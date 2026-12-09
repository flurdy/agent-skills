#!/usr/bin/env bash
set -euo pipefail

TEST_DIR=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
SKILL="$TEST_DIR/../SKILL.md"

fail() {
    printf 'FAIL: %s\n' "$*" >&2
    exit 1
}

assert_contains() {
    local expected=$1
    grep -Fq -- "$expected" "$SKILL" || fail "expected '$expected' in $SKILL"
}

for invariant in \
    'owner/repo#number' \
    'PR URL' \
    'current-repository shorthand' \
    'gh-pr-snapshot.py' \
    '`--expected-head`' \
    '--expected-state-key' \
    '`--automation`' \
    '`--premium-established`' \
    'must not prompt' \
    '`complete`' \
    '`partial`' \
    '`stale`' \
    '`failed`' \
    'matching checkout' \
    'HEAD exactly matches' \
    'Local repository search unavailable' \
    'No GitHub review' \
    'schemaVersion' \
    'review-pr/v1' \
    '"reason"' \
    'premium-route-unavailable' \
    'target fields are' \
    'changesOverview' \
    'checkoutReason' \
    'Linked Confluence pages' \
    '/wiki/rest/api/content/<pageId>' \
    'Never claim a requirement met from an unread page' \
    '"confluence": []' \
    'not in this PR' \
    'not-in-this-pr' \
    'Draft Comments' \
    'draftComments' \
    'never posted' \
    'informational' \
    'review-request-number' \
    'workspace-primary-number' \
    'ambiguous-target' \
    'limitations' \
    'test files not fully read' \
    'jiraKey' \
    'jiraSummary' \
    'Follow-up turns after the verdict' \
    'merged or closed, or the head moved' \
    '| Safe to merge | Approve |' \
    '| Needs changes | Request changes |' \
    '| Needs discussion | Discuss before approving |' \
    'No recommendation: snapshot' \
    'after any Draft Comments' \
    'no confidence score or percentage' \
    'stops early' \
    '"verdict": "safe-to-merge|needs-changes|needs-discussion|null"' \
    'Unresolved Reviewer Comments'; do
    assert_contains "$invariant"
done

# The manual template ends with the reviewer action, after the verdict and any draft comments.
manual_headings=$(awk '
    /^### Manual output$/ { manual = 1; next }
    manual && /^```markdown$/ { block = 1; next }
    block && /^```$/ { exit }
    block && /^### / { print }
' "$SKILL")
[[ "$(tail -n 3 <<< "$manual_headings")" == $'### Verdict\n### Draft Comments\n### Recommendation' ]] \
    || fail 'manual output must end with Verdict, Draft Comments, then Recommendation'

# The recommendation is manual-only: automation JSON keeps its fields.
if awk '/^### Automation output$/ { automation = 1 } automation' "$SKILL" | grep -Fi >/dev/null '"recommendation"'; then
    fail 'automation output must not gain a recommendation field'
fi

if grep -Fq 'gh pr view {PR_NUMBER}' "$SKILL"; then
    fail 'review-pr must not document cwd-scoped PR fetching'
fi
if grep -Fq 'gh pr diff {PR_NUMBER}' "$SKILL"; then
    fail 'review-pr must not document cwd-scoped diff fetching'
fi
if grep -Eq '^[[:space:]]*(gh pr review|gh pr comment|git checkout|git switch|git fetch|git reset|git clean)' "$SKILL"; then
    fail 'review-pr must remain read-only'
fi

assert_contains 'Never offer, create, fetch or remove a worktree in `--automation` or watch'
procedure="$TEST_DIR/../references/detached-checkout.md"
for boundary in 'Ask once per manual run' 'worktree add --detach' '--expected-base BASE_SHA' \
    'On **every exit**' 'worktree remove DEST' 'Keep it by choice only with explicit approval'; do
    grep -Fq -- "$boundary" "$procedure" || fail "missing manual-checkout boundary: $boundary"
done

printf '%s\n' 'review-pr contract tests passed'
