---
name: beads-check-dolt-migration
description: "Detect whether a beads repository needs classic-to-Dolt migration or an in-place Dolt schema upgrade."
allowed-tools: "Read,Grep,Glob,Bash(bd --version),Bash(bd --help),Bash(bd migrate --help),Bash(git worktree list:*),Bash(~/.agents/skills/next/scripts/next-select stores:*)"
model-tier: economy
model: haiku
effort: high
version: "1.3.0"
author: "flurdy"
---

# Beads Migration and Schema Check

Read-only detection of whether a repository needs classic-to-Dolt migration, a Dolt schema upgrade, or no action. Reports the current state without changing files, databases, remotes, or Git state.

## When to Use

- Before running `/beads-migrate-to-dolt`
- After upgrading `bd`, especially across a minor or major version
- When `bd` reports pending schema migrations or a remote migration gate
- When `bd` commands fail and the storage format or schema may be stale
- When onboarding to a repo with beads

## Before upgrading bd

Schema upgrades are one-way and remote-backed stores have one migrator. Before installing a newer bd
on any machine, every clone of each remote-backed store should pull, commit and push with its
**current** bd, so all clones share one head. A clone that diverges first must be reconciled at the
old schema before anyone migrates. Recommend this ordering when a bd upgrade is planned; this check
never runs those remote actions itself.

## Instructions

### 1. Check for Beads Installation

Read repository rules and [Beads](../beads/SKILL.md). At a workspace root use
`~/.agents/skills/next/scripts/next-select stores` for **file-only** discovery. Do not run
issue resolution or list commands to locate an old store. Bind `ROOT` to one canonical absolute
repository with its own physical `.beads`. Account for the Git common directory, linked worktrees,
workspace ownership and redirects before reporting absence. For ambiguous ownership stop as unknown.
If no installation exists, report "No beads installation found" and stop.

### 2. Detect Storage Format

On-disk inspection is authoritative:

```bash
# Classic format indicators
test -f .beads/beads.db && echo "FOUND: SQLite database"
test -f .beads/issues.jsonl && echo "FOUND: JSONL issues file"

# Dolt format indicators
test -d .beads/dolt && echo "FOUND: server-mode Dolt directory"
test -d .beads/embeddeddolt && echo "FOUND: embedded-Dolt directory"
```

`issues.jsonl` is not proof of classic storage: modern bd can export JSONL for interchange while Dolt remains authoritative.

### 3. Check Configuration, Remotes, and Worktrees

**Safety gate before store-opening probes:** bd may auto-migrate on store open. On an old,
unknown or potentially pending schema, stop at file-only evidence unless the installed probe path
is proven nonmutating. Recommend the [migration core's protected-backup path](../beads-migrate-to-dolt/SKILL.md#2-quiesce-and-verify-a-mandatory-backup)
for separate authorization; do not perform its backup or migration from this read-only check.
The bd commands below are conditional on that proof, not permission to open an unprotected store.

For a self-contained Dolt store use the migration skill's [file-only preview](../beads-migrate-to-dolt/scripts/prepare.py)
(Python 3.10+, absolute path; no `bd`, `dolt`, `lsof`, network or writes):

```text
python3 -I -B ~/.agents/skills/beads-migrate-to-dolt/scripts/prepare.py ROOT
```

Use only the default preview in this check. Never invoke its apply mode, the live comparison or a
server lifecycle command. `preview` identifies a candidate layout, **not** schema currency, writer
quiescence or permission to migrate. `blocked` means manual review, not proof of corruption. If a
protected `beads-compare/v1` report is already available, identify its exact scope and freshness;
never open the retained backup to fill gaps. No `run_admin` is needed for file-only discovery.

Inspect only safe fields of metadata/config and the physical database's `.dolt/repo_state.json`;
never dump configs, userinfo or credentials. Use the repository's Git wrapper for worktree listing.
Only with the nonmutation proof above, use the supported `bd -C "$ROOT" --readonly --sandbox`
commands for `dolt status`, `dolt remote list` and `config get no-push`, redacting remote URLs.

Look for:
- `sync.remote` or `sync.branch` in config
- A configured Dolt remote
- Worktrees at `.git/beads-worktrees/` from the classic sync mechanism

### 4. Check bd and Schema Compatibility

```bash
bd --version
# Only when proven nonmutating for this target:
bd -C "$ROOT" --readonly --sandbox migrate --inspect --json
```

Keep the exit status and sanitized diagnostics separate from JSON. A server warning can obscure
an actual refusal. `--readonly` alone does not prove that startup or schema changes are impossible.
On bd 1.4.1 ordinary reads can refuse schema skew, while inspection can still return an issue count
and a stale or empty bd version marker. Neither that marker nor the JSON format version proves the
numeric migration ledger. Absence of `remote_migrate_gate` is not evidence of a local-only store.
Do not bypass a gate or use `bd doctor` to infer storage.

### 5. Classify and Report

| State | Indicators | Recommendation |
|-------|------------|----------------|
| **Classic** | `beads.db` exists, no Dolt directory | Full migration needed |
| **JSONL-only** | `issues.jsonl` exists, no SQLite or Dolt directory | Initialize Dolt and import |
| **Dolt, unknown** | File-only evidence, stale version marker or unverified migration ledger | Hand off to the protected check; do not declare current or broken |
| **Dolt, current** | Verified ledger at the expected version with no pending migrations | No migration needed |
| **Dolt, pending (local-only)** | Inspection reports pending migrations and no Dolt remote | Back up, then run the schema-upgrade path |
| **Dolt, pending (remote-backed)** | Confirmed remote with pending migrations or `remote_migrate_gate` | Choose exactly one designated clone; protect peer history and review the supported adoption preview separately |
| **Dolt, pending (diverged from remote)** | Pending migrations and the neither Dolt head is an ancestor of the other (needs a fresh fetch, which this check does not perform; a stale cached ref proves nothing) | Reconcile histories at the old schema first, then migrate; see the migration skill's ancestry step |
| **Partial/broken Dolt** | Confirmed incomplete or inconsistent physical storage, not just a read refusal | Stop for recovery; never rebuild automatically |
| **No beads** | No `.beads/` directory | Run `bd init` only if the repo should use beads |

Include in the report:
- Current storage format and mode
- bd CLI version
- Current and target schema versions, when available
- Issue count, when readable
- Configured Dolt remote or sync branch
- Whether `no-push` is enabled and will require a one-command approved override
- Whether classic worktrees exist
- Any `remote_migrate_gate` and its two choices
- Whether remote ancestry still needs a fresh fetch before migration
- Server-mode stores whose running server predates the installed bd (restart after migration)
- Clear recommendation: migrate classic data, upgrade schema here, adopt another clone, repair, or do nothing

## Remote-Backed Upgrade Safety

When bd 1.1+ reports pending schema migrations on a database with a remote:

- Never set `BD_ALLOW_REMOTE_MIGRATE=1` during this check.
- Ask the operator which single clone is the designated migrator.
- The designated clone backs up, proves remote ancestry, runs the installed consent operation with `BD_ALLOW_REMOTE_MIGRATE=1` (on bd 1.4.x `bd migrate schema`), verifies, then pushes.
- Ask for explicit permission immediately before `bd dolt push`.
- Other clones preserve unpushed issues and history, then follow the migration skill’s verified adoption procedure. An existing store may only validate during bootstrap. Never migrate peers independently.

## Rules

- This skill is strictly read-only. Never modify files, databases, remotes, or Git state.
- Always preserve output from commands that may fail on old formats or a migration gate.
- Prefer on-disk evidence over backend defaults reported by old `bd doctor` versions.
- Never recommend independent schema migration on multiple clones of one Dolt remote.
