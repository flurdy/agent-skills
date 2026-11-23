#!/usr/bin/env bash
# Shared GitHub target resolution for the pr-status list scripts. Source it, then call
# `resolve_targets "${1:-}"` for `host<TAB>org` lines and `local_repos` for
# `host<TAB>owner/repo` lines.
#
# Resolution order (first hit wins):
#   1. $PR_STATUS_ORG, then an explicit argument -> that org on the default host
#   2. every distinct host/org among the cwd repo's origin and the workspace members
#   3. nothing -> stderr message, non-zero exit
#
# Step 2 spans hosts: a workspace can mix github.com and GitHub Enterprise members, and
# its root is often deliberately local-only with no remote of its own. Only hosts gh
# already knows count (see github_remote.py); other remotes are skipped.
#
# `local_repos` lets list scripts query member repos directly: `gh search prs` reads
# GitHub's search index, which can lag a freshly opened PR by minutes, whereas
# `gh pr list --repo` is authoritative.

GITHUB_REMOTE="$(dirname "${BASH_SOURCE[0]}")/github_remote.py"

remote_target() {   # $1 = remote URL; prints host<TAB>owner/repo, or fails
  python3 "$GITHUB_REMOTE" --with-host "$1"
}

default_host() {
  python3 "$GITHUB_REMOTE" --default-host
}

workspace_repos() {   # prints host<TAB>owner/repo per member repo with a GitHub origin
  local script root line name url section
  script="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../wrap-up/scripts" 2>/dev/null && pwd)/multirepo.sh"
  [ -x "$script" ] || return 1
  root=""
  section=""
  while IFS= read -r line; do
    case "$line" in
      ---ROOT---)  section="root";  continue ;;
      ---REPOS---) section="repos"; continue ;;
      ---*---)     section="";      continue ;;
    esac
    case "$section" in
      root)  root="$line"; section="" ;;
      repos)
        [ -n "$root" ] || continue
        name="${line%%|*}"
        url="$(git -C "$root/$name" remote get-url origin 2>/dev/null || true)"
        [ -n "$url" ] || continue
        remote_target "$url" || true
        ;;
    esac
  done < <("$script" --members-only)
}

local_repos() {   # cwd origin plus workspace members, host<TAB>owner/repo, unique
  local url
  {
    url="$(git remote get-url origin 2>/dev/null || true)"
    [ -n "$url" ] && remote_target "$url" || true
    workspace_repos 2>/dev/null || true
  } | sort -u
}

resolve_targets() {   # $1 = optional explicit org; prints host<TAB>org
  local org targets
  org="${PR_STATUS_ORG:-${1:-}}"
  if [ -n "$org" ]; then
    printf '%s\t%s\n' "$(default_host)" "$org"; return 0
  fi
  targets="$(local_repos | sed 's#/.*##' | sort -u)"
  if [ -n "$targets" ]; then
    printf '%s\n' "$targets"; return 0
  fi
  echo "$(basename "${0}"): cannot resolve a GitHub org — neither the cwd repo nor any workspace member has an origin on a GitHub host gh knows. Pass the org as an argument or set \$PR_STATUS_ORG." >&2
  return 1
}
