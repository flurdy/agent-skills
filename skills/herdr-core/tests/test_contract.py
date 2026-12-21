"""Offline instruction contracts for the herdr-core discovery stub."""

import re
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
ROOT = SKILL.parents[1]


class HerdrCoreContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (SKILL / "SKILL.md").read_text()
        cls.front = cls.text.split("---", 2)[1]
        cls.flat = " ".join(cls.text.split())

    def assert_phrases(self, *phrases):
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, self.flat)

    def test_metadata_and_read_only_discovery_grants(self):
        self.assertIn("name: herdr-core", self.front)
        self.assertIn("model-tier: standard", self.front)
        self.assertIn("model: sonnet", self.front)
        self.assertIn("effort: medium", self.front)
        grants = re.search(r'^allowed-tools: "(.*)"$', self.front, re.M).group(1)
        self.assertEqual(
            grants.split(","),
            [
                "Read",
                "AskUserQuestion",
                "Bash(hc --skill)",
                "Bash(hc -V)",
                "Bash(hc --help)",
                "Bash(herdr-app --skill)",
                "Bash(herdr-app --version)",
                "Bash(herdr-app --help)",
            ],
        )

    def test_loads_bundled_guides_and_rejects_legacy_herdr(self):
        self.assert_phrases(
            "never** `herdr`",
            "`$HC_TERMINAL_ID`",
            "hc --skill",
            "herdr-app --skill",
            "Do not run bare `herdr-app`",
            "Do not install, update, start, or restart",
        )

    def test_preserves_delegation_peer_session_and_billing_boundaries(self):
        self.assert_phrases(
            "supply CLI syntax, not extra authority",
            "[delegate-work](../delegate-work/SKILL.md)",
            "overriding harness policy",
            "[peer-session](../peer-session/SKILL.md)",
            "metered-model billing consent",
        )

    def test_catalog_and_test_gate(self):
        catalog = (ROOT / "skills/README.md").read_text()
        rows = re.findall(r"^\| herdr-core \|(.*)\|$", catalog, re.M)
        self.assertEqual(len(rows), 1)
        for term in ("hc", "herdr-app", "bundled guides"):
            self.assertIn(term, rows[0])
        makefile = (ROOT / "Makefile").read_text()
        targets = makefile.split("TEST_TARGETS :=", 1)[1].split("test:", 1)[0]
        self.assertIn("test-herdr-core", targets)
        self.assertIn("-s skills/herdr-core/tests", makefile)


if __name__ == "__main__":
    unittest.main()
