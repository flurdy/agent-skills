from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).parents[2] / "pr-review-requests/scripts/format-request-dashboard.py"
SPEC = importlib.util.spec_from_file_location("format_request_dashboard", SCRIPT)
DASHBOARD = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = DASHBOARD
SPEC.loader.exec_module(DASHBOARD)

NOW = "2026-07-30T10:00:00Z"
HEAD = "a" * 40
OLD = "b" * 40


def review(author, state, at="2026-07-20T10:00:00Z", head=HEAD):
    return {"author": author, "state": state, "submittedAt": at, "headSha": head}


def pull(number, **extra):
    row = {"key": f"acme/widgets#{number}", "repository": "acme/widgets", "number": number,
           "url": f"https://github.com/acme/widgets/pull/{number}", "title": "Widget change",
           "author": "alice", "available": True, "isDraft": False, "headSha": HEAD, "ciHeadSha": HEAD,
           "checksState": "SUCCESS", "mergeState": "CLEAN", "reviewDecision": "REVIEW_REQUIRED",
           "otherReviews": [], "priorReview": None, "updatedAt": "2026-07-30T09:00:00Z",
           "requestEvent": {"createdAt": "2026-07-30T08:00:00Z", "requester": "alice"}}
    row.update(extra)
    return row


SETTLED = {"reviewDecision": "APPROVED", "updatedAt": "2026-07-20T10:00:00Z",
           "otherReviews": [review("bob", "APPROVED"), review("carol", "APPROVED")]}


def ask(number, **extra):
    fields = {"lastAskedAt": "2026-07-30T09:30:00Z", "askCount": 1, "askers": ["Dan"],
              "gist": "please look", "previous": False, "own": False, "channels": ["Squad"]}
    row = pull(number, **{**fields, **extra})
    row.pop("requestEvent")
    return row


def channel(asks, **extra):
    result = {"configured": True, "channels": [{"label": "Squad", "complete": True, "threads": [
        {"previous": False, "messageLink": "https://chat.example.com/root"}]}],
        "asks": asks, "ended": [], "newAsks": [], "errors": []}
    result.update(extra)
    return result


def render(requests=(), asks=None, policy=None, baseline=False, **extra):
    payload = {"now": NOW, "checkedAt": "10:00:00", "baseline": baseline,
               "collector": {"status": "complete", "requests": list(requests), "transitions": [],
                             "errors": [], "failedRepositories": []},
               "channel": asks}
    payload.update(extra)
    keys = [row["key"] for row in payload["collector"].get("requests") or []]
    payload.setdefault("feedback", {"summaries": {key: {"complete": True} for key in keys},
                                    "deltas": [], "errors": []})
    return DASHBOARD.render(payload, DASHBOARD.Policy(policy))


class DashboardTest(unittest.TestCase):
    def test_settled_team_request_is_hidden_and_counted(self):
        out = render([pull(1, requestSource="team", **SETTLED)])
        self.assertIn("1 open · 1 settled hidden", out)
        self.assertNotIn("widgets#1", out)
        self.assertNotIn("Detail", out)

    def test_recent_or_stale_or_short_of_minimum_stays_visible(self):
        cases = {
            "recent": {**SETTLED, "updatedAt": "2026-07-29T10:00:00Z"},
            "stale": {**SETTLED, "otherReviews": [review("bob", "APPROVED", head=OLD)]},
            "changes": {**SETTLED, "otherReviews": [review("bob", "APPROVED"),
                                                    review("carol", "CHANGES_REQUESTED")]},
        }
        for name, fields in cases.items():
            with self.subTest(name):
                self.assertIn("widgets#1", render([pull(1, requestSource="team", **fields)]))
        below = render([pull(1, requestSource="team", **SETTLED)],
                       policy={"repositories": {"acme/widgets": 3}})
        self.assertIn("widgets#1", below)

    def test_direct_request_is_never_hidden(self):
        out = render([pull(1, requestSource="user", **SETTLED)])
        self.assertIn("widgets#1", out)
        self.assertIn("🔎 Review", out)

    def test_dismissed_approvals_are_shown_with_live_count(self):
        reviews = [review("bob", "APPROVED"), review("carol", "DISMISSED"), review("erin", "DISMISSED"),
                   review("bob", "COMMENTED", at="2026-07-21T10:00:00Z")]
        out = render([], channel([ask(2, reviewDecision="APPROVED", otherReviews=reviews,
                                      updatedAt="2026-07-30T09:00:00Z")]),
                     policy={"minApprovals": 2})
        self.assertIn("✅ 1 approved (bob) · 2 dismissed", out)
        self.assertIn("🔎 Review", out)
        self.assertNotIn("👥 Covered", out)

    def test_top_level_asks_render_including_previous_carry_over(self):
        out = render([], channel([ask(3), ask(4, previous=True)]))
        self.assertIn("### Thread asks — [Squad](https://chat.example.com/root)", out)
        self.assertIn("widgets#3", out)
        self.assertIn("↩ 30m", out)
        self.assertIn("2 open", out)

    def test_empty_thread_only_when_complete(self):
        self.assertIn("_None._", render([], channel([])).split("Thread asks")[1])
        partial = channel([])
        partial["channels"][0]["complete"] = False
        self.assertIn("_? Incomplete fetch._", render([], partial))

    def test_automation_reviewers_are_marked_and_do_not_count(self):
        reviews = [review("ci-bot", "APPROVED"), review("ci-bot2", "COMMENTED")]
        out = render([pull(5, requestSource="team", reviewDecision="APPROVED", otherReviews=reviews,
                           updatedAt="2026-07-20T10:00:00Z")],
                     policy={"automationReviewers": ["ci-bot", "CI-BOT2"]})
        self.assertIn("🤖 ✅ ci-bot, 💬 ci-bot2", out)
        self.assertIn("widgets#5", out)

    def test_unknown_reviews_stay_unknown_and_visible(self):
        out = render([pull(7, requestSource="team", **{**SETTLED, "otherReviews": None})],
                     policy={"automationReviewers": ["ci-bot"]})
        self.assertIn("You: — · others: —", out)
        self.assertIn("widgets#7", out)

    def test_changes_table_skips_baseline_and_hidden_rows(self):
        transitions = [{"key": "acme/widgets#1", "transition": "status_changed", "changedFields": ["mergeState"]},
                       {"key": "acme/widgets#6", "transition": "newly_requested",
                        "requestEvent": {"requester": "alice"}}]
        requests = [pull(1, requestSource="team", **SETTLED), pull(6, requestSource="user")]
        collector = {"status": "complete", "requests": requests, "transitions": transitions}
        out = render(collector=collector)
        self.assertIn("| [widgets#6](https://github.com/acme/widgets/pull/6) | newly\\_requested |", out)
        self.assertIn("/review-pr acme/widgets#6", out)
        self.assertNotIn("status\\_changed", out)
        self.assertIn("1 changes", out)
        self.assertNotIn("### Changes", render(collector=collector, baseline=True))

    def test_unreachable_host_is_a_summary_segment(self):
        collector = {"status": "partial", "requests": [], "errors": [
            {"kind": "unreachable", "key": "ghe.example.com"}]}
        self.assertIn("⚠ ghe.example.com unreachable (network/VPN?)", render(collector=collector))

    def test_cli_reads_workspace_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "workspace.json").write_text(json.dumps(
                {"reviewPolicy": {"repositories": {"acme/widgets": 3}}}))
            payload = {"now": NOW, "checkedAt": "10:00:00",
                       "collector": {"status": "complete", "requests": [pull(1, requestSource="team", **SETTLED)]}}
            result = subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(payload), cwd=directory,
                                    capture_output=True, text=True, check=True)
        self.assertIn("widgets#1", result.stdout)


if __name__ == "__main__":
    unittest.main()
