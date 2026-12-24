#!/usr/bin/env bash
# Usage: gh-pr-conversation-comment.sh [--host <host>] <owner> <repo> <number> <body>
# --host targets that GitHub host; without it gh uses its default host.
set -euo pipefail

HOST_ARGS=()
if [[ ${1:-} == --host ]]; then
    HOST_ARGS=(--hostname "${2:?--host needs a value}")
    shift 2
fi

if [[ $# -ne 4 ]]; then
    printf 'Usage: %s [--host <host>] <owner> <repo> <number> <body>\n' "${0##*/}" >&2
    exit 2
fi

gh api "${HOST_ARGS[@]}" "repos/$1/$2/issues/$3/comments" -f body="$4"
