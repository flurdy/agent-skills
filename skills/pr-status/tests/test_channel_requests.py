from __future__ import annotations

from datetime import date, datetime
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT = Path(__file__).parents[2] / "pr-review-requests/scripts/channel-requests.py"
SPEC = importlib.util.spec_from_file_location("channel_requests", SCRIPT)
CHANNEL = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = CHANNEL
SPEC.loader.exec_module(CHANNEL)
COLLECTOR = CHANNEL.load_collector()

TODAY = date(2026, 7, 30)
CONFIG = {"label": "Squad", "threadPattern": "^example PR", "command": ["chat", "messages"]}


def at(hour: int, day: int = 30) -> str:
    return datetime(2026, 7, day, hour).astimezone().isoformat()


def message(identity, root, content, hour=10, day=30, **extra):
    return {"id": identity, "threadRootId": root, "timestamp": at(hour, day),
            "sender": extra.pop("sender", "Alice"), "content": content, **extra}


MESSAGES = [
    message("1", "1", "example PR 🧵", hour=9),
    message("2", "1", "Please look https://github.com/acme/widgets/pull/42/files thanks",
            reactions=[{"fromMe": True}]),
    message("3", "1", "<p>nudge https://github.com/acme/widgets/pull/42</p>", hour=11, sender="Bob"),
    message("4", "4", "example PR", hour=12),
    message("5", "4", "https://ghe.example.com/acme/tools/pull/7", fromMe=True),
    message("6", "6", "lunch?", hour=12),
    message("7", "6", "https://github.com/acme/widgets/pull/99"),
    message("8", "8", "example PR", hour=9, day=29),
    message("9", "8", "https://github.com/acme/widgets/pull/98", day=29),
    message("10", "8", "https://github.com/acme/widgets/pull/42", day=29),
    message("11", "11", "example PR", day=28),
    message("12", "11", "https://github.com/acme/widgets/pull/97", day=28),
]


class ThreadSelectionTest(unittest.TestCase):
    def test_scans_todays_roots_and_the_latest_earlier_day_only(self):
        threads, mentions = CHANNEL.thread_asks(CONFIG, MESSAGES, TODAY)
        self.assertEqual([("1", False), ("4", False), ("8", True)],
                         [(thread["rootId"], thread["previous"]) for thread in threads])
        self.assertEqual([42, 42, 7, 98, 42], [mention["number"] for mention in mentions])

    def test_zero_lookback_scans_today_only(self):
        threads, _ = CHANNEL.thread_asks({**CONFIG, "lookbackDays": 0}, MESSAGES, TODAY)
        self.assertEqual(["1", "4"], [thread["rootId"] for thread in threads])

    def test_previous_day_is_found_across_a_long_weekend(self):
        later = date(2026, 8, 2)
        threads, _ = CHANNEL.thread_asks(CONFIG, MESSAGES, later)
        self.assertEqual(["1", "4"], [thread["rootId"] for thread in threads])

    def test_groups_asks_per_pull_request_with_bounded_gist(self):
        _, mentions = CHANNEL.thread_asks(CONFIG, MESSAGES, TODAY)
        asks = CHANNEL.group_mentions(mentions, COLLECTOR.qualified)
        widget = asks["acme/widgets#42"]
        self.assertEqual((3, ["Alice", "Bob"]), (widget["askCount"], widget["askers"]))
        self.assertFalse(widget["previous"])
        self.assertTrue(asks["acme/widgets#98"]["previous"])
        self.assertEqual("nudge", widget["gist"])
        self.assertFalse(widget["reactedByMe"])
        self.assertTrue(asks["ghe.example.com/acme/tools#7"]["postedByMe"])

    def test_gist_strips_controls_and_truncates(self):
        text = CHANNEL.plain_text("\x1b[31m" + "x" * 200)
        self.assertNotIn("\x1b", text)
        self.assertEqual(CHANNEL.GIST_LENGTH, len(CHANNEL.gist(text)))


class ConfigTest(unittest.TestCase):
    def write(self, manifest):
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, directory)
        (directory / "workspace.json").write_text(json.dumps(manifest))
        nested = directory / "repos" / "one"
        nested.mkdir(parents=True)
        return nested

    def test_unconfigured_workspace_is_not_an_error(self):
        result = CHANNEL.collect(None, 5, self.write({"version": 1}))
        self.assertEqual((False, []), (result["configured"], result["errors"]))

    def test_rejects_out_of_range_lookback(self):
        start = self.write({"reviewChannels": [{**CONFIG, "lookbackDays": 30}]})
        with self.assertRaises(CHANNEL.ChannelError):
            CHANNEL.collect(None, 5, start)

    def test_rejects_shell_string_command(self):
        start = self.write({"reviewChannels": [{**CONFIG, "command": "chat messages"}]})
        with self.assertRaises(CHANNEL.ChannelError):
            CHANNEL.collect(None, 5, start)


class CollectTest(unittest.TestCase):
    def run_collect(self, previous, snapshots, workspace=None):
        listing = subprocess.CompletedProcess([], 0, json.dumps(
            {"data": MESSAGES, "metadata": {"has_more": False}}), "")

        class Client:
            def __init__(self, host=None, timeout=0):
                self.host = host

            def viewer_login(self):
                return "me"

            def fetch_repository(self, repository, numbers, **_):
                return [snapshots[(self.host, repository, number)] for number in numbers]

        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(CHANNEL.subprocess, "run", return_value=listing) as run, \
                mock.patch.object(CHANNEL, "load_collector", return_value=COLLECTOR), \
                mock.patch.object(COLLECTOR, "GhClient", Client), \
                mock.patch.object(COLLECTOR, "known_github_hosts",
                                  return_value=frozenset({"github.com", "ghe.example.com"})), \
                mock.patch.object(CHANNEL, "datetime") as clock:
            clock.now.return_value.astimezone.return_value.date.return_value = TODAY
            clock.fromisoformat = datetime.fromisoformat
            Path(directory, "workspace.json").write_text(json.dumps(
                {"reviewChannels": [CONFIG], **(workspace or {})}))
            result = CHANNEL.collect(previous, 5, Path(directory))
        self.assertEqual(["chat", "messages", "--since", "2026-07-26", "--limit", "500"],
                         run.call_args.args[0])
        return result

    SNAPSHOTS = {
        (None, "acme/widgets", 42): {"number": 42, "author": "alice", "state": "OPEN",
                                     "viewerReviews": [], "headSha": "a"},
        (None, "acme/widgets", 98): {"number": 98, "author": "bob", "state": "OPEN",
                                     "viewerReviews": [], "headSha": "b",
                                     "reviewDecision": "REVIEW_REQUIRED"},
        ("ghe.example.com", "acme/tools", 7): {"number": 7, "author": "ME", "state": "MERGED",
                                               "merged": True, "viewerReviews": []},
    }

    def test_enriches_marks_own_and_separates_ended(self):
        result = self.run_collect(None, self.SNAPSHOTS)
        self.assertTrue(result["baseline"])
        self.assertEqual(["acme/widgets#42", "acme/widgets#98"],
                         [ask["key"] for ask in result["asks"]])
        self.assertEqual(["ghe.example.com/acme/tools#7"], [ask["key"] for ask in result["ended"]])
        self.assertTrue(result["ended"][0]["own"])
        self.assertEqual([], result["newAsks"])

    def test_new_asks_are_unseen_messages_after_baseline(self):
        result = self.run_collect({"seenMessages": ["2", "9", "10"]}, self.SNAPSHOTS)
        self.assertEqual([{"key": "acme/widgets#42", "messageIds": ["3"],
                           "askers": ["Alice", "Bob"], "lastAskedAt": at(11)}],
                         result["newAsks"])

    def test_settled_previous_asks_are_dropped(self):
        snapshots = dict(self.SNAPSHOTS)
        snapshots[(None, "acme/widgets", 98)] = {
            **snapshots[(None, "acme/widgets", 98)], "reviewDecision": "REVIEW_REQUIRED",
            "viewerReviews": [{"state": "APPROVED", "headSha": "b", "submittedAt": at(8)}]}
        result = self.run_collect(None, snapshots)
        self.assertEqual(["acme/widgets#42"], [ask["key"] for ask in result["asks"]])
        self.assertEqual(1, result["previousSettled"])


def review(author, state, sha="a", hour=8):
    return {"author": author, "state": state, "headSha": sha, "submittedAt": at(hour)}


def tally(reviews, policy=None, **row):
    return CHANNEL.ReviewTally({"otherReviews": reviews, "headSha": "a", **row}, CHANNEL.Policy(policy))


class ApprovalSummaryTest(unittest.TestCase):
    def test_counts_current_head_stale_and_dismissed_from_latest_decisive_reviews(self):
        reviews = [review("ann", "APPROVED"), review("bob", "APPROVED", hour=7),
                   review("bob", "DISMISSED", hour=9), review("cat", "APPROVED", "old"),
                   review("cat", "COMMENTED", hour=10), review("dan", "DISMISSED")]
        self.assertEqual({"live": 1, "stale": 1, "dismissed": 2}, tally(reviews).summary())

    def test_unknown_history_is_none_and_never_covered(self):
        unknown = tally(None, reviewDecision="APPROVED")
        self.assertIsNone(unknown.summary())
        self.assertFalse(unknown.covered(1))

    def test_automation_reviewers_do_not_count(self):
        counted = tally([review("CI-Bot", "APPROVED")], {"automationReviewers": ["ci-bot"]},
                        reviewDecision="APPROVED")
        self.assertEqual({"live": 0, "stale": 0, "dismissed": 0}, counted.summary())
        self.assertFalse(counted.covered(1))

    def test_required_approvals_is_the_stricter_of_row_and_repository(self):
        policy = CHANNEL.Policy({"minApprovals": 2, "repositories": {"acme/widgets": 3}})
        self.assertEqual(3, CHANNEL.required_approvals({"key": "acme/widgets#1", "minApprovals": 1}, policy))
        self.assertEqual(4, CHANNEL.required_approvals({"key": "acme/widgets#1", "minApprovals": 4}, policy))
        self.assertEqual(2, CHANNEL.required_approvals({"key": "acme/other#1"}, policy))

    def test_rejects_non_positive_minimum(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory, "workspace.json")
            manifest.write_text(json.dumps({"reviewChannels": [{**CONFIG, "minApprovals": 0}]}))
            with self.assertRaises(CHANNEL.ChannelError):
                CHANNEL.load_channels(manifest)


PREVIOUS = (None, "acme/widgets", 98)


class ApprovalCollectTest(CollectTest):
    def collect_previous(self, reviews, workspace=None):
        """Collect with the previous-thread ask aggregate-approved and the given review history."""
        snapshots = {**self.SNAPSHOTS, PREVIOUS: {
            **self.SNAPSHOTS[PREVIOUS], "reviewDecision": "APPROVED", "otherReviews": reviews}}
        result = self.run_collect(None, snapshots, workspace)
        return result, next((ask for ask in result["asks"] if ask["key"] == "acme/widgets#98"), None)

    def test_dismissed_approval_is_reported_and_minimum_blocks_settling(self):
        result, ask = self.collect_previous(
            [review("ann", "APPROVED", "b"), review("bob", "DISMISSED", "b")],
            {"reviewChannels": [{**CONFIG, "minApprovals": 2}]})
        self.assertEqual({"live": 1, "stale": 0, "dismissed": 1}, ask["approvals"])
        self.assertTrue(ask["belowMinimum"])
        self.assertEqual(0, result["previousSettled"])

    def test_previous_ask_with_enough_approvals_still_settles(self):
        result, ask = self.collect_previous([review("ann", "APPROVED", "b")])
        self.assertEqual((1, None), (result["previousSettled"], ask))

    def test_repository_minimum_keeps_previous_ask(self):
        for policy in ({"minApprovals": 2}, {"repositories": {"acme/widgets": 2}}):
            with self.subTest(policy):
                result, ask = self.collect_previous([review("ann", "APPROVED", "b")],
                                                    {"reviewPolicy": policy})
                self.assertEqual(0, result["previousSettled"])
                self.assertEqual((2, True), (ask["minApprovals"], ask["belowMinimum"]))

    def test_aggregate_approval_alone_does_not_settle_a_previous_ask(self):
        automation = {"reviewPolicy": {"automationReviewers": ["ci-bot"]}}
        cases = {
            "stale approval": ([review("ann", "APPROVED", "old")], None),
            "automation approval": ([review("ci-bot", "APPROVED", "b")], automation),
            "changes requested": ([review("ann", "APPROVED", "b"),
                                   review("cat", "CHANGES_REQUESTED", "b")], None),
            "unknown history": (None, None),
        }
        for name, (reviews, workspace) in cases.items():
            with self.subTest(name):
                result, ask = self.collect_previous(reviews, workspace)
                self.assertEqual(0, result["previousSettled"])
                self.assertIsNotNone(ask)

    def test_invalid_review_policy_is_a_config_error(self):
        with self.assertRaises(CHANNEL.ChannelError):
            self.collect_previous([], {"reviewPolicy": {"minApprovals": "two"}})


class AuthorKindTest(CollectTest):
    def test_thread_asks_keep_review_author_kind(self):
        snapshots = dict(self.SNAPSHOTS)
        snapshots[(None, "acme/widgets", 42)] = {
            **snapshots[(None, "acme/widgets", 42)],
            "otherReviews": [{**review("review-app", "COMMENTED"), "authorKind": "bot"}]}
        result = self.run_collect(None, snapshots)
        ask = next(ask for ask in result["asks"] if ask["key"] == "acme/widgets#42")
        self.assertEqual(["bot"], [item["authorKind"] for item in ask["otherReviews"]])


class TopLevelAsksTest(CollectTest):
    def test_asks_and_carried_over_previous_ask_are_top_level_not_under_channels(self):
        result = self.run_collect(None, self.SNAPSHOTS)
        self.assertEqual(["label", "threads", "complete"], list(result["channels"][0]))
        by_key = {ask["key"]: ask for ask in result["asks"]}
        self.assertTrue(by_key["acme/widgets#98"]["previous"])
        self.assertFalse(by_key["acme/widgets#42"]["previous"])


class UnreachableHostTest(unittest.TestCase):
    def test_unreachable_host_is_reported_once_and_its_repositories_skipped(self):
        probes = []

        class Client:
            def __init__(self, host=None, timeout=0):
                self.host = host

            def viewer_login(self):
                probes.append(self.host)
                raise COLLECTOR.HostUnreachable("ghe.example.com", "TLS handshake timeout")

            def fetch_repository(self, *_, **__):
                raise AssertionError("an unreachable host must not be fetched")

        asks = {
            f"ghe.example.com/acme/{name}#1": {"host": "ghe.example.com",
                                               "repository": f"acme/{name}", "number": 1}
            for name in ("tools", "widgets")
        }
        with mock.patch.object(COLLECTOR, "GhClient", Client), \
                mock.patch.object(COLLECTOR, "known_github_hosts",
                                  return_value=frozenset({"github.com", "ghe.example.com"})):
            errors = CHANNEL.enrich(asks, COLLECTOR, CHANNEL.monotonic() + 5)
        self.assertEqual(["ghe.example.com"], probes)
        self.assertEqual([("ghe.example.com", "unreachable")],
                         [(error["key"], error["kind"]) for error in errors])
        self.assertFalse(any(ask["available"] for ask in asks.values()))


class EnterpriseQueryTest(unittest.TestCase):
    def test_enterprise_host_queries_omit_enterprise_team_fragment(self):
        query = COLLECTOR.PULL_REQUEST_FIELDS
        self.assertIn("EnterpriseTeam", COLLECTOR.GhClient()._graphql(query))
        self.assertNotIn("EnterpriseTeam", COLLECTOR.GhClient(host="ghe.example.com")._graphql(query))


if __name__ == "__main__":
    unittest.main()
