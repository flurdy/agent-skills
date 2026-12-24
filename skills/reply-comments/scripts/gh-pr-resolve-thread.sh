#!/usr/bin/env bash
# Usage: gh-pr-resolve-thread.sh [--host <host>] <thread_id>
# --host targets that GitHub host; without it gh uses its default host.
set -euo pipefail

HOST_ARGS=()
if [[ ${1:-} == --host ]]; then
    HOST_ARGS=(--hostname "${2:?--host needs a value}")
    shift 2
fi

if [[ $# -ne 1 ]]; then
    printf 'Usage: %s [--host <host>] <thread_id>\n' "${0##*/}" >&2
    exit 2
fi

gh api "${HOST_ARGS[@]}" graphql \
  -f query='mutation($threadId:ID!){
    resolveReviewThread(input:{threadId:$threadId}){ thread{ isResolved } }
  }' \
  -f threadId="$1"
