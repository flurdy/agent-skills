#!/usr/bin/env bash
# Usage: gh-pr-reply-comment.sh [--host <host>] <owner> <repo> <number> <comment_id> <body>
# --host targets that GitHub host; without it gh uses its default host.
set -euo pipefail

HOST_ARGS=()
if [[ ${1:-} == --host ]]; then
    HOST_ARGS=(--hostname "${2:?--host needs a value}")
    shift 2
fi

if [[ $# -ne 5 ]]; then
    printf 'Usage: %s [--host <host>] <owner> <repo> <number> <comment_id> <body>\n' "${0##*/}" >&2
    exit 2
fi

gh api "${HOST_ARGS[@]}" "repos/$1/$2/pulls/$3/comments/$4/replies" -f body="$5"
