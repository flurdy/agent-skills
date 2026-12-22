"""Fixture-only preparation. No native Git, bd, Dolt, or account access."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'


class PrepareTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.state = self.home / '.local/state'
        self.state.mkdir(parents=True)
        self.env = {'HOME': str(self.home), 'PATH': f'{self.home}:/usr/bin:/bin'}
        self.root = self.fixture('sample', 'embedded')
        self.commands = self.home / 'commands'
        self.stub('lsof', 'echo "p$PPID"; if [ "$BUSY" ]; then echo p123456; fi')
        self.stub('dolt', '''
            base=$(dirname "$0")
            echo "$PWD $*" >> "$base/commands"
            test "$*" = 'dump -fn baseline.sql' || exit 2
            test "$DOLT_DISABLE_METRICS" = 1 && test "$HOME" != "$base" || exit 2
            if test -f "$base/BROKEN"; then echo private-diagnostic >&2; exit 3; fi
            if test -f "$base/DRIFT"; then echo extra >> "$base/sample/.beads/config.yaml"; fi
            if test ! -f "$base/EMPTY"; then echo private-data > baseline.sql; fi
        ''')

    def fixture(self, name, mode):
        root = self.home / name
        (root / '.git').mkdir(parents=True)
        src = root / '.beads'
        data = src / ('dolt' if mode == 'server' else 'embeddeddolt') / 'tracker' / '.dolt'
        (data / 'noms').mkdir(parents=True)
        (data / 'noms/manifest').write_text('dataset')
        (data / 'repo_state.json').write_text('{"head":"refs/heads/main","remotes":{}}')
        (src / 'metadata.json').write_text(json.dumps({'backend':'dolt', 'database':'dolt',
                                                     'dolt_mode':mode, 'dolt_database':'tracker'}))
        (src / 'config.yaml').write_text('sync:\n  remote: git+ssh://example.test/private-data\n')
        (src / 'issues.jsonl').write_text('private-data')
        (src / 'issues.jsonl').chmod(0o640)
        return root

    def stub(self, name, body):
        path = self.home / name
        path.write_text('#!/bin/sh\nset -e\n' + body + '\n')
        path.chmod(0o700)

    def invoke(self, *args, ok=True, **env):
        run = subprocess.run([sys.executable, '-B', SCRIPTS / 'prepare.py', *args], cwd=self.home,
                             env={**self.env, **env}, capture_output=True, text=True, timeout=15)
        self.assertEqual(run.returncode == 0, ok, run.stdout + run.stderr)
        self.assertNotIn('private-', run.stdout + run.stderr)
        return json.loads(run.stdout)

    def apply(self, *roots, **opts):
        return self.invoke('--apply', '--writers-paused', *roots, **opts)

    def test_preview_and_missing_consent_never_open_or_write(self):
        self.assertEqual(self.invoke(self.root)['status'], 'preview')
        self.invoke('--apply', self.root, ok=False)
        self.assertEqual(list(self.state.iterdir()), [])
        self.assertFalse(self.commands.exists())

    def test_batch_is_explicit_private_exclusive_and_dump_runs_in_detached_copy(self):
        other = self.fixture('other', 'server')
        before = (self.root / '.beads/issues.jsonl').read_bytes()
        result = self.apply(self.root, other)
        self.assertEqual(result['status'], 'prepared')
        self.assertEqual(len(result['stores']), 2)
        commands = self.commands.read_text().splitlines()
        for i, item in enumerate(result['stores']):
            backup, work = Path(item['backup']), Path(item['work'])
            for folder in (backup, work):
                self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
            recorded = backup / 'beads/issues.jsonl'
            self.assertEqual(recorded.read_bytes(), before)
            self.assertEqual(recorded.stat().st_mode & 0o777, 0o640)
            self.assertEqual(commands[i], f'{work}/pre-copy/tracker dump -fn baseline.sql')
            self.assertTrue((work / 'baseline.sql').is_file())
            self.assertEqual(len(item['sha256']), 64)
        fresh = self.apply(self.root)['stores'][0]
        self.assertNotEqual(fresh['backup'], result['stores'][0]['backup'])
        self.assertEqual(fresh['sha256'], result['stores'][0]['sha256'])

    def test_batch_preflights_all_paths_before_copying(self):
        other = self.fixture('other', 'server')
        (other / '.beads/redirect').write_text('elsewhere')
        self.apply(self.root, other, ok=False)
        self.apply(self.root, self.root, ok=False)
        self.apply('sample', ok=False)
        self.assertFalse(self.commands.exists())
        self.assertEqual(list(self.state.iterdir()), [])

    def test_unprotected_inputs_fail_closed(self):
        src = self.root / '.beads'
        for path in (src/'beads.db', src/'config.local.yaml', self.root/'.git/beads-worktrees'):
            path.touch()
            self.apply(self.root, ok=False)
            path.unlink()
        (src/'config.yaml').write_text('dolt:\n  data-dir: /external\n')
        self.apply(self.root, ok=False)
        (src/'config.yaml').write_text('')
        self.apply(self.root, BEADS_DIR='/external', ok=False)
        (src/'link').symlink_to('nowhere')
        self.apply(self.root, ok=False)
        self.assertFalse(self.commands.exists())

    def test_unknown_or_busy_lsof_never_dumps(self):
        self.apply(self.root, BUSY='1', ok=False)
        self.stub('lsof', 'exit 1')
        self.apply(self.root, ok=False)
        self.assertFalse(self.commands.exists())

    def test_user_dolt_settings_are_not_a_database(self):
        (self.home / '.dolt').mkdir()
        self.invoke(self.root)
        (self.home / '.dolt/noms').mkdir()
        self.invoke(self.root, ok=False)

    def test_stale_server_record_and_legacy_branch_require_review(self):
        root = self.fixture('other', 'server')
        info = root / '.beads/dolt/.dolt'
        info.mkdir()
        (info / 'sql-server.info').touch()
        self.apply(root, ok=False)
        (self.root / '.git/packed-refs').write_text('deadbeef refs/heads/beads-sync\n')
        self.apply(self.root, ok=False)
        self.assertFalse(self.commands.exists())

    def test_unsafe_output_parent_refused(self):
        parent = self.state / 'beads-migration-backups'
        parent.symlink_to(self.root, target_is_directory=True)
        self.apply(self.root, ok=False)
        self.assertFalse(self.commands.exists())

    def test_failure_or_source_drift_never_returns_ready_or_continues(self):
        other = self.fixture('other', 'server')
        for case in ('BROKEN', 'EMPTY', 'DRIFT'):
            with self.subTest(case=case):
                marker = self.home / case
                marker.touch()
                result = self.apply(self.root, other, ok=False)
                marker.unlink()
                self.assertEqual(result['status'], 'blocked')
                self.assertEqual(len(result['stores']), 1)
                self.assertTrue(Path(result['stores'][0]['backup']).is_dir())
                self.assertNotIn('other.', self.commands.read_text())
