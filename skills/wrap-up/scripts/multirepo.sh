#!/usr/bin/env bash
# Multi-repo working-copy roll-up for /wrap-up §3b.
#
# The default hygiene probe (landscape/working-copy.sh) only inspects the cwd repo.
# In a multi-repo workspace (mgit services, a workspace.json manifest, or git submodules)
# that silently misses
# unpushed/uncommitted state in sibling repos. This walks every member repo and emits
# its branch / ahead / behind / dirty counts so the wrap-up can roll them up.
#
# Workspace-root detection (first match wins):
#   - $MGIT_ROOT, when it points at a directory holding .mgit.conf
#   - nearest ancestor holding .mgit.conf  -> mgit workspace (parse `services=a,b,c`)
#   - nearest git root holding a version-1 workspace.json -> workspace (repositories[].path)
#   - nearest ancestor holding .gitmodules -> git submodules
#   - nearest ancestor with a *child* directory whose .mgit.conf or workspace.json
#     lists this repo
#   - otherwise                            -> single repo (marker=none, nothing to roll up)
#
# The child-directory step exists because a member repo is usually not inside the
# workspace: mgit and workspace.json link siblings in via repos/<name> symlinks, so the
# config sits at
# ~/w/workspace/.mgit.conf while the repo lives at ~/w/<name>. It is a sibling, never
# an ancestor, so an ancestor-only walk reports marker=none from every member repo.
# Candidates are accepted only when a listed member actually resolves to this repo — one
# parent can hold several unrelated workspaces, and proximity alone would mis-assign.
#
# Output (delimited; parse, don't eyeball):
#   ---MARKER---  mgit | workspace | submodules | none
#   ---ROOT---    <absolute repo root>
#   ---REPOS---
#   <name>|<branch>|<ahead>|<behind>|<upstream>|<modified>|<untracked>
#   ... (one line per member repo, including the root repo itself as ".")
#
# ahead/behind are "-" when there is no upstream. upstream is yes|no.
#
# --members-only skips the per-repo git status sweep and emits MARKER, ROOT, bare
# member paths under ---REPOS---, and unavailable configured paths under
# ---DIAGNOSTICS---. Callers that only need the workspace shape (who are the members?)
# pay one root-walk instead of a `git status` per member, which on a large monorepo
# member is the whole cost of the call.
set -u

MEMBERS_ONLY=0
[ "${1:-}" = "--members-only" ] && MEMBERS_ONLY=1

mgit_services() {   # $1 = dir holding .mgit.conf; prints one service path per line
  sed -n 's/^services=//p' "$1/.mgit.conf" | head -1 | tr ',' '\n' | tr -d '[:blank:]'
}

# $1 = dir holding workspace.json; prints one repositories[].path per line. Fails unless
# the manifest is version 1 with a repositories list, so unrelated workspace.json files
# (Nx, editors) are never mistaken for a multi-repo workspace.
workspace_paths() {
  python3 -I - "$1/workspace.json" 2>/dev/null <<'PY'
import json
import sys

try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        manifest = json.load(handle)
except (OSError, ValueError):
    sys.exit(1)
if not isinstance(manifest, dict) or manifest.get("version") != 1:
    sys.exit(1)
repositories = manifest.get("repositories")
if not isinstance(repositories, list):
    sys.exit(1)
for entry in repositories:
    path = entry.get("path") if isinstance(entry, dict) else None
    if isinstance(path, str) and path.strip() and "\n" not in path:
        print(path.strip())
PY
}

members_of() {   # $1 = marker, $2 = workspace dir; prints member paths
  case "$1" in
    mgit)      mgit_services "$2" ;;
    workspace) workspace_paths "$2" ;;
  esac
}

claims_repo() {   # $1 = marker, $2 = candidate workspace dir, $3 = resolved repo root
  local s
  [ -n "$3" ] || return 1
  while IFS= read -r s; do
    [ -n "$s" ] || continue
    [ "$(readlink -f "$2/$s" 2>/dev/null)" = "$3" ] && return 0
  done < <(members_of "$1" "$2")
  return 1
}

self="$(git rev-parse --show-toplevel 2>/dev/null || true)"
[ -n "$self" ] && self="$(readlink -f "$self")"

root=""
marker="none"
if [ -n "${MGIT_ROOT:-}" ] && [ -f "${MGIT_ROOT}/.mgit.conf" ]; then
  root="$(readlink -f "$MGIT_ROOT")"
  marker="mgit"
else
  d="$(readlink -f "${PWD}")"
  while : ; do
    if [ -f "$d/.mgit.conf" ]; then
      root="$d"; marker="mgit"; break
    fi
    if [ -f "$d/workspace.json" ] && [ -e "$d/.git" ] && workspace_paths "$d" >/dev/null; then
      root="$d"; marker="workspace"; break
    fi
    if [ -f "$d/.gitmodules" ] && [ -e "$d/.git" ]; then
      root="$d"; marker="submodules"; break
    fi
    for conf in "$d"/*/.mgit.conf "$d"/*/workspace.json; do
      [ -f "$conf" ] || continue
      ws="$(dirname "$conf")"
      kind="mgit"; [ "${conf##*/}" = "workspace.json" ] && kind="workspace"
      if claims_repo "$kind" "$ws" "$self"; then
        root="$ws"; marker="$kind"; break 2
      fi
    done
    [ "$d" = "/" ] && break
    d="$(dirname "$d")"
  done
fi

[ -z "$root" ] && root="$self"
if [ -z "$root" ]; then
  echo "---MARKER---"; echo "none"
  echo "---ROOT---"
  echo "---REPOS---"
  exit 0
fi

members=()   # relative paths from root; "." is the root repo itself
if [ "$marker" = "mgit" ] || [ "$marker" = "workspace" ]; then
  members+=(".")
  while IFS= read -r s; do
    [ -n "$s" ] && members+=("$s")
  done < <(members_of "$marker" "$root")
elif [ "$marker" = "submodules" ]; then
  members+=(".")
  while IFS= read -r p; do
    [ -n "$p" ] && members+=("$p")
  done < <(git -C "$root" config --file .gitmodules --get-regexp '\.path$' 2>/dev/null | awk '{print $2}')
fi

echo "---MARKER---"; echo "$marker"
echo "---ROOT---"; echo "$root"
echo "---REPOS---"
[ "$marker" = "none" ] && exit 0

if [ "$MEMBERS_ONLY" -eq 1 ]; then
  unavailable=()
  for m in "${members[@]}"; do
    if git -C "$root/$m" rev-parse --git-dir >/dev/null 2>&1; then
      echo "$m"
    else
      unavailable+=("$m")
    fi
  done
  echo "---DIAGNOSTICS---"
  for m in "${unavailable[@]}"; do
    echo "Unavailable configured workspace member: $m"
  done
  exit 0
fi

for m in "${members[@]}"; do
  dir="$root/$m"
  git -C "$dir" rev-parse --git-dir >/dev/null 2>&1 || continue
  name="$m"; [ "$m" = "." ] && name="$(basename "$root")"
  branch="$(git -C "$dir" rev-parse --abbrev-ref HEAD 2>/dev/null)"
  if git -C "$dir" rev-parse --abbrev-ref '@{u}' >/dev/null 2>&1; then
    upstream="yes"
    ahead="$(git -C "$dir" rev-list --count '@{u}..HEAD' 2>/dev/null || echo 0)"
    behind="$(git -C "$dir" rev-list --count 'HEAD..@{u}' 2>/dev/null || echo 0)"
  else
    upstream="no"; ahead="-"; behind="-"
  fi
  modified="$(git -C "$dir" status --porcelain 2>/dev/null | grep -cv '^??')"
  untracked="$(git -C "$dir" status --porcelain 2>/dev/null | grep -c '^??')"
  echo "${name}|${branch}|${ahead}|${behind}|${upstream}|${modified}|${untracked}"
done
