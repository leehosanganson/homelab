"""Decide whether a Renovate PR needs a fresh review and collect trusted review inputs."""

import hashlib
import json
import os
from pathlib import Path
import re

STICKY_MARKER = "<!-- renovate-review:sticky -->"
REVIEW_BOT = "github-actions[bot]"
AGE_CHECK = "renovate/stability-days"
DIFF_LIMIT = 20000
AGE_LABEL = "**Release age at last run (Renovate `renovate/stability-days` check):**"
AGE_TEXT = {
    "success": "passed",
    "pending": "pending; Renovate will not automerge until it passes",
    "failure": "failed",
    "not-reported": "not reported by Renovate for this update",
}
HEADER_LINE = re.compile(r"^(\+\+\+|---) (a/|b/|/dev/null)")


def fingerprint(diff):
    """Hash only the changed lines, so a rebase onto a newer main keeps the same fingerprint."""
    changed = [
        line
        for line in diff.splitlines()
        if line.startswith("diff --git ") or (line[:1] in "+-" and not HEADER_LINE.match(line))
    ]
    return hashlib.sha256("\n".join(changed).encode()).hexdigest()[:16]


def diff_marker(value):
    return f"<!-- renovate-review:diff:{value} -->"


def sticky_comment(pages):
    for page in pages:
        for comment in page:
            if comment.get("user", {}).get("login") == REVIEW_BOT and STICKY_MARKER in comment.get("body", ""):
                return comment
    return None


def age_state(status):
    for entry in status.get("statuses", []):
        if entry.get("context") == AGE_CHECK:
            return entry.get("state", "unknown")
    return "not-reported"


def age_line(state):
    return f"{AGE_LABEL} {AGE_TEXT.get(state, state)}"


def refresh_age(body, state):
    """Return the sticky body with the current release-age line, or None if it is already current."""
    pattern = re.compile(rf"^{re.escape(AGE_LABEL)}.*$", re.M)
    if not pattern.search(body) or age_line(state) in body:
        return None
    return pattern.sub(lambda _: age_line(state), body, count=1)


def truncate(diff, limit=DIFF_LIMIT):
    if len(diff) <= limit:
        return diff
    return diff[:limit] + f"\n[diff truncated after {limit} characters; read the full files under review-context/]\n"


def prepare(diff, comment_pages, status, force=False):
    value = fingerprint(diff)
    existing = sticky_comment(comment_pages)
    reviewed = existing is not None and diff_marker(value) in existing.get("body", "")
    state = age_state(status)
    skip = reviewed and not force
    refreshed = refresh_age(existing["body"], state) if skip else None
    return {
        "fingerprint": value,
        "comment_id": str(existing["id"]) if existing else "",
        "age_state": state,
        "age_line": age_line(state),
        "skip": "true" if skip else "false",
        "refresh_age": "true" if refreshed else "false",
        "refreshed_body": refreshed,
    }


if __name__ == "__main__":
    diff = Path("pr.diff").read_text()
    result = prepare(
        diff,
        json.loads(Path("review-comments-before.json").read_text()),
        json.loads(Path("pr-status.json").read_text()),
        force=os.environ.get("FORCE_REVIEW") == "true",
    )
    Path("pr-diff-for-prompt.txt").write_text(truncate(diff))
    refreshed = result.pop("refreshed_body")
    if refreshed:
        Path("review-body.md").write_text(refreshed)
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        for key, value in result.items():
            output.write(f"{key}={value}\n")
    if result["skip"] == "true":
        print(f"Skipping: the sticky review already covers diff {result['fingerprint']}")
        if refreshed:
            print(f"Updating the release-age line: {result['age_line']}")
    else:
        print(f"Reviewing diff {result['fingerprint']} (release age check: {result['age_state']})")
