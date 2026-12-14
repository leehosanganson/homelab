"""Turn the agent's final message into the sticky PR comment body, or fail closed."""

import json
import os
from pathlib import Path
import re

STICKY_MARKER = "<!-- renovate-review:sticky -->"
HEADING = "## Renovate PR Review Summary"
SECTIONS = ("Breaking Changes", "Security Risk", "Version Compatibility", "Deployment Impact", "Upgrade Rationale")
RECOMMENDATION = re.compile(r"\*\*Recommendation:\*\*\s*(GO|NO-GO)\b")
AGE_TEXT = {
    "success": "passed",
    "pending": "pending; Renovate will not automerge until it passes",
    "failure": "failed",
    "not-reported": "not reported by Renovate for this update",
}
MAX_BODY = 60000


def final_text(lines):
    """Return the text of the last assistant message that contains the review heading."""
    messages = {}
    order = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        part = event.get("part") or {}
        if event.get("type") != "text" or not isinstance(part.get("text"), str):
            continue
        message = part.get("messageID", "")
        if message not in messages:
            order.append(message)
            messages[message] = []
        messages[message].append(part["text"])
    for message in reversed(order):
        text = "".join(messages[message])
        if HEADING in text:
            return text
    raise ValueError("The agent produced no message containing the review heading")


def extract_review(text):
    review = text[text.rindex(HEADING):].strip()
    review = re.sub(r"\n```\s*$", "", review)
    review = re.sub(r"<!--.*?-->", "", review, flags=re.S)
    # Defuse @mentions without touching image references such as image@sha256:...
    review = re.sub(r"(?<![\w.])@(?=[A-Za-z0-9])", "@​", review)
    missing = [name for name in SECTIONS if not re.search(rf"^###\s*\d*\.?\s*{name}", review, re.M | re.I)]
    if missing:
        raise ValueError(f"Review is missing sections: {', '.join(missing)}")
    if not RECOMMENDATION.search(review):
        raise ValueError("Review has no '**Recommendation:** GO' or '**Recommendation:** NO-GO' line")
    return review


def build_body(review, age_state, diff_marker, run_marker):
    age = AGE_TEXT.get(age_state, age_state)
    heading, rest = review.split("\n", 1) if "\n" in review else (review, "")
    body = "\n".join(
        [
            STICKY_MARKER,
            diff_marker,
            run_marker,
            heading,
            "",
            f"**Release age (Renovate `renovate/stability-days` check):** {age}",
            "",
            rest.lstrip("\n"),
        ]
    )
    if len(body) > MAX_BODY:
        raise ValueError(f"Review body is {len(body)} characters; GitHub comments allow at most 65536")
    return body


if __name__ == "__main__":
    text = final_text(Path("review-events.jsonl").read_text().splitlines())
    review = extract_review(text)
    body = build_body(review, os.environ["AGE_STATE"], os.environ["DIFF_MARKER"], os.environ["RUN_MARKER"])
    Path("review-body.md").write_text(body)
    print(body)
