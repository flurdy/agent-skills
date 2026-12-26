from __future__ import annotations

import json
from pathlib import Path

from workspace_fixture import SKILL_DIR, WorkspaceFixture, issue

LIST = SKILL_DIR / "scripts" / "next-bd"
SELECT = SKILL_DIR / "scripts" / "next-select"
DATE = "2026-01-01T00:00:00Z"


class LabelFilterTest(WorkspaceFixture):
    def test_matches_only_labels_and_preserves_ranking_and_context(self) -> None:
        blocked = issue("blocked", 0, "bug", DATE, labels=["api"])
        data = {
            "ready": [
                issue("api-in-title", 0, "bug", DATE),
                issue("partial", 2, "task", DATE, labels=["Web-Api", "API"]),
                issue("exact", 2, "bug", DATE, labels=["ui", "api", "api-client"]),
                issue("literal", 1, "task", DATE, labels=["C++[v.2]*"]),
                issue("other", 0, "bug", DATE, labels=["run-on:elsewhere", "api"]),
                issue("later", 4, "task", DATE), blocked,
            ],
            "blocked": [blocked],
            "in_progress": [issue("busy", 1, "task", DATE, labels=["ui"])],
            "deferred": [issue("waiting", 1, "task", DATE)],
        }
        local = self.base / "local"
        self.create_store(local, **data)
        workspace = self.create_workspace(repositories={
            "api": {**data, "ready": [*data["ready"], issue("unrelated", 0, "bug", DATE)]},
            "broken": {"faults": {"blocked": "error"}},
        })
        for directory in (local, workspace):
            unlabeled = ["api-in-title"] + (["unrelated"] if directory == workspace else [])
            for query, expected in [
                ("api", ["exact"]), ("~aPI", ["exact", "partial"]),
                ("C++[v.2]*", ["literal"]), ("~++[V.2]*", ["literal"]),
                ("~.*", []), ("missing", []),
                ("!api", [*unlabeled, "literal", "partial"]),
                ("!~aPI", [*unlabeled, "literal"]),
                ("!~++[V.2]*", [*unlabeled, "exact", "partial"]),
                ("!missing", [*unlabeled, "literal", "exact", "partial"]),
            ]:
                with self.subTest(directory=directory, query=query):
                    result = self.run_script(LIST, directory, "--json", f"--label={query}")
                    self.assertEqual([row["id"] for row in json.loads(result.stdout)], expected)
                    if directory == workspace:
                        self.assertIn("broken: blocked", result.stderr)
            listing = self.run_script(LIST, directory, "--list", "--label=missing").stdout
            self.assertIn("## Ready to Work (0 beads)", listing)
            for name in ("busy", "blocked", "waiting", "other", "later"):
                self.assertIn(f"Title for {name}", listing)
            if directory == workspace:
                self.assertIn("Beads store unavailable", listing)
                self.assertIn("Source diagnostics:", listing)
        for call in self.recorded_calls():
            if call["arguments"][0] != "version":
                self.assertIn("--readonly", call["arguments"])

    def test_local_pick_reuses_the_filtered_order(self) -> None:
        local = self.base / "local"
        self.create_store(local, ready=[issue("first", 0, "bug", DATE),
                                        issue("chosen", 2, "task", DATE, labels=["ui"])])
        listing = self.run_script(LIST, local, "--list", "--label=ui").stdout
        self.assertIn("| 1 | chosen |", listing)
        for index in ("1", "2"):
            stale = self.run_script(SELECT, local, "start", index, "--label=ui", "--expect-id", "first",
                                    "--expect-repo", "local", check=False)
            self.assertEqual(stale.returncode, 6)
        self.run_script(SELECT, local, "start", "1", "--label=ui", "--expect-id", "chosen",
                        "--expect-repo", "local")
        updates = [c["arguments"][1] for c in self.recorded_calls() if c["arguments"][0] == "update"]
        self.assertEqual(updates, ["chosen"])

    def test_workspace_pick_rejects_an_identical_id_in_a_different_store(self) -> None:
        root = self.create_workspace(
            root_data={"ready": [issue("first", 0, "bug", DATE),
                                 issue("dup", 1, "task", DATE, labels=["api"])]},
            repositories={"member": {"ready": [issue("dup", 2, "bug", DATE, labels=["Web-API"])]}},
        )
        query = "--label=~api"
        listing = self.run_script(LIST, root, "--list", query).stdout
        self.assertIn("| 1 | workspace | dup |", listing)
        self.assertIn("| 2 | member | dup |", listing)
        pick = ("1", query, "--expect-id", "dup", "--expect-repo", "workspace")
        result = self.run_script(SELECT, root, "resolve", *pick)
        self.assertEqual(json.loads(result.stdout)["repository"], "workspace")
        fixture = root / ".beads" / "fixture.json"
        data = json.loads(fixture.read_text())
        data["ready"][1]["labels"] = []
        fixture.write_text(json.dumps(data))
        for command in ("resolve", "handoff", "start"):
            result = self.run_script(SELECT, root, command, *pick, check=False)
            self.assertEqual(result.returncode, 6, result.stdout)
            stale = json.loads(result.stdout)
            self.assertEqual(stale["status"], "stale")
            self.assertEqual((stale["expected"], stale["actual"]), ("workspace:dup", "member:dup"))
        for flags in ((), ("--expect-id", "dup"), ("--expect-repo", "member")):
            result = self.run_script(SELECT, root, "start", "1", query, *flags, check=False)
            self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(c["arguments"][0] in ("comments", "update") for c in self.recorded_calls()))
        self.run_script(SELECT, root, "start", "1", query, "--expect-id", "dup", "--expect-repo", "member")
        updates = [Path(c["directory"]) for c in self.recorded_calls() if c["arguments"][0] == "update"]
        self.assertEqual(updates, [(root / "repos" / "member").resolve()])

    def test_exclusion_pick_rechecks_the_same_query_and_owner(self) -> None:
        root = self.create_workspace(
            root_data={"ready": [issue("first", 0, "bug", DATE, labels=["herdr"])]},
            repositories={"member": {"ready": [issue("chosen", 2, "task", DATE, labels=["ui"])]}},
        )
        query = "--label=!~HERDR"
        pick = ("1", query, "--expect-id", "chosen", "--expect-repo", "member")
        listing = self.run_script(LIST, root, "--list", query).stdout
        self.assertIn("| 1 | member | chosen |", listing)
        resolved = self.run_script(SELECT, root, "resolve", *pick)
        self.assertEqual(json.loads(resolved.stdout)["repository"], "member")

        fixture = root / "repos" / "member" / ".beads" / "fixture.json"
        data = json.loads(fixture.read_text())
        data["ready"][0]["labels"].append("herdr-workbench")
        fixture.write_text(json.dumps(data))
        stale = self.run_script(SELECT, root, "start", *pick, check=False)
        self.assertEqual(stale.returncode, 6, stale.stdout)
        self.assertFalse(any(c["arguments"][0] in ("comments", "update") for c in self.recorded_calls()))

        data["ready"][0]["labels"].pop()
        fixture.write_text(json.dumps(data))
        self.run_script(SELECT, root, "start", *pick)
        updates = [c for c in self.recorded_calls() if c["arguments"][0] == "update"]
        self.assertEqual([(Path(c["directory"]), c["arguments"][1]) for c in updates],
                         [(fixture.parents[1].resolve(), "chosen")])

    def test_invalid_filters_and_incompatible_modes_do_not_widen_the_list(self) -> None:
        local = self.base / "local"
        self.create_store(local)
        for flags in [("--label",), ("--label=",), ("--label=~",), ("--label=a", "--label=b"),
                      ("--safe", "--label=a"), ("--safe-json", "--label=a"),
                      ("--status", "--label=a"), ("--related", "--label=a")]:
            with self.subTest(flags=flags):
                result = self.run_script(LIST, local, *flags, check=False)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--label", result.stderr)
        for query in ("!", "!~", "!~ "):
            with self.subTest(query=query):
                for script, args in ((LIST, ("--list",)),
                                     (SELECT, ("start", "1", "--expect-id", "a", "--expect-repo", "local"))):
                    result = self.run_script(script, local, *args, f"--label={query}", check=False)
                    self.assertEqual(result.returncode, 2, result.stdout)
                    self.assertIn("--label", result.stderr)
        self.assertEqual(self.recorded_calls(), [])
