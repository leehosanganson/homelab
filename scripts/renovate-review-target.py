"""Validate the exact Renovate PR head before starting a review."""

import json
import os
from pathlib import Path
import re


def validate(pr, repository, number):
    if not re.fullmatch(r"[1-9][0-9]*", number):
        raise ValueError("Invalid PR number")
    head = pr.get("head") or {}
    head_repository = head.get("repo") or {}
    base_repository = (pr.get("base") or {}).get("repo") or {}
    if (
        pr.get("number") != int(number)
        or pr.get("state") != "open"
        or head_repository.get("full_name") != repository
        or base_repository.get("full_name") != repository
        or not head.get("ref", "").startswith("renovate/")
        or not re.fullmatch(r"[0-9a-f]{40}", head.get("sha", ""))
    ):
        raise ValueError("Expected an open, same-repository Renovate PR with an exact head SHA")
    return head["sha"]


if __name__ == "__main__":
    number = os.environ["PR_NUM"]
    pr = json.loads(Path("pr_data.json").read_text())
    sha = validate(pr, os.environ["GITHUB_REPOSITORY"], number)
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        output.write(f"number={number}\nsha={sha}\n")
    print(f"Review target: PR {number}, commit {sha}")
