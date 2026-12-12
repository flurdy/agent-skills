"""Homebrew bump PR evidence; synthetic gh responses, never real GitHub requests."""
import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
SPEC = importlib.util.spec_from_file_location("homebrew_bump_prs", SCRIPTS / "homebrew_bump_prs.py")
BUMP = importlib.util.module_from_spec(SPEC)
REFRESH_SPEC = importlib.util.spec_from_file_location("catalog_refresh", SCRIPTS / "catalog_refresh.py")
REFRESH = importlib.util.module_from_spec(REFRESH_SPEC)


def setUpModule():
    SPEC.loader.exec_module(BUMP)
    REFRESH_SPEC.loader.exec_module(REFRESH)


def pull_request(number, version, state="MERGED", draft=False, queue=None, created="2026-01-02T00:00:00Z"):
    return {"number": number, "title": f"pi-coding-agent {version}",
            "url": f"https://github.com/Homebrew/homebrew-core/pull/{number}",
            "state": state, "isDraft": draft, "createdAt": created, "updatedAt": created,
            "closedAt": None if state == "OPEN" else created, "mergedAt": created if state == "MERGED" else None,
            "reviewDecision": "APPROVED", "mergeQueueEntry": queue,
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "PENDING"}}}]}}


def response(nodes, queue_configured=True):
    return json.dumps({"data": {
        "repository": {"mergeQueue": {"url": "https://example.test/queue"} if queue_configured else None},
        "search": {"nodes": nodes}}})


class HomebrewBumpTests(unittest.TestCase):
    def collect(self, native=None):
        native = native or ("ok", response([]))
        with patch.object(BUMP.shutil, "which", return_value="/usr/bin/gh"), \
                patch.object(BUMP, "run_native", return_value=native) as run:
            result = BUMP.collect("pi-coding-agent", "Homebrew/homebrew-core")
        return result, run

    def test_open_queued_pr_reports_state_timestamps_and_position(self):
        queued = {"state": "QUEUED", "position": 2, "enqueuedAt": "2026-01-03T01:00:00Z"}
        nodes = [pull_request(2, "1.1.0", state="OPEN", queue=queued, created="2026-01-03T00:00:00Z"),
                 pull_request(1, "1.0.0")]
        result, run = self.collect(("ok", response(nodes)))
        argv = run.call_args.args[0]
        self.assertEqual(argv[:3], ["gh", "api", "graphql"])
        self.assertIn("q=repo:Homebrew/homebrew-core is:pr in:title \"pi-coding-agent\" sort:created-desc", argv)
        self.assertEqual(run.call_args.kwargs["exit_statuses"], {4: "unauthenticated"})
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["mergeQueue"], "enabled")
        latest = result["pullRequests"][0]
        self.assertEqual((latest["number"], latest["version"], latest["state"]), (2, "1.1.0", "open"))
        self.assertEqual(latest["createdAt"], "2026-01-03T00:00:00Z")
        self.assertIsNone(latest["mergedAt"])
        self.assertEqual(latest["mergeQueue"], {"status": "queued", "state": "queued", "position": 2,
                                                "enqueuedAt": "2026-01-03T01:00:00Z"})
        self.assertEqual((latest["checks"], latest["reviewDecision"]), ("pending", "approved"))
        self.assertEqual(result["pullRequests"][1]["mergeQueue"], {"status": "not-applicable"})

    def test_queue_states_distinguish_not_queued_from_no_queue(self):
        result, _ = self.collect(("ok", response([pull_request(3, "1.2.0", state="OPEN", draft=True)])))
        self.assertEqual(result["pullRequests"][0]["state"], "draft")
        self.assertEqual(result["pullRequests"][0]["mergeQueue"], {"status": "not-queued"})
        result, _ = self.collect(("ok", response([pull_request(3, "1.2.0", state="OPEN")], queue_configured=False)))
        self.assertEqual(result["mergeQueue"], "not-configured")
        self.assertEqual(result["pullRequests"][0]["mergeQueue"], {"status": "not-applicable"})

    def test_only_exact_formula_bump_titles_newest_first_and_bounded(self):
        other = pull_request(9, "9.0.0")
        other["title"] = "pi-coding-agent-extra 9.0.0"
        nodes = [other] + [pull_request(n, f"1.{n}.0", created=f"2026-01-{n:02d}T00:00:00Z") for n in range(1, 6)]
        result, _ = self.collect(("ok", response(nodes)))
        self.assertEqual([pr["number"] for pr in result["pullRequests"]], [5, 4, 3])

    def test_no_matching_pr_is_explicit_and_ok(self):
        result, _ = self.collect()
        self.assertEqual((result["status"], result["pullRequests"]), ("ok", []))

    def test_failures_degrade_to_explicit_statuses(self):
        for native, expected in ((("unauthenticated", ""), "unauthenticated"),
                                 (("timeout", ""), "timeout"),
                                 (("failed", ""), "error"),
                                 (("ok", "not json"), "error"),
                                 (("ok", json.dumps({"errors": [{"message": "rate limited"}]})), "error")):
            result, _ = self.collect(native)
            self.assertEqual(result["status"], expected, native)
            self.assertEqual(result["pullRequests"], [])

    def test_missing_gh_never_runs_a_command(self):
        with patch.object(BUMP.shutil, "which", return_value=None), patch.object(BUMP, "run_native") as run:
            result = BUMP.collect("pi-coding-agent", "Homebrew/homebrew-core")
        self.assertEqual(result["status"], "missing-gh")
        run.assert_not_called()

    def test_rejects_identifiers_that_could_alter_the_search(self):
        for formula, repository in (('pi" repo:other/x', "Homebrew/homebrew-core"), ("pi", "not a repo")):
            with self.assertRaises(ValueError):
                BUMP.collect(formula, repository)

    def test_run_native_maps_selected_exit_codes(self):
        argv = [sys.executable, "-c", "import sys; sys.exit(4)"]
        self.assertEqual(REFRESH.run_native(argv, 5, exit_statuses={4: "unauthenticated"}), ("unauthenticated", ""))
        self.assertEqual(REFRESH.run_native(argv, 5), ("failed", ""))


if __name__ == "__main__":
    unittest.main()
