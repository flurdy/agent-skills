#!/usr/bin/env bash
# List all open PRs by the current user across every GitHub host/org in scope.
# Target resolution: see resolve-org.sh. One JSON object per line:
# {host, number, title, owner, repo}
#
# Two sources per target, run concurrently and unioned:
#   1. `gh search prs` org-wide — catches repos outside the workspace, but reads the
#      search index, which can lag a freshly opened PR by several minutes.
#   2. `gh pr list --repo` for the cwd repo and every workspace member in a target org —
#      authoritative, so a PR opened seconds ago still shows up.
set -euo pipefail

# shellcheck source=resolve-org.sh
source "$(dirname "${BASH_SOURCE[0]}")/resolve-org.sh"
TARGETS="$(resolve_targets "${1:-}")"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

sources=0
while IFS=$'\t' read -r host org; do
  sources=$((sources + 1))
  { GH_HOST="$host" gh search prs --author @me --state open --owner "$org" --limit 50 \
      --json repository,number,title \
    | jq -c --arg host "$host" --arg owner "$org" \
      '.[] | {host: $host, number, title, owner: $owner, repo: .repository.name}' \
    >"$TMP/search.$sources"; } 2>"$TMP/search.$sources.err" \
    || echo "search $host/$org" >>"$TMP/failed" &
done <<<"$TARGETS"

while IFS=$'\t' read -r host repo; do
  [ -n "$repo" ] || continue
  grep -qxF "$host"$'\t'"${repo%%/*}" <<<"$TARGETS" || continue
  sources=$((sources + 1))
  { gh pr list --repo "$host/$repo" --author @me --state open --limit 50 \
      --json number,title \
    | jq -c --arg host "$host" --arg owner "${repo%%/*}" --arg repo "${repo#*/}" \
      '.[] | {host: $host, number, title, owner: $owner, repo: $repo}' \
    >"$TMP/direct.$sources"; } 2>"$TMP/direct.$sources.err" \
    || echo "$host/$repo" >>"$TMP/failed" &
done < <(local_repos)
wait

if [ -s "$TMP/failed" ]; then
  while IFS= read -r src; do
    echo "$(basename "$0"): source failed: $src" >&2
  done <"$TMP/failed"
  [ "$(wc -l <"$TMP/failed")" -lt "$sources" ] || exit 1
fi

cat "$TMP"/search.* "$TMP"/direct.* 2>/dev/null | jq -c -s 'unique_by([.host, .owner, .repo, .number]) | .[]'
