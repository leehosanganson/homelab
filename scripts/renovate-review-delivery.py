"""Fail closed when a run exits without its review in the sticky comment."""

import json
import os
from pathlib import Path

STICKY_MARKER = "<!-- renovate-review:sticky -->"


def delivered(pages, marker):
    return any(
        comment.get("user", {}).get("login") == "github-actions[bot]"
        and STICKY_MARKER in comment.get("body", "")
        and marker in comment.get("body", "")
        and "Renovate PR Review Summary" in comment.get("body", "")
        and "**Recommendation:**" in comment.get("body", "")
        for page in pages
        for comment in page
    )


if __name__ == "__main__":
    pages = json.loads(Path("review-comments.json").read_text())
    if not delivered(pages, os.environ["RUN_MARKER"]):
        raise SystemExit("No matching review comment delivered; process exit alone is not completion")
    print("Verified review comment delivery (not a review-quality assessment)")
