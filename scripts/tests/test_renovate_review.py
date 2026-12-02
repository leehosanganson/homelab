"""Regression checks for the open-ended Renovate review context budget."""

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

    def test_review_stays_open_ended(self):
        self.assertTrue(self.config["compaction"]["auto"])
        self.assertTrue(self.config["compaction"]["prune"])
        for name in ("dependency-reviewer", "general", "explore", "scout"):
            self.assertNotIn("steps", self.config["agent"][name])
            self.assertNotIn("maxSteps", self.config["agent"][name])


if __name__ == "__main__":
    unittest.main()
