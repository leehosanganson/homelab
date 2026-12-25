"""Regression checks for the Renovate review workflow, scripts, and agent boundaries."""

import importlib.util
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
SERVER_CONTEXT = 65536
# Largest observed request minus the old 61,440-token compaction threshold.
OBSERVED_OVERSHOOT = 73718 - 61440


class ReviewBudgetTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((ROOT / ".github/opencode/opencode.json").read_text())

    def test_compaction_leaves_room_for_observed_tool_result_growth(self):
        provider, model = self.config["agent"]["dependency-reviewer"]["model"].split("/", 1)
        limits = self.config["provider"][provider]["models"][model]["limit"]
        reserve = self.config["compaction"]["reserved"]
        # OpenCode 1.19.6 session/overflow.ts uses reserved only with limit.input.
        threshold = limits["input"] - reserve if limits.get("input") else limits["context"] - limits["output"]
        self.assertGreater(threshold, 0)
        self.assertLessEqual(threshold + OBSERVED_OVERSHOOT + limits["output"], SERVER_CONTEXT)

    def test_install_version_check_does_not_depend_on_next_step_path(self):
        workflow = (ROOT / ".github/workflows/renovate-review.yml").read_text()
        self.assertIn('"$HOME/.opencode/bin/opencode" --version', workflow)

    def test_both_providers_allow_reasoning_and_final_review(self):
        for provider in ("llama-cpp", "litellm"):
            limits = self.config["provider"][provider]["models"]["local-model"]["limit"]
            self.assertGreaterEqual(limits["output"], 8192)
            self.assertEqual(limits["context"], SERVER_CONTEXT)

    def test_local_review_uses_low_reasoning_without_disabling_thinking(self):
        provider, model = self.config["agent"]["dependency-reviewer"]["model"].split("/", 1)
        options = self.config["provider"][provider]["models"][model]["options"]
        self.assertEqual(options["reasoningEffort"], "low")

    def test_request_allows_full_output_at_observed_decode_speed(self):
        provider, model = self.config["agent"]["dependency-reviewer"]["model"].split("/", 1)
        settings = self.config["provider"][provider]
        # Observed long request: 92 seconds of prefill, about 8.5 output tokens/s.
        required_ms = (92 + settings["models"][model]["limit"]["output"] / 8.5) * 1000
        self.assertGreaterEqual(settings["options"]["timeout"], required_ms)
        self.assertLessEqual(settings["options"]["timeout"], 20 * 60 * 1000)
        self.assertEqual(settings["options"]["chunkTimeout"], 60000)

    def test_review_stays_open_ended(self):
        self.assertTrue(self.config["compaction"]["auto"])
        self.assertTrue(self.config["compaction"]["prune"])
        for name in ("dependency-reviewer", "general", "explore", "scout"):
            self.assertNotIn("steps", self.config["agent"][name])
            self.assertNotIn("maxSteps", self.config["agent"][name])


class ReplayTargetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("review_target", ROOT / "scripts/renovate-review-target.py")
        cls.target = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.target)

    def pr(self):
        return {
            "number": 1364,
            "state": "open",
            "title": "dependency update",
            "head": {"ref": "renovate/immich", "sha": "a" * 40, "repo": {"full_name": "owner/repo"}},
            "base": {"repo": {"full_name": "owner/repo"}},
        }

    def test_accepts_exact_open_same_repository_renovate_head(self):
        self.assertEqual(self.target.validate(self.pr(), "owner/repo", "1364"), "a" * 40)

    def test_rejects_wrong_target_closed_fork_and_non_renovate(self):
        for field, value in (("number", 99), ("state", "closed")):
            pr = self.pr()
            pr[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.target.validate(pr, "owner/repo", "1364")
        for field, value in (("ref", "feature/test"), ("sha", "main"), ("repo", None), ("repo", {"full_name": "fork/repo"})):
            pr = self.pr()
            pr["head"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.target.validate(pr, "owner/repo", "1364")

    def test_rejects_other_base_repository(self):
        pr = self.pr()
        pr["base"]["repo"]["full_name"] = "other/repo"
        with self.assertRaises(ValueError):
            self.target.validate(pr, "owner/repo", "1364")

    def test_workflow_checks_out_base_before_running_trusted_code(self):
        workflow = (ROOT / ".github/workflows/renovate-review.yml").read_text()
        trusted_ref = "ref: ${{ github.event.pull_request.base.sha || github.workflow_sha }}"
        self.assertIn(trusted_ref, workflow)
        self.assertLess(workflow.index(trusted_ref), workflow.index("python3 scripts/renovate-review-target.py"))
        self.assertIn("ref: ${{ steps.pr-details.outputs.sha }}", workflow)
        self.assertIn("path: review-context", workflow)
        self.assertEqual(workflow.count("persist-credentials: false"), 2)

    def test_rejects_untrusted_number_syntax(self):
        for number in ("0", "-1", "1/../../issues", "1364\\nother=value"):
            with self.subTest(number=number), self.assertRaises(ValueError):
                self.target.validate(self.pr(), "owner/repo", number)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


REVIEW = """## Renovate PR Review Summary

**PR:** 1416 — update prowlarr digest

### 1. Breaking Changes
None detected

### 2. Security Risk
No HIGH/CRITICAL vulnerabilities found

### 3. Version Compatibility
All dependencies in sync

### 4. Deployment Impact
No deployment impact expected

### 5. Upgrade Rationale
Routine rebuild of linuxserver/prowlarr@sha256:abc.

**Recommendation:** GO — routine digest refresh
"""

DIFF = """diff --git a/kubernetes/apps/x/deployment.yaml b/kubernetes/apps/x/deployment.yaml
index 1111111..2222222 100644
--- a/kubernetes/apps/x/deployment.yaml
+++ b/kubernetes/apps/x/deployment.yaml
@@ -20,7 +20,7 @@ spec:
       containers:
-          image: app:1.0@sha256:old
+          image: app:1.0@sha256:new
"""


def comment(body, login="github-actions[bot]", id=7):
    return {"id": id, "user": {"login": login}, "body": body}


class PrepareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prepare = load("prepare", "scripts/renovate-review-prepare.py")

    def test_rebase_keeps_fingerprint_but_version_change_does_not(self):
        rebased = DIFF.replace("index 1111111..2222222", "index 3333333..4444444").replace("@@ -20,7 +20,7 @@", "@@ -25,7 +25,7 @@")
        self.assertEqual(self.prepare.fingerprint(DIFF), self.prepare.fingerprint(rebased))
        self.assertNotEqual(self.prepare.fingerprint(DIFF), self.prepare.fingerprint(DIFF.replace("sha256:new", "sha256:newer")))

    def test_skips_only_when_sticky_bot_comment_covers_this_diff(self):
        marker = self.prepare.diff_marker(self.prepare.fingerprint(DIFF))
        status = {"statuses": [{"context": "renovate/stability-days", "state": "success"}]}
        reviewed = [[comment(self.prepare.STICKY_MARKER + marker)]]
        self.assertEqual(self.prepare.prepare(DIFF, reviewed, status)["skip"], "true")
        self.assertEqual(self.prepare.prepare(DIFF, reviewed, status, force=True)["skip"], "false")
        self.assertEqual(self.prepare.prepare(DIFF, [[comment(marker)]], status)["skip"], "false")
        self.assertEqual(self.prepare.prepare(DIFF, [[comment(self.prepare.STICKY_MARKER + marker, login="someone")]], status)["skip"], "false")
        stale = [[comment(self.prepare.STICKY_MARKER + self.prepare.diff_marker("0" * 16), id=42)]]
        result = self.prepare.prepare(DIFF, stale, status)
        self.assertEqual((result["skip"], result["comment_id"], result["age_state"]), ("false", "42", "success"))

    def test_yaml_document_separator_changes_count(self):
        removed = DIFF.replace("-          image: app:1.0@sha256:old", "----\n-          image: app:1.0@sha256:old")
        self.assertNotEqual(self.prepare.fingerprint(DIFF), self.prepare.fingerprint(removed))

    def test_refreshes_stale_age_line_without_new_review(self):
        marker = self.prepare.diff_marker(self.prepare.fingerprint(DIFF))
        body = "\n".join([self.prepare.STICKY_MARKER, marker, "## Renovate PR Review Summary", "", self.prepare.age_line("pending"), "", "rest"])
        passed = {"statuses": [{"context": "renovate/stability-days", "state": "success"}]}
        result = self.prepare.prepare(DIFF, [[comment(body)]], passed)
        self.assertEqual((result["skip"], result["refresh_age"]), ("true", "true"))
        self.assertIn(self.prepare.age_line("success"), result["refreshed_body"])
        self.assertNotIn(self.prepare.age_line("pending"), result["refreshed_body"])
        current = self.prepare.prepare(DIFF, [[comment(result["refreshed_body"])]], passed)
        self.assertEqual(current["refresh_age"], "false")
        self.assertIsNone(current["refreshed_body"])

    def test_reports_missing_age_check(self):
        self.assertEqual(self.prepare.prepare(DIFF, [], {"statuses": []})["age_state"], "not-reported")

    def test_truncates_large_diffs_for_the_prompt(self):
        text = self.prepare.truncate("x" * 30000)
        self.assertLess(len(text), 21000)
        self.assertIn("review-context/", text)


class PublishTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.publish = load("publish", "scripts/renovate-review-publish.py")

    def events(self, *messages):
        lines = ["not json", json.dumps({"type": "step_start", "part": {}})]
        for index, texts in enumerate(messages):
            for text in texts:
                lines.append(json.dumps({"type": "text", "part": {"messageID": f"msg_{index}", "text": text}}))
        return lines

    def test_uses_last_message_with_review_and_drops_preamble(self):
        text = self.publish.final_text(self.events(["thinking"], ["Here it is:\n\n```markdown\n" + REVIEW[:40], REVIEW[40:] + "```"]))
        review = self.publish.extract_review(text)
        self.assertTrue(review.startswith("## Renovate PR Review Summary"))
        self.assertTrue(review.endswith("routine digest refresh"))

    def test_rejects_missing_review_sections_or_recommendation(self):
        with self.assertRaises(ValueError):
            self.publish.final_text(self.events(["Let me search for CVEs"]))
        with self.assertRaises(ValueError):
            self.publish.extract_review(REVIEW.replace("### 2. Security Risk", "### 2. Notes"))
        with self.assertRaises(ValueError):
            self.publish.extract_review(REVIEW.replace("**Recommendation:** GO", "Recommendation: maybe"))

    def test_strips_fake_markers_and_defuses_mentions(self):
        review = self.publish.extract_review(REVIEW + "\n<!-- renovate-review:sticky -->\nping @someone and see.@other")
        self.assertNotIn("<!--", review)
        self.assertIn("@\u200bsomeone", review)
        self.assertIn(".@\u200bother", review)
        self.assertIn("prowlarr@sha256:abc", review)

    def test_body_carries_markers_and_workflow_age_result(self):
        body = self.publish.build_body(REVIEW.strip(), "AGE LINE", "<!-- diff -->", "<!-- run -->")
        self.assertTrue(body.startswith(self.publish.STICKY_MARKER + "\n<!-- diff -->\n<!-- run -->\n## Renovate PR Review Summary"))
        self.assertIn("\n\nAGE LINE\n\n**PR:**", body)

    def test_rejects_unfilled_recommendation_template(self):
        with self.assertRaises(ValueError):
            self.publish.extract_review(REVIEW.replace("**Recommendation:** GO —", "**Recommendation:** GO / NO-GO —"))
        self.assertIn("NO-GO", self.publish.extract_review(REVIEW.replace("**Recommendation:** GO", "**Recommendation:** NO-GO")))

    def test_strips_nested_and_unclosed_markers(self):
        review = self.publish.extract_review(REVIEW + "\n<<!-- x -->!-- renovate-review:sticky -->\nhidden <!-- rest")
        self.assertNotIn("<!--", review)
        self.assertIn("&lt;!-- rest", review)


class DeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.delivery = load("delivery", "scripts/renovate-review-delivery.py")
        cls.publish = load("publish", "scripts/renovate-review-publish.py")

    def test_requires_sticky_bot_comment_for_this_run(self):
        marker = "<!-- renovate-review:run:1:1:abc -->"
        posted = comment(self.publish.build_body(REVIEW.strip(), "age", "<!-- diff -->", marker))
        self.assertTrue(self.delivery.delivered([[posted]], marker))
        self.assertFalse(self.delivery.delivered([], marker))
        self.assertFalse(self.delivery.delivered([[posted]], "<!-- renovate-review:run:2:1:abc -->"))
        self.assertFalse(self.delivery.delivered([[comment(marker + REVIEW)]], marker))
        posted["user"]["login"] = "someone-else"
        self.assertFalse(self.delivery.delivered([[posted]], marker))


class AgentBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((ROOT / ".github/opencode/opencode.json").read_text())
        self.workflow = (ROOT / ".github/workflows/renovate-review.yml").read_text()

    def test_review_agents_cannot_run_shell_or_reach_general_subagents(self):
        reviewer = self.config["agent"]["dependency-reviewer"]["permission"]
        self.assertEqual(reviewer["bash"], "deny")
        self.assertEqual(reviewer["question"], "deny")
        self.assertEqual(reviewer["task"], {"*": "deny", "dependency-explore": "allow"})
        explore = self.config["agent"]["dependency-explore"]["permission"]
        for tool in ("bash", "edit", "task", "webfetch", "websearch"):
            self.assertEqual(explore[tool], "deny", tool)

    def test_agent_step_gets_no_github_token_and_never_posts(self):
        start = self.workflow.index("- name: Run OpenCode Review Agent")
        step = self.workflow[start:self.workflow.index("- name:", start + 1)]
        self.assertNotIn("GITHUB_TOKEN", step)
        self.assertNotIn("gh pr comment", step)
        self.assertNotIn("Fallback rule", self.workflow)

    def test_digest_only_updates_skip_review_and_queue(self):
        reviewed = ("github.event_name == 'workflow_dispatch' || (startsWith(github.head_ref, 'renovate/') "
                    "&& github.head_ref != 'renovate/weekly-image-digests' "
                    "&& github.head_ref != 'renovate/factory-dev' "
                    "&& !contains(github.event.pull_request.title, ' digest to '))")
        concurrency = self.workflow[self.workflow.index("concurrency:"):self.workflow.index("jobs:")]
        self.assertIn(f"group: ${{{{ ({reviewed}) && github.workflow || format(", concurrency)
        self.assertIn("queue: max", concurrency)
        self.assertIn(f"if: ${{{{ {reviewed} }}}}", self.workflow)

    def test_review_format_matches_publish_validation(self):
        publish = load("publish", "scripts/renovate-review-publish.py")
        template = (ROOT / ".github/PULL_REQUEST_TEMPLATE/dependency-reviewer.md").read_text()
        self.assertTrue(template.startswith(publish.HEADING))
        for name in publish.SECTIONS:
            self.assertIn(name, template)
        self.assertNotIn("Release Age", template)


if __name__ == "__main__":
    unittest.main()
