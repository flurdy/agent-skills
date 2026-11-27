import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest


SKILL = Path(__file__).resolve().parents[1]
AUTHORITY = SKILL / "scripts" / "release-gates"
sys.path.insert(0, str(SKILL / "scripts"))
import single_repo  # noqa: E402


DEPLOYING = textwrap.dedent("""\
    ci:
      provider: github-actions
    single_repo:
      service: app
      status_command: ["scripts/status", "--json"]  # read-only
      requires: ["git"]
    """)
NON_DEPLOYING = "ci:\n  provider: github-actions\nnon_deploying: [app]\nsingle_repo:\n  service: app\n"
SETTLED = '{"image": "quay.io/acme/app:0.4.169", "desired": 2, "ready": 2, "updated": 2, "settled": true, "context": "prod"}'


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class DeclarationTests(unittest.TestCase):
    def test_undeclared_and_valid_declarations(self):
        self.assertIsNone(single_repo.parse_declaration("ci:\n  provider: none\n"))
        self.assertEqual(single_repo.parse_declaration(DEPLOYING), {
            "service": "app", "status_command": ["scripts/status", "--json"], "requires": ["git"]})
        self.assertEqual(single_repo.parse_declaration(NON_DEPLOYING)["status_command"], None)

    def test_malformed_declarations_fail_closed(self):
        for text in (
            "single_repo: {service: app}\n",
            "single_repo:\n  service: app\nsingle_repo:\n  service: app\n",
            "single_repo:\n  service: app\n  service: other\n",
            "single_repo:\n  service: app\n  deploy: kubernetes\n",
            "single_repo:\n    service: app\n",
            "single_repo:\n\tservice: app\n",
            "single_repo:\n  service: a/b\n",
            "single_repo:\n  status_command: [\"scripts/status\"]\n",
            "single_repo:\n  service: app\n  status_command: scripts/status\n",
            "single_repo:\n  service: app\n  status_command: [\"/usr/bin/kubectl\"]\n",
            "single_repo:\n  service: app\n  status_command: [\"../other/status\"]\n",
            "single_repo:\n  service: app\n  status_command: []\n",
            "single_repo:\n  service: app\n  requires: [\"jq; rm\"]\n",
            "\"single_repo\":\n  service: app\n",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                single_repo.parse_declaration(text)

    def test_status_requires_true_settlement_and_an_immutable_tag(self):
        self.assertEqual(single_repo.status_evidence(SETTLED), ("2/2", "0.4.169", "prod"))
        rolling = json.loads(SETTLED) | {"settled": False}
        self.assertEqual(single_repo.status_evidence(json.dumps(rolling))[0], "rolling")
        for image in ("quay.io/acme/app:latest", "quay.io/acme/app", "quay.io/acme/app@sha256:" + "a" * 64):
            self.assertEqual(single_repo.image_tag(image), "-", image)
        self.assertEqual(single_repo.image_tag("ghcr.io/acme/app:0.1.18@sha256:" + "a" * 64), "0.1.18")
        for text in ("not json", "[]", '{"desired": 0, "ready": 0, "settled": true}',
                     '{"desired": true, "ready": 1, "settled": true}', '{"desired": 2, "ready": 1, "settled": true}'):
            self.assertEqual(single_repo.status_evidence(text)[0], "unknown", text)


class SingleRepoProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.root = base / "project"
        self.bin = base / "bin"
        self.root.mkdir()
        self.bin.mkdir()
        git(self.root, "init", "-q", "-b", "main")
        # Fixture configuration is rewritten per test; keep it out of the cleanliness gate under test.
        (self.root / ".git" / "info" / "exclude").write_text("docs/\nscripts/\n")
        (self.root / "README.md").write_text("# app\n")
        self.commit("initial")
        self.upstream = git(self.root, "rev-parse", "HEAD")
        git(self.root, "remote", "add", "origin", "git@github.com:acme/app.git")
        git(self.root, "update-ref", "refs/remotes/origin/main", self.upstream)
        git(self.root, "branch", "-q", "--set-upstream-to=origin/main", "main")
        (self.root / "CHANGELOG.md").write_text("candidate\n")
        self.commit("candidate")
        self.gh_log = base / "gh.log"
        self.status_log = base / "status.log"
        self.write(self.bin / "gh", f"""\
            #!/usr/bin/env python3
            import json, os, sys
            open({str(self.gh_log)!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
            run = {{"head_sha": "{self.upstream}", "head_branch": "main", "status": "completed",
                   "conclusion": os.environ.get("TEST_CONCLUSION", "success"), "html_url": "https://example.invalid/1"}}
            print(json.dumps({{"total_count": 1, "workflow_runs": [run]}}))
            """)
        self.write_status(SETTLED)

    def tearDown(self):
        self.temp.cleanup()

    def commit(self, message):
        git(self.root, "add", "-A")
        git(self.root, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "-m", message)

    @staticmethod
    def write(path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(body))
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def write_status(self, payload, code=0):
        output = Path(self.temp.name) / "status.json"
        output.write_text(payload if isinstance(payload, str) else json.dumps(payload))
        self.write(self.root / "scripts" / "status", f"""\
            #!/usr/bin/env bash
            echo "$*" >> {str(self.status_log)!r}
            cat {str(output)!r}
            exit {code}
            """)

    def manifest(self, text):
        docs = self.root / "docs"
        docs.mkdir(exist_ok=True)
        (docs / "release-manifest.yaml").write_text(text)

    def run_gates(self, *args, env=None):
        environment = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "RELEASE_CI_GH": str(self.bin / "gh"),
                       "GH_HOST": "", **(env or {})}
        environment.pop("RELEASE_PROJECT_ROOT", None)
        result = subprocess.run([str(AUTHORITY), "--project-root", str(self.root), *args],
                                capture_output=True, text=True, check=False, env=environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def row(self, result):
        self.assertEqual([row["service"] for row in result["services"]], ["app"], result)
        return result["services"][0]

    def test_deploying_single_repo_is_ready_with_exact_ci_and_settled_rollout(self):
        self.manifest(DEPLOYING)
        result = self.run_gates()
        row = self.row(result)
        self.assertEqual(row["verdict"], "READY", row["gates"])
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["context"], "prod")
        self.assertEqual(row["gates"]["ci"]["result"], "pass")
        self.assertEqual(row["gates"]["deployment"]["result"], "pass")
        self.assertEqual(row["gates"]["order"], {"result": "pass", "evidence": ["prerequisites settled"]})
        self.assertEqual(row["prerequisites"], [])
        self.assertEqual(row["gates"]["contracts"]["result"], "na")
        self.assertFalse(row["nonDeploying"])
        self.assertEqual((row["deploy"], row["tag"]), ("2/2", "0.4.169"))
        self.assertEqual(row["checkout"], str(self.root.resolve()))
        self.assertEqual(row["headSha"], git(self.root, "rev-parse", "HEAD"))
        self.assertTrue(any(entry.startswith("contracts:") for entry in result["optionalAbsent"]))
        self.assertIn(f"head_sha={self.upstream}", self.gh_log.read_text())
        self.assertEqual(self.status_log.read_text().strip(), "--json")

    def test_failed_ci_blocks_and_unsettled_or_missing_rollout_holds(self):
        self.manifest(DEPLOYING)
        self.assertEqual(self.row(self.run_gates(env={"TEST_CONCLUSION": "failure"}))["verdict"], "NOT READY")
        self.write_status(json.loads(SETTLED) | {"settled": False})
        self.assertEqual(self.row(self.run_gates())["gates"]["deployment"]["result"], "hold")
        for payload, code in (("{}", 0), (SETTLED, 3), (json.loads(SETTLED) | {"image": "quay.io/acme/app:latest"}, 0)):
            with self.subTest(payload=payload, code=code):
                self.write_status(payload, code)
                gate = self.row(self.run_gates())["gates"]["deployment"]
                self.assertEqual(gate["result"], "hold")
                self.assertIn("declared deployment evidence unavailable", gate["evidence"][0])

    def test_non_deploying_single_repo_waives_ci_without_running_a_status_command(self):
        self.manifest(NON_DEPLOYING)
        row = self.row(self.run_gates(env={"TEST_CONCLUSION": "failure"}))
        self.assertTrue(row["nonDeploying"])
        self.assertEqual(row["verdict"], "READY")
        self.assertEqual({row["gates"][name]["result"] for name in ("ci", "order", "deployment")}, {"na"})
        self.assertFalse(self.status_log.exists())

    def test_dirty_tree_and_missing_upstream_still_hold(self):
        self.manifest(DEPLOYING)
        (self.root / "scratch.txt").write_text("dirty\n")
        self.assertEqual(self.row(self.run_gates())["gates"]["work"]["result"], "hold")
        (self.root / "scratch.txt").unlink()
        git(self.root, "branch", "-q", "--unset-upstream")
        self.assertNotEqual(self.row(self.run_gates())["verdict"], "READY")

    def test_classification_must_be_explicit(self):
        both = DEPLOYING + "non_deploying: [app]\n"
        neither = "ci:\n  provider: github-actions\nsingle_repo:\n  service: app\n"
        for manifest in (both, neither):
            with self.subTest(manifest=manifest):
                self.manifest(manifest)
                row = self.row(self.run_gates())
                self.assertEqual(row["verdict"], "HOLD")
                self.assertEqual(row["gates"]["setup"]["result"], "hold")

    def test_declared_manual_order_is_preserved(self):
        self.manifest(DEPLOYING + "order:\n  manual:\n    app: [database]\n")
        row = self.row(self.run_gates())
        self.assertEqual(row["prerequisites"], ["database"])
        self.assertEqual(row["gates"]["order"]["result"], "hold")

    def test_declaration_conflicting_with_project_adapters_holds_without_rows(self):
        self.manifest(DEPLOYING)
        self.write(self.root / "scripts" / "release-digest", "#!/usr/bin/env bash\nexit 0\n")
        result = self.run_gates()
        self.assertEqual((result["services"], result["verdict"]), ([], "HOLD"))
        self.assertTrue(any("project release adapters" in error for error in result["errors"]))
        self.assertFalse(self.gh_log.exists())

    def test_malformed_declaration_holds_without_collection(self):
        self.manifest("single_repo:\n  service: app\n  deploy: yes\n")
        result = self.run_gates()
        self.assertEqual(result["services"], [])
        self.assertTrue(any("single_repo" in error for error in result["errors"]))
        self.assertFalse(self.gh_log.exists())

    def test_undeclared_project_keeps_missing_adapter_hold(self):
        result = self.run_gates()
        self.assertEqual((result["services"], result["verdict"]), ([], "HOLD"))
        self.assertTrue(any("release-digest adapter missing" in error for error in result["errors"]))

    def test_setup_check_distinguishes_unconfigured_configured_and_broken(self):
        self.assertEqual(self.run_gates("--check-setup")["status"], "not-configured")
        self.manifest(DEPLOYING)
        setup = self.run_gates("--check-setup")
        self.assertEqual((setup["status"], setup["mode"], setup["reasons"]), ("configured", "single-repo", []))
        for change, reason in (
            (lambda: self.manifest(DEPLOYING.replace('"git"', '"no-such-tool-xyz"')), "no-such-tool-xyz"),
            (lambda: (self.root / "scripts" / "status").chmod(0o644), "not executable"),
            (lambda: self.manifest(DEPLOYING.replace("scripts/status", "scripts/missing")), "missing"),
            (lambda: self.manifest(DEPLOYING + "non_deploying: [app]\n"), "both"),
            (lambda: self.manifest("single_repo: {}\n"), "single_repo"),
            (lambda: self.manifest(DEPLOYING.replace("github-actions", "jenkins")), "provider"),
        ):
            with self.subTest(reason=reason):
                self.manifest(DEPLOYING)
                self.write_status(SETTLED)
                change()
                setup = self.run_gates("--check-setup")
                self.assertEqual(setup["status"], "broken", setup)
                self.assertTrue(any(reason in item for item in setup["reasons"]), setup["reasons"])
        self.assertFalse(self.gh_log.exists(), "setup check must not contact providers")
        self.assertFalse(self.status_log.exists(), "setup check must not run the status command")

    def test_status_command_symlinked_outside_the_repository_is_broken(self):
        outside = Path(self.temp.name) / "outside-status"
        self.write(outside, "#!/usr/bin/env bash\necho '{}'\n")
        (self.root / "scripts" / "status").unlink()
        (self.root / "scripts" / "status").symlink_to(outside)
        self.manifest(DEPLOYING)
        setup = self.run_gates("--check-setup")
        self.assertEqual(setup["status"], "broken")
        self.assertTrue(any("outside" in item for item in setup["reasons"]))
        self.assertEqual(self.row(self.run_gates())["gates"]["deployment"]["result"], "hold")


if __name__ == "__main__":
    unittest.main()
