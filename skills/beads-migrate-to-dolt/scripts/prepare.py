"""File-only preview or attended backup/export of explicitly selected offline Beads stores."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile

STATE = Path.home() / '.local/state'
BACKUPS = STATE / 'beads-migration-backups'
WORK = STATE / 'beads-migration-work'
MODES = {'embedded': 'embeddeddolt', 'server': 'dolt'}
IDENT = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_-]*')
ERRORS = (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, RuntimeError)


class Blocked(Exception):
    """Only fixed, redaction-safe diagnostics reach the report."""


def require(condition, code):
    if not condition:
        raise Blocked(code)


def canonical(path):
    require(path.is_absolute() and path.resolve(strict=True) == path and path.is_dir(),
            'expected-canonical-directory')


def private(path):
    canonical(path)
    info = path.stat()
    require(info.st_uid == os.getuid() and not info.st_mode & 0o077, 'unsafe-permissions')


def destination(path):
    canonical(path.parent)
    if os.path.lexists(path):
        private(path)
    for parent in (path, *path.parents):
        require(parent.name not in ('.git', '.beads', '.dolt') and
                not any(os.path.lexists(parent / key) for key in ('.git', '.dolt/noms', '.dolt/repo_state.json')),
                'unsafe-destination')


def inventory(root, *, running=False):
    """Reject unhandled topology rather than trusting a partial YAML interpretation."""
    canonical(root)
    require(not any(os.environ.get(k) for k in (
        'BEADS_DIR', 'BEADS_DB', 'BEADS_DOLT_DIR', 'BEADS_DOLT_SERVER_HOST',
        'BEADS_DOLT_SERVER_PORT', 'BEADS_DOLT_SHARED_SERVER', 'BEADS_DOLT_PORT',
        'BEADS_DOLT_DATA_DIR', 'GIT_DIR', 'GIT_COMMON_DIR', 'GIT_WORK_TREE')), 'storage-override')
    git = root / '.git'
    canonical(git)
    require(not any(os.path.lexists(git / name) for name in ('commondir', 'worktrees', 'beads-worktrees',
                                                              'refs/heads/beads-sync', 'refs/remotes/origin/beads-sync')),
            'review-worktrees')
    packed = git / 'packed-refs'
    if os.path.lexists(packed):
        require(stat.S_ISREG(packed.lstat().st_mode), 'review-worktrees')
        with packed.open('rb') as refs:
            require(not any(line.rstrip().endswith(b'/beads-sync') for line in refs), 'review-worktrees')
    src = root / '.beads'
    canonical(src)
    require(not any(os.path.lexists(src / key) for key in (
        'redirect', 'config.local.yaml', 'beads.db', 'beads.db-wal', 'beads.db-shm', '.env')),
        'review-storage-layout')
    for file in (src / 'config.yaml', src / 'metadata.json'):
        require(stat.S_ISREG(file.lstat().st_mode) and file.stat().st_size <= 1048576,
                'invalid-store-config')
    meta = json.loads((src / 'metadata.json').read_bytes())
    require(isinstance(meta, dict) and
            set(meta) <= {'backend', 'database', 'dolt_database', 'dolt_mode', 'project_id'} and
            meta.get('backend') == 'dolt' and meta.get('database') == 'dolt', 'review-metadata')
    mode, db = meta['dolt_mode'], meta['dolt_database']
    require(mode in MODES and isinstance(db, str) and IDENT.fullmatch(db), 'invalid-database')
    section = ''
    for line in (src / 'config.yaml').read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        match = re.fullmatch(r'( *)([a-z.-]+): *(.*)', line)
        require(match, 'review-yaml')
        indent, key, value = match.groups()
        if not indent:
            section = key if key in ('sync', 'backup') and not value else ''
            if section:
                continue
        key = f'{section}.{key}' if indent else key
        require(key in ('issue-prefix', 'sync.remote', 'sync.branch', 'backup.enabled', 'no-push')
                and value and value[0] not in '{[&*!|>', 'review-config-or-legacy-sources')
    engine = src / MODES[mode]
    canonical(engine)
    require(not any(os.path.lexists(src / directory) for directory in MODES.values()
                    if directory != engine.name), 'mixed-engines')
    require({p.name for p in engine.iterdir() if p.is_dir()} <= {db, '.dolt', '.doltcfg'},
            'multiple-databases')
    data = engine / db
    canonical(data)
    canonical(data / '.dolt')
    canonical(data / '.dolt/noms')
    manifest = data / '.dolt/noms/manifest'
    require(stat.S_ISREG(manifest.lstat().st_mode) and manifest.stat().st_size > 0,
            'incomplete-database')
    info = engine / '.dolt/sql-server.info'
    require(not os.path.lexists(data / '.dolt/sql-server.info'), 'review-server-binding')
    if running:
        canonical(engine / '.dolt')
        require(mode == 'server' and info.is_file() and not info.is_symlink(), 'server-not-running')
    else:
        require(not os.path.lexists(info), 'review-server-binding')
    return {'root': str(root), 'mode': mode, 'database': db}


def digest(path):
    with path.open('rb') as stream:
        result = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def manifest(root):
    result = hashlib.sha256()

    def visit(path):
        info = path.lstat()
        directory = stat.S_ISDIR(info.st_mode)
        require(directory or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1), 'unsupported-file')
        entry = [str(path.relative_to(root)), info.st_mode, info.st_uid, info.st_gid,
                 None if directory else digest(path)]
        result.update(json.dumps(entry).encode() + b'\n')
        if directory:
            for child in sorted(path.iterdir()):
                visit(child)

    visit(root)
    return result.hexdigest()


def idle(src):
    # +D includes unopened paths (-Q). Require a positive control, not merely empty output.
    with (src / 'metadata.json').open('rb'):
        probe = subprocess.run(['lsof', '-nP', '-w', '-Q', '-F', 'p', '+D', str(src)], timeout=45,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    require(probe.returncode == 0 and not probe.stderr and
            probe.stdout.splitlines() == [f'p{os.getpid()}'.encode()], 'busy-or-unverified')


def dolt_env(work):
    # Do not inherit provider credentials, CLI profiles or a default SQL host.
    return {'PATH': os.environ['PATH'], 'HOME': str(work), 'DOLT_DISABLE_METRICS': '1',
            'GIT_TERMINAL_PROMPT': '0'}


def prepare(item):
    root = Path(item['root'])
    src = root / '.beads'
    db = item['database']
    idle(src)
    before = manifest(src)
    require(inventory(root) == item, 'changed-layout')
    backup = Path(tempfile.mkdtemp(prefix='store-', dir=BACKUPS))
    item['backup'] = str(backup)
    saved = backup / 'beads'
    shutil.copytree(src, saved, symlinks=True)
    require(manifest(saved) == before == manifest(src), 'backup-mismatch')
    (backup / 'source.sha256').write_text(before + '\n', encoding='ascii')
    work = Path(tempfile.mkdtemp(prefix='store-', dir=WORK))
    item['work'] = str(work)
    data = saved / MODES[item['mode']] / db
    copy = work / 'pre-copy' / db
    shutil.copytree(data, copy, symlinks=True)
    require(manifest(copy) == manifest(data), 'working-copy-mismatch')
    idle(src)
    # Run inside the detached database, never via --data-dir or against the backup.
    dump = copy / 'baseline.sql'
    require(not os.path.lexists(dump), 'export-collision')
    subprocess.run(['dolt', 'dump', '-fn', dump.name], cwd=copy, stdin=subprocess.DEVNULL,
                   env=dolt_env(work),
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=300)
    require(stat.S_ISREG(dump.lstat().st_mode) and dump.stat().st_size > 0, 'invalid-export')
    export = work / dump.name
    dump.rename(export)
    idle(src)
    require(manifest(src) == before == manifest(saved), 'snapshot-drift')
    item.update(sha256=before, exportSha256=digest(export))
    with (work / 'prepared.json').open('x', encoding='utf-8') as handle:
        json.dump({**item, 'status': 'prepared'}, handle)
    item['status'] = 'prepared'


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('roots', nargs='+', type=Path)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--writers-paused', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    items = []
    report = {'schema': 'beads-prepare/v1', 'stores': items,
              'writes': [str(BACKUPS), str(WORK)]}
    try:
        require(not args.apply or args.writers_paused, 'writers-not-paused')
        require(len(args.roots) == len(set(args.roots)), 'duplicate-root')
        require(len(args.roots) <= 16, 'batch-too-large')
        for path in (BACKUPS, WORK):
            destination(path)
        plans = []
        seen = [BACKUPS, WORK]
        for root in args.roots:
            require(not any(root.is_relative_to(path) or path.is_relative_to(root) for path in seen),
                    'overlapping-roots')
            plans.append(inventory(root))
            seen.append(root)
        if args.apply:
            for path in (BACKUPS, WORK):
                path.mkdir(mode=0o700, exist_ok=True)
                private(path)
            for plan in plans:
                items.append(plan)
                prepare(plan)
        else:
            items.extend(plans)
        report['status'] = 'prepared' if args.apply else 'preview'
    except (Blocked, *ERRORS) as exc:
        for item in items:
            item.setdefault('status', 'incomplete')
        report.update(status='blocked', reason=str(exc) if isinstance(exc, Blocked) else type(exc).__name__)
    print(json.dumps(report))
    return int(report['status'] == 'blocked')


if __name__ == '__main__':
    raise SystemExit(main())
