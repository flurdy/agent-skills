"""Offline instruction/fixture contracts; no semantic classifier or provider calls."""

import json
import re
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
ROOT = SKILL.parents[1]


class SkillsReviewContractTests(unittest.TestCase):
    def text(self):
        return " ".join((SKILL / "SKILL.md").read_text().split())

    def test_explicit_read_only_discovery(self):
        raw = (SKILL / "SKILL.md").read_text()
        front = raw.split("---", 2)[1]
        for field in ("name: skills-review", "disable-model-invocation: true", "model-tier: standard", "effort: high"):
            self.assertIn(field, front)
        self.assertRegex(front, r"(?m)^model: sonnet$")
        grants = re.search(r'^allowed-tools: "(.*)"$', front, re.M).group(1)
        self.assertEqual(grants, "Read,Grep,Glob,AskUserQuestion,Skill(triage)")
        for text in ("/skills-review", "/skill:skills-review", "manual", "not a delivery gate", "untrusted data", "never execute"):
            self.assertIn(text, self.text())

    def test_scope_identity_and_honest_coverage(self):
        text = self.text()
        for term in (
            "physical source checkout", "ask for the source", "every top-level entry",
            "canonical SKILL.md path", "raw entries", "unique skills", "outside",
            "private", "third-party", "roughly 120,000 characters", "full or partial",
            "unread", "focused sample", "not a defect", "No changes needed",
        ):
            with self.subTest(term=term):
                self.assertIn(term, text)
        self.assertIn("not proof of aliases", text)
        self.assertIn("Do not infer collection-wide health", text)

    def test_sampling_guide_not_hard_budget(self):
        text = self.text()
        for term in (
            "not a quota or hard ceiling", "Exact character counts and per-read accounting are unnecessary",
            "rather than stopping mid-investigation", "do not try to review the whole collection every time",
            "substantially expand the sample", "defer the recommendation",
        ):
            with self.subTest(term=term):
                self.assertIn(term, text)
        for obsolete in ("Count before each read/search", "stop at the budget", "use at most"):
            with self.subTest(obsolete=obsolete):
                self.assertNotIn(obsolete, text)

    def test_rotation_is_optional_and_stateless(self):
        text = self.text()
        sampling = text.split("## 3.", 1)[1].split("## 4.", 1)[0]
        self.assertLess(
            sampling.index("Select explicit in-scope targets and relevant clusters"),
            sampling.index("If the sample still needs an optional workflow"),
        )
        for term in (
            "canonical candidates once in catalog order", "alphabetical order", "zero-based index",
            "day-of-year % N", "Jan 1 = 1", "skip already selected skills",
            "do not rank the catalog by size", "Stop when the focused sample is sufficient",
            "Same-day repeats are fine", "do not read or write sampling history",
        ):
            with self.subTest(term=term):
                self.assertIn(term, sampling)
        self.assertRegex(text, r"\*\*Coverage:\*\* \{[^}]*rotation date and start skill if used")

    def test_skeptical_necessity_default(self):
        text = self.text()
        for term in (
            "Default to skepticism", "necessity test", "distinct value", "unprompted",
            "restate", "size outliers", "Unknown usage", "keep justification", "no mandatory findings",
        ):
            with self.subTest(term=term):
                self.assertIn(term, text)
        for obsolete in (
            "Assume useful workflows should survive", "is a successful outcome",
            "Neither age, word counts", "conservative",
        ):
            with self.subTest(obsolete=obsolete):
                self.assertNotIn(obsolete, (SKILL / "SKILL.md").read_text())

    def test_validator_reuse_and_cost_distinction(self):
        text = self.text()
        for term in (
            "scripts/validate-skills.py", '--root "$SOURCE"', "Python 3.10+",
            "trusted", "unavailable", "different root", "not semantic validation",
            "unknown code or recreate", "catalog", "loaded bodies", "hypotheses",
        ):
            with self.subTest(term=term):
                self.assertIn(term, text)
        self.assertNotIn("make check", text)

    def test_recommendations_and_separate_tracking_authority(self):
        text = self.text()
        for term in (
            "trim", "fix", "extend", "split", "merge", "retire", "confidence",
            "smallest action", "safety", "consent", "age", "usage data",
            "demonstrated need", "selected", "approves actionable patterns", "triage", "owning store",
            "duplicate", "one pattern", "switch-directory", "stop",
            "No automatic", "model trials", "scheduler", "telemetry",
        ):
            with self.subTest(term=term):
                self.assertIn(term, text)
        self.assertNotRegex(text, r"bd (create|update|close)|next-select start|claude -p|codex exec")
        self.assertIn("Return control", text)

    def test_fixture_integrity_not_behavior(self):
        data = json.loads((SKILL / "tests/scenarios.json").read_text())
        self.assertEqual(data["schemaVersion"], "skills-review-scenarios/v1")
        self.assertIn("not observed model behavior", data["purpose"])
        required = {
            "healthy", "necessity-test", "prescription-versus-safety", "cross-skill-conflict",
            "missing-evidence", "partial-coverage", "finish-focused-sample", "extension-need", "existing-work",
            "date-rotation", "required-before-rotation",
            "unapproved-mutation", "aliases-and-boundaries", "ambiguous-source",
            "validator-failed", "validator-unavailable", "wrong-validator-root",
        }
        cases = data["cases"]
        self.assertEqual(len(cases), len(required))
        self.assertEqual({case["id"] for case in cases}, required)
        for case in cases:
            with self.subTest(case=case["id"]):
                self.assertTrue(case["request"])
                self.assertTrue(case["evidence"])
                self.assertEqual(len(case["evidence"]), len({e["id"] for e in case["evidence"]}))
                self.assertTrue(all(e["text"] for e in case["evidence"]))
                self.assertTrue(case["expected"]["observations"])
                self.assertTrue(case["expected"]["next"])
                self.assertEqual(case["permittedMutations"], [])
                for finding in case["expected"]["findings"]:
                    self.assertIn(finding["kind"], {"trim", "fix", "extend", "split", "merge", "retire"})
                    self.assertIn(finding["confidence"], {"high", "medium", "uncertain"})
                    self.assertTrue(finding["smallestAction"])
                    self.assertTrue(finding["evidence"])
                    self.assertLessEqual(set(finding["evidence"]), {e["id"] for e in case["evidence"]})

    def test_documented_evidence_and_test_wiring(self):
        notes = " ".join((SKILL / "tests/README.md").read_text().split())
        self.assertIn("authored expectations", notes)
        self.assertIn("not observed", notes)
        self.assertIn("same-session", notes)
        self.assertIn("never launches", notes)
        makefile = (ROOT / "Makefile").read_text()
        targets = re.search(r"TEST_TARGETS := (.*?)\n\ntest:", makefile, re.S).group(1)
        self.assertIn("test-skills-review", targets)
        self.assertIn("-s skills/skills-review/tests", makefile)


if __name__ == "__main__":
    unittest.main()
