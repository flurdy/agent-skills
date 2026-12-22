"""Baseline a verified disposable copy, or compare it with its protected live store."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from prepare import (BACKUPS, ERRORS, IDENT, MODES, WORK, Blocked, canonical, digest,  # noqa: E402
                     dolt_env, inventory, manifest, private, require)

LEDGERS = ('schema_migrations', 'ignored_schema_migrations')
NEW_TABLES = {'epoch_minted_addresses', 'id_tombstones', 'issue_versions', 'store_epoch',
              'wisp_id_tombstones'}
NEW_FIELDS = {'arrival_seq', 'current_revision', 'participation_generation'}
MARKERS = {'bd_version', 'bd_version_max'}
REQUIRED = {'issues', 'comments', 'dependencies', 'labels', 'events', *LEDGERS}


def fingerprint(value):
    return hashlib.sha256(json.dumps(sorted(value), separators=(',', ':')).encode()).hexdigest()


def table_digest(table, columns, rows, regenerated):
    if regenerated and table in ('comments', 'events'):
        index = columns.index('id')
        ids = {r[index] for r in rows}
        require('-' not in ids and len(ids) == len(rows), 'invalid-auxiliary-ids')
        rows = [r[:index] + r[index+1:] for r in rows]
    return fingerprint(rows)


def marker_values(columns, rows):
    keys = {k.encode().hex().upper(): k for k in MARKERS}
    markers = {}
    for row in rows:
        key = keys.get(row[columns.index('key')])
        if key:
            value = bytes.fromhex(row[columns.index('value')]).decode('ascii')
            require(key not in markers and re.fullmatch(r'\d+\.\d+\.\d+', value), 'invalid-marker')
            markers[key] = value
    return markers


def reconcile_markers(columns, rows, before, expected):
    after = marker_values(columns, rows)
    require(before.keys() == after.keys(), 'marker-set-changed')
    changed = sorted(k for k in before if after[k] != before[k])
    for k in changed:
        require(after[k] == expected, 'unexpected-marker-change')
        for row in rows:
            if row[columns.index('key')] == k.encode().hex().upper():
                row[columns.index('value')] = before[k].encode().hex().upper()
    return changed


def ledger(versions):
    require(versions and all(int(v) == i for i, v in enumerate(versions, 1)), 'ledger-gap')
    return len(versions)


def schema_delta(before, after, old, target):
    require(all(set(cols) <= set(after.get(t, [])) for t, cols in before.items()), 'lost-columns')
    tables = set(after) - set(before)
    columns = {f'{t}.{c}' for t in before for c in after[t] if c not in before[t]}
    expected, fields = set(), set()
    if old != target:
        require(old in (53, 66) and target == 74, 'unreviewed-transition')
        expected.update(NEW_TABLES)
        fields.update(NEW_FIELDS)
        if old == 53:
            expected.update({'bd_events_journal', 'bd_events_seq', 'leases', 'provenance_events'})
            fields.update({'row_lock', 'storage_class'})
    require(tables == expected and columns == {f'{t}.{c}' for t in ('issues', 'wisps') for c in fields},
            'unexpected-schema-delta')
    return sorted(tables), sorted(columns)


def decode_rows(rows, width):
    names = [f'f{i}' for i in range(width)]
    result = []
    for row in rows:
        require(isinstance(row, dict) and row.keys() == set(names), 'malformed-row')
        values = [row[k] for k in names]
        require(all(isinstance(v, str) and re.fullmatch(r'-|(?:[A-F0-9]{2})*', v) for v in values),
                'invalid-cell')
        result.append(values)
    return result


def reader(directory, db, work):
    canonical(directory)
    canonical(directory / '.dolt')
    require((directory / '.dolt/noms/manifest').is_file(), 'missing-manifest')

    def select(query):
        require(query.lower().startswith('select ') and ';' not in query, 'not-a-read')
        proc = subprocess.run(['dolt', '--data-dir', str(directory), '--use-db', db, 'sql',
                               '-r', 'json', '-q', query], cwd=work, env=dolt_env(work),
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=60, check=True)
        data = json.loads(proc.stdout)
        if data == {}:  # Dolt 2.8 empty result, confirmed separately by count(*) for data rows.
            return []
        require(isinstance(data, dict) and isinstance(data.get('rows'), list), 'invalid-result')
        return data['rows']

    return select


def state(select, db):
    row, = select('select database() db, active_branch() branch, dolt_hashof("HEAD") head, '
                  '(select count(*) from dolt_log) history, (select count(*) from dolt_status) changes, '
                  '(select count(*) from dolt_conflicts) conflicts, '
                  '(select count(*) from dolt_schema_conflicts) schema_conflicts, '
                  '(select count(*) from dolt_constraint_violations) violations')
    require(row['db'] == db and re.fullmatch(r'[0-9a-v]{32}', row['head']) and
            re.fullmatch(r'[a-zA-Z0-9._/-]+', row['branch']), 'invalid-identity')
    require(all(int(row[k]) == 0 for k in ('changes', 'conflicts', 'schema_conflicts', 'violations')),
            'dirty-or-conflicted')
    return {'head': row['head'], 'branch': row['branch'], 'history': int(row['history'])}


def snapshot(select, db, base=None, target=None, marker=None):
    info = state(select, db)
    cols = {}
    for row in select('select table_name t,column_name c from information_schema.columns '
                      'where table_schema=database() and table_name in (select table_name from '
                      'information_schema.tables where table_schema=database() and table_type="BASE TABLE") '
                      'order by table_name,ordinal_position'):
        require(all(IDENT.fullmatch(row[k]) for k in ('t', 'c')), 'unsupported-identifier')
        cols.setdefault(row['t'], []).append(row['c'])
    total, = select('select count(*) n from information_schema.tables where table_schema=database() '
                    'and table_type="BASE TABLE"')
    require(REQUIRED <= cols.keys() and len(cols) == int(total['n']), 'incomplete-schema')
    limits = {t: ledger([r['version'] for r in select(f'select version from `{t}` order by version')])  # noqa: S608 - fixed LEDGERS
              for t in LEDGERS}
    version = limits['schema_migrations']
    if version in (53, 66, 74):
        require(limits['ignored_schema_migrations'] == {53:11, 66:26, 74:31}[version],
                'unexpected-local-ledger')
    old = base['schema'] if base else version
    original = base['columns'] if base else cols
    additions, fields = schema_delta(original, cols, old, version)
    if base:
        require(version == target and info['branch'] == base['branch'], 'target-mismatch')
        if target == old:
            require(info['head'] == base['head'] and limits == base['ledgers'], 'restart-drift')
        else:
            ancestor, = select(f'select count(*) n from dolt_log where commit_hash="{base["head"]}"')  # noqa: S608 - validated Dolt hash
            require(int(ancestor['n']) == 1, 'history-not-preserved')
    counts, hashes, normalized, markers, changed = {}, {}, {}, {}, []
    for t in cols:
        count, = select(f'select count(*) n from `{t}`')  # noqa: S608 - IDENT checked above
        counts[t] = int(count['n'])
        if t in additions:
            require(counts[t] == (1 if t == 'bd_events_seq' else 0), 'unexpected-new-table-data')
            continue
        columns = original[t]
        limit = base['ledgers'][t] if base and t in LEDGERS else None
        where = f' where version <= {limit}' if limit else ''
        # Local and server Dolt disagree on JSON number types. Compare SQL bytes,
        # preserving NULL separately from the empty string and every duplicate row.
        projection = ','.join(f"ifnull(hex(cast(`{c}` as binary)), '-') as f{i}"
                              for i, c in enumerate(columns))
        query = f'select {projection} from `{t}`{where}'  # noqa: S608 - IDENT, numeric aliases and integer ledger bound only
        rows = decode_rows(select(query), len(columns))
        require(len(rows) == (limit or counts[t]), 'row-count-mismatch')
        if t == 'local_metadata':
            markers = marker_values(columns, rows)
            if base and marker and target != old:
                changed = reconcile_markers(columns, rows, base['markers'], marker)
        hashes[t] = table_digest(t, columns, rows, False)
        if t in ('comments', 'events'):
            normalized[t] = table_digest(t, columns, rows, True)
    statuses = {}
    for row in select('select status, count(*) n from issues group by status'):
        require(IDENT.fullmatch(row['status']), 'invalid-status')
        statuses[row['status']] = int(row['n'])
    require(sum(statuses.values()) == counts['issues'], 'incomplete-status-counts')
    require(info == state(select, db), 'state-changed')
    return dict(info, schema=version, ledgers=limits, counts=counts, issueStatuses=statuses,
                hashes=hashes, auxiliary=normalized,
                columns=cols, markers=markers, changedMarkers=changed, newTables=additions, newColumns=fields)


def comparison(before, after):
    mismatches, regenerated = [], []
    for table, expected in before['hashes'].items():
        if after['hashes'][table] == expected:
            continue
        if (table in ('comments', 'events') and before['schema'] < 61 <= after['schema'] and
                before['auxiliary'][table] == after['auxiliary'][table]):
            regenerated.append(table)
        else:
            mismatches.append(table)
    return {'changedTables': mismatches, 'regeneratedIds': regenerated}


def audit(work, live, expected, target, marker):
    private(WORK)
    private(work)
    require(work.parent == WORK and work.name.startswith('store-'), 'not-a-working-copy')
    receipt = work / 'prepared.json'
    require(stat.S_ISREG(receipt.lstat().st_mode) and receipt.stat().st_size < 65536, 'invalid-receipt')
    prepared = json.loads(receipt.read_bytes())
    db = prepared['database']
    backup = Path(prepared['backup'])
    require(prepared['status'] == 'prepared' and prepared['work'] == str(work) and IDENT.fullmatch(db)
            and prepared['mode'] in MODES and backup.parent == BACKUPS and backup.name.startswith('store-'),
            'invalid-binding')
    private(backup)
    require(manifest(backup / 'beads') == prepared['sha256'], 'backup-drift')
    export = work / 'baseline.sql'
    require(stat.S_ISREG(export.lstat().st_mode) and digest(export) == prepared['exportSha256'], 'export-drift')
    copy = work / 'pre-copy' / db
    canonical(copy / '.dolt/noms')
    require(not (copy / '.dolt/sql-server.info').exists(), 'unexpected-server')
    before = snapshot(reader(copy, db, work), db)
    checksum = hashlib.sha256(json.dumps([prepared, before], sort_keys=True).encode()).hexdigest()
    summary = ('head', 'branch', 'schema', 'ledgers', 'history', 'counts', 'issueStatuses')
    result = {k: before[k] for k in summary}
    result.update(status='baseline', baseline=checksum, root=prepared['root'])
    if live:
        require(checksum == expected and prepared['root'] == str(live), 'stale-or-wrong-baseline')
        require(not live.is_relative_to(BACKUPS) and not live.is_relative_to(WORK), 'not-live')
        mode = prepared['mode']
        binding = inventory(live, running=mode == 'server')
        require(all(prepared[k] == v for k, v in binding.items()), 'live-binding-changed')
        data = live / '.beads' / MODES[mode]
        directory = data if mode == 'server' else data / db
        after = snapshot(reader(directory, db, work), db, before, target, marker)
        result['after'] = {k: after[k] for k in (*summary, 'newTables', 'newColumns', 'changedMarkers')}
        result.update(comparison(before, after))
        result['status'] = 'mismatch' if result['changedTables'] else 'match'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('work', type=Path)
    parser.add_argument('--live', type=Path)
    parser.add_argument('--baseline')
    parser.add_argument('--target-schema', type=int)
    parser.add_argument('--bd-version')
    args = parser.parse_args()
    try:
        require((args.live and args.baseline and args.target_schema) or
                not any((args.live, args.baseline, args.target_schema is not None, args.bd_version)),
                'incomplete-comparison-options')
        result = audit(args.work, args.live, args.baseline, args.target_schema, args.bd_version)
    except (Blocked, *ERRORS) as exc:
        result = {'status':'blocked', 'reason': str(exc) if isinstance(exc, Blocked) else type(exc).__name__}
    print(json.dumps({'schemaVersion': 'beads-compare/v1', **result}))
    return int(result['status'] not in ('baseline', 'match'))


if __name__ == '__main__':
    raise SystemExit(main())
