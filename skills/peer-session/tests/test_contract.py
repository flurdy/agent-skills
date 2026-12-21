"""Offline instruction contracts; these do not message sessions or execute an agent."""

import re
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
ROOT = SKILL.parents[1]


class PeerSessionContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (SKILL / "SKILL.md").read_text()
        cls.front = cls.text.split("---", 2)[1]
        cls.flat = " ".join(cls.text.split())

    def assert_phrases(self, *phrases):
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                self.assertTrue(phrase in self.flat, f"missing: {phrase}")

    def test_metadata_grants_only_messaging_and_host_skills(self):
        self.assertIn("name: peer-session", self.front)
        self.assertIn("model-tier: standard", self.front)
        self.assertIn("effort: high", self.front)
        grants = re.search(r'^allowed-tools: "(.*)"$', self.front, re.M).group(1)
        self.assertEqual(
            grants.split(","),
            ["Read", "AskUserQuestion", "ToolSearch", "ListAgents", "SendMessage", "Skill(orca-cli)", "Skill(herdr-core)"],
        )
        description = re.search(r"^description: (.*)$", self.front, re.M).group(1)
        for term in ("native Claude Code", "Orca", "Herdr", "transport switching"):
            self.assertIn(term, description)

    def test_one_transport_chosen_up_front_without_automatic_switching(self):
        self.assert_phrases(
            "## Choose one transport",
            "another live Claude Code session on this machine",
            "Pi callers or recipients, other machines without a native Remote Control row",
            "a Remote Control session `ListAgents` lists from another machine",
            "`ToolSearch` **if exposed**",
            "Use only `to`, `message`, `summary` and `notify_when_idle`",
            "native is unavailable for this run",
            "Pi exposes neither tool",
            "Never switch transport automatically",
            "a new, separately approved request",
        )
        self.assertFalse("not a second transport" in self.flat, "stale single-transport rule")
        for section in ("## 1.", "## 2.", "## 3.", "## 4."):
            body = self.text.split(section, 1)[1].split("\n## ", 1)[0]
            with self.subTest(section=section):
                self.assertLess(body.index("### Native"), body.index("### Orca"))
                self.assertIn("### Herdr", body)
                self.assertLess(body.index("### Orca"), body.index("### Herdr"))

    def test_native_binding_excludes_self_and_never_guesses(self):
        self.assert_phrases(
            "Call `ListAgents` once",
            "Remote Control sessions on other machines",
            "subagents, agent-team teammates, cloud rows",
            "a Remote Control row may be this session itself",
            "same name, kind, short identifier and working directory",
            "can't receive cross-session messages",
            "not proof of identity, ownership or liveness",
            "Exclude self only when this session is positively identified",
            "the candidate stays ambiguous",
            "short identifier",
            "never guess between same-project peers",
        )

    def test_identification_pings_need_separate_consent(self):
        self.assert_phrases(
            "#### Optional identification pings",
            "identification only, no action needed",
            "may start a turn and use that session's quota",
            "untrusted self-reports",
            "never bind identity",
            "Ping approval never authorizes the request itself",
            "no second batch",
        )

    def test_ping_choices_cannot_expand_to_unrelated_sessions(self):
        pings = self.text.split("#### Optional identification pings", 1)[1].split("### Orca", 1)[0]
        flat = " ".join(pings.split())
        for phrase in (
            "Only offer candidates within the user's requested project/session scope",
            "Never offer a `ping all sessions` option",
            "confirm the candidate subset with the user",
            "revalidate each bound address before its ping",
        ):
            with self.subTest(phrase=phrase):
                self.assertTrue(phrase in flat, f"missing: {phrase}")

    def test_native_message_is_bounded_and_cannot_launder_permissions(self):
        self.assert_phrases(
            "**4 KiB UTF-8**",
            "first line self-contained",
            "status, facts, decisions or one question",
            "denied, blocked or unauthorized in the caller's session",
            "cannot approve prompts in the recipient",
            "single correlated native reply",
            "only from the main conversation",
        )

    def test_native_receipts_and_replies_stay_unverified_until_correlated(self):
        self.assert_phrases(
            "call `ListAgents` again",
            "`SendMessage` exactly once",
            "`Not sent`",
            "Readiness only",
            "**outcome unknown**",
            "Do not sleep, poll or start a watcher",
            "whose first line carries the request ID",
            "label it late",
            "**response unverified**",
        )
        evidence = self.text.split("## 3.", 1)[1].split("### Orca", 1)[0]
        self.assertFalse("turn_started" in evidence, "native evidence borrows Orca terms")

    def test_orca_path_is_preserved(self):
        self.assert_phrases(
            "at most 20 lines",
            "`satisfied: true`",
            "**16 KiB**",
            "`0600`",
            "`turn_started`",
            "**120 seconds after send**",
            "same-request recovery",
            "Never send to an implicit active/current terminal",
        )

    def herdr_section(self, number, *phrases):
        section = self.text.split(f"## {number}.", 1)[1].split("\n## ", 1)[0]
        self.assertIn("### Herdr", section)
        body = " ".join(section.split("### Herdr", 1)[1].split("\n### ", 1)[0].split())
        for phrase in phrases:
            with self.subTest(section=number, phrase=phrase):
                self.assertIn(phrase, body)

    def test_herdr_requires_explicit_choice_and_version_matched_capabilities(self):
        self.assert_phrases(
            "ask herdr:<terminal-id>", "tell herdr:<terminal-id>", "**herdr-core**",
            "`hc --skill`", "`hc schema`", "`hc send --help`", "not `herdr`",
            "no global preference", "ask before discovery", "never install",
        )

    def test_herdr_refuses_ambiguous_recovered_busy_or_draft_targets(self):
        self.herdr_section(
            1, "same machine", "`core.id`", "`created_ms`", "`foreground.pid`",
            "`foreground.name`", "`foreground.cwd`", "`status.app`", "`turn`", "`/session`",
            "exclude self", "session ID", "`state=live`", "`status.state=idle`",
            "`done`", "`working`", "`blocked`", "`error`", "at most 20 lines",
            "blank editor", "draft", "stop", "never clear",
        )

    def test_herdr_approval_and_private_reply_route(self):
        self.herdr_section(
            2, "`ask`", "`tell`", "private artifact", "session ID", "stable sender",
            "`HC_TERMINAL_ID`", "hands off", "not atomic", "return-send hints",
        )
        self.assert_phrases(
            "### Private artifact rules (Orca and Herdr)", "Herdr: the bound tuple",
            "unknown billing needs explicit current-request consent", "approval **before every send**",
        )

    def test_herdr_checks_before_one_conditional_send_and_limits_evidence(self):
        self.herdr_section(
            3, "immediately before", "repeat section 1", "invalidates approval", "exactly once",
            "`hc send --if idle --json", "Never use `--force`", "`--timeout`", "outer deadline",
            "`turn` matching preflight", "`started: true`", "Input submitted, not an answer or completion",
            "**outcome unknown**", "never retry",
        )
        self.herdr_section(
            4, "For `tell`, stop at the receipt", "For `ask` after confirmed submission, allow one",
            "120 seconds", "`hc wait", "`not_started`", "request ID", "`ended: true`", "one turn advance",
            "session ID", "unverified", "no polling", "Only the correlated artifact",
        )

    def test_catalog_docs_and_test_gate(self):
        catalog = (ROOT / "skills/README.md").read_text()
        rows = re.findall(r"^\| peer-session \|(.*)\|$", catalog, re.M)
        self.assertEqual(len(rows), 1)
        for route in ("native", "Herdr", "Orca"):
            self.assertIn(route, rows[0])
        makefile = (ROOT / "Makefile").read_text()
        targets = makefile.split("TEST_TARGETS :=", 1)[1].split("test:", 1)[0]
        self.assertIn("test-peer-session", targets)
        self.assertIn("-s skills/peer-session/tests", makefile)
        self.assertTrue((SKILL / "tests/README.md").is_file())
        self.assert_phrases("human-operated native pilot", "not live-delivery evidence")


if __name__ == "__main__":
    unittest.main()
