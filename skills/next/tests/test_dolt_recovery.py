"""Read-only eligibility of a stopped, bd-owned local Dolt server for attended recovery."""
from __future__ import annotations

import importlib.util
import json
import socket
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from workspace_fixture import SKILL_DIR, WorkspaceFixture, issue

sys.dont_write_bytecode = True
SPEC = importlib.util.spec_from_file_location("dolt_recovery", SKILL_DIR / "scripts" / "dolt_recovery.py")
dolt_recovery = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(dolt_recovery)
NEXT_SELECT = SKILL_DIR / "scripts" / "next-select"


class DoltRecoveryTest(WorkspaceFixture):
    def stopped_store(self, name: str = "store") -> Path:
        directory = self.base / name
        self.create_store(directory)
        self.make_stopped_server(directory)
        return directory

    def assess(self, directory: Path, **environ: str) -> dict:
        with patch.object(dolt_recovery, "bd_version", return_value="1.4.1"):
            return dolt_recovery.assess(directory, environ={"HOME": str(self.home), **environ})

    def test_stopped_bd_owned_server_with_its_own_listener_pin_is_eligible(self) -> None:
        directory = self.stopped_store()
        port = int((directory / ".beads" / "dolt-server.port").read_text())
        result = self.assess(directory)
        self.assertEqual(result["reasons"], [])
        self.assertTrue(result["eligible"])
        self.assertEqual(result["port"], port)
        self.assertEqual(dolt_recovery.start_command(result["directory"]),
                         f"cd {result['directory']} && bd --sandbox dolt start")

    def test_scalar_log_settings_do_not_affect_eligibility(self) -> None:
        directory = self.stopped_store()
        config = directory / ".beads/dolt/config.yaml"
        config.write_text("log_level: warning\n" + config.read_text())
        self.assertTrue(self.assess(directory)["eligible"])

    def test_unproven_ownership_or_routing_is_ineligible(self) -> None:
        cases = {
            "remote listener": lambda d: self.rewrite(d / ".beads/dolt/config.yaml", "127.0.0.1", "db.example.com"),
            "listener port differs": lambda d: (d / ".beads/dolt-server.port").write_text("1"),
            "extra dolt setting": lambda d: self.append(d / ".beads/dolt/config.yaml", "data_dir: /elsewhere\n"),
            "metadata pin": lambda d: self.merge_metadata(d, dolt_server_port=3307),
            "embedded store": lambda d: self.merge_metadata(d, dolt_mode="embedded"),
            "redirect": lambda d: (d / ".beads/redirect").write_text("/elsewhere"),
            "env file": lambda d: (d / ".beads/.env").write_text("X=1"),
            "no pid record": lambda d: (d / ".beads/dolt-server.pid").unlink(),
            "no storage": lambda d: (d / ".beads/dolt/.dolt").rmdir(),
            "project config": lambda d: self.append(d / ".beads/config.yaml", "dolt:\n  shared-server: true\n"),
            "local config": lambda d: self.append(d / ".beads/config.local.yaml", "dolt.port: 3307\n"),
            "user config": lambda d: self.append(self.home / ".config/bd/config.yaml", "dolt:\n  host: x\n"),
        }
        for label, mutate in cases.items():
            with self.subTest(label):
                directory = self.stopped_store(label.replace(" ", "-"))
                mutate(directory)
                result = self.assess(directory)
                self.assertFalse(result["eligible"], result)
                self.assertTrue(result["reasons"])
                (self.home / ".config/bd/config.yaml").unlink(missing_ok=True)

    def test_routing_environment_and_disabled_auto_start_are_ineligible(self) -> None:
        directory = self.stopped_store()
        for environ in ({"BEADS_DOLT_SERVER_PORT": "3307"}, {"BD_DOLT_SHARED_SERVER": "1"},
                        {"BEADS_DIR": "/elsewhere"}, {"BEADS_PROXIED_SERVER_URL": "x"},
                        {"BEADS_DOLT_AUTO_START": "0"}, {"BEADS_DOLT_AUTO_START": "maybe"}):
            with self.subTest(environ):
                self.assertFalse(self.assess(directory, **environ)["eligible"])
        self.assertTrue(self.assess(directory, BEADS_DOLT_AUTO_START="true")["eligible"])

    def test_listening_port_is_not_a_stopped_server(self) -> None:
        directory = self.stopped_store()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            (directory / ".beads/dolt-server.port").write_text(str(listener.getsockname()[1]))
            (directory / ".beads/dolt/config.yaml").write_text("listener:\n  host: 127.0.0.1\n")
            result = self.assess(directory)
        self.assertFalse(result["eligible"])
        self.assertTrue(any("accepting connections" in reason for reason in result["reasons"]))

    def test_reasons_never_echo_dolt_config_values(self) -> None:
        directory = self.stopped_store()
        self.append(directory / ".beads/dolt/config.yaml", "user:\n  password: hunter2\n")
        result = self.assess(directory)
        self.assertFalse(result["eligible"])
        self.assertNotIn("hunter2", json.dumps(result))

    def test_recover_check_reports_the_exact_command_without_running_it(self) -> None:
        workspace = self.create_workspace(repositories={"down": {"faults": {"ready": "dolt-down"}}})
        self.make_stopped_server(self.base / "sources" / "down")
        result = self.run_script(NEXT_SELECT, workspace, "recover-check", "down", check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        directory = str((self.base / "sources" / "down").resolve())
        self.assertEqual(payload["status"], "eligible")
        self.assertEqual(payload["bd_version"], "1.3.4")
        self.assertEqual(payload["command"], {
            "cwd": directory, "argv": ["bd", "--sandbox", "dolt", "start"],
            "shell": f"cd {directory} && bd --sandbox dolt start"})
        self.assertEqual([call["arguments"] for call in self.recorded_calls()], [["version", "--json", "--readonly"]])

    def test_listing_and_recover_check_share_the_version_gate(self) -> None:
        workspace = self.create_workspace(repositories={"down": {"faults": {"ready": "dolt-down"}}})
        self.make_stopped_server(self.base / "sources" / "down")
        for version in ("1.3.4", "1.4.1", "1.4.0", "1.4.10", "1.4.1-rc1", "1.3.bad", ""):
            with self.subTest(version=version):
                self.environment["FAKE_BD_VERSION"] = version
                listing = self.run_script(SKILL_DIR / "scripts" / "next-bd", workspace, "--safe-json")
                hint = json.loads(listing.stdout)["unavailable_stores"][0]["hint"]
                result = self.run_script(NEXT_SELECT, workspace, "recover-check", "down", check=False)
                payload = json.loads(result.stdout)
                if version in ("1.3.4", "1.4.1"):
                    self.assertEqual(result.returncode, 0, payload)
                    self.assertIn("/next recover down", hint)
                    self.assertIn(payload["command"]["shell"], hint)
                else:
                    self.assertEqual(result.returncode, 8, payload)
                    self.assertNotIn("command", payload)
                    self.assertIn(payload["reasons"][0], hint)
                    self.assertNotIn("/next recover down", hint)
                    self.assertNotIn("bd --sandbox dolt start", hint)
        self.assertTrue(all("--readonly" in call["arguments"] for call in self.recorded_calls()))

    def test_failed_or_malformed_version_probe_cannot_authorize_recovery(self) -> None:
        directory = self.stopped_store()
        for failure in (FileNotFoundError(), subprocess.TimeoutExpired("bd", 5),
                        subprocess.CalledProcessError(1, "bd")):
            with self.subTest(failure=failure), patch.object(subprocess, "run", side_effect=failure):
                result = dolt_recovery.assess(directory, environ={"HOME": str(self.home)})
                self.assertFalse(result["eligible"])
                self.assertIn("version unknown", result["reasons"][0])
        for stdout in ("{", "[]", '{"version": 1}', '{"version": "untrusted"}'):
            with self.subTest(stdout=stdout), patch.object(subprocess, "run") as run:
                run.return_value.stdout = stdout
                self.assertIsNone(dolt_recovery.bd_version())

    def test_recover_check_refuses_uncharacterized_bd_unknown_and_ineligible_stores(self) -> None:
        workspace = self.create_workspace(repositories={"down": {}, "plain": {}})
        self.make_stopped_server(self.base / "sources" / "down")
        self.environment["FAKE_BD_VERSION"] = "1.4.0"
        newer = self.run_script(NEXT_SELECT, workspace, "recover-check", "down", check=False)
        self.assertEqual(newer.returncode, 8)
        self.assertIn("uncharacterized", json.loads(newer.stdout)["reasons"][-1])
        del self.environment["FAKE_BD_VERSION"]
        plain = self.run_script(NEXT_SELECT, workspace, "recover-check", "plain", check=False)
        self.assertEqual(plain.returncode, 8)
        self.assertNotIn("command", json.loads(plain.stdout))
        missing = self.run_script(NEXT_SELECT, workspace, "recover-check", "nope", check=False)
        self.assertEqual(missing.returncode, 4)
        self.assertEqual(json.loads(missing.stdout)["status"], "not-found")

    def test_listing_offers_recovery_only_for_eligible_stores(self) -> None:
        workspace = self.create_workspace(
            root_data={"ready": [issue("root-task", 2, "task", "2026-01-01T00:00:00Z")]},
            repositories={"down": {"faults": {"ready": "dolt-down"}},
                          "pinned": {"faults": {"ready": "dolt-down"}}},
        )
        self.make_stopped_server(self.base / "sources" / "down")
        stores = {row["repository"]: row["hint"] for row in json.loads(
            self.run_script(SKILL_DIR / "scripts" / "next-bd", workspace, "--safe-json").stdout)["unavailable_stores"]}
        self.assertIn("/next recover down", stores["down"])
        self.assertIn("bd --sandbox dolt start", stores["down"])
        self.assertNotIn("/next recover pinned", stores["pinned"])
        self.assertIn("not eligible for `/next recover`", stores["pinned"])
        calls = [call["arguments"] for call in self.recorded_calls()]
        self.assertIn(["version", "--json", "--readonly"], calls)
        self.assertFalse(any("dolt" in args for args in calls))

    @staticmethod
    def rewrite(path: Path, old: str, new: str) -> None:
        path.write_text(path.read_text().replace(old, new))

    @staticmethod
    def append(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(text)

    @staticmethod
    def merge_metadata(directory: Path, **fields: object) -> None:
        path = directory / ".beads/metadata.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), **fields}))
