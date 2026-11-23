#!/usr/bin/env bash
set -euo pipefail

TEST_DIR=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
SCRIPT="$TEST_DIR/../scripts/multirepo.sh"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

fail() {
  printf 'FAIL: %s\n' "$*" >&2
  [[ ! -f "$TMP/output" ]] || cat "$TMP/output" >&2
  exit 1
}

new_repo() {
  git init -q -b main "$1"
  git -C "$1" -c user.name=t -c user.email=t@example.com -c commit.gpgsign=false commit -q --allow-empty -m init
}

assert_section() {
  local section=$1 expected=$2 actual
  actual=$(awk -v marker="---${section}---" '
    $0 == marker { emit=1; next }
    /^---.*---$/ { emit=0 }
    emit' "$TMP/output")
  [[ "$actual" == "$expected" ]] || fail "expected ${section}:
$expected
got:
$actual"
}

ws="$TMP/workspace"
new_repo "$ws"
new_repo "$TMP/alpha"
new_repo "$TMP/beta"
mkdir -p "$ws/repos"
ln -s ../../alpha "$ws/repos/alpha"
ln -s ../../beta "$ws/repos/beta"
cat >"$ws/workspace.json" <<'JSON'
{"version": 1, "name": "workspace",
 "repositories": [
   {"name": "alpha", "path": "repos/alpha", "role": "primary"},
   {"name": "beta", "path": "repos/beta", "role": "service"},
   {"name": "gone", "path": "repos/gone", "role": "service"}
 ],
 "infrastructure": []}
JSON

(cd "$ws" && "$SCRIPT" --members-only) >"$TMP/output"
assert_section MARKER workspace
assert_section ROOT "$(readlink -f "$ws")"
assert_section REPOS ".
repos/alpha
repos/beta"
assert_section DIAGNOSTICS "Unavailable configured workspace member: repos/gone"

(cd "$ws" && "$SCRIPT") >"$TMP/output"
assert_section REPOS "workspace|main|-|-|no|0|2
repos/alpha|main|-|-|no|0|0
repos/beta|main|-|-|no|0|0"

# A member repo is a sibling of the workspace, not a descendant.
(cd "$TMP/alpha" && "$SCRIPT" --members-only) >"$TMP/output"
assert_section MARKER workspace
assert_section ROOT "$(readlink -f "$ws")"

# A sibling workspace that does not list the repo is not adopted.
new_repo "$TMP/stray"
(cd "$TMP/stray" && "$SCRIPT" --members-only) >"$TMP/output"
assert_section MARKER none

# An unrelated workspace.json (wrong shape) is not a multi-repo workspace.
other="$TMP/other"
new_repo "$other"
printf '{"version": 2, "projects": {}}\n' >"$other/workspace.json"
(cd "$other" && "$SCRIPT" --members-only) >"$TMP/output"
assert_section MARKER none

echo "multirepo tests passed"
