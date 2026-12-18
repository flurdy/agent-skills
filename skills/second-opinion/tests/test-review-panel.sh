#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HELPER="$(cd "$SCRIPT_DIR/.." && pwd)/scripts/review-panel.sh"
ORIGINAL_PATH="$PATH"

fail() {
  printf 'FAIL: %s\n' "$*" >&2
  exit 1
}

expect_failure() {
  local message="$1"
  shift
  : > "$ERROR_LOG"
  if "$@" > /dev/null 2> "$ERROR_LOG"; then
    fail "command unexpectedly succeeded: $*"
  fi
  grep -Fq -- "$message" "$ERROR_LOG" || {
    cat "$ERROR_LOG" >&2
    fail "missing expected error: $message"
  }
}

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT
mkdir -p "$TMP_DIR/bin" "$TMP_DIR/bin-no-gemini" "$TMP_DIR/home"
AGENT_LOG="$TMP_DIR/home/agents.log"
CURL_LOG="$TMP_DIR/curl.log"
ERROR_LOG="$TMP_DIR/error.log"
WATCHDOG_SLEEP_LOG="$TMP_DIR/watchdog-sleeps.log"
export AGENT_LOG CURL_LOG WATCHDOG_SLEEP_LOG
REQUEST_LOG="$TMP_DIR/requests.jsonl"
export REQUEST_LOG

for agent in claude codex gemini; do
  cat > "$TMP_DIR/bin/$agent" <<'FAKE_AGENT'
#!/usr/bin/env bash
set -euo pipefail
agent="$(basename "$0")"
prompt="$(cat)"
[[ -z "${SECRET_MARKER+x}" ]] || { printf 'SECRET_MARKER leaked\n' >&2; exit 70; }
[[ -z "${OPENROUTER_API_KEY+x}" ]] || { printf 'OPENROUTER_API_KEY leaked\n' >&2; exit 71; }
printf '%s|%s|%s\n' "$agent" "$*" "$(printf '%s' "$prompt" | sha256sum | awk '{print $1}')" >> "$HOME/agents.log"
mode_file="$HOME/fake-agent-mode-$agent"
mode="normal"
[[ ! -f "$mode_file" ]] || mode="$(cat "$mode_file")"
case "$mode" in
  fail)
    printf 'simulated %s failure\n' "$agent" >&2
    exit 9
    ;;
  empty)
    exit 0
    ;;
  oversized)
    head -c 5242880 /dev/zero | tr '\0' x
    exit 0
    ;;
  oversized-stderr)
    head -c 2097152 /dev/zero | tr '\0' e >&2
    exit 9
    ;;
  noisy-success)
    head -c 16384 /dev/zero | tr '\0' n >&2
    ;;
  ignore-term)
    trap '' TERM
    sleep 30
    ;;
  descendant-ignore-term)
    trap '' TERM
    printf '%s\n' "$$" > "$HOME/route-parent-pid-$agent"
    (
      trap '' TERM
      sleep 8
    ) &
    descendant_pid=$!
    printf '%s\n' "$descendant_pid" > "$HOME/route-descendant-pid-$agent"
    wait "$descendant_pid"
    ;;
esac
printf '%s-response\n' "$agent"
FAKE_AGENT
  chmod +x "$TMP_DIR/bin/$agent"
done

REAL_SLEEP="$(command -v sleep)"
cat > "$TMP_DIR/bin/sleep" <<FAKE_SLEEP
#!/usr/bin/env bash
set -euo pipefail
if [[ -n "\${WATCHDOG_SLEEP_LOG:-}" ]]; then
  printf '%s\\n' "\$\$" >> "\$WATCHDOG_SLEEP_LOG"
fi
exec "$REAL_SLEEP" "\$@"
FAKE_SLEEP
chmod +x "$TMP_DIR/bin/sleep"

cat > "$TMP_DIR/bin/curl" <<'FAKE_CURL'
#!/usr/bin/env bash
set -euo pipefail
# --disable must lead so a user ~/.curlrc cannot trace the bearer token to disk.
# curl only honours it as the first argument.
[[ $# -eq 3 && "$1" == "--disable" && "$2" == "--config" ]] || exit 2
config_file="$3"
printf '%s\n' "$config_file" >> "$CURL_LOG"
request_file="$(awk -F '"' '/^data-binary = "@/{print $2}' "$config_file")"
request_file="${request_file#@}"
response_file="$(awk -F '"' '/^output = "/{print $2}' "$config_file")"
model="$(jq -r '.model' "$request_file")"
jq -c '{model, max_tokens, reasoning, hasReasoning:has("reasoning")}' "$request_file" >> "$REQUEST_LOG"
jq -e '
  (.messages | length) == 2 and
  (.messages[0].role == "system" and
    (.messages[0].content | contains("SECOND_OPINION_COMPLETE"))) and
  (.messages[1].role == "user" and .messages[1].content == "identical private panel prompt\n") and
  (has("tools") | not)
' "$request_file" >/dev/null || exit 4
if [[ "$model" == "${FAIL_OPENROUTER_MODEL:-}" ]]; then
  jq -n --arg model "$model" '{error:{message:("simulated failure for " + $model)}}' > "$response_file"
elif [[ ",${INCOMPLETE_OPENROUTER_MODELS:-}," == *",$model,"* ]]; then
  jq -n --arg model "$model" '{
    id:("gen-" + $model), model:$model,
    choices:[{finish_reason:"stop", native_finish_reason:"stop", message:{
      content:"I will inspect the repository first, then provide the review.",
      reasoning:"hidden reasoning must not persist"
    }}],
    usage:{total_tokens:12}
  }' > "$response_file"
else
  jq -n --arg model "$model" '{
    id:("gen-" + $model), model:$model,
    choices:[{finish_reason:"stop", native_finish_reason:"stop", message:{
      content:("response from " + $model + "\n\n<!-- SECOND_OPINION_COMPLETE -->"),
      reasoning:"hidden reasoning must not persist"
    }}],
    usage:{total_tokens:20}
  }' > "$response_file"
fi
FAKE_CURL
chmod +x "$TMP_DIR/bin/curl"

CONFIG="$TMP_DIR/config.json"
cat > "$CONFIG" <<'JSON'
{
  "version": 1,
  "modelPolicies": {
    "openrouter/~moonshotai/allowed": {"metered": true, "consent": "allow"}
  },
  "profiles": {
    "legacy": {
      "models": [
        {"model":"openrouter/qwen/legacy-a","vendor":"Qwen"},
        {"model":"openrouter/x-ai/legacy-b","vendor":"xAI","role":"critique"}
      ],
      "limits":{"maxParallel":2,"maxPromptBytes":4096,"maxOutputTokensPerModel":100,"defaultTimeoutSeconds":5}
    },
    "allowed": {
      "models": [
        {"model":"openrouter/~moonshotai/allowed","vendor":"Moonshot AI","role":"authorized review"}
      ],
      "limits":{"maxParallel":1,"maxPromptBytes":4096,"maxOutputTokensPerModel":100,"defaultTimeoutSeconds":5}
    },
    "mixed": {
      "quorum": 2,
      "consensusQuorum": 3,
      "routes": [
        {"id":"claude-main","kind":"local","agent":"claude","model":"fable","effort":"high","role":"reasoning","provider":"forged","effectiveModel":"forged","modelSource":"forged","effectiveEffort":"forged","effortSource":"forged"},
        {"id":"codex-main","kind":"local","agent":"codex"},
        {"id":"qwen-a","kind":"openrouter","model":"openrouter/qwen/model-a","vendor":"Qwen"},
        {"id":"qwen-b","kind":"openrouter","model":"openrouter/QWEN/model-b","vendor":"Qwen","role":"corroboration"}
      ],
      "limits":{"maxParallel":4,"maxPromptBytes":4096,"maxOutputTokensPerModel":100,"defaultTimeoutSeconds":5}
    },
    "same-provider-quorum": {
      "quorum": 3,
      "consensusQuorum": 2,
      "routes": [
        {"id":"claude-fable","kind":"local","agent":"claude","model":"fable","role":"reasoning"},
        {"id":"claude-opus","kind":"local","agent":"claude","model":"opus","role":"critical review"},
        {"id":"codex-main","kind":"local","agent":"codex","role":"verification"}
      ],
      "limits":{"maxParallel":3,"maxPromptBytes":4096,"maxOutputTokensPerModel":100,"defaultTimeoutSeconds":5}
    },
    "toggled": {
      "enabled": true,
      "quorum": 2,
      "consensusQuorum": 2,
      "routes": [
        {"id":"toggled-claude","kind":"local","agent":"claude","enabled":true,"role":"reasoning"},
        {"id":"toggled-codex","kind":"local","agent":"codex","enabled":false,"role":"critique"},
        {"id":"toggled-qwen","kind":"openrouter","model":"openrouter/qwen/toggled","vendor":"Qwen","enabled":true,"role":"verification"}
      ],
      "limits":{"maxParallel":2,"maxPromptBytes":4096,"maxOutputTokensPerModel":100,"defaultTimeoutSeconds":5}
    },
    "disabled-profile": {
      "enabled": false,
      "quorum": 1,
      "routes": [
        {"id":"disabled-claude","kind":"local","agent":"claude","role":"review"}
      ],
      "limits":{"maxParallel":1,"maxPromptBytes":4096,"maxOutputTokensPerModel":100,"defaultTimeoutSeconds":5}
    },
    "invalid-gemini-effort": {
      "quorum": 1,
      "routes": [{"id":"gemini","kind":"local","agent":"gemini","effort":"high","role":"review"}],
      "limits":{"maxParallel":1,"maxPromptBytes":4096,"maxOutputTokensPerModel":100,"defaultTimeoutSeconds":5}
    },
    "missing-gemini": {
      "quorum": 1,
      "routes": [{"id":"gemini","kind":"local","agent":"gemini","role":"review"}],
      "limits":{"maxParallel":1,"maxPromptBytes":4096,"maxOutputTokensPerModel":100,"defaultTimeoutSeconds":5}
    }
  }
}
JSON

PROMPT="$TMP_DIR/prompt.txt"
printf '%s\n' 'identical private panel prompt' > "$PROMPT"
ln -s "$TMP_DIR/bin/claude" "$TMP_DIR/bin-no-gemini/claude"
ln -s "$TMP_DIR/bin/codex" "$TMP_DIR/bin-no-gemini/codex"
RUN_ENV=(env "PATH=$TMP_DIR/bin:$ORIGINAL_PATH" "HOME=$TMP_DIR/home" "OPENROUTER_API_KEY=test-key" "SECRET_MARKER=must-not-leak" "WATCHDOG_SLEEP_LOG=$WATCHDOG_SLEEP_LOG")
NO_SETSID_RUN_ENV=(env "PATH=$TMP_DIR/bin:$ORIGINAL_PATH" "HOME=$TMP_DIR/home" "OPENROUTER_API_KEY=test-key" "SECRET_MARKER=must-not-leak" "WATCHDOG_SLEEP_LOG=$WATCHDOG_SLEEP_LOG" "REVIEW_PANEL_FORCE_NO_SETSID=1")
NO_GEMINI_ENV=(env "PATH=$TMP_DIR/bin-no-gemini:/usr/bin:/bin" "HOME=$TMP_DIR/home")

focused_json="$("${RUN_ENV[@]}" "$HELPER" check --config "$CONFIG" --panel focused --prompt-file "$PROMPT")"
jq -e '
  .ready and .source == "built-in" and .quorum == 2 and .consensusQuorum == 2 and
  .limits.defaultTimeoutSeconds == 600 and
  [.routes[].id] == ["claude","codex"] and .openrouter.requestCount == 0 and
  .openrouter.completionContractBytes == 0 and
  (.promptSha256 | test("^[a-f0-9]{64}$"))
' <<< "$focused_json" >/dev/null || fail "focused built-in was not normalized"

expect_failure 'panel not found: premium' "${RUN_ENV[@]}" "$HELPER" check \
  --config "$CONFIG" --prompt-file "$PROMPT"

PREMIUM_CONFIG="$TMP_DIR/premium.json"
jq '.profiles.premium = .profiles.mixed' "$CONFIG" > "$PREMIUM_CONFIG"
default_json="$("${RUN_ENV[@]}" "$HELPER" check --config "$PREMIUM_CONFIG" --prompt-file "$PROMPT")"
explicit_json="$("${RUN_ENV[@]}" "$HELPER" check --config "$PREMIUM_CONFIG" --panel premium --prompt-file "$PROMPT")"
[[ "$default_json" == "$explicit_json" ]] || fail "omitted panel differs from explicit premium"
jq -e '.panel == "premium" and .source == "config" and (.routes | length) == 4 and
  .openrouter.requestCount == 2' <<< "$default_json" >/dev/null || fail "default panel is not premium"
jq '.profiles.premium.enabled = false' "$PREMIUM_CONFIG" > "$TMP_DIR/disabled-premium.json"
expect_failure 'panel is disabled: premium' "${RUN_ENV[@]}" "$HELPER" check \
  --config "$TMP_DIR/disabled-premium.json" --prompt-file "$PROMPT"
[[ ! -s "$AGENT_LOG" && ! -s "$CURL_LOG" ]] || fail "default checks launched a reviewer"

expect_failure 'panel not found: local-legacy' "${RUN_ENV[@]}" "$HELPER" check \
  --config "$CONFIG" --panel local-legacy --prompt-file "$PROMPT"

jq '.profiles.mixed.limits.maxParallel = 8' "$CONFIG" > "$TMP_DIR/parallel.json"
parallel_check="$("${RUN_ENV[@]}" "$HELPER" check --config "$TMP_DIR/parallel.json" --panel mixed)"
jq -e '.limits.maxParallel == 8' <<< "$parallel_check" >/dev/null || fail "parallel ceiling was rejected"
jq '.profiles.mixed.limits.maxParallel = 9' "$CONFIG" > "$TMP_DIR/parallel.json"
expect_failure 'panel routes or limits are invalid' "${RUN_ENV[@]}" "$HELPER" check \
  --config "$TMP_DIR/parallel.json" --panel mixed

for invalid in 'null' 'false' '""' '42'; do
  jq --argjson role "$invalid" '.profiles.mixed.routes[1].role = $role' "$CONFIG" > "$TMP_DIR/bad-role.json"
  expect_failure 'panel routes or limits are invalid' "${RUN_ENV[@]}" "$HELPER" check \
    --config "$TMP_DIR/bad-role.json" --panel mixed --prompt-file "$PROMPT"
done

same_provider_json="$("${RUN_ENV[@]}" "$HELPER" check --config "$CONFIG" --panel same-provider-quorum --prompt-file "$PROMPT")"
same_provider_panel_sha="$(jq -r '.panelSha256' <<< "$same_provider_json")"
same_provider_prompt_sha="$(jq -r '.promptSha256' <<< "$same_provider_json")"
"${RUN_ENV[@]}" "$HELPER" run-local --config "$CONFIG" --panel same-provider-quorum \
  --prompt-file "$PROMPT" --panel-sha256 "$same_provider_panel_sha" \
  --prompt-sha256 "$same_provider_prompt_sha" > "$TMP_DIR/same-provider-results.json"
printf '%s\n' "$same_provider_json" > "$TMP_DIR/same-provider-check.json"
"$HELPER" evaluate --policy consensus --check-file "$TMP_DIR/same-provider-check.json" \
  --results-file "$TMP_DIR/same-provider-results.json" > "$TMP_DIR/same-provider-eval.json"
jq -e '
  .quorumRequired == 3 and .quorumUnit == "routes" and
  .consensusQuorumRequired == 2 and .consensusQuorumUnit == "providers" and
  .successfulRouteCount == 3 and .successfulProviderCount == 2 and
  .quorumMet and .consensusEligible and
  .sameProviderCorroboration == [{"provider":"anthropic","routeIds":["claude-fable","claude-opus"]}]
' "$TMP_DIR/same-provider-eval.json" >/dev/null || fail "route quorum collapsed same-provider reviews"
jq 'map(select(.id != "claude-opus"))' "$TMP_DIR/same-provider-results.json" \
  > "$TMP_DIR/same-provider-partial-results.json"
"$HELPER" evaluate --policy consensus --check-file "$TMP_DIR/same-provider-check.json" \
  --results-file "$TMP_DIR/same-provider-partial-results.json" > "$TMP_DIR/same-provider-partial-eval.json"
jq -e '
  .successfulRouteCount == 2 and .successfulProviderCount == 2 and
  (.quorumMet | not) and (.consensusEligible | not)
' "$TMP_DIR/same-provider-partial-eval.json" >/dev/null || \
  fail "provider threshold enabled consensus before route quorum"

legacy_json="$("${RUN_ENV[@]}" "$HELPER" check --config "$CONFIG" --panel legacy --prompt-file "$PROMPT")"
jq -e '
  .legacy and .quorum == 2 and .consensusQuorum == 2 and .openrouter.requestCount == 2 and
  .openrouter.completionContractBytes > 0 and
  [.routes[].role] == ["independent review","critique"] and
  [.routes[].id] == ["openrouter-1","openrouter-2"]
' <<< "$legacy_json" >/dev/null || fail "legacy profile was not normalized"
printf '%s\n' "$legacy_json" > "$TMP_DIR/legacy-check.json"
"$HELPER" evaluate --policy consensus --check-file "$TMP_DIR/legacy-check.json" > "$TMP_DIR/missing-eval.json"
jq -e '
  (.quorumMet | not) and (.consensusEligible | not) and
  (.unavailableRoutes | length) == 2 and all(.unavailableRoutes[]; .status == "missing")
' "$TMP_DIR/missing-eval.json" >/dev/null || fail "an entirely unavailable panel could not be evaluated"

allowed_json="$("${RUN_ENV[@]}" "$HELPER" check --config "$CONFIG" --panel allowed --prompt-file "$PROMPT")"
jq -e '
  .openrouter.consentRequired == false and
  .openrouter.runnable and
  (.routes[0] | .availability == "configured-allow" and .meteredClassification == true and
    .consentPolicy == "allow" and .consentBasis == "configured" and .provider == "moonshotai")
' <<< "$allowed_json" >/dev/null || fail "configured OpenRouter consent was not normalized"
ALIAS_PROVIDER_CONFIG="$TMP_DIR/alias-provider.json"
jq '.profiles.allowed |= (del(.models) | .routes = [
      {id:"alias",kind:"openrouter",model:"openrouter/~moonshotai/allowed",vendor:"Moonshot AI",role:"alias"},
      {id:"pinned",kind:"openrouter",model:"openrouter/moonshotai/pinned",vendor:"Moonshot AI",role:"pinned"}
    ] | .quorum = 2 | .consensusQuorum = 2)' \
  "$CONFIG" > "$ALIAS_PROVIDER_CONFIG"
expect_failure 'consensusQuorum must be an integer between 1 and the enabled unique provider count (1)' \
  "${RUN_ENV[@]}" "$HELPER" check --config "$ALIAS_PROVIDER_CONFIG" --panel allowed --prompt-file "$PROMPT"

for invalid_alias in 'openrouter/~/x' 'openrouter/~~moonshotai/x' 'openrouter/moon~shotai/x'; do
  INVALID_ALIAS_CONFIG="$TMP_DIR/invalid-alias.json"
  jq --arg model "$invalid_alias" '.profiles.allowed.models[0].model = $model' "$CONFIG" > "$INVALID_ALIAS_CONFIG"
  expect_failure 'legacy models must contain 1-8 canonical OpenRouter entries' "${RUN_ENV[@]}" "$HELPER" check \
    --config "$INVALID_ALIAS_CONFIG" --panel allowed --prompt-file "$PROMPT"
done

allowed_panel_sha="$(jq -r '.panelSha256' <<< "$allowed_json")"
allowed_openrouter_sha="$(jq -r '.openrouterSha256' <<< "$allowed_json")"
allowed_prompt_sha="$(jq -r '.promptSha256' <<< "$allowed_json")"
: > "$CURL_LOG"
: > "$REQUEST_LOG"
"${RUN_ENV[@]}" "$HELPER" run-openrouter --configured-consent --config "$CONFIG" --panel allowed \
  --prompt-file "$PROMPT" --panel-sha256 "$allowed_panel_sha" \
  --openrouter-sha256 "$allowed_openrouter_sha" --prompt-sha256 "$allowed_prompt_sha" \
  > "$TMP_DIR/allowed-results.json"
jq -e 'length == 1 and .[0].status == "ok" and .[0].consentPolicy == "allow" and .[0].consentBasis == "configured"' \
  "$TMP_DIR/allowed-results.json" >/dev/null || fail "configured consent result provenance was missing"
jq -se 'length == 1 and .[0].model == "~moonshotai/allowed"' "$REQUEST_LOG" >/dev/null || \
  fail "OpenRouter alias identity was not preserved on the request"
[[ "$(wc -l < "$CURL_LOG" | tr -d '[:space:]')" -eq 1 ]] || fail "configured consent did not run its one authorized request"

MUTATED_ALLOWED_POLICY_CONFIG="$TMP_DIR/mutated-allowed-policy.json"
jq '.modelPolicies["openrouter/~moonshotai/allowed"].consent = "ask"' "$CONFIG" > "$MUTATED_ALLOWED_POLICY_CONFIG"
: > "$CURL_LOG"
expect_failure 'panel changed since check' "${RUN_ENV[@]}" "$HELPER" run-openrouter --configured-consent \
  --config "$MUTATED_ALLOWED_POLICY_CONFIG" --panel allowed --prompt-file "$PROMPT" \
  --panel-sha256 "$allowed_panel_sha" --openrouter-sha256 "$allowed_openrouter_sha" \
  --prompt-sha256 "$allowed_prompt_sha"
[[ ! -s "$CURL_LOG" ]] || fail "policy digest mismatch invoked curl"

INVALID_POLICY_CONFIG="$TMP_DIR/invalid-policy.json"
jq '.modelPolicies["openrouter/~moonshotai/allowed"].metered = false' "$CONFIG" > "$INVALID_POLICY_CONFIG"
expect_failure 'modelPolicies must map exact OpenRouter model IDs' "${RUN_ENV[@]}" "$HELPER" check \
  --config "$INVALID_POLICY_CONFIG" --panel allowed --prompt-file "$PROMPT"

legacy_panel_sha="$(jq -r '.panelSha256' <<< "$legacy_json")"
legacy_openrouter_sha="$(jq -r '.openrouterSha256' <<< "$legacy_json")"
legacy_prompt_sha="$(jq -r '.promptSha256' <<< "$legacy_json")"
"${RUN_ENV[@]}" "$HELPER" run-openrouter --confirmed --config "$CONFIG" --panel legacy \
  --prompt-file "$PROMPT" --panel-sha256 "$legacy_panel_sha" \
  --openrouter-sha256 "$legacy_openrouter_sha" --prompt-sha256 "$legacy_prompt_sha" \
  > "$TMP_DIR/legacy-results.json"
"$HELPER" evaluate --policy quorum --check-file "$TMP_DIR/legacy-check.json" \
  --results-file "$TMP_DIR/legacy-results.json" > "$TMP_DIR/legacy-eval.json"
jq -e --arg prompt "$legacy_prompt_sha" '
  .quorumMet and .successfulProviderCount == 2 and
  [.results[].id] == ["openrouter-1","openrouter-2"] and
  all(.results[]; .status == "ok" and .promptSha256 == $prompt)
' "$TMP_DIR/legacy-eval.json" >/dev/null || \
  fail "legacy models coordinator execution failed"

unoverridden_json="$("${RUN_ENV[@]}" "$HELPER" check --config "$CONFIG" --panel mixed --prompt-file "$PROMPT")"
jq -e '
  (.routes[] | select(.id == "claude-main") |
    .provider == "anthropic" and .effectiveModel == "fable" and .modelSource == "panel" and
    .effectiveEffort == "high" and .effortSource == "panel")
' <<< "$unoverridden_json" >/dev/null || fail "reserved derived route fields influenced normalization"

jq '.profiles.mixed.routes[].role //= "independent review"' "$CONFIG" > "$TMP_DIR/explicit-roles.json"
explicit_roles="$("${RUN_ENV[@]}" "$HELPER" check --config "$TMP_DIR/explicit-roles.json" --panel mixed --prompt-file "$PROMPT")"
jq -e --argjson explicit "$explicit_roles" '. == $explicit' <<< "$unoverridden_json" >/dev/null || \
  fail "omitted roles differed from explicit defaults in the bound panel check"

mixed_json="$("${RUN_ENV[@]}" "$HELPER" check --config "$CONFIG" --panel mixed --prompt-file "$PROMPT" \
  --route-model claude-main=opus --route-effort claude-main=xhigh \
  --route-model codex-main=gpt-test --route-effort codex-main=high)"
jq -e '
  .quorum == 2 and .consensusQuorum == 3 and .openrouter.requestCount == 2 and .openrouter.consentRequired and
  [.routes[].id] == ["claude-main","codex-main","qwen-a","qwen-b"] and
  [.routes[].role] == ["reasoning","independent review","independent review","corroboration"] and
  (.routes[] | select(.id == "claude-main") | .effectiveModel == "opus" and .modelSource == "override" and .effectiveEffort == "xhigh") and
  (.routes[] | select(.id == "codex-main") | .effectiveModel == "gpt-test" and .effectiveEffort == "high") and
  (.routes[] | select(.id == "qwen-a") | .availability == "requires-consent" and .consentPolicy == "ask" and .consentBasis == "confirmation-required") and
  ([.routes[].provider] | unique | sort) == ["anthropic","openai","qwen"]
' <<< "$mixed_json" >/dev/null || fail "mixed profile, consent policy, or route overrides were incorrect"

expect_failure 'panel is disabled: disabled-profile' "${RUN_ENV[@]}" "$HELPER" check \
  --config "$CONFIG" --panel disabled-profile --prompt-file "$PROMPT"

TOO_HIGH_CONSENSUS_CONFIG="$TMP_DIR/too-high-consensus.json"
jq '.profiles.toggled.consensusQuorum = 3' "$CONFIG" > "$TOO_HIGH_CONSENSUS_CONFIG"
expect_failure 'consensusQuorum must be an integer between 1 and the enabled unique provider count (2)' \
  "${RUN_ENV[@]}" "$HELPER" check --config "$TOO_HIGH_CONSENSUS_CONFIG" --panel toggled --prompt-file "$PROMPT"

TOO_HIGH_QUORUM_CONFIG="$TMP_DIR/too-high-quorum.json"
jq '.profiles.toggled.quorum = 3' "$CONFIG" > "$TOO_HIGH_QUORUM_CONFIG"
expect_failure 'quorum must be an integer between 1 and the enabled route count (2)' \
  "${RUN_ENV[@]}" "$HELPER" check --config "$TOO_HIGH_QUORUM_CONFIG" --panel toggled --prompt-file "$PROMPT"

LOWER_CONSENSUS_CONFIG="$TMP_DIR/lower-consensus.json"
jq '.profiles.toggled.consensusQuorum = 1' "$CONFIG" > "$LOWER_CONSENSUS_CONFIG"
lower_consensus_json="$("${RUN_ENV[@]}" "$HELPER" check \
  --config "$LOWER_CONSENSUS_CONFIG" --panel toggled --prompt-file "$PROMPT")"
jq -e '.quorum == 2 and .consensusQuorum == 1' <<< "$lower_consensus_json" >/dev/null || \
  fail "independent route and provider thresholds were not accepted"

toggled_json="$("${RUN_ENV[@]}" "$HELPER" check --config "$CONFIG" --panel toggled --prompt-file "$PROMPT")"
jq -e '
  .quorum == 2 and .consensusQuorum == 2 and
  [.routes[].id] == ["toggled-claude","toggled-codex","toggled-qwen"] and
  (.routes[] | select(.id == "toggled-codex") | .enabled == false and .availability == "disabled") and
  [.localRoutes[].id] == ["toggled-claude"] and [.openrouterRoutes[].id] == ["toggled-qwen"] and
  .openrouter.requestCount == 1
' <<< "$toggled_json" >/dev/null || fail "disabled route normalization was incorrect"
toggled_panel_sha="$(jq -r '.panelSha256' <<< "$toggled_json")"
toggled_openrouter_sha="$(jq -r '.openrouterSha256' <<< "$toggled_json")"
toggled_prompt_sha="$(jq -r '.promptSha256' <<< "$toggled_json")"
TOGGLED_COMMON=(--config "$CONFIG" --panel toggled --prompt-file "$PROMPT" \
  --panel-sha256 "$toggled_panel_sha" --prompt-sha256 "$toggled_prompt_sha")
: > "$AGENT_LOG"
"${RUN_ENV[@]}" "$HELPER" run-local "${TOGGLED_COMMON[@]}" > "$TMP_DIR/toggled-local.json"
[[ "$(wc -l < "$AGENT_LOG" | tr -d '[:space:]')" -eq 1 ]] || fail "disabled local route was invoked"
jq -e 'length == 1 and .[0].id == "toggled-claude" and .[0].status == "ok"' \
  "$TMP_DIR/toggled-local.json" >/dev/null || fail "enabled local route did not run alone"
REENABLED_CONFIG="$TMP_DIR/reenabled.json"
jq '.profiles.toggled.routes[1].enabled = true' "$CONFIG" > "$REENABLED_CONFIG"
expect_failure 'panel changed since check' "${RUN_ENV[@]}" "$HELPER" run-local \
  --config "$REENABLED_CONFIG" --panel toggled --prompt-file "$PROMPT" \
  --panel-sha256 "$toggled_panel_sha" --prompt-sha256 "$toggled_prompt_sha"
"${RUN_ENV[@]}" "$HELPER" decline-openrouter "${TOGGLED_COMMON[@]}" \
  --openrouter-sha256 "$toggled_openrouter_sha" > "$TMP_DIR/toggled-declined.json"
printf '%s\n' "$toggled_json" > "$TMP_DIR/toggled-check.json"
"$HELPER" evaluate --policy consensus --check-file "$TMP_DIR/toggled-check.json" \
  --results-file "$TMP_DIR/toggled-local.json" --results-file "$TMP_DIR/toggled-declined.json" \
  > "$TMP_DIR/toggled-eval.json"
jq -e '
  .quorumRequired == 2 and .consensusQuorumRequired == 2 and
  .quorumMet == false and .consensusEligible == false and
  [.results[] | {id,status}] == [
    {"id":"toggled-claude","status":"ok"},
    {"id":"toggled-codex","status":"disabled"},
    {"id":"toggled-qwen","status":"declined"}
  ]
' "$TMP_DIR/toggled-eval.json" >/dev/null || fail "disabled route evaluation evidence was incorrect"

completion_contract_bytes="$(jq -r '.openrouter.completionContractBytes' <<< "$mixed_json")"
CONTRACT_OVERHEAD_PROMPT="$TMP_DIR/contract-overhead.txt"
head -c $((4097 - completion_contract_bytes)) /dev/zero | tr '\0' x > "$CONTRACT_OVERHEAD_PROMPT"
expect_failure 'prompt plus completion contract is 4097 bytes; panel maximum is 4096' \
  "${RUN_ENV[@]}" "$HELPER" check --config "$CONFIG" --panel mixed \
  --prompt-file "$CONTRACT_OVERHEAD_PROMPT"

panel_sha="$(jq -r '.panelSha256' <<< "$mixed_json")"
openrouter_sha="$(jq -r '.openrouterSha256' <<< "$mixed_json")"
expect_failure 'configured consent does not authorize every OpenRouter route' "${RUN_ENV[@]}" "$HELPER" run-openrouter \
  --configured-consent --config "$CONFIG" --panel mixed --prompt-file "$PROMPT" \
  --route-model claude-main=opus --route-effort claude-main=xhigh \
  --route-model codex-main=gpt-test --route-effort codex-main=high \
  --panel-sha256 "$panel_sha" --openrouter-sha256 "$openrouter_sha" \
  --prompt-sha256 "$(jq -r '.promptSha256' <<< "$mixed_json")"

prompt_sha="$(jq -r '.promptSha256' <<< "$mixed_json")"
COMMON=(--config "$CONFIG" --panel mixed --prompt-file "$PROMPT" \
  --route-model claude-main=opus --route-effort claude-main=xhigh \
  --route-model codex-main=gpt-test --route-effort codex-main=high \
  --panel-sha256 "$panel_sha" --prompt-sha256 "$prompt_sha")

: > "$AGENT_LOG"
local_results="$TMP_DIR/local-results.json"
"${RUN_ENV[@]}" "$HELPER" run-local "${COMMON[@]}" > "$local_results"
jq -e --arg prompt "$prompt_sha" '
  [.[].role] == ["reasoning","independent review"] and
  [.[] | .id] == ["claude-main","codex-main"] and all(.[]; .status == "ok") and
  all(.[]; .promptSha256 == $prompt) and
  (.[0].effectiveModel == "opus" and .[0].effectiveEffort == "xhigh" and .[0].modelSource == "override") and
  (.[1].effectiveModel == "gpt-test" and .[1].effectiveEffort == "high")
' "$local_results" >/dev/null || fail "local results lost order, binding, or provenance"
expected_prompt_sha="$(printf '%s' 'identical private panel prompt' | sha256sum | awk '{print $1}')"
[[ "$(wc -l < "$AGENT_LOG" | tr -d '[:space:]')" -eq 2 ]] || fail "local routes were not called exactly once"
[[ "$(cut -d'|' -f3 "$AGENT_LOG" | sort -u)" == "$expected_prompt_sha" ]] || fail "local routes received different prompts"
grep -Fq 'claude|-p --tools Read,Grep,Glob --model opus --effort xhigh|' "$AGENT_LOG" || fail "Claude native flags were incorrect"
grep -Fq 'codex|exec --sandbox read-only --model gpt-test -c model_reasoning_effort="high" -|' "$AGENT_LOG" || fail "Codex native flags were incorrect"

# Fast routes cancel their watchdogs and reap each timer child before returning.
: > "$WATCHDOG_SLEEP_LOG"
"${RUN_ENV[@]}" "$HELPER" run-local "${COMMON[@]}" > "$TMP_DIR/watchdog-fast.json"
[[ -s "$WATCHDOG_SLEEP_LOG" ]] || fail "watchdog timer PIDs were not recorded"
while IFS= read -r timer_pid; do
  [[ -n "$timer_pid" ]] || continue
  if kill -0 "$timer_pid" >/dev/null 2>&1; then
    fail "watchdog timer process remained after fast route completion: $timer_pid"
  fi
done < "$WATCHDOG_SLEEP_LOG"

: > "$CURL_LOG"
declined_results="$TMP_DIR/declined-results.json"
"${RUN_ENV[@]}" "$HELPER" decline-openrouter "${COMMON[@]}" --openrouter-sha256 "$openrouter_sha" > "$declined_results"
jq -e '[.[].role] == ["independent review","corroboration"] and all(.[]; .status == "declined")' \
  "$declined_results" >/dev/null || fail "declined routes lost their labels or status"
[[ ! -s "$CURL_LOG" ]] || fail "declining OpenRouter invoked curl"

declined_eval="$TMP_DIR/declined-eval.json"
printf '%s\n' "$mixed_json" > "$TMP_DIR/mixed-check.json"
"$HELPER" evaluate --policy consensus --check-file "$TMP_DIR/mixed-check.json" \
  --results-file "$local_results" --results-file "$declined_results" > "$declined_eval"
jq -e '
  .quorumRequired == 2 and .consensusQuorumRequired == 3 and
  .quorumMet and (.consensusEligible | not) and .successfulProviderCount == 2 and
  (.unavailableRoutes | length) == 2 and (.sameProviderCorroboration | length) == 0
' "$declined_eval" >/dev/null || fail "local-only quorum incorrectly enabled consensus after decline"

: > "$CURL_LOG"
openrouter_results="$TMP_DIR/openrouter-results.json"
"${RUN_ENV[@]}" "$HELPER" run-openrouter --confirmed "${COMMON[@]}" \
  --openrouter-sha256 "$openrouter_sha" > "$openrouter_results"
jq -e --arg prompt "$prompt_sha" '
  [.[].role] == ["independent review","corroboration"] and
  [.[] | .id] == ["qwen-a","qwen-b"] and all(.[]; .status == "ok" and .provider == "qwen") and
  all(.[]; .modelSource == "panel" and .effortSource == "native-default" and .promptSha256 == $prompt)
' "$openrouter_results" >/dev/null || fail "OpenRouter subset results lost order, binding, or normalized identity"
[[ "$(wc -l < "$CURL_LOG" | tr -d '[:space:]')" -eq 2 ]] || fail "OpenRouter subset was not invoked exactly once per route"

: > "$CURL_LOG"
wrong_openrouter_sha="$(printf '0%.0s' {1..64})"
expect_failure 'OpenRouter subset changed since check' "${RUN_ENV[@]}" "$HELPER" run-openrouter --confirmed \
  "${COMMON[@]}" --openrouter-sha256 "$wrong_openrouter_sha"
[[ ! -s "$CURL_LOG" ]] || fail "OpenRouter subset digest mismatch invoked curl"

approved_eval="$TMP_DIR/approved-eval.json"
"$HELPER" evaluate --policy quorum --check-file "$TMP_DIR/mixed-check.json" \
  --results-file "$local_results" --results-file "$openrouter_results" > "$approved_eval"
jq -e '
  .quorumRequired == 2 and .consensusQuorumRequired == 3 and
  .quorumMet and (.consensusEligible | not) and .successfulProviderCount == 3 and
  .sameProviderCorroboration == [{"provider":"qwen","routeIds":["qwen-a","qwen-b"]}]
' "$approved_eval" >/dev/null || fail "route quorum or same-provider corroboration was incorrect"

# Preamble-only responses remain visible but cannot contribute provider coverage.
: > "$CURL_LOG"
incomplete_openrouter_results="$TMP_DIR/incomplete-openrouter-results.json"
INCOMPLETE_OPENROUTER_MODELS='qwen/model-a,QWEN/model-b' \
  "${RUN_ENV[@]}" "$HELPER" run-openrouter --confirmed "${COMMON[@]}" \
  --openrouter-sha256 "$openrouter_sha" > "$incomplete_openrouter_results"
jq -e '
  length == 2 and all(.[];
    .status == "incomplete" and
    (.error | contains("completion marker")) and
    .termination.finishReason == "stop" and
    ((tostring | contains("hidden reasoning must not persist")) | not)
  )
' "$incomplete_openrouter_results" >/dev/null || fail "incomplete OpenRouter results lost bounded diagnostics"
"$HELPER" evaluate --policy quorum --check-file "$TMP_DIR/mixed-check.json" \
  --results-file "$local_results" --results-file "$incomplete_openrouter_results" \
  > "$TMP_DIR/incomplete-eval.json"
jq -e '
  .quorumMet and .successfulProviderCount == 2 and
  .successfulProviders == ["anthropic","openai"] and
  ([.unavailableRoutes[] | select(.provider == "qwen" and .status == "incomplete")] | length) == 2 and
  all(.results[] | select(.provider == "qwen"); .termination.finishReason == "stop") and
  (.sameProviderCorroboration | length) == 0
' "$TMP_DIR/incomplete-eval.json" >/dev/null || fail "incomplete responses contributed to route quorum"

# Different successful response text never changes mechanical quorum.
jq '.[0].response = "contradicts every other route"' "$openrouter_results" > "$TMP_DIR/contradictory.json"
"$HELPER" evaluate --policy consensus --check-file "$TMP_DIR/mixed-check.json" \
  --results-file "$local_results" --results-file "$TMP_DIR/contradictory.json" > "$TMP_DIR/contradictory-eval.json"
jq -e '
  .quorumMet and .consensusEligible and .consensusQuorumRequired == 3 and .interpretationRequired
' "$TMP_DIR/contradictory-eval.json" >/dev/null || fail "mechanical evaluator attempted semantic consensus"

# Cross-prompt/stale results are rejected before quorum evaluation.
jq --arg wrong "$wrong_openrouter_sha" '.[0].promptSha256 = $wrong' "$local_results" > "$TMP_DIR/stale-local.json"
expect_failure 'result panel or prompt digest mismatch' "$HELPER" evaluate --policy quorum \
  --check-file "$TMP_DIR/mixed-check.json" --results-file "$TMP_DIR/stale-local.json"
jq 'del(.[0].promptSha256)' "$local_results" > "$TMP_DIR/unbound-local.json"
expect_failure 'result panel or prompt digest mismatch' "$HELPER" evaluate --policy quorum \
  --check-file "$TMP_DIR/mixed-check.json" --results-file "$TMP_DIR/unbound-local.json"

# A failing route is preserved without substitution.
printf '%s\n' fail > "$TMP_DIR/home/fake-agent-mode-codex"
"${RUN_ENV[@]}" "$HELPER" run-local "${COMMON[@]}" > "$TMP_DIR/failing-local.json"
rm -f "$TMP_DIR/home/fake-agent-mode-codex"
jq -e 'length == 2 and (.[1].status == "error" and .[1].exitCode == 9)' "$TMP_DIR/failing-local.json" >/dev/null || fail "local failure was not preserved"

# Empty output is an error and cannot satisfy route quorum.
printf '%s\n' empty > "$TMP_DIR/home/fake-agent-mode-codex"
"${RUN_ENV[@]}" "$HELPER" run-local "${COMMON[@]}" > "$TMP_DIR/empty-local.json"
rm -f "$TMP_DIR/home/fake-agent-mode-codex"
jq -e '.[1].status == "error" and .[1].exitCode == 65 and (.[] | select(.id == "codex-main") | .error | contains("empty response"))' \
  "$TMP_DIR/empty-local.json" >/dev/null || fail "empty local output was not rejected"
"$HELPER" evaluate --policy quorum --check-file "$TMP_DIR/mixed-check.json" \
  --results-file "$TMP_DIR/empty-local.json" --results-file "$declined_results" > "$TMP_DIR/empty-eval.json"
jq -e '(.quorumMet | not) and .successfulProviderCount == 1' "$TMP_DIR/empty-eval.json" >/dev/null || \
  fail "empty local output satisfied quorum"

# Multi-megabyte local output is capped while streaming and becomes a small route error.
printf '%s\n' oversized > "$TMP_DIR/home/fake-agent-mode-claude"
"${RUN_ENV[@]}" "$HELPER" run-local "${COMMON[@]}" > "$TMP_DIR/oversized-local.json"
rm -f "$TMP_DIR/home/fake-agent-mode-claude"
jq -e '.[0].status == "error" and .[0].exitCode == 66 and .[0].response == null and (.[] | select(.id == "claude-main") | .error | contains("65536-byte"))' \
  "$TMP_DIR/oversized-local.json" >/dev/null || fail "oversized local output was not bounded"
(( $(wc -c < "$TMP_DIR/oversized-local.json") < 70000 )) || fail "oversized stdout leaked into result data"

# Multi-megabyte stderr is drained and capped while preserving the route's exit code.
printf '%s\n' oversized-stderr > "$TMP_DIR/home/fake-agent-mode-codex"
"${RUN_ENV[@]}" "$HELPER" run-local "${COMMON[@]}" > "$TMP_DIR/oversized-stderr-local.json"
rm -f "$TMP_DIR/home/fake-agent-mode-codex"
jq -e '.[1].status == "error" and .[1].exitCode == 9 and ((.[1].error | length) == 8192)' \
  "$TMP_DIR/oversized-stderr-local.json" >/dev/null || fail "oversized local stderr was not bounded"
(( $(wc -c < "$TMP_DIR/oversized-stderr-local.json") < 20000 )) || fail "oversized stderr leaked into result data"

# Successful routes may log more than the capture limit to stderr.
printf '%s\n' noisy-success > "$TMP_DIR/home/fake-agent-mode-codex"
"${RUN_ENV[@]}" "$HELPER" run-local "${COMMON[@]}" > "$TMP_DIR/noisy-success-local.json"
rm -f "$TMP_DIR/home/fake-agent-mode-codex"
jq -e '.[1].status == "ok" and .[1].exitCode == 0 and .[1].response == "codex-response\n"' \
  "$TMP_DIR/noisy-success-local.json" >/dev/null || fail "successful noisy route was rejected"

# A TERM-ignoring local route is forcibly killed after the timeout grace period.
printf '%s\n' ignore-term > "$TMP_DIR/home/fake-agent-mode-codex"
"${RUN_ENV[@]}" "$HELPER" run-local "${COMMON[@]}" --timeout 1 > "$TMP_DIR/timeout-local.json"
rm -f "$TMP_DIR/home/fake-agent-mode-codex"
jq -e '.[1].status == "error" and .[1].exitCode == 124 and (.[] | select(.id == "codex-main") | .error | contains("timed out"))' \
  "$TMP_DIR/timeout-local.json" >/dev/null || fail "TERM-ignoring route was not forcibly timed out"

# The no-setsid path creates a process group, kills descendants that retain FIFO descriptors,
# and returns within the timeout plus the one-second kill grace.
printf '%s\n' descendant-ignore-term > "$TMP_DIR/home/fake-agent-mode-codex"
SECONDS=0
"${NO_SETSID_RUN_ENV[@]}" "$HELPER" run-local "${COMMON[@]}" --timeout 1 > "$TMP_DIR/no-setsid-timeout.json"
elapsed=$SECONDS
rm -f "$TMP_DIR/home/fake-agent-mode-codex"
(( elapsed <= 4 )) || fail "no-setsid timeout took ${elapsed}s"
jq -e '.[1].status == "error" and .[1].exitCode == 124 and (.[] | select(.id == "codex-main") | .error | contains("timed out"))' \
  "$TMP_DIR/no-setsid-timeout.json" >/dev/null || fail "no-setsid descendant route was not timed out"
for pid_file in "$TMP_DIR/home/route-parent-pid-codex" "$TMP_DIR/home/route-descendant-pid-codex"; do
  [[ -s "$pid_file" ]] || fail "route process PID was not recorded: $pid_file"
  route_pid="$(cat "$pid_file")"
  if kill -0 "$route_pid" >/dev/null 2>&1; then
    fail "no-setsid route process remained after timeout: $route_pid"
  fi
done
rm -f "$TMP_DIR/home/route-parent-pid-codex" "$TMP_DIR/home/route-descendant-pid-codex"

# Missing local routes remain unavailable without substitution.
missing_gemini_json="$("${NO_GEMINI_ENV[@]}" "$HELPER" check --config "$CONFIG" --panel missing-gemini --prompt-file "$PROMPT")"
missing_gemini_panel_sha="$(jq -r '.panelSha256' <<< "$missing_gemini_json")"
missing_gemini_prompt_sha="$(jq -r '.promptSha256' <<< "$missing_gemini_json")"
"${NO_GEMINI_ENV[@]}" "$HELPER" run-local --config "$CONFIG" --panel missing-gemini \
  --prompt-file "$PROMPT" --panel-sha256 "$missing_gemini_panel_sha" \
  --prompt-sha256 "$missing_gemini_prompt_sha" > "$TMP_DIR/missing-gemini-local.json"
jq -e 'length == 1 and (.[0].id == "gemini" and .[0].status == "unavailable")' \
  "$TMP_DIR/missing-gemini-local.json" >/dev/null || fail "missing local route was not preserved"

expect_failure 'prompt changed since check' bash -c '
  printf changed >> "$1"
  shift
  "$@"
' _ "$PROMPT" "${RUN_ENV[@]}" "$HELPER" run-openrouter --confirmed "${COMMON[@]}" --openrouter-sha256 "$openrouter_sha"
printf '%s\n' 'identical private panel prompt' > "$PROMPT"

MUTATED_CONFIG="$TMP_DIR/mutated.json"
jq '.profiles.mixed.routes[2].model = "openrouter/qwen/mutated"' "$CONFIG" > "$MUTATED_CONFIG"
expect_failure 'panel changed since check' "${RUN_ENV[@]}" "$HELPER" run-local \
  --config "$MUTATED_CONFIG" --panel mixed --prompt-file "$PROMPT" \
  --route-model claude-main=opus --route-effort claude-main=xhigh \
  --route-model codex-main=gpt-test --route-effort codex-main=high \
  --panel-sha256 "$panel_sha" --prompt-sha256 "$prompt_sha"

expect_failure 'OpenRouter route models come from the selected panel' "${RUN_ENV[@]}" "$HELPER" check \
  --config "$CONFIG" --panel mixed --route-model qwen-a=other
expect_failure 'panel routes or limits are invalid' "${RUN_ENV[@]}" "$HELPER" check \
  --config "$CONFIG" --panel invalid-gemini-effort
expect_failure 'unsupported Claude effort' "${RUN_ENV[@]}" "$HELPER" check \
  --config "$CONFIG" --panel mixed --route-effort claude-main=minimal
expect_failure 'unknown route override id' "${RUN_ENV[@]}" "$HELPER" check \
  --config "$CONFIG" --panel mixed --route-model absent=model

BOTH_CONFIG="$TMP_DIR/both.json"
jq '.profiles.mixed.models = .profiles.legacy.models' "$CONFIG" > "$BOTH_CONFIG"
expect_failure 'exactly one of models or routes' "${RUN_ENV[@]}" "$HELPER" check --config "$BOTH_CONFIG" --panel mixed

jq -se 'all(.[]; .max_tokens == 100 and (.hasReasoning | not))' "$REQUEST_LOG" \
  >/dev/null || fail "existing requests changed with omitted reasoning settings"

BUDGET_CONFIG="$TMP_DIR/budget.json"
jq '.profiles.mixed.limits.maxOutputTokensPerModel = 64000 |
    .profiles.mixed.routes[2].effort = "high" |
    .profiles.mixed.routes[3].maxOutputTokens = 2000' "$CONFIG" > "$BUDGET_CONFIG"
budget_check="$("${RUN_ENV[@]}" "$HELPER" check --config "$BUDGET_CONFIG" --panel mixed --prompt-file "$PROMPT")"
jq -e '
  .openrouter.maxOutputTokensTotal == 66000 and
  (.routes[] | select(.id == "qwen-a") |
    .effectiveEffort == "high" and .effortSource == "panel" and
    .effectiveMaxOutputTokens == 64000 and .outputTokensSource == "profile") and
  (.routes[] | select(.id == "qwen-b") |
    .effectiveEffort == "native-default" and .effectiveMaxOutputTokens == 2000 and .outputTokensSource == "route")
' <<< "$budget_check" >/dev/null || fail "budget/effort check provenance was incorrect"
budget_panel_sha="$(jq -r '.panelSha256' <<< "$budget_check")"
budget_subset_sha="$(jq -r '.openrouterSha256' <<< "$budget_check")"
budget_prompt_sha="$(jq -r '.promptSha256' <<< "$budget_check")"
BUDGET_ARGS=(--config "$BUDGET_CONFIG" --panel mixed --prompt-file "$PROMPT"
  --panel-sha256 "$budget_panel_sha" --openrouter-sha256 "$budget_subset_sha" --prompt-sha256 "$budget_prompt_sha")
: > "$REQUEST_LOG"
: > "$CURL_LOG"
"${RUN_ENV[@]}" "$HELPER" run-openrouter --confirmed "${BUDGET_ARGS[@]}" > "$TMP_DIR/budget-results.json"
jq -se '
  length == 2 and
  (map(select(.model == "qwen/model-a")) | .[0].max_tokens == 64000 and .[0].reasoning == {effort:"high"}) and
  (map(select(.model == "QWEN/model-b")) | .[0].max_tokens == 2000 and (.[0].hasReasoning | not))
' "$REQUEST_LOG" >/dev/null || fail "coordinator dropped approved request settings"
[[ "$(wc -l < "$CURL_LOG")" -eq 2 ]] || fail "coordinator retried budget routes"
: > "$CURL_LOG"
"${RUN_ENV[@]}" "$HELPER" decline-openrouter "${BUDGET_ARGS[@]}" > "$TMP_DIR/budget-declined.json"
for file in "$TMP_DIR/budget-results.json" "$TMP_DIR/budget-declined.json"; do
  jq -e '.[0].effectiveEffort == "high" and .[0].effortSource == "panel" and
    .[0].effectiveMaxOutputTokens == 64000 and .[1].effectiveMaxOutputTokens == 2000' "$file" \
    >/dev/null || fail "run/decline lost approved effort or budget provenance"
done
for mutation in '.profiles.mixed.routes[2].effort = "low"' '.profiles.mixed.routes[3].maxOutputTokens = 1000'; do
  jq "$mutation" "$BUDGET_CONFIG" > "$TMP_DIR/changed-budget.json"
  changed_check="$("${RUN_ENV[@]}" "$HELPER" check --config "$TMP_DIR/changed-budget.json" --panel mixed --prompt-file "$PROMPT")"
  [[ "$(jq -r '.panelSha256' <<< "$changed_check")" != "$budget_panel_sha" ]] || fail "panel did not bind effort/budget"
  [[ "$(jq -r '.openrouterSha256' <<< "$changed_check")" != "$budget_subset_sha" ]] || fail "subset did not bind effort/budget"
  expect_failure 'panel changed since check' "${RUN_ENV[@]}" "$HELPER" run-openrouter --confirmed \
    "${BUDGET_ARGS[@]}" --config "$TMP_DIR/changed-budget.json"
done
jq '.profiles.mixed.limits.maxOutputTokensPerModel = 128000' "$BUDGET_CONFIG" > "$TMP_DIR/ceiling.json"
ceiling_check="$("${RUN_ENV[@]}" "$HELPER" check --config "$TMP_DIR/ceiling.json" --panel mixed)"
jq -e '.routes[] | select(.id == "qwen-a") | .effectiveMaxOutputTokens == 128000' \
  <<< "$ceiling_check" >/dev/null || fail "128000-token ceiling was rejected"
for value in '0' '-1' '128001' '1.5' '"64000"' 'null' 'true'; do
  for field in '.profiles.mixed.limits.maxOutputTokensPerModel' '.profiles.mixed.routes[2].maxOutputTokens'; do
    jq "$field = $value" "$BUDGET_CONFIG" > "$TMP_DIR/invalid-budget.json"
    expect_failure 'panel routes or limits are invalid' "${RUN_ENV[@]}" "$HELPER" check \
      --config "$TMP_DIR/invalid-budget.json" --panel mixed
  done
done
jq '.profiles.mixed.routes[2].maxOutputTokens = 101' "$CONFIG" > "$TMP_DIR/invalid-budget.json"
expect_failure 'panel routes or limits are invalid' "${RUN_ENV[@]}" "$HELPER" check --config "$TMP_DIR/invalid-budget.json" --panel mixed
jq '.profiles.mixed.routes[0].maxOutputTokens = 10' "$CONFIG" > "$TMP_DIR/invalid-budget.json"
expect_failure 'panel routes or limits are invalid' "${RUN_ENV[@]}" "$HELPER" check --config "$TMP_DIR/invalid-budget.json" --panel mixed
for value in '"ultra"' 'null' '1' '[]' 'false'; do
  jq ".profiles.mixed.routes[2].effort = $value" "$CONFIG" > "$TMP_DIR/invalid-budget.json"
  expect_failure 'panel routes or limits are invalid' "${RUN_ENV[@]}" "$HELPER" check --config "$TMP_DIR/invalid-budget.json" --panel mixed
done
for effort in none minimal low medium high xhigh max; do
  override_check="$("${RUN_ENV[@]}" "$HELPER" check --config "$BUDGET_CONFIG" --panel mixed --route-effort "qwen-a=$effort")"
  jq -e --arg effort "$effort" '.routes[] | select(.id == "qwen-a") |
    .effectiveEffort == $effort and .effortSource == "override"' <<< "$override_check" \
    >/dev/null || fail "OpenRouter effort override provenance lost"
done
[[ ! -s "$CURL_LOG" ]] || fail "rejected/declined budget run invoked curl"
expect_failure 'unsupported OpenRouter effort' "${RUN_ENV[@]}" "$HELPER" check \
  --config "$BUDGET_CONFIG" --panel mixed --route-effort qwen-a=ultra
expect_failure 'panel changed since check' "${RUN_ENV[@]}" "$HELPER" run-openrouter --confirmed \
  "${BUDGET_ARGS[@]}" --route-effort qwen-a=low
: > "$REQUEST_LOG"
override_check="$("${RUN_ENV[@]}" "$HELPER" check --config "$BUDGET_CONFIG" --panel mixed \
  --prompt-file "$PROMPT" --route-effort qwen-a=low)"
"${RUN_ENV[@]}" "$HELPER" run-openrouter --confirmed --config "$BUDGET_CONFIG" --panel mixed \
  --prompt-file "$PROMPT" --route-effort qwen-a=low \
  --panel-sha256 "$(jq -r '.panelSha256' <<< "$override_check")" \
  --openrouter-sha256 "$(jq -r '.openrouterSha256' <<< "$override_check")" \
  --prompt-sha256 "$budget_prompt_sha" > "$TMP_DIR/override-budget-results.json"
jq -se 'map(select(.model == "qwen/model-a")) | length == 1 and
  .[0].max_tokens == 64000 and .[0].reasoning == {effort:"low"}' "$REQUEST_LOG" \
  >/dev/null || fail "approved effort override was not sent"
jq -e '.[0].effectiveEffort == "low" and .[0].effortSource == "override"' \
  "$TMP_DIR/override-budget-results.json" >/dev/null || fail "override result provenance was reset"
printf '%s\n' "$override_check" > "$TMP_DIR/override-budget-check.json"
"$HELPER" evaluate --policy quorum --check-file "$TMP_DIR/override-budget-check.json" \
  --results-file "$TMP_DIR/override-budget-results.json" > "$TMP_DIR/override-budget-eval.json"
jq -e '.results[] | select(.id == "qwen-a") | .effectiveEffort == "low" and
  .effortSource == "override" and .effectiveMaxOutputTokens == 64000' "$TMP_DIR/override-budget-eval.json" \
  >/dev/null || fail "evaluation lost effort/budget provenance"
# Legacy entries must survive both normalization and the helper projection.
jq '.profiles.legacy.models[0] += {effort:"high",maxOutputTokens:80}' "$CONFIG" > "$TMP_DIR/legacy-budget.json"
legacy_budget_check="$("${RUN_ENV[@]}" "$HELPER" check --config "$TMP_DIR/legacy-budget.json" --panel legacy --prompt-file "$PROMPT")"
: > "$REQUEST_LOG"
"${RUN_ENV[@]}" "$HELPER" run-openrouter --confirmed --config "$TMP_DIR/legacy-budget.json" --panel legacy \
  --prompt-file "$PROMPT" --panel-sha256 "$(jq -r '.panelSha256' <<< "$legacy_budget_check")" \
  --openrouter-sha256 "$(jq -r '.openrouterSha256' <<< "$legacy_budget_check")" \
  --prompt-sha256 "$(jq -r '.promptSha256' <<< "$legacy_budget_check")" > "$TMP_DIR/legacy-budget-results.json"
jq -se 'map(select(.model == "qwen/legacy-a")) | length == 1 and
  .[0].max_tokens == 80 and .[0].reasoning == {effort:"high"}' "$REQUEST_LOG" \
  >/dev/null || fail "legacy reasoning/budget was dropped"
# Workspace-disabled routes: still counted for quorum, never invoked, bound into digests.
POLICY_WORKSPACE="$TMP_DIR/policy-workspace"
POLICY_OUTSIDE="$TMP_DIR/policy-outside"
POLICY_FILE="$TMP_DIR/home/.agents/disabled-models.json"
mkdir -p "$POLICY_WORKSPACE/member" "$POLICY_OUTSIDE" "$TMP_DIR/home/.agents"
write_policy() {
  jq -n --arg root "$POLICY_WORKSPACE" --argjson agents "$1" '{version:1, rules:[{id:"work", roots:[$root],
    agents:$agents, models:["openrouter/qwen/model-a"], reason:"not approved here"}]}' > "$POLICY_FILE"
}
panel_in() {
  local directory="$1"
  shift
  (cd "$directory" && "${RUN_ENV[@]}" "$HELPER" "$@")
}
write_policy '["codex"]'
policy_check="$(panel_in "$POLICY_WORKSPACE/member" check --config "$CONFIG" --panel mixed --prompt-file "$PROMPT")"
jq -e '
  .quorum == 2 and .consensusQuorum == 3 and .disabledModels.matchedRules == ["work"] and
  ([.policyDeniedRoutes[].id] == ["codex-main", "qwen-a"]) and
  (.policyDeniedRoutes[0].policyReasons == ["work: not approved here"]) and
  ([.routes[] | select(.availability == "disabled-by-policy") | .id] == ["codex-main", "qwen-a"]) and
  ([.localRoutes[].id] == ["claude-main"]) and ([.openrouterRoutes[].id] == ["qwen-b"]) and
  .openrouter.requestCount == 1
' <<< "$policy_check" >/dev/null || fail "policy-denied routes were not reported or excluded: $policy_check"
outside_check="$(panel_in "$POLICY_OUTSIDE" check --config "$CONFIG" --panel mixed --prompt-file "$PROMPT")"
jq -e '.policyDeniedRoutes == [] and .disabledModels.matchedRules == [] and (.localRoutes | length) == 2' \
  <<< "$outside_check" >/dev/null || fail "policy applied outside its roots"
[[ "$(jq -r '.panelSha256' <<< "$outside_check")" != "$(jq -r '.panelSha256' <<< "$policy_check")" ]] || \
  fail "panel digest does not bind policy denials"
policy_args=(--config "$CONFIG" --panel mixed --prompt-file "$PROMPT"
  --panel-sha256 "$(jq -r '.panelSha256' <<< "$policy_check")"
  --prompt-sha256 "$(jq -r '.promptSha256' <<< "$policy_check")")
: > "$AGENT_LOG"
panel_in "$POLICY_WORKSPACE" run-local "${policy_args[@]}" > "$TMP_DIR/policy-local.json"
[[ "$(cut -d'|' -f1 "$AGENT_LOG")" == "claude" ]] || fail "policy-denied local route was invoked"
: > "$REQUEST_LOG"
panel_in "$POLICY_WORKSPACE" run-openrouter --confirmed "${policy_args[@]}" \
  --openrouter-sha256 "$(jq -r '.openrouterSha256' <<< "$policy_check")" > "$TMP_DIR/policy-openrouter.json"
jq -se 'map(.model) == ["QWEN/model-b"]' "$REQUEST_LOG" >/dev/null || fail "policy-denied OpenRouter route was requested"
printf '%s\n' "$policy_check" > "$TMP_DIR/policy-check.json"
"$HELPER" evaluate --policy consensus --check-file "$TMP_DIR/policy-check.json" \
  --results-file "$TMP_DIR/policy-local.json" --results-file "$TMP_DIR/policy-openrouter.json" > "$TMP_DIR/policy-eval.json"
jq -e '
  ([.results[] | select(.status == "disabled-by-policy") | .id] == ["codex-main", "qwen-a"]) and
  ([.unavailableRoutes[].id] == ["codex-main", "qwen-a"]) and
  (.results[] | select(.id == "codex-main") | .error | contains("work: not approved here")) and
  .quorumRequired == 2 and .successfulRouteCount == 2 and .quorumMet and
  .consensusQuorumRequired == 3 and (.consensusEligible | not)
' "$TMP_DIR/policy-eval.json" >/dev/null || fail "evaluation lowered thresholds or hid policy denials"
write_policy '["codex", "claude"]'
expect_failure 'panel changed since check' panel_in "$POLICY_WORKSPACE" run-local "${policy_args[@]}"
printf '%s' '{' > "$POLICY_FILE"
expect_failure 'disabled-model policy' panel_in "$POLICY_WORKSPACE" check --config "$CONFIG" --panel mixed
expect_failure 'malformed JSON; no panel routes run' panel_in "$POLICY_WORKSPACE" run-local "${policy_args[@]}"
[[ "$(wc -l < "$AGENT_LOG")" -eq 1 ]] || fail "changed or invalid policy still invoked routes"
rm -f "$POLICY_FILE"

# Opt-in sampling: chosen once per seed from eligible routes, bound into every digest.
SAMPLE_CONFIG="$TMP_DIR/sample.json"
jq '.profiles.pool = {
  quorum: 2, consensusQuorum: 2,
  routes: [
    {id:"claude-a",kind:"local",agent:"claude",model:"fable",effort:"high",role:"reasoning"},
    {id:"claude-b",kind:"local",agent:"claude",model:"opus",role:"critique"},
    {id:"codex-a",kind:"local",agent:"codex",role:"verification"},
    {id:"qwen-a",kind:"openrouter",model:"openrouter/qwen/model-a",vendor:"Qwen",effort:"low",maxOutputTokens:50,role:"verification"},
    {id:"grok",kind:"openrouter",model:"openrouter/x-ai/grok",vendor:"xAI",role:"adversarial"},
    {id:"gemini-off",kind:"local",agent:"gemini",enabled:false,role:"off"}
  ],
  limits:{maxParallel:4,maxPromptBytes:4096,maxOutputTokensPerModel:100,defaultTimeoutSeconds:5}
}' "$CONFIG" > "$SAMPLE_CONFIG"
sample_check() {
  "${RUN_ENV[@]}" "$HELPER" check --config "$SAMPLE_CONFIG" --panel pool --prompt-file "$PROMPT" "$@"
}

unsampled="$(sample_check)"
jq -e '.sampling == null and (.routes | length) == 6' <<< "$unsampled" >/dev/null || \
  fail "unsampled panel changed shape"
sampled_one="$(sample_check --sample 2 --sample-seed fixed-seed)"
sampled_two="$(sample_check --sample 2 --sample-seed fixed-seed)"
[[ "$(jq -c '[.sampling.selected, .panelSha256]' <<< "$sampled_one")" == \
   "$(jq -c '[.sampling.selected, .panelSha256]' <<< "$sampled_two")" ]] || fail "same seed chose a different sample"
jq -e '
  .sampling.method == "sha256-rank-v1" and .sampling.count == 2 and .sampling.seed == "fixed-seed" and
  (.sampling.selected | length) == 2 and [.routes[].id] == .sampling.selected and
  ([.routes[].provider] | unique | length) == 2 and (.sampling.sameProviderFill | not) and
  .sampling.pool == ["claude-a","claude-b","codex-a","qwen-a","grok"] and
  .sampling.ineligible == [{"id":"gemini-off","provider":"google","reason":"disabled"}] and
  .quorum == 2 and .consensusQuorum == 2 and .policyDeniedRoutes == []
' <<< "$sampled_one" >/dev/null || fail "sampled check was not bounded and distinct: $sampled_one"
[[ "$(jq -r .panelSha256 <<< "$sampled_one")" != "$(jq -r .panelSha256 <<< "$unsampled")" ]] || \
  fail "panel digest does not bind the sample"
for seed in seed-1 seed-2 seed-3 seed-4 seed-5 seed-6; do
  jq -e --argjson original "$unsampled" '
    . as $check |
    all(.routes[]; . as $route | ($original.routes[] | select(.id == $route.id)) as $base |
      [$route | .effectiveModel, .effectiveEffort, .effectiveMaxOutputTokens, .role, .consentPolicy] ==
      [$base | .effectiveModel, .effectiveEffort, .effectiveMaxOutputTokens, .role, .consentPolicy]) and
    ([.routes[].id] | unique | length) == 4 and ([.routes[].provider] | unique | length) == 4
  ' <<< "$(sample_check --sample 4 --sample-seed "$seed")" >/dev/null || \
    fail "sample $seed changed route settings, duplicated identities or skipped a distinct provider"
done
jq -e '(.sampling.selected | length) == 5 and .sampling.sameProviderFill and .quorum == 5 and .consensusQuorum == 4' \
  <<< "$(sample_check --sample 5 --sample-seed fill)" >/dev/null || fail "same-provider fill was not disclosed"
jq -e '.quorum == 1 and .consensusQuorum == 1' <<< "$(sample_check --sample 3 --sample-seed q --sample-quorum 1)" \
  >/dev/null || fail "explicit sample quorum was not applied"

independent="$(sample_check --sample 3 --sample-seed any --exclude-provider anthropic)"
jq -e '
  .sampling.selected == ["codex-a","qwen-a","grok"] and .sampling.excludedProviders == ["anthropic"] and
  ([.sampling.ineligible[] | select(.reason == "excluded-provider") | .id] == ["claude-a","claude-b"]) and
  [.localRoutes[].id] == ["codex-a"] and [.openrouterRoutes[].id] == ["qwen-a","grok"]
' <<< "$independent" >/dev/null || fail "excluded originating provider was sampled: $independent"
expect_failure 'sample of 4 needs 4 eligible routes' sample_check --sample 4 --sample-seed x --exclude-provider anthropic
for invalid in 0 9 two; do
  expect_failure '--sample must be an integer from 1 to 8' sample_check --sample "$invalid"
done
expect_failure '--sample-quorum must be an integer from 1 to the sample count' \
  sample_check --sample 2 --sample-quorum 3
expect_failure '--sample-seed must be' sample_check --sample 2 --sample-seed 'bad seed'
expect_failure '--exclude-provider must be' sample_check --sample 2 --exclude-provider Anthropic
expect_failure 'require --sample' sample_check --sample-seed lonely
expect_failure 'require --sample' sample_check --exclude-provider openai

generated="$(sample_check --sample 1)"
jq -e '.sampling.seed | test("^[a-f0-9]{16}$")' <<< "$generated" >/dev/null || fail "check did not report a generated seed"

sample_args=(--config "$SAMPLE_CONFIG" --panel pool --prompt-file "$PROMPT" --sample 3 --exclude-provider anthropic
  --panel-sha256 "$(jq -r .panelSha256 <<< "$independent")" --prompt-sha256 "$(jq -r .promptSha256 <<< "$independent")")
expect_failure 'requires the --sample-seed reported by check' "${RUN_ENV[@]}" "$HELPER" run-local "${sample_args[@]}"
expect_failure 'panel changed since check' "${RUN_ENV[@]}" "$HELPER" run-local "${sample_args[@]}" --sample-seed other
RESHAPED_POOL_CONFIG="$TMP_DIR/reshaped-pool.json"
jq '.profiles.pool.routes[0].enabled = false' "$SAMPLE_CONFIG" > "$RESHAPED_POOL_CONFIG"
expect_failure 'panel changed since check' "${RUN_ENV[@]}" "$HELPER" run-local "${sample_args[@]}" \
  --sample-seed any --config "$RESHAPED_POOL_CONFIG"
: > "$AGENT_LOG"
printf 'fail' > "$TMP_DIR/home/fake-agent-mode-codex"
"${RUN_ENV[@]}" "$HELPER" run-local "${sample_args[@]}" --sample-seed any > "$TMP_DIR/sample-local.json"
rm -f "$TMP_DIR/home/fake-agent-mode-codex"
[[ "$(cut -d'|' -f1 "$AGENT_LOG")" == "codex" ]] || fail "sampling ran an unselected local route"
jq -e '.openrouter.consentRequired and .openrouter.requestCount == 2' <<< "$independent" >/dev/null || \
  fail "sampling hid metered consent"
: > "$CURL_LOG"
expect_failure 'configured consent does not authorize every OpenRouter route' "${RUN_ENV[@]}" "$HELPER" \
  run-openrouter --configured-consent "${sample_args[@]}" --sample-seed any \
  --openrouter-sha256 "$(jq -r .openrouterSha256 <<< "$independent")"
[[ ! -s "$CURL_LOG" ]] || fail "sampled ask-policy routes ran without fresh consent"
: > "$REQUEST_LOG"
"${RUN_ENV[@]}" "$HELPER" run-openrouter --confirmed "${sample_args[@]}" --sample-seed any \
  --openrouter-sha256 "$(jq -r .openrouterSha256 <<< "$independent")" > "$TMP_DIR/sample-openrouter.json"
jq -se 'map(.model) | sort == ["qwen/model-a","x-ai/grok"]' "$REQUEST_LOG" >/dev/null || \
  fail "sampled OpenRouter subset was not exact"
printf '%s\n' "$independent" > "$TMP_DIR/sample-check.json"
"$HELPER" evaluate --policy consensus --check-file "$TMP_DIR/sample-check.json" \
  --results-file "$TMP_DIR/sample-local.json" --results-file "$TMP_DIR/sample-openrouter.json" > "$TMP_DIR/sample-eval.json"
jq -e '
  .sampling.selected == ["codex-a","qwen-a","grok"] and [.results[].id] == ["codex-a","qwen-a","grok"] and
  (.results[0].status == "error") and .successfulRouteCount == 2 and .quorumRequired == 3 and
  (.quorumMet | not) and (.consensusEligible | not)
' "$TMP_DIR/sample-eval.json" >/dev/null || fail "failed sampled route was replaced or lowered quorum"

single="$(sample_check --sample 1 --sample-seed solo --exclude-provider anthropic --exclude-provider qwen --exclude-provider x-ai)"
single_args=(--config "$SAMPLE_CONFIG" --panel pool --prompt-file "$PROMPT" --sample 1 --sample-seed solo
  --exclude-provider anthropic --exclude-provider qwen --exclude-provider x-ai
  --panel-sha256 "$(jq -r .panelSha256 <<< "$single")" --prompt-sha256 "$(jq -r .promptSha256 <<< "$single")")
"${RUN_ENV[@]}" "$HELPER" run-local "${single_args[@]}" > "$TMP_DIR/single-local.json"
printf '%s\n' "$single" > "$TMP_DIR/single-check.json"
"$HELPER" evaluate --policy consensus --check-file "$TMP_DIR/single-check.json" \
  --results-file "$TMP_DIR/single-local.json" > "$TMP_DIR/single-eval.json"
jq -e '.quorumMet and .successfulProviderCount == 1 and (.consensusEligible | not)' "$TMP_DIR/single-eval.json" \
  >/dev/null || fail "one sampled opinion was treated as consensus"

write_policy '["codex"]'
denied_sample="$(cd "$POLICY_WORKSPACE" && sample_check --sample 3 --sample-seed any)"
jq -e '
  ([.sampling.ineligible[] | select(.reason == "disabled-by-policy") | .id] == ["codex-a","qwen-a"]) and
  all(.sampling.selected[]; . != "codex-a" and . != "qwen-a")
' <<< "$denied_sample" >/dev/null || fail "policy-denied routes entered the sample pool"
expect_failure 'sample of 4 needs 4 eligible routes' bash -c 'cd "$1" && shift && "$@"' _ "$POLICY_WORKSPACE" \
  "${RUN_ENV[@]}" "$HELPER" check --config "$SAMPLE_CONFIG" --panel pool --sample 4
rm -f "$POLICY_FILE"

# Caller-file scratch: private, fixed shape under TMPDIR; cleanup refuses everything else.
SCRATCH_ROOT="$TMP_DIR/scratch-root"
mkdir -p "$SCRATCH_ROOT/nested"
scratch="$(TMPDIR="$SCRATCH_ROOT/" "$HELPER" scratch)"
[[ "$scratch" =~ ^"$SCRATCH_ROOT"/second-opinion\.[A-Za-z0-9]{10}$ ]] || fail "unexpected scratch path: $scratch"
[[ -n "$(find "$scratch" -maxdepth 0 -perm 700)" ]] || fail "scratch directory is not private"
printf 'prompt' > "$scratch/prompt.md"
expect_failure 'takes no arguments' env TMPDIR="$SCRATCH_ROOT" "$HELPER" scratch extra
expect_failure 'must be an absolute path' env TMPDIR=relative "$HELPER" scratch
expect_failure 'exactly one scratch directory' env TMPDIR="$SCRATCH_ROOT" "$HELPER" cleanup
mkdir "$SCRATCH_ROOT/nested/second-opinion.ABCDEFGHIJ" "$SCRATCH_ROOT/other.ABCDEFGHIJ"
for refused in "$SCRATCH_ROOT" "$SCRATCH_ROOT/other.ABCDEFGHIJ" "$SCRATCH_ROOT/nested/second-opinion.ABCDEFGHIJ" \
  "$SCRATCH_ROOT/nested/../second-opinion.ABCDEFGHIJ" "$SCRATCH_ROOT/second-opinion.SHORT" \
  "second-opinion.ABCDEFGHIJ" "$TMP_DIR/home"; do
  expect_failure 'not a second-opinion scratch directory' env TMPDIR="$SCRATCH_ROOT" "$HELPER" cleanup "$refused"
done
[[ -d "$SCRATCH_ROOT/nested/second-opinion.ABCDEFGHIJ" && -d "$SCRATCH_ROOT/other.ABCDEFGHIJ" ]] || \
  fail "cleanup removed a refused directory"
ln -s "$TMP_DIR/home" "$SCRATCH_ROOT/second-opinion.LINKLINKLI"
: > "$SCRATCH_ROOT/second-opinion.FILEFILEFI"
for refused in "$SCRATCH_ROOT/second-opinion.LINKLINKLI" "$SCRATCH_ROOT/second-opinion.FILEFILEFI"; do
  expect_failure 'not a directory owned by the current user' env TMPDIR="$SCRATCH_ROOT" "$HELPER" cleanup "$refused"
done
[[ -d "$TMP_DIR/home" && -L "$SCRATCH_ROOT/second-opinion.LINKLINKLI" ]] || fail "cleanup followed or removed a symlink"
TMPDIR="$SCRATCH_ROOT" "$HELPER" cleanup "$scratch/" || fail "cleanup refused its own scratch directory"
[[ ! -e "$scratch" ]] || fail "cleanup left the scratch directory behind"
TMPDIR="$SCRATCH_ROOT" "$HELPER" cleanup "$scratch" || fail "repeated cleanup was not a no-op"

# check-config: every profile goes through check itself; nothing is ever launched or requested.
config_check_fails() {
  local expected="$1"
  shift
  if CONFIG_CHECK_JSON="$("$@" 2> "$ERROR_LOG")"; then
    fail "check-config unexpectedly succeeded: $*"
  fi
  grep -Fq -- "$expected" "$ERROR_LOG" || {
    cat "$ERROR_LOG" >&2
    fail "missing expected error: $expected"
  }
}
VALID_CONFIG="$TMP_DIR/valid-config.json"
jq 'del(.profiles["invalid-gemini-effort"])' "$CONFIG" > "$VALID_CONFIG"
: > "$AGENT_LOG"
: > "$CURL_LOG"
valid_config_json="$("${RUN_ENV[@]}" "$HELPER" check-config --config "$VALID_CONFIG")" || \
  fail "valid config was rejected"
jq -e --arg config "$VALID_CONFIG" '
  .ok and .config == $config and .invalidProfiles == [] and .orphanedModelPolicies == [] and
  ([.profiles[] | {(.panel): .status}] | add) == {
    "legacy":"valid","allowed":"valid","mixed":"valid","same-provider-quorum":"valid",
    "toggled":"valid","disabled-profile":"disabled","missing-gemini":"valid"
  } and
  (.profiles[] | select(.panel == "disabled-profile") |
    .thresholds.enabledRoutes == 1 and .thresholds.runnableRoutes == 0 and (.thresholds.quorumReachable | not)) and
  (.profiles[] | select(.panel == "legacy") | .legacy and .source == "config") and
  (.profiles[] | select(.panel == "allowed") | .routes[0] |
    .consentBasis == "configured" and .availability == "configured-allow") and
  (.profiles[] | select(.panel == "toggled") |
    .thresholds.enabledRoutes == 2 and .thresholds.enabledProviders == 2 and
    (.routes[] | select(.id == "toggled-codex") | .enabled == false and .availability == "disabled"))
' <<< "$valid_config_json" >/dev/null || fail "valid config report was incorrect: $valid_config_json"
jq -e '
  .profiles[] | select(.panel == "mixed") |
  [.routes[].role] == ["reasoning","independent review","independent review","corroboration"] and
  .thresholds == {
    quorum: 2, enabledRoutes: 4, runnableRoutes: 4, quorumReachable: true,
    consensusQuorum: 3, enabledProviders: 3, runnableProviders: 3, consensusReachable: true
  } and
  (.routes[] | select(.id == "claude-main") |
    .kind == "local" and .agent == "claude" and .provider == "anthropic" and .enabled and
    .effectiveModel == "fable" and .effectiveEffort == "high" and .effectiveMaxOutputTokens == null and
    .availability == "installed (auth-unverified)" and .consentBasis == null) and
  (.routes[] | select(.id == "qwen-a") |
    .kind == "openrouter" and .provider == "qwen" and .effectiveModel == "openrouter/qwen/model-a" and
    .effectiveMaxOutputTokens == 100 and .availability == "requires-consent" and
    .consentBasis == "confirmation-required")
' <<< "$valid_config_json" >/dev/null || fail "route table or thresholds were incorrect: $valid_config_json"

config_check_fails 'invalid profiles: invalid-gemini-effort' \
  "${RUN_ENV[@]}" "$HELPER" check-config --config "$CONFIG"
jq -e '
  (.ok | not) and .invalidProfiles == ["invalid-gemini-effort"] and
  (.profiles[] | select(.panel == "invalid-gemini-effort") |
    .status == "invalid" and (.error | startswith("panel routes or limits are invalid"))) and
  (.profiles[] | select(.panel == "mixed") | .status == "valid")
' <<< "$CONFIG_CHECK_JSON" >/dev/null || fail "invalid profile was not isolated: $CONFIG_CHECK_JSON"

ORPHAN_CONFIG="$TMP_DIR/orphan-config.json"
jq '.modelPolicies["openrouter/gone/model"] = {metered:true, consent:"allow"} |
  .modelPolicies["openrouter/qwen/toggled"] = {metered:true, consent:"ask"}' "$VALID_CONFIG" > "$ORPHAN_CONFIG"
orphan_json="$("${RUN_ENV[@]}" "$HELPER" check-config --config "$ORPHAN_CONFIG" --panel mixed)" || \
  fail "an orphaned policy must not fail the config"
jq -e '.ok and [.profiles[].panel] == ["mixed"] and
  .orphanedModelPolicies == [{"model":"openrouter/gone/model","consent":"allow"}]' \
  <<< "$orphan_json" >/dev/null || fail "orphaned policy was not reported: $orphan_json"

config_check_fails 'invalid profiles: toggled' \
  "${RUN_ENV[@]}" "$HELPER" check-config --config "$TOO_HIGH_CONSENSUS_CONFIG" --panel toggled
jq -e '.invalidProfiles == ["toggled"] and (.profiles | length) == 1 and
  (.profiles[0].error | contains("consensusQuorum must be an integer between 1 and the enabled unique provider count (2)"))' \
  <<< "$CONFIG_CHECK_JSON" >/dev/null || fail "infeasible consensusQuorum was not reported: $CONFIG_CHECK_JSON"

unreachable_json="$("${NO_GEMINI_ENV[@]}" "$HELPER" check-config --config "$VALID_CONFIG" --panel missing-gemini)" || \
  fail "an unavailable CLI must not fail the config"
jq -e '.ok and (.profiles[0] | .status == "valid" and .routes[0].availability == "unavailable" and
  .thresholds.runnableRoutes == 0 and (.thresholds.quorumReachable | not) and
  (.thresholds.consensusReachable | not))' <<< "$unreachable_json" >/dev/null || \
  fail "unreachable quorum was not reported: $unreachable_json"

write_policy '["codex"]'
denied_json="$(panel_in "$POLICY_WORKSPACE" check-config --config "$VALID_CONFIG" --panel mixed)" || \
  fail "policy denials must not fail the config"
rm -f "$POLICY_FILE"
jq -e '.profiles[0] |
  ([.routes[] | select(.availability == "disabled-by-policy") | .id] == ["codex-main","qwen-a"]) and
  (.routes[] | select(.id == "codex-main") | .policyReasons == ["work: not approved here"]) and
  .thresholds.runnableRoutes == 2 and .thresholds.quorumReachable and
  .thresholds.runnableProviders == 2 and (.thresholds.consensusReachable | not)' \
  <<< "$denied_json" >/dev/null || fail "policy denials were not reported: $denied_json"

built_in_json="$("${RUN_ENV[@]}" "$HELPER" check-config --config "$TMP_DIR/absent.json" --panel focused)" || \
  fail "built-in focused needs no config file"
jq -e '.ok and .profiles[0].source == "built-in" and .orphanedModelPolicies == []' \
  <<< "$built_in_json" >/dev/null || fail "built-in profile was not reported: $built_in_json"
config_check_fails 'invalid profiles: nope' "${RUN_ENV[@]}" "$HELPER" check-config --config "$VALID_CONFIG" --panel nope
jq -e '.profiles[0].error == "panel not found: nope"' <<< "$CONFIG_CHECK_JSON" >/dev/null || \
  fail "missing panel was not named: $CONFIG_CHECK_JSON"
expect_failure 'config file not found' "${RUN_ENV[@]}" "$HELPER" check-config --config "$TMP_DIR/absent.json"
expect_failure 'modelPolicies must map exact OpenRouter model IDs' "${RUN_ENV[@]}" "$HELPER" check-config \
  --config "$INVALID_POLICY_CONFIG"
expect_failure 'unknown check-config argument: --prompt-file' "${RUN_ENV[@]}" "$HELPER" check-config \
  --config "$VALID_CONFIG" --prompt-file "$PROMPT"
EDGE_CONFIG="$TMP_DIR/edge-config.json"
jq '.profiles = {
  focused: null,
  "disabled bad": (.profiles["invalid-gemini-effort"] + {enabled: false}),
  "line\nbreak": .profiles.legacy
}' "$CONFIG" > "$EDGE_CONFIG"
config_check_fails 'invalid profiles: focused, "disabled bad"' \
  "${RUN_ENV[@]}" "$HELPER" check-config --config "$EDGE_CONFIG"
jq -e '.invalidProfiles == ["focused", "disabled bad"] and
  (.profiles[2] | .panel == "line\nbreak" and .status == "valid")' \
  <<< "$CONFIG_CHECK_JSON" >/dev/null || fail "not all configured entries were checked"

KEYRING_LOG="$TMP_DIR/keyring.log"
printf '#!/usr/bin/env bash\nprintf "called" > "$KEYRING_LOG"\n' > "$TMP_DIR/bin/secret-api-key"
chmod +x "$TMP_DIR/bin/secret-api-key"
keyring_json="$("${RUN_ENV[@]}" OPENROUTER_API_KEY= SECRET_API_KEY_PROJECT=test KEYRING_LOG="$KEYRING_LOG" \
  "$HELPER" check-config --config "$VALID_CONFIG" --panel allowed)" || fail "offline keyring report failed"
jq -e '.profiles[0] | .openrouter.auth == "keyring-unchecked" and
  .routes[0].availability == "keyring-unchecked" and .routes[0].consentBasis == "configured"' \
  <<< "$keyring_json" >/dev/null || fail "offline keyring status was not reported"
[[ ! -e "$KEYRING_LOG" && ! -s "$AGENT_LOG" && ! -s "$CURL_LOG" ]] || \
  fail "check-config launched a credential lookup, reviewer or request"

printf '%s\n' 'review-panel tests passed'
