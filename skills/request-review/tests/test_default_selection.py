"""Offline contract: with no arguments the skill must not draft every open PR."""

import unittest
from pathlib import Path

TEXT = (Path(__file__).resolve().parents[1] / "SKILL.md").read_text()


class DefaultSelectionContract(unittest.TestCase):
    def test_ladder_precedes_the_open_pr_listing(self):
        flat = " ".join(TEXT.split())
        for phrase in ("**This session:**", "**Current branch:**", "**Otherwise ask.**"):
            self.assertIn(phrase, flat)
        self.assertLess(flat.index("**Current branch:**"), flat.rindex("gh-pr-list-open.sh"))

    def test_candidates_show_review_state_and_nothing_is_preselected(self):
        flat = " ".join(TEXT.split())
        for phrase in ("reviewDecision,reviewRequests,createdAt", "Preselect none", "never fold in an approved PR"):
            self.assertIn(phrase, flat)

    def test_usage_no_longer_promises_all_open_prs(self):
        self.assertNotIn("# all my open PRs", TEXT)


if __name__ == "__main__":
    unittest.main()
