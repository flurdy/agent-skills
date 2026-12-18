#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
SKILL="$ROOT/skills/second-opinion/SKILL.md"
README="$ROOT/skills/second-opinion/README.md"
REFERENCE="$ROOT/skills/second-opinion/references/external-model-resolution.md"
FABLE_PROMPT="$ROOT/prompts/ask-fable.md"

fail() {
  printf 'FAIL: %s\n' "$*" >&2
  exit 1
}

for file in "$SKILL" "$README" "$REFERENCE" "$FABLE_PROMPT"; do
  [[ -f "$file" ]] || fail "missing $file"
done

grep -Fq '/second-opinion ask "..." --agent claude --effort xhigh' "$SKILL" || \
  fail "skill does not document direct Claude effort"
grep -Fq 'accept direct `--effort low|medium|high|xhigh|max` only for the Claude route' "$SKILL" || \
  fail "skill does not validate direct Claude effort"
grep -Fq 'pass it through to Claude Code' "$SKILL" || \
  fail "skill does not execute direct Claude effort"
grep -Fq 'Direct Claude routes accept `--effort low|medium|high|xhigh|max`' "$README" || \
  fail "readme does not document direct Claude effort"
grep -Fq 'Explicit `--effort <level>` is supported only for a direct Claude route' "$REFERENCE" || \
  fail "model resolution reference does not define direct effort"
grep -Fq -- '--agent claude --model fable --effort xhigh' "$FABLE_PROMPT" || \
  fail "ask-fable does not request xhigh effort"

for invariant in 'no agent → `peer`' '`quorum` with no panel → `premium`' '`consensus` with no panel → `extreme`' '"Focused quorum" and "focussed quorum"' 'Explicit flags take precedence' 'without silently selecting focused'; do
  grep -Fq -- "$invariant" "$SKILL" || fail "missing panel selection contract: $invariant"
done
for prompt in ask-quorum ask-premium; do
  grep -Fq -- '--agent quorum --panel premium' "$ROOT/prompts/$prompt.md" || \
    fail "$prompt must select premium explicitly"
done

grep -Fq -- '--agent quorum --panel flash' "$ROOT/prompts/ask-flash.md" || \
  fail "ask-flash must select flash explicitly"
grep -Fq -- '"Flash quorum" means `--agent quorum --panel flash`' "$SKILL" || \
  fail "missing flash quorum mapping"
grep -Fq -- 'without selecting another panel' "$SKILL" || fail "missing flash no-fallback rule"

PR_CONTRACT="$ROOT/skills/second-opinion/references/pr-evidence.md"
for invariant in 'gh-pr-snapshot.py' 'reviewReady' 'headSha' 'baseSha' 'stateKey' 'nodeId' '--verify-only' '--expected-head' '--expected-base' '--expected-state-key' 'pwd -P' 'checkout.available' 'already matches' 'full collection' 'stale/unvalidated' 'partial' 'same sanitized packet' 'not OS-level isolation' 'Do not retry'; do
  grep -Fq -- "$invariant" "$PR_CONTRACT" || fail "missing immutable PR invariant: $invariant"
done
if grep -Eq 'gh pr (view|diff)|codex review --base' "$SKILL"; then
  fail 'second-opinion still assembles a mutable PR packet'
fi
grep -Fq 'references/pr-evidence.md' "$SKILL" || fail 'PR context contract must be mandatory'
grep -Fq 'All modes, including PR review' "$SKILL" || fail 'Codex must receive the actual packet'
grep -Fq 'no current PR assessment' "$SKILL" || fail 'stale external claims must not authorize a current assessment'
grep -Fq 'final revalidation **before** this section' "$SKILL" || fail 'PR stability must gate panel synthesis, not only the final assessment'
for file in "$SKILL" "$README" "$REFERENCE"; do
  for setting in 'reasoning.effort' 'maxOutputTokens' '128,000'; do
    grep -Fq "$setting" "$file" || fail "missing OpenRouter setting $setting in $file"
  done
done
for setting in effectiveMaxOutputTokens effectiveEffort maxOutputTokensTotal; do
  grep -Fq "$setting" "$SKILL" || fail "consent disclosure omits $setting"
done
for file in "$SKILL" "$README" "$REFERENCE" "$ROOT/skills/second-opinion/references/billing-evidence.md"; do
  # shellcheck disable=SC2088  # literal text asserted in the docs, never expanded
  for setting in '~/.agents/second-opinion/config.json' 'subscriptionRoutes' 'modelPolicies' 'current-run confirmation'; do
    grep -Fq -- "$setting" "$file" || fail "missing billing setting $setting in $file"
  done
  ! grep -Fq -- 'review-subscription-policy' "$file" || fail "obsolete subscription declaration in $file"
done
for invariant in 'authorized: true' 'claude auth status --json' 'Logged in using ChatGPT' 'API override' 'OPENAI_BASE_URL' 'billing prompt'; do
  grep -Fq -- "$invariant" "$SKILL" || fail "missing stable subscription policy invariant: $invariant"
done
for brittle in 'direct-route.py' 'cliPath' 'cliVersion' 'allowedModelUsage'; do
  ! grep -Fq -- "$brittle" "$SKILL" || fail "skill retains brittle route binding: $brittle"
done
PLAN_CONTRACT="$ROOT/skills/second-opinion/references/guarded-plan.md"
[[ -f "$PLAN_CONTRACT" ]] || fail 'missing guarded-plan support matrix'
for invariant in 'unsupported' 'file-only' 'before creating' 'Do not emulate' 'inherited cwd' 'async-only' 'billing' 'incomplete' '0.85.1' '0.67.0'; do
  grep -Fq -- "$invariant" "$PLAN_CONTRACT" || fail "missing guarded-plan invariant: $invariant"
done
TRANSPORT="$ROOT/skills/second-opinion/references/panel-stdin.md"
for invariant in 'private stdin transport' 'Caller-file panel commands remain unsupported' 'Do not emulate'; do
  grep -Fq -- "$invariant" "$PLAN_CONTRACT" || fail "missing private-panel boundary: $invariant"
done
for invariant in 'review-panel-stdin.py' 'single quotes' 'SIGKILL' 'not a sandbox' 'consent' 'promptSha256' 'caller-selected' '16 MiB'; do
  grep -Fq -- "$invariant" "$TRANSPORT" || fail "missing stdin transport contract: $invariant"
done
grep -Fq 'instead of every caller-file preparation' "$SKILL" || fail 'guarded sessions still prepare caller files'
POLICY="$ROOT/skills/second-opinion/references/disabled-models.md"
for invariant in 'Bash(~/.agents/skills/second-opinion/scripts/disabled-models.py:*)' 'check-direct {claude|codex|gemini}' 'do not substitute another agent' 'ineligible for `peer`' 'policyDeniedRoutes' 'never invoked'; do
  grep -Fq -- "$invariant" "$SKILL" || fail "missing disabled-model invariant: $invariant"
done
for invariant in '.agents/disabled-models.json' 'rejects any attempt to supply one' 'only make a threshold harder' 'fresh check and consent' 'not universal model enforcement'; do
  grep -Fq -- "$invariant" "$POLICY" || fail "missing disabled-model contract: $invariant"
done
PANELS="$ROOT/skills/second-opinion/references/review-panels.md"
for invariant in '--exclude-provider' 'never consensus' 'repeat every sampling option' 'never widen'; do
  grep -Fq -- "$invariant" "$SKILL" || fail "missing sampling invariant: $invariant"
done
for invariant in '## Opt-in route sampling' 'sha256-rank-v1' 'never replaced' 'never authorizes'; do
  grep -Fq -- "$invariant" "$PANELS" || fail "missing sampling contract: $invariant"
done
grep -Fq 'sampleSeed' "$TRANSPORT" || fail 'stdin transport does not document sampling'
for invariant in '/second-opinion check-config' 'review-panel.sh check-config' 'launches no route' 'orphanedModelPolicies' 'quorumReachable' '`/model-update-check`' 'separate explicit request'; do
  grep -Fq -- "$invariant" "$SKILL" || fail "missing check-config invariant: $invariant"
done
grep -Fq '/second-opinion check-config' "$README" || fail 'readme does not document check-config'
for invariant in '### Checking the whole configuration' 'no validation rules of' 'orphanedModelPolicies' 'consensusReachable'; do
  grep -Fq -- "$invariant" "$PANELS" || fail "missing check-config contract: $invariant"
done
for invariant in '## Investigation follow-up' 'at most **one** investigation' 'never create, update or claim a bead' 'to `/triage`, which owns store resolution' 'finish reason `length`' 'declined OpenRouter consent' 'Do not read other sessions' 'Never include prompts, responses'; do
  grep -Fq -- "$invariant" "$SKILL" || fail "missing investigation follow-up invariant: $invariant"
done
python3 - "$SKILL" <<'PY'
import pathlib
import sys
text = pathlib.Path(sys.argv[1]).read_text()
preflight = text.index('## Guarded-session preflight')
assert preflight < text.index('## 2. Gather and sanitize context')
assert 'references/guarded-plan.md' in text[preflight:text.index('## 2. Gather and sanitize context')]
PY
printf 'second-opinion skill contract tests passed\n'
