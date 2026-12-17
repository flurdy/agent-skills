from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import test_channel_requests as channel_tests

SCRIPT = Path(__file__).parents[2] / "pr-review-requests/scripts/request-dashboard.py"
SPEC = importlib.util.spec_from_file_location("request_dashboard", SCRIPT)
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

    def test_merge_icons_distinguish_drafts_and_keep_next_actions(self):
        cases = [("CLEAN", "✅"), ("BEHIND", "⏪"), ("DIRTY", "💥"), ("BLOCKED", "🚧"),
                 ("UNSTABLE", "🟠"), ("UNKNOWN", "❓"), (None, "❓"), ("CHECKING", "⏳")]
        for state, symbol in cases:
            with self.subTest(state=state):
                self.assertEqual(DASHBOARD.merge_cell({"mergeState": state}), symbol)
        out = render([pull(1, isDraft=True, mergeState="BLOCKED"), pull(2, mergeState="BEHIND")])
        self.assertIn("| 📝 | 🔔 Awaiting review | — | Wait for ready |", out)
        self.assertIn("| ⏪ | 🔔 Awaiting review | — | 📝 Await author |", out)

    def test_dismissed_approvals_are_shown_with_live_count(self):
        reviews = [review("bob", "APPROVED"), review("carol", "DISMISSED"), review("erin", "DISMISSED"),
                   review("bob", "COMMENTED", at="2026-07-21T10:00:00Z")]
        out = render([], channel([ask(2, reviewDecision="APPROVED", otherReviews=reviews,
                                      updatedAt="2026-07-30T09:00:00Z")]),
                     policy={"minApprovals": 2})
        self.assertIn("| ✅ 1 🚫 2 |", out)
        self.assertIn("🔎 Review", out)
        self.assertNotIn("👥 Covered", out)

    def test_long_reviews_keep_status_counts_instead_of_widening_the_table(self):
        reviews = [review("long-reviewer-one", "APPROVED"), review("example-reviewer-two", "APPROVED"),
                   review("another-reviewer", "APPROVED"), review("another-reviewer-02", "COMMENTED"),
                   review("checks-bot", "COMMENTED")]
        fields = dict(author="example-author-name", title="ABC-12345 Update example entries", otherReviews=reviews)
        rows = [pull(1234, **fields), pull(1235, requestSource="team", **fields)]
        summary = {"complete": True, "threads": 15, "conversationCount": 10,
                   "latestConversation": {"author": "example-review-bot", "updatedAt": NOW}}
        feedback = {"summaries": {row["key"]: summary for row in rows}}
        for baseline in (True, False):
            with self.subTest(baseline=baseline):
                out = render(rows, channel([ask(3210, **fields)]), policy={"automationReviewers": ["checks-bot"]},
                             feedback=feedback, baseline=baseline)
                self.assertEqual(out.count("| ✅ 3 💬 1 · 🤖 |"), 3)
                self.assertIn("[widgets#1234](https://github.com/acme/widgets/pull/1234)", out)
                self.assertIn("| example-author-name | 2h | 1h |", out)
                self.assertIn("| 15 open · 10 msgs · 0m | 💬 Resolve discussion |", out)
                self.assertIn("| please look | 🔎 Review |", out)
                self.assertNotIn("example-review-bot", out)
                headers = [line for line in out.splitlines() if line.startswith("| PR |")]
                self.assertEqual(headers, [
                    "| PR | Title | Author | Req | Upd | CI | Merge | Reviews | Feedback | Next |",
                    "| PR | Title | Author | Req | Upd | CI | Merge | Reviews | Feedback |",
                    "| PR | Title | Author | Asked | Upd | CI | Merge | Reviews | Ask | Next |",
                ])
                team = out.split("### Team requests — informational")[1].split("### Thread asks")[0]
                self.assertTrue(team.rstrip().endswith("| 15 open · 10 msgs · 0m |"))

    def test_viewer_and_feedback_keep_unknown_distinct_from_empty(self):
        rows = [pull(1), pull(2, priorReview=review("me", "APPROVED")), pull(3, otherReviews=None)]
        feedback = {"summaries": {rows[0]["key"]: {"complete": True},
                                  rows[1]["key"]: {"complete": False, "conversationCount": 1}}}
        out = render(rows, feedback=feedback)
        self.assertIn("| 🔔 Awaiting review | — | 🔎 Review |", out)
        self.assertIn("| You: ✅ | ? ≥1 msg | Recheck |", out)
        self.assertIn("| — | ? | Recheck |", out)

    def test_team_changes_keep_feedback_author_without_suggesting_review(self):
        row = pull(7, requestSource="team", otherReviews=[review("bob", "COMMENTED")])
        collector = {"requests": [row], "transitions": [{"key": row["key"], "transition": "ready"}]}
        delta = {"key": row["key"], "source": "conversation", "author": "bob", "change": "new", "gist": "Hi"}
        out = render(collector=collector, feedback={"deltas": [delta]})
        dashboard, changes = out.split("### Changes")
        self.assertIn("| 💬 1 | ? |", dashboard)
        self.assertNotIn("bob", dashboard)
        self.assertIn("conversation by bob: Hi", changes)
        self.assertNotIn("/review-pr", changes)

    def test_compact_reviews_preserve_viewer_blockers_and_automation_states(self):
        reviews = [review("old", "APPROVED", head=OLD), review("blocker", "CHANGES_REQUESTED"),
                   review("previous", "DISMISSED"), review("ci", "APPROVED"), review("lint", "APPROVED"),
                   review("scan", "COMMENTED")]
        out = render([pull(1, priorReview=review("me", "COMMENTED"), otherReviews=reviews)],
                     policy={"automationReviewers": ["ci", "lint", "scan"]})
        self.assertIn("| You: 💬 · 🔄 1 👎 1 🚫 1 · 🤖 ✅ 2 💬 1 |", out)
        self.assertIn("💬 Resolve discussion", out)

    def test_thread_ask_is_covered_only_at_its_own_stricter_minimum(self):
        approved = {"reviewDecision": "APPROVED", "otherReviews": [review("bob", "APPROVED")]}
        self.assertIn("👥 Covered", render([], channel([ask(2, **approved)])))
        for age in ("2026-07-30T09:00:00Z", "2026-07-20T10:00:00Z"):
            with self.subTest(age):
                out = render([], channel([ask(2, minApprovals=2, updatedAt=age, **approved)]))
                self.assertIn("widgets#2", out)
                self.assertIn("🔎 Review", out)
                self.assertNotIn("👥 Covered", out)
                self.assertNotIn("settled hidden", out)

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

    def test_comment_only_bots_use_robot_shorthand(self):
        policy = {"automationReviewers": ["ci", "lint"]}
        comments = [review("ci", "COMMENTED"), review("lint", "COMMENTED")]
        self.assertIn("| 🤖 |", render([pull(1, otherReviews=comments[:1])], policy=policy))
        self.assertIn("| 🤖 2 |", render([pull(1, otherReviews=comments)], policy=policy))
        changes = [review("ci", "CHANGES_REQUESTED")]
        self.assertIn("| 🤖 👎 1 |", render([pull(1, otherReviews=changes)], policy=policy))

    def test_automation_reviewers_are_marked_and_do_not_count(self):
        reviews = [review("ci-bot", "APPROVED"), review("ci-bot2", "COMMENTED")]
        out = render([pull(5, requestSource="team", reviewDecision="APPROVED", otherReviews=reviews,
                           updatedAt="2026-07-20T10:00:00Z")],
                     policy={"automationReviewers": ["ci-bot", "CI-BOT2"]})
        self.assertIn("| 🤖 ✅ 1 💬 1 |", out)
        self.assertNotIn("ci-bot", out)
        self.assertIn("widgets#5", out)

    def test_unknown_reviews_stay_unknown_and_visible(self):
        out = render([pull(7, requestSource="team", **{**SETTLED, "otherReviews": None})],
                     policy={"automationReviewers": ["ci-bot"]})
        self.assertIn("| ✅ | — | — |", out)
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

    def test_policy_is_read_from_enclosing_workspace(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "workspace.json").write_text(json.dumps(
                {"reviewPolicy": {"repositories": {"acme/widgets": 3}}}))
            nested = Path(directory, "repos/widgets")
            nested.mkdir(parents=True)
            policy = DASHBOARD.load_policy(nested)
        self.assertEqual(policy.minimum("acme/widgets#1"), 3)
        self.assertEqual(policy.minimum("acme/other#1"), 1)


class ThreadAskEndToEndTest(unittest.TestCase):
    """The channel helper's real output, rendered by the formatter under one workspace config."""

    def row(self, reviews, channel_minimum=1, policy=None):
        harness = channel_tests.CollectTest()
        target = channel_tests.PREVIOUS
        snapshots = {**harness.SNAPSHOTS, target: {
            **harness.SNAPSHOTS[target], "reviewDecision": "APPROVED", "otherReviews": reviews}}
        workspace = {"reviewChannels": [{**channel_tests.CONFIG, "minApprovals": channel_minimum}],
                     "reviewPolicy": policy or {}}
        out = render(asks=harness.run_collect(None, snapshots, workspace), policy=policy)
        return next((line for line in out.splitlines() if line.startswith("| widgets#98 ")), None)

    def test_one_approval_short_of_either_minimum_stays_for_review(self):
        one = [channel_tests.review("ann", "APPROVED", "b")]
        cases = {"channel stricter": (2, None), "default stricter": (1, {"minApprovals": 2}),
                 "repository stricter": (1, {"repositories": {"acme/widgets": 2}})}
        for name, (channel_minimum, policy) in cases.items():
            with self.subTest(name):
                self.assertIn("| 🔎 Review |", self.row(one, channel_minimum, policy) or "dropped")

    def test_ineligible_approvals_stay_for_review(self):
        automation = {"automationReviewers": ["ci-bot"]}
        cases = {"stale": ([channel_tests.review("ann", "APPROVED", "old")], None),
                 "automation": ([channel_tests.review("ci-bot", "APPROVED", "b")], automation),
                 "unknown": (None, None)}
        for name, (reviews, policy) in cases.items():
            with self.subTest(name):
                self.assertIn("| 🔎 Review |", self.row(reviews, policy=policy) or "dropped")

    def test_enough_current_head_approvals_settle_the_previous_ask(self):
        two = [channel_tests.review(name, "APPROVED", "b") for name in ("ann", "bob")]
        self.assertIsNone(self.row(two, 2, {"minApprovals": 2}))
        self.assertIsNone(self.row(two[:1]))


class FakeHelpers:
    def __init__(self, outputs):
        self.outputs = outputs
        self.calls = []

    def __call__(self, script, arguments, stdin, timeout):
        self.calls.append((script.name, arguments, None if stdin is None else json.loads(stdin)))
        output = self.outputs[script.name]
        return output if isinstance(output, str) else json.dumps(output)


REQUESTS = {"status": "complete", "requests": [pull(1, requestSource="user")], "transitions": [],
            "state": {"hosts": {"github.com": {"entries": []}}}}
CHANNEL_OUT = {"configured": False, "state": {"seenMessages": ["9"]}}
FEEDBACK_OUT = {"summaries": {"acme/widgets#1": {"complete": True}}, "deltas": [], "errors": [],
                "state": {"acme/widgets#1": {"review:1": {}}}, "deadlineReached": False}


class CollectTest(unittest.TestCase):
    def helpers(self, **overrides):
        outputs = {"gh-pr-review-requests.py": REQUESTS, "channel-requests.py": CHANNEL_OUT,
                   "request-feedback.py": FEEDBACK_OUT}
        outputs.update(overrides)
        return FakeHelpers(outputs)

    def test_first_run_is_baseline_without_state_flags(self):
        fake = self.helpers()
        payload, state = DASHBOARD.collect(None, fake, 60, None, DASHBOARD.monotonic())
        self.assertTrue(payload["baseline"])
        self.assertNotIn("--state-stdin", fake.calls[0][1])
        self.assertEqual(fake.calls[2][2], {"keys": ["acme/widgets#1"], "previous": {}})
        self.assertIsNone(payload["channel"])
        self.assertEqual(state["collector"], REQUESTS["state"])
        self.assertEqual(state["channel"], {"seenMessages": ["9"]})
        self.assertEqual(state["feedback"], FEEDBACK_OUT["state"])

    def test_prior_state_is_forwarded_and_kept_on_failure(self):
        prior = {"schemaVersion": 1, "collector": {"old": True}, "channel": {"seenMessages": ["1"]},
                 "feedback": {"acme/widgets#1": {"old": {}}, "acme/gone#2": {}}}
        fake = self.helpers(**{"gh-pr-review-requests.py": {**REQUESTS, "status": "failed", "requests": []},
                               "channel-requests.py": "not json"})
        payload, state = DASHBOARD.collect(prior, fake, 60, None, DASHBOARD.monotonic())
        self.assertEqual(fake.calls[0][2], {"old": True})
        self.assertIn("--state-stdin", fake.calls[1][1])
        self.assertFalse(payload["baseline"])
        self.assertEqual(state["collector"], {"old": True})
        self.assertEqual(state["channel"], {"seenMessages": ["1"]})
        self.assertEqual(state["feedback"], {})
        self.assertEqual(len(fake.calls), 2, "no feedback call for an empty scope")
        out = DASHBOARD.render({**payload, "now": NOW, "checkedAt": "10:00:00"}, DASHBOARD.Policy(None))
        self.assertIn("⚠ requests failed", out)
        self.assertIn("⚠ channel failed", out)

    def test_cli_prints_dashboard_marker_and_state(self):
        fake = self.helpers()
        with mock.patch("sys.stdin", io.StringIO("")), mock.patch("sys.stdout", new=io.StringIO()) as out:
            self.assertEqual(DASHBOARD.main([], runner=fake), 0)
        dashboard, state = out.getvalue().split(DASHBOARD.STATE_MARKER + "\n")
        self.assertIn("· baseline", dashboard)
        self.assertEqual(json.loads(state)["schemaVersion"], 1)

    def test_cli_rejects_foreign_state(self):
        with mock.patch("sys.stdin", io.StringIO('{"hosts": {}}')), mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(DASHBOARD.main(["--state-stdin"], runner=self.helpers()), 1)

if __name__ == "__main__":
    unittest.main()
