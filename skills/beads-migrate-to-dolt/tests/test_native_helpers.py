"""Opt-in integration against a disposable synthetic database; no bd or live store."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'


@unittest.skipUnless(os.getenv('BEADS_NATIVE_MIGRATION_TESTS') == '1', 'opt-in Dolt/lsof smoke test')
class NativeHelpers(unittest.TestCase):
    def test_full_round_trip_and_same_count_corruption(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        (home / '.local/state').mkdir(parents=True)
        root = home / 'project'
        src = root / '.beads'
        db = src / 'embeddeddolt/tracker'
        db.mkdir(parents=True)
        (root / '.git').mkdir()
        (src / 'config.yaml').write_text('issue-prefix: demo\n')
        (src / 'metadata.json').write_text(json.dumps({'backend':'dolt','database':'dolt',
                                                     'dolt_mode':'embedded','dolt_database':'tracker'}))
        env = {'HOME':str(home), 'PATH':os.environ['PATH'], 'DOLT_DISABLE_METRICS':'1'}

        def run(*argv, cwd=home, ok=True):
            p = subprocess.run(argv, cwd=cwd, env=env, text=True, capture_output=True, timeout=90)
            self.assertEqual(p.returncode == 0, ok, p.stdout + p.stderr)
            return p.stdout

        def helper(command, *args, ok=True):
            output = run(sys.executable, '-I', '-B', SCRIPTS / command, *args, ok=ok)
            self.assertNotIn('sensitive fixture', output)
            return json.loads(output)

        def commit(sql):
            run('dolt', 'sql', '-q', sql, cwd=db)
            run('dolt', 'add', '.', cwd=db)
            run('dolt', 'commit', '-m', 'fixture', '--author', 'Example <example@example.test>', cwd=db)

        run('dolt', 'init', '--name', 'Example', '--email', 'example@example.test', cwd=db)
        statements = []
        for name, n in [('schema_migrations',66), ('ignored_schema_migrations',26)]:
            statements.extend([f'create table {name} (version int primary key)',
                               f'insert into {name} values ' + ','.join(f'({i})' for i in range(1,n+1))])  # noqa: S608 - fixture constants
        for t in ('issues','wisps','labels','events','comments','dependencies'):
            statements.append(f'create table {t} (id int primary key, status varchar(20), body text)')
        statements.append("insert into issues values (1, 'open', 'sensitive fixture'), (2,'closed',null)")
        commit(';'.join(statements))
        with (src / 'metadata.json').open('rb'):
            held = helper('prepare.py', '--apply', '--writers-paused', root, ok=False)
            self.assertEqual(held['reason'], 'busy-or-unverified')
        item = helper('prepare.py', '--apply', '--writers-paused', root)['stores'][0]
        w = Path(item['work'])
        base = helper('compare.py', w)
        self.assertEqual(base['counts']['issues'], 2)
        self.assertEqual(base['schema'], 66)
        self.assertEqual(base['issueStatuses'], {'open':1, 'closed':1})
        self.assertEqual(helper('compare.py', w, '--live', root, '--target-schema', '66',
                                '--baseline', base['baseline'])['status'], 'match')
        args = [w, '--live',root,'--target-schema','74','--baseline',base['baseline']]
        self.assertEqual(helper('compare.py', *args[:-1], 'wrong', ok=False)['status'], 'blocked')
        changes = ['insert into schema_migrations values (67),(68),(69),(70),(71),(72),(73),(74)',
                   'insert into ignored_schema_migrations values (27),(28),(29),(30),(31)']
        for table in ('issues','wisps'):
            changes.extend(f'alter table {table} add column {c} int' for c in
                           ('arrival_seq', 'current_revision', 'participation_generation'))
        changes.extend(f'create table {t} (id int primary key)' for t in
                       ('epoch_minted_addresses','id_tombstones','issue_versions','store_epoch','wisp_id_tombstones'))
        commit(';'.join(changes))
        self.assertEqual(helper('compare.py', *args)['status'], 'match')
        commit("update issues set body='' where id=2")
        failure = helper('compare.py', *args, ok=False)
        self.assertEqual(failure['changedTables'], ['issues'])
        self.assertEqual(helper('compare.py', w)['baseline'], base['baseline'])
        (w / 'baseline.sql').write_text('changed')
        self.assertEqual(helper('compare.py', w, ok=False)['reason'], 'export-drift')
