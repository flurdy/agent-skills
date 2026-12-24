#!/usr/bin/env bash
# Usage: gh-pr-review-threads.sh [--host <host>] <owner> <repo> <number>
# Returns thread IDs, resolution status, and first comment databaseId + body
# --host targets that GitHub host; without it gh uses its default host.
HOST_ARGS=()
if [[ ${1:-} == --host ]]; then
    HOST_ARGS=(--hostname "${2:?--host needs a value}")
    shift 2
fi

gh api "${HOST_ARGS[@]}" graphql \
  -f query='query($owner:String!,$repo:String!,$pr:Int!){
    repository(owner:$owner,name:$repo){
      pullRequest(number:$pr){
        reviewThreads(first:100){
          nodes{ id isResolved comments(first:1){ nodes{ databaseId body } } }
        }
      }
    }
  }' \
  -f owner="$1" -f repo="$2" -F pr="$3" \
  --jq '.data.repository.pullRequest.reviewThreads.nodes'
