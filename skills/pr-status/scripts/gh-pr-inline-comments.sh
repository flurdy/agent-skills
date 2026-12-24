#!/usr/bin/env bash
# Usage: gh-pr-inline-comments.sh [--host <host>] <owner> <repo> <number>
# --host targets that GitHub host; without it gh uses its default host.
HOST_ARGS=()
if [[ ${1:-} == --host ]]; then
    HOST_ARGS=(--hostname "${2:?--host needs a value}")
    shift 2
fi

gh api "${HOST_ARGS[@]}" "repos/$1/$2/pulls/$3/comments" \
  --jq '.[] | {id, path, line, body, user: .user.login, in_reply_to_id, created_at}'
