from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).parents[1]
NEXT_DIR = SKILL_DIR.parent / "next"
sys.path.insert(0, str(NEXT_DIR / "tests"))

from workspace_fixture import WorkspaceFixture, issue  # noqa: E402

SCRIPT = SKILL_DIR / "scripts" / "beads.sh"
DATE = "2026-01-01T00:00:00Z"


class LandscapeBeadsTest(WorkspaceFixture):
    def setUp(self) -> None:
        super().setUp()
        self.skills = self.home / ".agents" / "skills"
        self.skills.mkdir(parents=True)
        (self.skills / "next").symlink_to(NEXT_DIR, target_is_directory=True)

    def sections(self, directory: Path) -> dict[str, list[str]]:
        result = self.run_script(SCRIPT, directory)
        self.assertEqual(result.stderr, "")
        parsed: dict[str, list[str]] = {}
        for line in result.stdout.splitlines():
            if line.startswith("---") and line.endswith("---"):
                current = parsed.setdefault(line.strip("-"), [])
            else:
                current.append(line)
        return parsed

    @staticmethod
    def rows(lines: list[str]) -> list[dict[str, Any]]:
        return [json.loads(line) for line in lines]

    def test_workspace_keeps_owner_qualified_claims_and_ready_rows(self) -> None:
        workspace = self.create_workspace(
            root_data={"ready": [issue("root-task", 3, "task", DATE)],
                       "in_progress": [issue("root-claim", 2, "task", DATE)]},
            repositories={"member": {
                "ready": [{**issue("member-bug", 2, "bug", DATE, labels=["api"]), "parent": "member-epic"}],
                "in_progress": [issue("member-claim", 1, "feature", DATE)],
            }},
        )
        sections = self.sections(workspace)
        self.assertEqual(sections["STATUS"], ["OK"])
        self.assertEqual(sections["WORKSPACE"], ["true"])
        self.assertEqual(sections["UNAVAILABLE"], [])
        self.assertEqual(sections["DIAGNOSTICS"], [])
        self.assertEqual(
            [(row["repository"], row["selector"]) for row in self.rows(sections["IN-PROGRESS"])],
            [("member", "member:member-claim"), ("workspace", "workspace:root-claim")],
        )
        ready = self.rows(sections["READY"])
        self.assertEqual([row["selector"] for row in ready], ["member:member-bug", "workspace:root-task"])
        self.assertEqual(ready[0], {
            "repository": "member", "selector": "member:member-bug", "id": "member-bug", "priority": 2,
            "issue_type": "bug", "labels": ["api"], "title": "Title for member-bug", "parent": "member-epic",
            "rank": 9,
        })
        self.assertTrue(all("--readonly" in call["arguments"] for call in self.recorded_calls()))

    def test_unreadable_store_is_reported_and_healthy_stores_are_retained(self) -> None:
        workspace = self.create_workspace(
            root_data={"ready": [issue("root-task", 2, "task", DATE)]},
            repositories={
                "down": {"ready": [issue("hidden-task", 0, "bug", DATE)], "faults": {"ready": "dolt-down"}},
                "broken": {"in_progress": [issue("hidden-claim", 1, "task", DATE)],
                           "faults": {"blocked": "error"}},
                "healthy": {"in_progress": [issue("healthy-claim", 2, "task", DATE)]},
            },
        )
        self.make_stopped_server(self.base / "sources" / "down")
        sections = self.sections(workspace)
        self.assertEqual(sections["STATUS"], ["OK"])
        unavailable = dict(line.split("|", 1) for line in sections["UNAVAILABLE"])
        self.assertEqual(set(unavailable), {"down", "broken"})
        self.assertIn("/next recover down", unavailable["down"])
        self.assertEqual(unavailable["broken"], "blocked: simulated blocked failure")
        self.assertIn("broken: blocked: simulated blocked failure", sections["DIAGNOSTICS"])
        self.assertEqual([row["selector"] for row in self.rows(sections["IN-PROGRESS"])], ["healthy:healthy-claim"])
        self.assertEqual([row["selector"] for row in self.rows(sections["READY"])], ["workspace:root-task"])

    def test_local_store_stays_repository_column_free(self) -> None:
        local = self.base / "local"
        self.create_store(local, ready=[issue("task", 2, "task", DATE)],
                          in_progress=[issue("claim", 2, "task", DATE)])
        sections = self.sections(local)
        self.assertEqual(sections["WORKSPACE"], ["false"])
        for name, selector in (("IN-PROGRESS", "local:claim"), ("READY", "local:task")):
            (row,) = self.rows(sections[name])
            self.assertNotIn("repository", row)
            self.assertEqual(row["selector"], selector)

    def test_unreadable_local_store_is_not_an_empty_backlog(self) -> None:
        local = self.base / "down"
        self.create_store(local, ready=[issue("hidden", 2, "task", DATE)], faults={"ready": "error"})
        sections = self.sections(local)
        self.assertEqual(sections["STATUS"], ["OK"])
        self.assertEqual(sections["UNAVAILABLE"], ["local|ready: simulated ready failure"])
        self.assertEqual(sections["READY"], [])

    def test_collector_failure_is_unavailable_without_a_local_fallback(self) -> None:
        local = self.base / "local"
        self.create_store(local, ready=[issue("task", 2, "task", DATE)])
        self.environment["NEXT_BEADS_READ_TIMEOUT_SECONDS"] = "0"
        sections = self.sections(local)
        self.assertEqual(sections["STATUS"], ["UNAVAILABLE"])
        self.assertEqual(len(sections["ERROR"]), 1)
        self.assertIn("next-bd", sections["ERROR"][0])
        self.assertNotIn("READY", sections)
        self.assertEqual(self.recorded_calls(), [])

        (self.skills / "next").unlink()
        del self.environment["NEXT_BEADS_READ_TIMEOUT_SECONDS"]
        sections = self.sections(local)
        self.assertEqual(sections["STATUS"], ["UNAVAILABLE"])
        self.assertEqual(self.recorded_calls(), [])

    def test_repository_without_a_store_reports_no_beads(self) -> None:
        plain = self.base / "plain"
        self.create_store(plain)
        (plain / ".beads" / "fixture.json").unlink()
        (plain / ".beads").rmdir()
        self.assertEqual(self.sections(plain), {"STATUS": ["NO_BEADS_IN_REPO"]})
        self.assertEqual(self.recorded_calls(), [])


if __name__ == "__main__":
    unittest.main()
