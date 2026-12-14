"""Decide whether a Renovate PR needs a fresh review and collect trusted review inputs."""

import hashlib
import json
import os
from pathlib import Path

STICKY_MARKER = "<!-- renovate-review:sticky -->"
REVIEW_BOT = "github-actions[bot]"
AGE_CHECK = "renovate/stability-days"
DIFF_LIMIT = 20000


def fingerprint(diff):
    """Hash only the changed lines, so a rebase onto a newer main keeps the same fingerprint."""
    changed = [
        line
        for line in diff.splitlines()
        if line.startswith("diff --git ")
        or (line[:1] in "+-" and not line.startswith(("+++", "---")))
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


def truncate(diff, limit=DIFF_LIMIT):
    if len(diff) <= limit:
        return diff
    return diff[:limit] + f"\n[diff truncated after {limit} characters; read the full files under review-context/]\n"


def prepare(diff, comment_pages, status, force=False):
    value = fingerprint(diff)
    existing = sticky_comment(comment_pages)
    reviewed = existing is not None and diff_marker(value) in existing.get("body", "")
    return {
        "fingerprint": value,
        "comment_id": str(existing["id"]) if existing else "",
        "age_state": age_state(status),
        "skip": "true" if reviewed and not force else "false",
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
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        for key, value in result.items():
            output.write(f"{key}={value}\n")
    if result["skip"] == "true":
        print(f"Skipping: the sticky review already covers diff {result['fingerprint']}")
    else:
        print(f"Reviewing diff {result['fingerprint']} (release age check: {result['age_state']})")
