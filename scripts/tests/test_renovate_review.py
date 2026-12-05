"""Regression checks for the open-ended Renovate review context budget."""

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


class DeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("delivery", ROOT / "scripts/renovate-review-delivery.py")
        cls.delivery = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.delivery)

    def test_requires_bot_comment_for_this_run_and_commit(self):
        marker = "<!-- renovate-review:1:1:abc -->"
        comment = {"user": {"login": "github-actions[bot]"}, "body": marker + "\\n## PR Review Summary\\nRecommendation: NO-GO"}
        self.assertTrue(self.delivery.delivered([[comment]], marker))
        self.assertFalse(self.delivery.delivered([], marker))
        self.assertFalse(self.delivery.delivered([[comment]], "other-run"))
        comment["user"]["login"] = "someone-else"
        self.assertFalse(self.delivery.delivered([[comment]], marker))


if __name__ == "__main__":
    unittest.main()
