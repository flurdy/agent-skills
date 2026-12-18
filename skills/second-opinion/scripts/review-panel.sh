#!/usr/bin/env bash
# Resolve and execute configurable second-opinion review panels.
# OpenRouter requests remain delegated to the hardened openrouter-panel.sh helper.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly SCRIPT_DIR
readonly OPENROUTER_HELPER="$SCRIPT_DIR/openrouter-panel.sh"
readonly DEFAULT_CONFIG_PATH="${HOME}/.agents/second-opinion/config.json"
readonly DEFAULT_PANEL="premium"
readonly HARD_MAX_ROUTES=8
readonly HARD_MAX_PARALLEL=8
readonly HARD_MAX_PROMPT_BYTES=65536
readonly HARD_MAX_OUTPUT_TOKENS=128000
readonly HARD_MAX_LOCAL_OUTPUT_BYTES=65536
readonly HARD_MAX_TIMEOUT_SECONDS=1800

usage() {
  cat <<'USAGE'
Usage:
  review-panel.sh check [--panel NAME] [--config FILE] [--prompt-file FILE]
                        [--route-model ID=MODEL] [--route-effort ID=EFFORT]...
                        [--sample COUNT [--sample-seed SEED] [--sample-quorum N]
                         [--exclude-provider PROVIDER]...]
  review-panel.sh check-config [--panel NAME] [--config FILE]
  review-panel.sh run-local --prompt-file FILE --panel-sha256 DIGEST --prompt-sha256 DIGEST
                            [panel and route override options] [--timeout SECONDS]
  review-panel.sh run-openrouter (--confirmed|--configured-consent) --prompt-file FILE
                                 --panel-sha256 DIGEST --openrouter-sha256 DIGEST
                                 --prompt-sha256 DIGEST [panel and route override options]
                                 [--timeout SECONDS]
  review-panel.sh decline-openrouter --prompt-file FILE --panel-sha256 DIGEST
                                     --openrouter-sha256 DIGEST --prompt-sha256 DIGEST
                                     [panel and route override options]
  review-panel.sh evaluate --policy quorum|consensus --check-file FILE --results-file FILE...
  review-panel.sh scratch
  review-panel.sh cleanup DIRECTORY

Profiles live under version-1 config "profiles". A profile contains either legacy
OpenRouter "models" or policy-neutral "routes", never both. Profiles and routes may
be disabled; quorum counts enabled routes while optional consensusQuorum counts
unique providers. The default panel is premium and must be configured; it never falls
back to focused. Explicit --panel focused has a built-in when absent from config.
limits.maxParallel accepts 1-8 concurrent requests per batch.
Local response and error capture are bounded while streaming. OpenRouter effort is passed as
reasoning.effort; maxOutputTokens may lower the profile ceiling (up to 128,000).
Routes denied for the current directory by ~/.agents/disabled-models.json still count
towards thresholds but are never run; an invalid policy stops every command but evaluate.
--sample chooses COUNT routes once from the enabled, permitted and non-excluded routes,
preferring distinct providers. check reports the seed; later stages must repeat it and
every other sampling option unchanged. Sampled quorum defaults to COUNT.
check-config uses check's validator for every configured profile, or one, without a prompt and reports
each as valid, invalid or disabled, plus modelPolicies no profile references. It launches
no route and exits non-zero naming every invalid profile.
scratch prints a new private directory under $TMPDIR for caller files; cleanup removes
only such a directory.
USAGE
}

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || die "$1 is required"
}

load_openrouter_api_key() {
  [[ -z "${OPENROUTER_API_KEY:-}" ]] || return 0
  [[ -n "${SECRET_API_KEY_PROJECT:-}" ]] || return 0
  command -v secret-api-key >/dev/null 2>&1 || return 0
  OPENROUTER_API_KEY="$(secret-api-key lookup openrouter "$SECRET_API_KEY_PROJECT" 2>/dev/null || true)"
}

sha256_stream() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 | awk '{print $1}'
  elif command -v openssl >/dev/null 2>&1; then
    openssl dgst -sha256 | awk '{print $NF}'
  else
    return 1
  fi
}

sha256_file() {
  sha256_stream < "$1"
}

built_in_panel() {
  case "$1" in
    focused)
      cat <<'JSON'
{"quorum":2,"routes":[{"id":"claude","kind":"local","agent":"claude","role":"independent review"},{"id":"codex","kind":"local","agent":"codex","role":"independent review"}],"limits":{"maxParallel":2,"maxPromptBytes":65536,"maxOutputTokensPerModel":2000,"defaultTimeoutSeconds":600}}
JSON
      ;;
    *) return 1 ;;
  esac
}

parse_panel_options() {
  CONFIG_PATH="$DEFAULT_CONFIG_PATH"
  PANEL_NAME="$DEFAULT_PANEL"
  PROMPT_FILE=""
  ROUTE_MODELS=()
  ROUTE_EFFORTS=()
  SAMPLE_COUNT=""
  SAMPLE_SEED=""
  SAMPLE_QUORUM=""
  EXCLUDE_PROVIDERS=()
  REMAINING_ARGS=()

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --config)
        [[ $# -ge 2 ]] || die "--config requires a path"
        CONFIG_PATH="$2"
        shift 2
        ;;
      --panel)
        [[ $# -ge 2 ]] || die "--panel requires a name"
        PANEL_NAME="$2"
        shift 2
        ;;
      --prompt-file)
        [[ $# -ge 2 ]] || die "--prompt-file requires a path"
        PROMPT_FILE="$2"
        shift 2
        ;;
      --route-model)
        [[ $# -ge 2 ]] || die "--route-model requires ID=MODEL"
        ROUTE_MODELS+=("$2")
        shift 2
        ;;
      --route-effort)
        [[ $# -ge 2 ]] || die "--route-effort requires ID=EFFORT"
        ROUTE_EFFORTS+=("$2")
        shift 2
        ;;
      --sample)
        [[ $# -ge 2 ]] || die "--sample requires a count"
        SAMPLE_COUNT="$2"
        shift 2
        ;;
      --sample-seed)
        [[ $# -ge 2 ]] || die "--sample-seed requires a value"
        SAMPLE_SEED="$2"
        shift 2
        ;;
      --sample-quorum)
        [[ $# -ge 2 ]] || die "--sample-quorum requires a count"
        SAMPLE_QUORUM="$2"
        shift 2
        ;;
      --exclude-provider)
        [[ $# -ge 2 ]] || die "--exclude-provider requires a provider"
        EXCLUDE_PROVIDERS+=("$2")
        shift 2
        ;;
      *)
        REMAINING_ARGS+=("$1")
        shift
        ;;
    esac
  done
  validate_sampling_options
}

validate_sampling_options() {
  if [[ -z "$SAMPLE_COUNT" ]]; then
    [[ -z "$SAMPLE_SEED" && -z "$SAMPLE_QUORUM" && ${#EXCLUDE_PROVIDERS[@]} -eq 0 ]] || \
      die "--sample-seed, --sample-quorum and --exclude-provider require --sample"
    return 0
  fi
  [[ "$SAMPLE_COUNT" =~ ^[1-8]$ ]] || die "--sample must be an integer from 1 to $HARD_MAX_ROUTES"
  if [[ -n "$SAMPLE_QUORUM" ]]; then
    [[ "$SAMPLE_QUORUM" =~ ^[1-8]$ ]] && (( SAMPLE_QUORUM <= SAMPLE_COUNT )) || \
      die "--sample-quorum must be an integer from 1 to the sample count ($SAMPLE_COUNT)"
  fi
  [[ -z "$SAMPLE_SEED" || "$SAMPLE_SEED" =~ ^[A-Za-z0-9._-]{1,64}$ ]] || \
    die "--sample-seed must be 1-64 letters, digits, dots, underscores or hyphens"
  local provider
  for provider in "${EXCLUDE_PROVIDERS[@]}"; do
    [[ "$provider" =~ ^[a-z0-9][a-z0-9._-]{0,63}$ ]] || \
      die "--exclude-provider must be a lowercase provider such as anthropic, openai or google"
  done
}

generate_sample_seed() {
  od -An -N8 -tx1 /dev/urandom | tr -d ' \n'
}

load_config() {
  MODEL_POLICIES='{}'
  CONFIG_SNAPSHOT=''
  [[ -f "$CONFIG_PATH" ]] || return 0
  CONFIG_SNAPSHOT="$(cat -- "$CONFIG_PATH")"
  jq -es 'length == 1 and (.[0] | .version == 1 and (.profiles | type == "object"))' \
    <<< "$CONFIG_SNAPSHOT" >/dev/null 2>&1 || \
    die "config must be valid JSON with version 1 and a profiles object: $CONFIG_PATH"
  MODEL_POLICIES="$(jq -c 'if has("modelPolicies") then .modelPolicies else {} end' <<< "$CONFIG_SNAPSHOT")"
  jq -e '
    (type == "object") and
    all(to_entries[];
      (.key | test("^openrouter/~?[A-Za-z0-9][A-Za-z0-9._-]*/.+$")) and
      (.value | type == "object" and .metered == true and (.consent == "ask" or .consent == "allow"))
    )
  ' <<< "$MODEL_POLICIES" >/dev/null 2>&1 || \
    die "modelPolicies must map exact OpenRouter model IDs to {metered: true, consent: ask|allow}"
}

load_raw_profile() {
  local configured=""
  [[ "$1" == true ]] || load_config

  if [[ -n "$CONFIG_SNAPSHOT" ]]; then
    configured="$(jq -c --arg panel "$PANEL_NAME" '.profiles | select(has($panel)) | .[$panel]' <<< "$CONFIG_SNAPSHOT")"
  fi

  if [[ -n "$configured" ]]; then
    RAW_PROFILE="$configured"
    PROFILE_SOURCE="config"
    return
  fi
  RAW_PROFILE="$(built_in_panel "$PANEL_NAME")" || {
    [[ -n "$CONFIG_SNAPSHOT" ]] || die "config file not found: $CONFIG_PATH"
    die "panel not found: $PANEL_NAME"
  }
  PROFILE_SOURCE="built-in"
}

normalize_profile() {
  local audit="${1:-false}"
  load_raw_profile "$audit"

  if ! jq -e '
    (type == "object") and
    ((has("enabled") | not) or (.enabled | type == "boolean")) and
    (((.models | type == "array") and (has("routes") | not)) or
     ((.routes | type == "array") and (has("models") | not)))
  ' <<< "$RAW_PROFILE" >/dev/null 2>&1; then
    die "panel must contain exactly one of models or routes and an optional boolean enabled field"
  fi
  PANEL_ENABLED="$(jq -c '.enabled != false' <<< "$RAW_PROFILE")"
  [[ "$audit" == true || "$PANEL_ENABLED" == true ]] || die "panel is disabled: $PANEL_NAME"

  if jq -e 'has("models")' <<< "$RAW_PROFILE" >/dev/null; then
    if ! jq -e '
      (.models | length >= 1 and length <= 8) and
      all(.models[];
        (.model | type == "string" and test("^openrouter/~?[A-Za-z0-9][A-Za-z0-9._-]*/.+$")) and
        (.vendor | type == "string" and length > 0)
      )
    ' <<< "$RAW_PROFILE" >/dev/null 2>&1; then
      die "legacy models must contain 1-$HARD_MAX_ROUTES canonical OpenRouter entries"
    fi
    PANEL_JSON="$(jq -c '
      (.models | length) as $routes |
      {
        quorum: (.quorum // ([2, $routes] | min)),
        consensusQuorum,
        routes: [.models | to_entries[] | {
          id: ("openrouter-" + ((.key + 1) | tostring)),
          kind: "openrouter",
          enabled: true,
          model: .value.model,
          vendor: .value.vendor
        } + (.value | with_entries(select(.key == "role" or .key == "effort" or .key == "maxOutputTokens")))],
        limits: .limits
      }
    ' <<< "$RAW_PROFILE")"
    LEGACY_PROFILE=true
  else
    PANEL_JSON="$(jq -c '{quorum, consensusQuorum, routes, limits}' <<< "$RAW_PROFILE")"
    LEGACY_PROFILE=false
  fi

  validate_and_apply_overrides
}

validate_limits_and_routes() {
  if ! jq -e \
    --argjson max_routes "$HARD_MAX_ROUTES" \
    --argjson max_parallel "$HARD_MAX_PARALLEL" \
    --argjson max_prompt "$HARD_MAX_PROMPT_BYTES" \
    --argjson max_output "$HARD_MAX_OUTPUT_TOKENS" \
    --argjson max_timeout "$HARD_MAX_TIMEOUT_SECONDS" '
    .limits.maxOutputTokensPerModel as $output_ceiling |
    (.routes | type == "array" and length >= 1 and length <= $max_routes) and
    (.limits | type == "object") and
    (.limits.maxParallel | type == "number" and floor == . and . >= 1 and . <= $max_parallel) and
    (.limits.maxPromptBytes | type == "number" and floor == . and . >= 1 and . <= $max_prompt) and
    (.limits.maxOutputTokensPerModel | type == "number" and floor == . and . >= 1 and . <= $max_output) and
    (.limits.defaultTimeoutSeconds | type == "number" and floor == . and . >= 1 and . <= $max_timeout) and
    all(.routes[];
      (.id | type == "string" and test("^[A-Za-z0-9][A-Za-z0-9._-]*$")) and
      ((has("role") | not) or (.role | type == "string" and length > 0)) and
      ((has("enabled") | not) or (.enabled | type == "boolean")) and
      (
        (.kind == "local" and (has("maxOutputTokens") | not) and
          (.agent == "claude" or .agent == "codex" or .agent == "gemini") and
          ((has("model") | not) or (.model | type == "string" and length > 0)) and
          (
            (has("effort") | not) or
            (.agent == "claude" and (.effort | test("^(low|medium|high|xhigh|max)$"))) or
            (.agent == "codex" and (.effort | test("^(minimal|low|medium|high|xhigh)$")))
          ))
        or
        (.kind == "openrouter" and
          (.model | type == "string" and test("^openrouter/~?[A-Za-z0-9][A-Za-z0-9._-]*/.+$")) and
          (.vendor | type == "string" and length > 0) and
          (has("agent") | not) and
          ((has("effort") | not) or
            (.effort | type == "string" and test("^(none|minimal|low|medium|high|xhigh|max)$"))) and
          ((has("maxOutputTokens") | not) or
            (.maxOutputTokens | type == "number" and floor == . and . >= 1 and . <= $output_ceiling)))
      )
    ) and
    ([.routes[].id] | unique | length) == (.routes | length) and
    ([.routes[] | if .kind == "local" then ("local/" + .agent + "/" + (.model // "native-default")) else .model end] | unique | length) == (.routes | length)
  ' <<< "$PANEL_JSON" >/dev/null 2>&1; then
    die "panel routes or limits are invalid, duplicated, or exceed compiled ceilings"
  fi

  PANEL_JSON="$(jq -c --argjson model_policies "$MODEL_POLICIES" '
    .limits.maxOutputTokensPerModel as $output_ceiling |
    .routes |= map(
      . + {
        role: (.role // "independent review"),
        enabled: (if has("enabled") then .enabled else true end),
        provider: (if .kind == "local" then ({claude:"anthropic",codex:"openai",gemini:"google"}[.agent]) else (.model | sub("^openrouter/~?"; "") | split("/")[0] | ascii_downcase) end),
        effectiveModel: (.model // "native-default"),
        modelSource: (if has("model") then "panel" else "native-default" end),
        effectiveEffort: (.effort // "native-default"),
        effortSource: (if has("effort") then "panel" else "native-default" end)
      } |
      if .kind == "openrouter" then
        ($model_policies[.model] // {metered: true, consent: "ask"}) as $policy |
        . + {
          effectiveMaxOutputTokens: (.maxOutputTokens // $output_ceiling),
          outputTokensSource: (if has("maxOutputTokens") then "route" else "profile" end),
          meteredClassification: $policy.metered,
          consentPolicy: $policy.consent,
          consentBasis: (if $policy.consent == "allow" then "configured" else "confirmation-required" end)
        }
      else . end
    )
  ' <<< "$PANEL_JSON")"

  local route_count provider_count
  route_count="$(jq -r '[.routes[] | select(.enabled)] | length' <<< "$PANEL_JSON")"
  provider_count="$(jq -r '[.routes[] | select(.enabled) | .provider] | unique | length' <<< "$PANEL_JSON")"
  PANEL_JSON="$(jq -c --argjson providers "$provider_count" '
    .consensusQuorum = (.consensusQuorum // ([.quorum, $providers] | min))
  ' <<< "$PANEL_JSON")"
  if ! jq -e --argjson routes "$route_count" '
    .quorum | type == "number" and floor == . and . >= 1 and . <= $routes
  ' <<< "$PANEL_JSON" >/dev/null 2>&1; then
    die "quorum must be an integer between 1 and the enabled route count ($route_count)"
  fi
  if ! jq -e --argjson providers "$provider_count" '
    .consensusQuorum | type == "number" and floor == . and . >= 1 and . <= $providers
  ' <<< "$PANEL_JSON" >/dev/null 2>&1; then
    die "consensusQuorum must be an integer between 1 and the enabled unique provider count ($provider_count)"
  fi
}

apply_model_override() {
  local override="$1"
  [[ "$override" == *=* ]] || die "--route-model requires ID=MODEL"
  local id="${override%%=*}"
  local value="${override#*=}"
  [[ -n "$id" && -n "$value" ]] || die "--route-model requires non-empty ID and MODEL"
  jq -e --arg id "$id" 'any(.routes[]; .id == $id)' <<< "$PANEL_JSON" >/dev/null || \
    die "unknown route override id: $id"
  jq -e --arg id "$id" 'any(.routes[]; .id == $id and .kind == "local")' <<< "$PANEL_JSON" >/dev/null || \
    die "OpenRouter route models come from the selected panel and cannot be overridden: $id"
  PANEL_JSON="$(jq -c --arg id "$id" --arg value "$value" '
    .routes |= map(if .id == $id then .model = $value | .effectiveModel = $value | .modelSource = "override" else . end)
  ' <<< "$PANEL_JSON")"
}

apply_effort_override() {
  local override="$1"
  [[ "$override" == *=* ]] || die "--route-effort requires ID=EFFORT"
  local id="${override%%=*}"
  local value="${override#*=}"
  [[ -n "$id" && -n "$value" ]] || die "--route-effort requires non-empty ID and EFFORT"
  local agent
  agent="$(jq -r --arg id "$id" '.routes[] | select(.id == $id) | .agent // .kind' <<< "$PANEL_JSON")"
  [[ -n "$agent" ]] || die "unknown route override id: $id"
  case "$agent" in
    openrouter)
      [[ "$value" =~ ^(none|minimal|low|medium|high|xhigh|max)$ ]] || die "unsupported OpenRouter effort for $id: $value"
      ;;
    claude)
      [[ "$value" =~ ^(low|medium|high|xhigh|max)$ ]] || die "unsupported Claude effort for $id: $value"
      ;;
    codex)
      [[ "$value" =~ ^(minimal|low|medium|high|xhigh)$ ]] || die "unsupported Codex effort for $id: $value"
      ;;
    gemini)
      die "effort is unsupported for Gemini routes: $id"
      ;;
  esac
  PANEL_JSON="$(jq -c --arg id "$id" --arg value "$value" '
    .routes |= map(if .id == $id then .effort = $value | .effectiveEffort = $value | .effortSource = "override" else . end)
  ' <<< "$PANEL_JSON")"
}

# The user-owned deny policy marks matching routes without disabling them, so quorum and
# consensus thresholds keep counting them: denied routes are reported, never invoked.
apply_disabled_models_policy() {
  require_command python3
  local policy status=0
  policy="$(python3 -I "$SCRIPT_DIR/disabled-models.py" evaluate)" || status=$?
  jq -e '.status | type == "string"' <<< "$policy" >/dev/null 2>&1 || die "disabled-model policy could not be evaluated"
  if (( status != 0 )); then
    die "disabled-model policy $(jq -r '.path' <<< "$policy") is invalid: $(jq -r '.error' <<< "$policy"); no panel routes run"
  fi
  PANEL_JSON="$(jq -c --argjson policy "$policy" '
    .disabledModels = ($policy | {status, revision, matchedRules}) |
    .routes |= map(
      del(.policyDenied, .policyReasons) |
      (if .kind == "local" then $policy.deniedAgents[.agent] else $policy.deniedModels[.model] end) as $reasons |
      if .enabled and $reasons != null then . + {policyDenied: true, policyReasons: $reasons} else . end
    )
  ' <<< "$PANEL_JSON")"
}

# Sampling ranks eligible routes by SHA-256(seed, route ID): the same seed and pool always yield
# the same routes, and only those routes remain in the panel, so every digest binds the choice.
apply_sampling() {
  [[ -n "$SAMPLE_COUNT" ]] || return 0
  local excluded eligible_ids id rank keys='{}' pool_size
  excluded="$(jq -cn '$ARGS.positional | unique' --args "${EXCLUDE_PROVIDERS[@]}")"
  eligible_ids="$(jq -r --argjson excluded "$excluded" '
    .routes[] | select(.enabled and (.policyDenied | not) and (.provider as $p | $excluded | index($p) | not)) | .id
  ' <<< "$PANEL_JSON")"
  while IFS= read -r id; do
    [[ -n "$id" ]] || continue
    rank="$(printf '%s\n%s' "$SAMPLE_SEED" "$id" | sha256_stream)" || die "a SHA-256 command is required"
    keys="$(jq -c --arg id "$id" --arg rank "$rank" '.[$id] = $rank' <<< "$keys")"
  done <<< "$eligible_ids"
  pool_size="$(jq 'length' <<< "$keys")"
  (( pool_size >= SAMPLE_COUNT )) || \
    die "sample of $SAMPLE_COUNT needs $SAMPLE_COUNT eligible routes; panel $PANEL_NAME has $pool_size after disabled, policy-denied and excluded-provider routes"

  PANEL_JSON="$(jq -c \
    --argjson keys "$keys" \
    --argjson excluded "$excluded" \
    --argjson count "$SAMPLE_COUNT" \
    --arg seed "$SAMPLE_SEED" \
    --arg quorum "$SAMPLE_QUORUM" '
    .routes as $routes |
    ([$routes[] | select($keys[.id] != null)] | sort_by($keys[.id])) as $ranked |
    (reduce $ranked[] as $route ([]; if any(.[]; .provider == $route.provider) then . else . + [$route] end)) as $distinct |
    ($distinct + [$ranked[] | select(.id as $id | all($distinct[]; .id != $id))])[:$count] as $picked |
    [$picked[].id] as $picked_ids |
    .sampling = {
      method: "sha256-rank-v1",
      count: $count,
      seed: $seed,
      excludedProviders: $excluded,
      pool: [$routes[] | select($keys[.id] != null) | .id],
      selected: [$routes[] | select(.id as $id | $picked_ids | index($id)) | .id],
      ineligible: [$routes[] | select($keys[.id] == null) | {
        id, provider,
        reason: (if (.enabled | not) then "disabled" elif .policyDenied then "disabled-by-policy" else "excluded-provider" end)
      }],
      sameProviderFill: (($picked | length) > ([$picked[].provider] | unique | length))
    } |
    .routes = [$routes[] | select(.id as $id | $picked_ids | index($id))] |
    .quorum = (if $quorum == "" then $count else ($quorum | tonumber) end) |
    .consensusQuorum = ([.quorum, ([.routes[].provider] | unique | length)] | min)
  ' <<< "$PANEL_JSON")"
}

validate_and_apply_overrides() {
  validate_limits_and_routes
  local override
  for override in "${ROUTE_MODELS[@]}"; do
    apply_model_override "$override"
  done
  for override in "${ROUTE_EFFORTS[@]}"; do
    apply_effort_override "$override"
  done
  validate_limits_and_routes
  for override in "${ROUTE_MODELS[@]}"; do
    apply_model_override "$override"
  done
  for override in "${ROUTE_EFFORTS[@]}"; do
    apply_effort_override "$override"
  done
  apply_disabled_models_policy
  apply_sampling

  PANEL_CANONICAL="$(jq -cS . <<< "$PANEL_JSON")"
  PANEL_SHA256="$(printf '%s' "$PANEL_CANONICAL" | sha256_stream)" || die "a SHA-256 command is required"
  local completion_contract_bytes completion_contract_sha256
  completion_contract_bytes="$("$OPENROUTER_HELPER" completion-contract-bytes)"
  completion_contract_sha256="$("$OPENROUTER_HELPER" completion-contract-sha256)"
  OPENROUTER_JSON="$(jq -cS \
    --argjson contract_bytes "$completion_contract_bytes" \
    --arg contract_sha256 "$completion_contract_sha256" '
    {
      routes: [.routes[] | select(.kind == "openrouter" and .enabled and (.policyDenied | not))],
      limits,
      completionContract: {bytes: $contract_bytes, sha256: $contract_sha256}
    }
  ' <<< "$PANEL_JSON")"
  OPENROUTER_SHA256="$(printf '%s' "$OPENROUTER_JSON" | sha256_stream)" || die "a SHA-256 command is required"
}

prompt_digest() {
  if [[ -z "$PROMPT_FILE" ]]; then
    printf ''
    return
  fi
  [[ -f "$PROMPT_FILE" ]] || die "prompt file not found: $PROMPT_FILE"
  [[ -s "$PROMPT_FILE" ]] || die "prompt file is empty"
  local bytes
  bytes="$(wc -c < "$PROMPT_FILE" | tr -d '[:space:]')"
  local max_bytes contract_bytes=0 request_prompt_bytes
  max_bytes="$(jq -r '.limits.maxPromptBytes' <<< "$PANEL_JSON")"
  if jq -e '.routes | length > 0' <<< "$OPENROUTER_JSON" >/dev/null; then
    contract_bytes="$(jq -r '.completionContract.bytes' <<< "$OPENROUTER_JSON")"
    [[ "$contract_bytes" =~ ^[0-9]+$ ]] || die "invalid OpenRouter completion contract size"
  fi
  request_prompt_bytes=$((bytes + contract_bytes))
  (( request_prompt_bytes <= max_bytes )) || \
    die "prompt plus completion contract is $request_prompt_bytes bytes; panel maximum is $max_bytes"
  sha256_file "$PROMPT_FILE" || die "a SHA-256 command is required"
}

snapshot_prompt() {
  local destination="$1"
  cat "$PROMPT_FILE" > "$destination"
  chmod 600 "$destination"
  local snapshot_sha
  snapshot_sha="$(sha256_file "$destination")" || die "a SHA-256 command is required"
  [[ "$snapshot_sha" == "$EXPECTED_PROMPT_SHA" ]] || \
    die "prompt changed while being snapshotted; reassemble and obtain fresh approval"
}

check_panel() {
  local audit="$1"
  shift
  parse_panel_options "$@"
  [[ ${#REMAINING_ARGS[@]} -eq 0 ]] || die "unknown check argument: ${REMAINING_ARGS[0]}"
  require_command jq
  if [[ -n "$SAMPLE_COUNT" && -z "$SAMPLE_SEED" ]]; then
    SAMPLE_SEED="$(generate_sample_seed)"
    [[ "$SAMPLE_SEED" =~ ^[a-f0-9]{16}$ ]] || die "could not generate a sample seed"
  fi
  normalize_profile "$audit"
  local prompt_sha
  prompt_sha="$(prompt_digest)"

  local openrouter_auth="missing" openrouter_curl="missing" openrouter_availability="unavailable"
  [[ "$audit" == true ]] || load_openrouter_api_key
  if [[ -n "${OPENROUTER_API_KEY:-}" ]]; then
    openrouter_auth="configured (not network-verified)"
  elif [[ "$audit" == true && -n "${SECRET_API_KEY_PROJECT:-}" ]] && command -v secret-api-key >/dev/null 2>&1; then
    openrouter_auth="keyring-unchecked"
  fi
  command -v curl >/dev/null 2>&1 && openrouter_curl="available"
  if [[ "$openrouter_auth" != "missing" && "$openrouter_curl" == "available" ]]; then
    openrouter_availability="available"
  fi

  local routes
  routes="$(jq -c --arg openrouter_availability "$openrouter_availability" --arg openrouter_auth "$openrouter_auth" '
    [.routes[] | . + {
      availability: (
        if (.enabled | not) then "disabled"
        elif .policyDenied then "disabled-by-policy"
        elif .kind != "openrouter" then "unchecked"
        elif $openrouter_availability != "available" then "unavailable"
        elif $openrouter_auth == "keyring-unchecked" then "keyring-unchecked"
        elif .consentPolicy == "allow" then "configured-allow"
        else "requires-consent"
        end
      )
    }]
  ' <<< "$PANEL_JSON")"
  local local_routes openrouter_routes
  local_routes="$(jq '[.[] | select(.kind == "local" and .enabled and (.policyDenied | not))]' <<< "$routes")"
  openrouter_routes="$(jq '[.[] | select(.kind == "openrouter" and .enabled and (.policyDenied | not))]' <<< "$routes")"

  local route_count completion_contract_bytes=0
  route_count="$(jq 'length' <<< "$local_routes")"
  if jq -e 'length > 0' <<< "$openrouter_routes" >/dev/null; then
    completion_contract_bytes="$(jq -r '.completionContract.bytes' <<< "$OPENROUTER_JSON")"
  fi
  if (( route_count > 0 )); then
    local index agent availability
    for ((index=0; index<route_count; index++)); do
      agent="$(jq -r --argjson i "$index" '.[$i].agent' <<< "$local_routes")"
      if command -v "$agent" >/dev/null 2>&1; then availability="installed (auth-unverified)"; else availability="unavailable"; fi
      local_routes="$(jq -c --argjson i "$index" --arg availability "$availability" '.[$i].availability = $availability' <<< "$local_routes")"
    done
    routes="$(jq -c --argjson local_routes "$local_routes" '
      map(. as $route | (($local_routes[] | select(.id == $route.id)) // $route))
    ' <<< "$routes")"
  fi

  jq -n \
    --arg panel "$PANEL_NAME" \
    --argjson audit "$audit" \
    --argjson panel_enabled "$PANEL_ENABLED" \
    --arg source "$PROFILE_SOURCE" \
    --argjson legacy "$LEGACY_PROFILE" \
    --arg panel_sha256 "$PANEL_SHA256" \
    --arg openrouter_sha256 "$OPENROUTER_SHA256" \
    --arg prompt_sha256 "$prompt_sha" \
    --argjson panel_data "$PANEL_JSON" \
    --argjson routes "$routes" \
    --argjson local_routes "$local_routes" \
    --argjson openrouter_routes "$openrouter_routes" \
    --arg openrouter_auth "$openrouter_auth" \
    --arg openrouter_curl "$openrouter_curl" \
    --arg openrouter_availability "$openrouter_availability" \
    --argjson completion_contract_bytes "$completion_contract_bytes" '
    {
      ready: true,
      panel: $panel,
      source: $source,
      legacy: $legacy,
      quorum: $panel_data.quorum,
      quorumUnit: "routes",
      consensusQuorum: $panel_data.consensusQuorum,
      consensusQuorumUnit: "providers",
      limits: $panel_data.limits,
      disabledModels: $panel_data.disabledModels,
      sampling: ($panel_data.sampling // null),
      policyDeniedRoutes: [$routes[] | select(.policyDenied) | {id, kind, agent, model, policyReasons}],
      panelSha256: $panel_sha256,
      openrouterSha256: $openrouter_sha256,
      promptSha256: (if $prompt_sha256 == "" then null else $prompt_sha256 end),
      routes: $routes,
      localRoutes: $local_routes,
      openrouterRoutes: $openrouter_routes,
      openrouter: {
        requestCount: ($openrouter_routes | length),
        maxOutputTokensTotal: ([$openrouter_routes[].effectiveMaxOutputTokens] | add // 0),
        completionContractBytes: $completion_contract_bytes,
        auth: (if ($openrouter_routes | length) == 0 then "not-required" else $openrouter_auth end),
        curl: (if ($openrouter_routes | length) == 0 then "not-required" else $openrouter_curl end),
        runnable: (($openrouter_routes | length) == 0 or $openrouter_availability == "available"),
        consentRequired: any($openrouter_routes[]; .consentPolicy != "allow")
      }
    } + (if $audit then {enabled: $panel_enabled} else {} end)'
}

# Use the same check path on one config snapshot. A failing profile must not end the report.
check_config() {
  CONFIG_PATH="$DEFAULT_CONFIG_PATH"
  local only_panel=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --config)
        [[ $# -ge 2 ]] || die "--config requires a path"
        CONFIG_PATH="$2"
        shift 2
        ;;
      --panel)
        [[ $# -ge 2 && -n "$2" ]] || die "--panel requires a name"
        only_panel="$2"
        shift 2
        ;;
      *) die "unknown check-config argument: $1" ;;
    esac
  done
  require_command jq
  load_config

  local names orphans='[]'
  if [[ -n "$only_panel" ]]; then
    names="$(jq -cn --arg panel "$only_panel" '$panel')"
  else
    [[ -n "$CONFIG_SNAPSHOT" ]] || die "config file not found: $CONFIG_PATH"
    names="$(jq -c '.profiles | keys_unsorted[]' <<< "$CONFIG_SNAPSHOT")"
  fi
  if [[ -n "$CONFIG_SNAPSHOT" ]]; then
    orphans="$(jq -c --argjson policies "$MODEL_POLICIES" '
      [.profiles[] | objects | (
        (.models | arrays | .[] | objects),
        (.routes | arrays | .[] | objects | select(.kind == "openrouter"))
      ) | .model | strings] as $referenced |
      [$policies | to_entries[] | select(.key as $model | $referenced | index($model) | not) |
        {model: .key, consent: .value.consent}]
    ' <<< "$CONFIG_SNAPSHOT")"
  fi

  local key name checked status profiles='[]'
  while IFS= read -r key; do
    [[ -n "$key" ]] || continue
    if jq -e 'contains("\u0000")' <<< "$key" >/dev/null; then
      profiles="$(jq -c --argjson panel "$key" '. + [{panel: $panel, status: "invalid", error: "panel name contains NUL"}]' <<< "$profiles")"
      continue
    fi
    # A trailing sentinel preserves names that end in newlines through command substitution.
    name="$(jq -rj . <<< "$key"; printf '.')"
    name="${name%.}"
    # Not an `if` condition: keep errexit active inside check_panel even though we collect its failure.
    set +e
    checked="$(set -e; check_panel true --config "$CONFIG_PATH" --panel "$name" 2>&1)"
    status=$?
    set -e
    if (( status == 0 )); then
      profiles="$(jq -c --argjson check "$checked" '
        ($check.routes | map(select(.enabled))) as $enabled |
        (if $check.enabled then $enabled | map(select(.availability | IN("unavailable", "disabled-by-policy") | not)) else [] end) as $runnable |
        ($runnable | length) as $runnable_routes |
        ($runnable | map(.provider) | unique | length) as $runnable_providers |
        . + [{
          panel: $check.panel,
          status: (if $check.enabled then "valid" else "disabled" end),
          source: $check.source,
          legacy: $check.legacy,
          thresholds: {
            quorum: $check.quorum,
            enabledRoutes: ($enabled | length),
            runnableRoutes: $runnable_routes,
            quorumReachable: ($runnable_routes >= $check.quorum),
            consensusQuorum: $check.consensusQuorum,
            enabledProviders: ($enabled | map(.provider) | unique | length),
            runnableProviders: $runnable_providers,
            consensusReachable: ($runnable_routes >= $check.quorum and $runnable_providers >= $check.consensusQuorum)
          },
          routes: [$check.routes[] | {
            id, kind, agent, provider, role, enabled, effectiveModel, effectiveEffort,
            effectiveMaxOutputTokens, availability, consentBasis, policyReasons
          }],
          openrouter: ($check.openrouter | {auth, curl})
        }]
      ' <<< "$profiles")"
      continue
    fi
    profiles="$(jq -c --arg panel "$name" --arg error "${checked#ERROR: }" '
      . + [{panel: $panel, status: "invalid", error: $error}]
    ' <<< "$profiles")"
  done <<< "$names"

  jq -n --arg config "$CONFIG_PATH" --argjson profiles "$profiles" --argjson orphans "$orphans" '
    [$profiles[] | select(.status == "invalid") | .panel] as $invalid |
    {
      ok: ($invalid | length == 0),
      config: $config,
      profiles: $profiles,
      invalidProfiles: $invalid,
      orphanedModelPolicies: $orphans
    }'
  local invalid
  invalid="$(jq -r '[.[] | select(.status == "invalid") | .panel |
    if test("^[A-Za-z0-9][A-Za-z0-9._-]*$") then . else @json end] | join(", ")' <<< "$profiles")"
  [[ -z "$invalid" ]] || die "invalid profiles: $invalid"
}

parse_run_args() {
  local require_openrouter_digest="$1"
  shift
  CONFIRMED=false
  CONFIGURED_CONSENT=false
  EXPECTED_PANEL_SHA=""
  EXPECTED_OPENROUTER_SHA=""
  EXPECTED_PROMPT_SHA=""
  TIMEOUT_OVERRIDE=""

  parse_panel_options "$@"
  if [[ ${#REMAINING_ARGS[@]} -gt 0 ]]; then set -- "${REMAINING_ARGS[@]}"; else set --; fi
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --confirmed) CONFIRMED=true; shift ;;
      --configured-consent) CONFIGURED_CONSENT=true; shift ;;
      --panel-sha256) [[ $# -ge 2 ]] || die "--panel-sha256 requires a digest"; EXPECTED_PANEL_SHA="$2"; shift 2 ;;
      --openrouter-sha256) [[ $# -ge 2 ]] || die "--openrouter-sha256 requires a digest"; EXPECTED_OPENROUTER_SHA="$2"; shift 2 ;;
      --prompt-sha256) [[ $# -ge 2 ]] || die "--prompt-sha256 requires a digest"; EXPECTED_PROMPT_SHA="$2"; shift 2 ;;
      --timeout) [[ $# -ge 2 ]] || die "--timeout requires seconds"; TIMEOUT_OVERRIDE="$2"; shift 2 ;;
      *) die "unknown run argument: $1" ;;
    esac
  done

  [[ -n "$PROMPT_FILE" ]] || die "--prompt-file is required"
  [[ -z "$SAMPLE_COUNT" || -n "$SAMPLE_SEED" ]] || die "--sample requires the --sample-seed reported by check"
  [[ "$EXPECTED_PANEL_SHA" =~ ^[a-f0-9]{64}$ ]] || die "--panel-sha256 must be the digest from check"
  [[ "$EXPECTED_PROMPT_SHA" =~ ^[a-f0-9]{64}$ ]] || die "--prompt-sha256 must be the digest from check"
  if [[ "$require_openrouter_digest" == true ]]; then
    [[ "$EXPECTED_OPENROUTER_SHA" =~ ^[a-f0-9]{64}$ ]] || die "--openrouter-sha256 must be the digest from check"
  fi
  require_command jq
  normalize_profile
  local actual_prompt_sha
  actual_prompt_sha="$(prompt_digest)"
  [[ "$PANEL_SHA256" == "$EXPECTED_PANEL_SHA" ]] || die "panel changed since check; rerun check"
  [[ "$actual_prompt_sha" == "$EXPECTED_PROMPT_SHA" ]] || die "prompt changed since check; reassemble and obtain fresh approval"
  if [[ "$require_openrouter_digest" == true ]]; then
    [[ "$OPENROUTER_SHA256" == "$EXPECTED_OPENROUTER_SHA" ]] || die "OpenRouter subset changed since check; obtain fresh consent"
  fi
  if [[ -n "$TIMEOUT_OVERRIDE" ]]; then
    [[ "$TIMEOUT_OVERRIDE" =~ ^[0-9]+$ ]] || die "timeout must be an integer number of seconds"
    (( TIMEOUT_OVERRIDE >= 1 && TIMEOUT_OVERRIDE <= HARD_MAX_TIMEOUT_SECONDS )) || die "timeout must be between 1 and $HARD_MAX_TIMEOUT_SECONDS seconds"
  fi
}

write_local_result() {
  local route_json="$1"
  local status="$2"
  local response_file="$3"
  local error_file="$4"
  local exit_code="$5"
  local result_file="$6"
  jq -n \
    --argjson route "$route_json" \
    --arg status "$status" \
    --rawfile response "$response_file" \
    --rawfile error "$error_file" \
    --argjson exit_code "$exit_code" \
    --arg panel_sha256 "$PANEL_SHA256" \
    --arg prompt_sha256 "$EXPECTED_PROMPT_SHA" '
    $route + {
      status: $status,
      response: (if $status == "ok" then $response else null end),
      error: (if $status == "ok" then null elif $error == "" then "route unavailable or failed" else $error end),
      exitCode: $exit_code,
      panelSha256: $panel_sha256,
      promptSha256: $prompt_sha256
    }' > "$result_file"
}

truncate_file() {
  local file="$1"
  local maximum="$2"
  local temporary="$file.bounded"
  head -c "$maximum" "$file" > "$temporary"
  mv "$temporary" "$file"
}

run_local_route() {
  local route_json="$1"
  local index="$2"
  local work_dir="$3"
  local timeout_seconds="$4"
  local prompt_snapshot="$5"
  local agent model effort
  agent="$(jq -r '.agent' <<< "$route_json")"
  model="$(jq -r '.effectiveModel' <<< "$route_json")"
  effort="$(jq -r '.effectiveEffort' <<< "$route_json")"
  local response_file="$work_dir/response-$index.txt"
  local error_file="$work_dir/error-$index.txt"
  local result_file="$work_dir/result-$index.json"
  : > "$response_file"
  : > "$error_file"

  if ! command -v "$agent" >/dev/null 2>&1; then
    printf '%s is not installed' "$agent" > "$error_file"
    write_local_result "$route_json" "unavailable" "$response_file" "$error_file" 127 "$result_file"
    return
  fi

  local -a command=(env -i)
  local environment_name environment_value
  for environment_name in HOME PATH USER LOGNAME SHELL TERM TMPDIR \
    XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME \
    CLAUDE_CONFIG_DIR CODEX_HOME GEMINI_CLI_HOME LANG LC_ALL; do
    if environment_value="$(printenv "$environment_name" 2>/dev/null)"; then
      command+=("$environment_name=$environment_value")
    fi
  done
  case "$agent" in
    claude)
      command+=(claude -p --tools "Read,Grep,Glob")
      [[ "$model" == "native-default" ]] || command+=(--model "$model")
      [[ "$effort" == "native-default" ]] || command+=(--effort "$effort")
      ;;
    codex)
      command+=(codex exec --sandbox read-only)
      [[ "$model" == "native-default" ]] || command+=(--model "$model")
      [[ "$effort" == "native-default" ]] || command+=(-c "model_reasoning_effort=\"$effort\"")
      command+=(-)
      ;;
    gemini)
      command+=(gemini --sandbox -o text)
      [[ "$model" == "native-default" ]] || command+=(-m "$model")
      ;;
    *) die "unsupported local agent: $agent" ;;
  esac

  local exit_code=0 status="ok"
  local timeout_marker="$work_dir/timeout-$index"
  local response_pipe="$work_dir/response-$index.pipe"
  local error_pipe="$work_dir/error-$index.pipe"
  local error_limit=8192
  mkfifo "$response_pipe" "$error_pipe"
  head -c $((HARD_MAX_LOCAL_OUTPUT_BYTES + 1)) < "$response_pipe" > "$response_file" &
  local response_reader_pid=$!
  {
    head -c $((error_limit + 1))
    cat >/dev/null
  } < "$error_pipe" > "$error_file" &
  local error_reader_pid=$!

  local signal_target
  if [[ "${REVIEW_PANEL_FORCE_NO_SETSID:-}" != "1" ]] && command -v setsid >/dev/null 2>&1; then
    setsid "${command[@]}" < "$prompt_snapshot" > "$response_pipe" 2> "$error_pipe" &
    signal_target="-$!"
  else
    set -m
    "${command[@]}" < "$prompt_snapshot" > "$response_pipe" 2> "$error_pipe" &
    signal_target="-$!"
    set +m
  fi
  local command_pid=$!
  # Register the group so an interrupt of the parent can reap it.
  if [[ -n "${SIGNAL_TARGETS_FILE:-}" ]]; then
    printf '%s\n' "$signal_target" >> "$SIGNAL_TARGETS_FILE"
  fi
  (
    timer_pid=""
    cleanup_timer() {
      local pid="$timer_pid"
      timer_pid=""
      if [[ -n "$pid" ]]; then
        kill "$pid" >/dev/null 2>&1 || true
        wait "$pid" 2>/dev/null || true
      fi
    }
    trap 'cleanup_timer; exit 0' TERM INT
    trap cleanup_timer EXIT

    sleep "$timeout_seconds" &
    timer_pid=$!
    wait "$timer_pid" 2>/dev/null || exit 0
    timer_pid=""

    if kill -0 "$command_pid" >/dev/null 2>&1; then
      : > "$timeout_marker"
      kill -TERM -- "$signal_target" >/dev/null 2>&1 || true
      sleep 1 &
      timer_pid=$!
      wait "$timer_pid" 2>/dev/null || exit 0
      timer_pid=""
      kill -KILL -- "$signal_target" >/dev/null 2>&1 || true
    fi
  ) &
  local watchdog_pid=$!
  wait "$command_pid" 2>/dev/null || exit_code=$?
  if [[ -f "$timeout_marker" ]]; then
    wait "$watchdog_pid" 2>/dev/null || true
    kill "$response_reader_pid" "$error_reader_pid" >/dev/null 2>&1 || true
  else
    kill -TERM "$watchdog_pid" >/dev/null 2>&1 || true
    wait "$watchdog_pid" 2>/dev/null || true
  fi
  wait "$response_reader_pid" 2>/dev/null || true
  wait "$error_reader_pid" 2>/dev/null || true

  local response_bytes error_bytes
  response_bytes="$(wc -c < "$response_file" | tr -d '[:space:]')"
  error_bytes="$(wc -c < "$error_file" | tr -d '[:space:]')"
  if [[ -f "$timeout_marker" ]]; then
    status="error"
    exit_code=124
    printf 'route timed out after %s seconds' "$timeout_seconds" > "$error_file"
  elif (( response_bytes > HARD_MAX_LOCAL_OUTPUT_BYTES )); then
    status="error"
    exit_code=66
    : > "$response_file"
    printf 'route output exceeded the %s-byte local capture limit' "$HARD_MAX_LOCAL_OUTPUT_BYTES" > "$error_file"
  elif (( exit_code != 0 )); then
    status="error"
  elif [[ ! -s "$response_file" ]]; then
    status="error"
    exit_code=65
    printf 'route returned an empty response' > "$error_file"
  fi
  if (( error_bytes > error_limit )); then
    truncate_file "$error_file" "$error_limit"
  fi
  write_local_result "$route_json" "$status" "$response_file" "$error_file" "$exit_code" "$result_file"
}

# Local routes run in their own process groups (setsid), so they survive a signal
# sent to this script's group. Without this, interrupting a panel leaves the agent
# CLIs running to their own timeout, billing tokens for a cancelled run.
terminate_local_routes() {
  local file="${SIGNAL_TARGETS_FILE:-}" target
  [[ -n "$file" && -f "$file" ]] || return 0
  while IFS= read -r target; do
    [[ -n "$target" ]] || continue
    kill -TERM -- "$target" >/dev/null 2>&1 || true
  done < "$file"
  sleep 1
  while IFS= read -r target; do
    [[ -n "$target" ]] || continue
    kill -KILL -- "$target" >/dev/null 2>&1 || true
  done < "$file"
}

interrupt_local_panel() {
  local code="$1"
  terminate_local_routes
  rm -rf "$WORK_DIR"
  exit "$code"
}

run_local() {
  parse_run_args false "$@"
  local timeout_seconds
  timeout_seconds="${TIMEOUT_OVERRIDE:-$(jq -r '.limits.defaultTimeoutSeconds' <<< "$PANEL_JSON")}"
  local max_parallel
  max_parallel="$(jq -r '.limits.maxParallel' <<< "$PANEL_JSON")"
  local routes_json count
  routes_json="$(jq -c '[.routes[] | select(.kind == "local" and .enabled and (.policyDenied | not))]' <<< "$PANEL_JSON")"
  count="$(jq 'length' <<< "$routes_json")"
  [[ "$count" -gt 0 ]] || { printf '[]\n'; return; }

  WORK_DIR="$(mktemp -d)"
  chmod 700 "$WORK_DIR"
  SIGNAL_TARGETS_FILE="$WORK_DIR/signal-targets"
  : > "$SIGNAL_TARGETS_FILE"
  trap 'rm -rf "$WORK_DIR"' EXIT
  trap 'interrupt_local_panel 130' INT
  trap 'interrupt_local_panel 143' TERM
  umask 077
  local prompt_snapshot="$WORK_DIR/prompt"
  snapshot_prompt "$prompt_snapshot"

  local index=0
  while (( index < count )); do
    local -a pids=()
    local launched=0
    while (( index < count && launched < max_parallel )); do
      run_local_route "$(jq -c --argjson i "$index" '.[$i]' <<< "$routes_json")" "$index" "$WORK_DIR" "$timeout_seconds" "$prompt_snapshot" &
      pids+=("$!")
      index=$((index + 1))
      launched=$((launched + 1))
    done
    local pid
    for pid in "${pids[@]}"; do wait "$pid"; done
  done
  jq -s --argjson order "$(jq 'to_entries | map({key:.value.id,value:.key}) | from_entries' <<< "$routes_json")" 'sort_by(.id as $id | $order[$id])' "$WORK_DIR"/result-*.json
}

openrouter_config() {
  jq -n --argjson subset "$OPENROUTER_JSON" '
    {version: 1, profiles: {selected: {
      models: [$subset.routes[] | {model, vendor, role} +
        with_entries(select(.key == "effort" or .key == "maxOutputTokens"))],
      limits: $subset.limits
    }}}
  '
}

run_openrouter() {
  parse_run_args true "$@"
  if [[ "$CONFIRMED" != true && "$CONFIGURED_CONSENT" != true ]]; then
    die "refusing metered OpenRouter requests without --confirmed or --configured-consent"
  fi
  if [[ "$CONFIGURED_CONSENT" == true ]] \
    && ! jq -e 'all(.routes[]; .consentPolicy == "allow" and .consentBasis == "configured")' <<< "$OPENROUTER_JSON" >/dev/null; then
    die "configured consent does not authorize every OpenRouter route"
  fi
  local count
  count="$(jq '.routes | length' <<< "$OPENROUTER_JSON")"
  [[ "$count" -gt 0 ]] || { printf '[]\n'; return; }

  local config_file check_json subset_profile_sha timeout_seconds
  local prompt_snapshot routes_file raw_results_file
  WORK_DIR="$(mktemp -d)"
  chmod 700 "$WORK_DIR"
  trap 'rm -rf "$WORK_DIR"' EXIT
  umask 077
  prompt_snapshot="$WORK_DIR/prompt"
  snapshot_prompt "$prompt_snapshot"
  config_file="$WORK_DIR/openrouter-config.json"
  routes_file="$WORK_DIR/routes.json"
  raw_results_file="$WORK_DIR/openrouter-results.json"
  openrouter_config > "$config_file"
  jq '.routes' <<< "$OPENROUTER_JSON" > "$routes_file"
  check_json="$($OPENROUTER_HELPER check --config "$config_file" --profile selected)"
  jq -e '.ready == true' <<< "$check_json" >/dev/null || die "OpenRouter subset is not runnable: $(jq -c '.problems' <<< "$check_json")"
  subset_profile_sha="$(jq -r '.profile_sha256' <<< "$check_json")"
  timeout_seconds="${TIMEOUT_OVERRIDE:-$(jq -r '.limits.defaultTimeoutSeconds' <<< "$PANEL_JSON")}"
  "$OPENROUTER_HELPER" run --confirmed --config "$config_file" --profile selected \
    --profile-sha256 "$subset_profile_sha" --prompt-file "$prompt_snapshot" --timeout "$timeout_seconds" \
    > "$raw_results_file"

  jq -n \
    --slurpfile routes "$routes_file" \
    --slurpfile results "$raw_results_file" \
    --arg panel_sha256 "$PANEL_SHA256" \
    --arg prompt_sha256 "$EXPECTED_PROMPT_SHA" '
    ($routes[0]) as $panel_routes |
    ($results[0]) as $raw_results |
    [range(0; $panel_routes | length) as $i |
      $raw_results[$i] + $panel_routes[$i] + {
        id: $panel_routes[$i].id,
        kind: "openrouter",
        agent: null,
        provider: $panel_routes[$i].provider,
        effectiveModel: $panel_routes[$i].model,
        modelSource: "panel",
        effectiveEffort: $panel_routes[$i].effectiveEffort,
        effortSource: $panel_routes[$i].effortSource,
        meteredClassification: $panel_routes[$i].meteredClassification,
        consentPolicy: $panel_routes[$i].consentPolicy,
        consentBasis: $panel_routes[$i].consentBasis,
        panelSha256: $panel_sha256,
        promptSha256: $prompt_sha256
      }
    ]'
}

decline_openrouter() {
  parse_run_args true "$@"
  jq --arg panel_sha256 "$PANEL_SHA256" --arg prompt_sha256 "$EXPECTED_PROMPT_SHA" '[.routes[] | . + {
    status: "declined",
    response: null,
    error: "OpenRouter subset declined",
    effectiveModel: .model,
    modelSource: "panel",
    meteredClassification: .meteredClassification,
    consentPolicy: .consentPolicy,
    consentBasis: .consentBasis,
    panelSha256: $panel_sha256,
    promptSha256: $prompt_sha256
  }]' <<< "$OPENROUTER_JSON"
}

evaluate_results() {
  local policy="" check_file=""
  local -a result_files=()
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --policy) [[ $# -ge 2 ]] || die "--policy requires quorum or consensus"; policy="$2"; shift 2 ;;
      --check-file) [[ $# -ge 2 ]] || die "--check-file requires a path"; check_file="$2"; shift 2 ;;
      --results-file) [[ $# -ge 2 ]] || die "--results-file requires a path"; result_files+=("$2"); shift 2 ;;
      *) die "unknown evaluate argument: $1" ;;
    esac
  done
  [[ "$policy" == "quorum" || "$policy" == "consensus" ]] || die "--policy must be quorum or consensus"
  [[ -f "$check_file" ]] || die "check file not found: $check_file"
  jq -e '
    .ready == true and (.routes | type == "array") and
    (.panelSha256 | type == "string" and test("^[a-f0-9]{64}$")) and
    (.promptSha256 | type == "string" and test("^[a-f0-9]{64}$"))
  ' "$check_file" >/dev/null || die "invalid check file"

  COMBINED_FILE="$(mktemp)"
  trap 'rm -f "$COMBINED_FILE"' EXIT
  if [[ ${#result_files[@]} -eq 0 ]]; then
    printf '[]\n' > "$COMBINED_FILE"
  else
    jq -s 'add' "${result_files[@]}" > "$COMBINED_FILE"
  fi
  local panel_sha prompt_sha
  panel_sha="$(jq -r '.panelSha256' "$check_file")"
  prompt_sha="$(jq -r '.promptSha256' "$check_file")"
  jq -e --arg panel_sha "$panel_sha" --arg prompt_sha "$prompt_sha" '
    all(.[]; .panelSha256 == $panel_sha and .promptSha256 == $prompt_sha)
  ' "$COMBINED_FILE" >/dev/null || die "result panel or prompt digest mismatch"
  jq -e '([.[].id] | unique | length) == length' "$COMBINED_FILE" >/dev/null || die "duplicate route results"

  jq -n \
    --arg policy "$policy" \
    --slurpfile check "$check_file" \
    --slurpfile returned "$COMBINED_FILE" '
    ($check[0]) as $panel |
    ($returned[0]) as $results |
    ([$panel.routes[] | . as $route |
      (($results[] | select(.id == $route.id)) // null) as $result |
      if ($route.enabled | not) then
        $route + {
          status:"disabled", response:null, error:"route disabled by panel configuration",
          panelSha256:$panel.panelSha256, promptSha256:$panel.promptSha256
        }
      elif ($route.policyDenied // false) then
        $route + {
          status:"disabled-by-policy", response:null,
          error:("route disabled by disabled-model policy: " + ($route.policyReasons | join("; "))),
          panelSha256:$panel.panelSha256, promptSha256:$panel.promptSha256
        }
      elif $result == null then
        $route + {
          status:"missing", response:null, error:"route returned no result",
          panelSha256:$panel.panelSha256, promptSha256:$panel.promptSha256
        }
      else
        $result + $route + {
          status:$result.status,
          response:($result.response // null),
          error:($result.error // null),
          exitCode:($result.exitCode // null),
          usage:($result.usage // null),
          panelSha256:$panel.panelSha256,
          promptSha256:$panel.promptSha256
        }
      end
    ]) as $ordered |
    ([$ordered[] | select(.status == "ok")]) as $successful_routes |
    ([$successful_routes[].provider] | unique) as $successful_providers |
    ([$ordered[] | select(.status != "ok") | {id, provider, status, error}]) as $unavailable |
    ([$successful_providers[] as $provider |
      [$ordered[] | select(.status == "ok" and .provider == $provider) | .id] as $ids |
      select(($ids | length) > 1) | {provider:$provider, routeIds:$ids}
    ]) as $same_provider |
    {
      policy: $policy,
      panel: $panel.panel,
      panelSha256: $panel.panelSha256,
      promptSha256: $panel.promptSha256,
      quorumRequired: $panel.quorum,
      quorumUnit: "routes",
      consensusQuorumRequired: $panel.consensusQuorum,
      consensusQuorumUnit: "providers",
      successfulRouteCount: ($successful_routes | length),
      successfulRouteIds: [$successful_routes[].id],
      successfulProviderCount: ($successful_providers | length),
      successfulProviders: $successful_providers,
      quorumMet: (($successful_routes | length) >= $panel.quorum),
      consensusEligible: (
        $policy == "consensus" and
        (($successful_routes | length) >= $panel.quorum) and
        (($successful_providers | length) >= $panel.consensusQuorum) and
        ($panel.sampling == null or ($successful_providers | length) >= 2)
      ),
      sampling: ($panel.sampling // null),
      results: $ordered,
      unavailableRoutes: $unavailable,
      sameProviderCorroboration: $same_provider,
      interpretationRequired: true
    }'
}

scratch_root() {
  local root="${TMPDIR:-/tmp}"
  [[ "$root" == /* ]] || die "TMPDIR must be an absolute path"
  while [[ "$root" == */ && "$root" != / ]]; do root="${root%/}"; done
  printf '%s\n' "$root"
}

# Caller files live in one fixed-shape directory so cleanup can refuse anything else.
create_scratch() {
  [[ $# -eq 0 ]] || die "scratch takes no arguments"
  local root directory
  root="$(scratch_root)"
  directory="$(mktemp -d "$root/second-opinion.XXXXXXXXXX")" || die "could not create a scratch directory under $root"
  chmod 700 "$directory"
  printf '%s\n' "$directory"
}

remove_scratch() {
  [[ $# -eq 1 ]] || die "cleanup takes exactly one scratch directory"
  local root directory="${1%/}"
  root="$(scratch_root)"
  [[ "${directory%/*}" == "$root" && "${directory##*/}" =~ ^second-opinion\.[A-Za-z0-9]{10}$ ]] || \
    die "refusing to remove $1: not a second-opinion scratch directory directly under $root"
  [[ -e "$directory" || -L "$directory" ]] || return 0
  [[ -d "$directory" && ! -L "$directory" && -O "$directory" ]] || \
    die "refusing to remove $1: not a directory owned by the current user"
  rm -rf -- "$directory"
}

command_name="${1:-help}"
shift || true
case "$command_name" in
  check) check_panel false "$@" ;;
  check-config) check_config "$@" ;;
  run-local) run_local "$@" ;;
  run-openrouter) run_openrouter "$@" ;;
  decline-openrouter) decline_openrouter "$@" ;;
  evaluate) evaluate_results "$@" ;;
  scratch) create_scratch "$@" ;;
  cleanup) remove_scratch "$@" ;;
  help|--help|-h) usage ;;
  *) die "unknown command: $command_name" ;;
esac
