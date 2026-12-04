#!/usr/bin/env bash
set -euo pipefail

TEST_DIR=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
SKILL="$TEST_DIR/../SKILL.md"
CATALOG="$TEST_DIR/../../README.md"
NAMING="$TEST_DIR/../../name-session/SKILL.md"

fail() {
  printf 'FAIL: %s\n' "$*" >&2
  exit 1
}

assert_contains() {
  local file=$1
  local text=$2
  grep -Fq -- "$text" "$file" || fail "expected '$text' in $file"
}

assert_not_contains() {
  local file=$1
  local text=$2
  if grep -Fq -- "$text" "$file"; then
    fail "did not expect '$text' in $file"
  fi
}

[[ -f "$SKILL" ]] || fail "missing wrap-up skill"

assert_contains "$SKILL" 'Follow `/name-session`'"'"'s client-selection convention.'
assert_contains "$NAMING" 'Harness selection comes from the current tool surface.'
assert_contains "$NAMING" 'Never use the shell, PATH, filesystem, process list, or installed binaries to detect another client.'
assert_contains "$NAMING" 'Treat the client as unknown when that surface does not conclusively identify Pi or Claude Code.'
assert_contains "$SKILL" 'Pi: `/name {slug}`; Claude Code: `/rename {slug}`.'
assert_contains "$SKILL" '⚠️ Uncommitted work — the resume block does not preserve file diffs. Review in a separate preservation task before removing this checkout.'
assert_contains "$SKILL" '⚠️ {N} unpushed commit(s) remain local. A handoff does not publish them or authorize a push.'
footer=$(sed -n '/^### 6\. Footer$/,/^## Failure modes$/p' "$SKILL")
for line in '````markdown' '- Pi: `/quit`' '- Claude Code: `/exit`' \
  'To resume later, paste the block above.' 'cat -- {quoted-path}' \
  '**Next:** Session closure is manual.'; do
  [[ $(grep -Fxc -- "$line" <<< "$footer") == 1 ]] || fail "expected one footer line: $line"
done
assert_contains "$SKILL" "Keep only the detected client's exit row; if the client is unknown, keep both labeled rows."
assert_contains "$SKILL" 'only when §5 verified a save in this run.'
assert_contains "$SKILL" 'exact returned `path` as a shell-quoted argument. Otherwise omit both'
assert_contains "$SKILL" 'Never imply automatic closure or resumption.'
assert_not_contains "$SKILL" '**Next:** run'
assert_not_contains "$SKILL" '**Next:** close this session manually — Pi:'
assert_not_contains "$SKILL" 'Run before `/exit`.'
assert_not_contains "$SKILL" 'Before running `/exit`'
assert_contains "$CATALOG" '| wrap-up |'
assert_contains "$SKILL" 'Bash(~/.agents/skills/artifact-hygiene/scripts/artifact_hygiene.py:*)'
assert_contains "$SKILL" 'Bash(~/.agents/skills/wrap-up/scripts/save-handoff.py:*)'
assert_contains "$SKILL" 'save_handoff'
assert_contains "$SKILL" 'Do not fall back to Bash, native file tools, a different directory, or `/grant-file` in Pi.'
assert_contains "$SKILL" '#### Other clients: use the helper under their own permission policy'
assert_not_contains "$SKILL" 'Write'
assert_not_contains "$SKILL" 'handoff-path.sh'
assert_contains "$SKILL" '### 3d. 🔐 Artifact hygiene'
assert_contains "$SKILL" 'artifact-hygiene/scripts/artifact_hygiene.py --pretty'
assert_contains "$SKILL" '../artifact-hygiene/SKILL.md#report'
assert_contains "$SKILL" 'coverage before findings'
assert_contains "$SKILL" 'partial is never clean'
assert_contains "$SKILL" 'Exit `0` alone is not clearance'
assert_contains "$SKILL" 'Never recover raw evidence'
assert_contains "$SKILL" 'Remediation is a separate explicitly approved task'
assert_contains "$SKILL" '**Working-copy risks:**'
assert_contains "$SKILL" 'Artifact hygiene ({audited-cwd}): {status}/{verdict}'
assert_contains "$SKILL" 'Audit failure never blocks saving the handoff'
assert_contains "$SKILL" 'Other repositories in §3b remain unaudited'
assert_contains "$SKILL" 'wrap-up-save/v1'
assert_contains "$SKILL" 'that same Pi tool invocation succeeds (or the other-client helper exits `0`)'
assert_contains "$SKILL" '"status": "saved"'
assert_contains "$SKILL" 'the exact expected absolute `path`'
assert_contains "$SKILL" 'mode: "new"'
assert_contains "$SKILL" '64-character lowercase hexadecimal `sha256`'
assert_contains "$SKILL" 'positive integer `bytes` count'
assert_contains "$SKILL" 'a fresh native TUI confirmation bound to the existing and replacement hashes'
assert_contains "$SKILL" '--overwrite-sha256'
assert_contains "$SKILL" 'mode: "overwrite"'
assert_contains "$SKILL" 'Never print `Saved to`'
assert_contains "$SKILL" 're-render the complete resume block'
assert_contains "$SKILL" 'the retired `~/.claude/handoffs/` exists (`legacy-storage-present`)'
assert_contains "$SKILL" '`backupPath` identifies the retained recovery copy: show that path and stop'
assert_contains "$SKILL" '[`/handoffs-tidy`](../handoffs-tidy/SKILL.md) for a separate'
assert_contains "$SKILL" 'Do not invoke it, inspect archive candidates, or touch the archive here.'

printf 'wrap-up client command contract tests passed\n'
