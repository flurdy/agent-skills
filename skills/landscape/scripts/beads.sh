#!/usr/bin/env bash
# Emit beads state for the landscape skill.
# Single entry point so the skill never chains `bd` probes + listings inline.
# Collection, store ownership, ranking and source diagnostics all come from
# next-bd's read-only packet; no store is read directly here.
# Sections are delimited by `---<NAME>---` markers for easy parsing.
#
# Exit code is always 0 — beads being absent or unreadable is not an error.
set -uo pipefail

NEXT_BD="$HOME/.agents/skills/next/scripts/next-bd"

status() {
    printf -- '---STATUS---\n%s\n' "$1"
}

unavailable() {
    status UNAVAILABLE
    printf -- '---ERROR---\n%s\n' "$(tr -s '[:space:][:cntrl:]' ' ' <<< "$1" | cut -c1-240)"
    exit 0
}

if ! command -v bd >/dev/null 2>&1; then
    status NO_BD
    exit 0
fi

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || pwd)
if [ ! -d "$REPO_ROOT/.beads" ]; then
    status NO_BEADS_IN_REPO
    exit 0
fi

[ -x "$NEXT_BD" ] || unavailable "next-bd is not installed at ~/.agents/skills/next/scripts/next-bd"

errors=$(mktemp)
trap 'rm -f "$errors"' EXIT
packet=$("$NEXT_BD" --safe-json 2>"$errors") || unavailable "next-bd failed: $(cat "$errors")"

rendered=$(jq -r '
  def clean: tostring | gsub("[\u0000-\u001f\u007f-\u009f]+"; " ");
  def row($workspace):
    (if $workspace then {repository} else {} end) +
    {selector, id, priority, issue_type, labels: (.labels // []), title, parent: (.parent // null)};
  if .version != 1 then error("unsupported next-bd packet version") else . end |
  .workspace as $workspace |
  "---STATUS---", "OK",
  "---WORKSPACE---", $workspace,
  "---UNAVAILABLE---", (.unavailable_stores[] | "\(.repository)|\(.hint // .reason)" | clean),
  "---DIAGNOSTICS---", (.diagnostics[] | clean),
  "---IN-PROGRESS---",
  (.in_progress | sort_by(.priority, .created_at, .repository, .id) | .[] | row($workspace) | tojson),
  "---READY---", (.candidates[] | row($workspace) + {rank} | tojson)
' <<< "$packet" 2>"$errors") || unavailable "unreadable next-bd packet: $(cat "$errors")"

printf '%s\n' "$rendered"
