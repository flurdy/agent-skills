"""Offline multi-host PR listing: targets come from every GitHub host the workspace uses."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
LIST_OPEN = SKILL / "scripts" / "gh-pr-list-open.sh"
LIST_CLOSED = SKILL / "scripts" / "gh-pr-list-closed.sh"
ENTERPRISE = "ghe.example.com"

# Records the effective host and arguments, then answers from per-host fixture files.
FAKE_GH = """#!/bin/bash
host=${GH_HOST:-github.com}
previous=""
for argument in "$@"; do
  [[ $previous == --hostname ]] && host=$argument
  [[ $previous == --repo && $argument == */*/* ]] && host=${argument%%/*}
  previous=$argument
done
printf '%s\\n' "$host $*" >>"$GH_TEST_DIR/calls"
case "$1 $2" in
  "search prs")
    state=open
    for argument in "$@"; do [[ $argument == closed ]] && state=closed; done
    cat "$GH_TEST_DIR/search-$state-$host.json" 2>/dev/null || echo '[]' ;;
  "pr list") echo '[]' ;;
  "api "*) echo true ;;
esac
"""


def git(*arguments, cwd):
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "user.name=t", "-c", "user.email=t@example.com",
         *arguments],
        cwd=cwd, check=True, capture_output=True,
    )


class MultiHostListTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)
        workspace = self.work / "workspace"
        for path, remote in (
            (workspace, None),
            (self.work / "public", "git@github.com:acme/widgets.git"),
            (self.work / "internal", f"git@{ENTERPRISE}:corp/gadgets.git"),
        ):
            path.mkdir()
            git("init", "-q", "-b", "main", cwd=path)
            git("commit", "-q", "--allow-empty", "-m", "init", cwd=path)
            if remote:
                git("remote", "add", "origin", remote, cwd=path)
        (workspace / "repos").mkdir()
        (workspace / "repos" / "public").symlink_to("../../public")
        (workspace / "repos" / "internal").symlink_to("../../internal")
        (workspace / "workspace.json").write_text(json.dumps({"version": 1, "repositories": [
            {"name": "public", "path": "repos/public"},
            {"name": "internal", "path": "repos/internal"},
        ]}))
        self.workspace = workspace

        bin_dir = self.work / "bin"
        bin_dir.mkdir()
        (bin_dir / "gh").write_text(FAKE_GH)
        (bin_dir / "gh").chmod(0o755)
        gh_config = self.work / "gh"
        gh_config.mkdir()
        (gh_config / "hosts.yml").write_text(f"{ENTERPRISE}:\n    user: someone\n")
        self.env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "HOME": str(self.work),
            "GH_CONFIG_DIR": str(gh_config),
            "GH_TEST_DIR": str(self.work),
        }

    def fixture(self, state, host, rows):
        (self.work / f"search-{state}-{host}.json").write_text(json.dumps(rows))

    def run_script(self, script, *arguments, env=None):
        result = subprocess.run(
            [str(script), *arguments], cwd=self.workspace, env=env or self.env,
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def calls(self):
        return (self.work / "calls").read_text().splitlines()

    def test_open_prs_come_from_every_member_host_and_carry_it(self):
        self.fixture("open", "github.com", [
            {"repository": {"name": "widgets"}, "number": 1, "title": "public change"}])
        self.fixture("open", ENTERPRISE, [
            {"repository": {"name": "gadgets"}, "number": 1, "title": "internal change"}])
        rows = self.run_script(LIST_OPEN)
        self.assertEqual(
            sorted((row["host"], row["owner"], row["repo"], row["number"]) for row in rows),
            sorted([("github.com", "acme", "widgets", 1), (ENTERPRISE, "corp", "gadgets", 1)]),
        )
        searches = [call for call in self.calls() if " search prs " in call]
        self.assertTrue(any(call.startswith("github.com ") and "--owner acme" in call for call in searches))
        self.assertTrue(any(call.startswith(f"{ENTERPRISE} ") and "--owner corp" in call for call in searches))
        direct = [call for call in self.calls() if " pr list " in call]
        self.assertIn(f"--repo {ENTERPRISE}/corp/gadgets", " ".join(direct))
        self.assertIn("--repo github.com/acme/widgets", " ".join(direct))

    def test_explicit_org_uses_the_default_host_only(self):
        self.fixture("open", ENTERPRISE, [
            {"repository": {"name": "gadgets"}, "number": 2, "title": "internal change"}])
        rows = self.run_script(LIST_OPEN, "corp", env=self.env | {"GH_HOST": ENTERPRISE})
        self.assertEqual([(row["host"], row["owner"], row["number"]) for row in rows],
                         [(ENTERPRISE, "corp", 2)])
        self.assertFalse(any(call.startswith("github.com ") for call in self.calls()))

    def test_closed_prs_carry_their_host(self):
        self.fixture("closed", ENTERPRISE, [{
            "repository": {"name": "gadgets"}, "number": 3, "title": "done",
            "closedAt": "2999-01-01T00:00:00Z"}])
        rows = self.run_script(LIST_CLOSED)
        self.assertEqual([(row["host"], row["owner"], row["repo"], row["merged"]) for row in rows],
                         [(ENTERPRISE, "corp", "gadgets", True)])
        merged_lookup = [call for call in self.calls() if " api " in call]
        self.assertTrue(merged_lookup and all("--hostname " + ENTERPRISE in call for call in merged_lookup))


if __name__ == "__main__":
    unittest.main()
