#!/usr/bin/env bash
# List recently closed/merged PRs by the current user across every GitHub host/org in
# scope. Target resolution: see resolve-org.sh. One JSON object per line:
# {host, number, title, owner, repo, closedAt, merged}
# Usage: gh-pr-list-closed.sh [org] [days]
set -euo pipefail

# shellcheck source=resolve-org.sh
source "$(dirname "${BASH_SOURCE[0]}")/resolve-org.sh"
TARGETS="$(resolve_targets "${1:-}")"

if [ -n "${2:-}" ]; then
  DAYS="$2"
else
  # Weekday-aware default: keep the window tight, but extend across the
  # weekend on Mon/Tue so Friday's closed PRs are still visible.
  case "$(date +%u)" in
    1) DAYS=3 ;;  # Mon → covers Fri+weekend
    2) DAYS=4 ;;  # Tue → covers Fri+weekend+Mon
    *) DAYS=3 ;;
  esac
fi
SINCE=$(date -u -d "${DAYS} days ago" +%Y-%m-%d 2>/dev/null || date -u -v-"${DAYS}"d +%Y-%m-%d)

while IFS=$'\t' read -r HOST ORG; do
  SEARCH=$(GH_HOST="$HOST" gh search prs --author @me --state closed --owner "$ORG" --limit 30 \
    --json repository,number,title,closedAt \
    | jq -c --arg since "$SINCE" '[.[] | select(.closedAt >= $since)]')
  [ "$SEARCH" = "[]" ] && continue

  # Check merged status per PR
  jq -r '.[] | "\(.repository.name)\t\(.number)"' <<<"$SEARCH" | sort -t$'\t' -k1,1 | \
  while IFS=$'\t' read -r REPO PR_NUM; do
    MERGED=$(gh api --hostname "$HOST" "repos/$ORG/$REPO/pulls/$PR_NUM" --jq '.merged' 2>/dev/null || echo "false")
    jq -c --arg num "$PR_NUM" --arg merged "$MERGED" --arg org "$ORG" --arg host "$HOST" \
      '.[] | select(.number == ($num | tonumber)) | {host: $host, number, title, owner: $org, repo: .repository.name, closedAt: .closedAt, merged: ($merged == "true")}' \
      <<<"$SEARCH"
  done
done <<<"$TARGETS"
