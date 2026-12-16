#!/usr/bin/env bash
# Query a configured OpenRouter panel subset with bounded input/output.
# The caller must obtain explicit per-run consent before passing --confirmed.
set -euo pipefail

readonly API_URL="https://openrouter.ai/api/v1/chat/completions"
readonly DEFAULT_CONFIG_PATH="${HOME}/.agents/second-opinion/config.json"
readonly DEFAULT_PROFILE="extreme"
readonly HARD_MAX_MODELS=8
readonly HARD_MAX_PARALLEL=4
readonly HARD_MAX_PROMPT_BYTES=65536
readonly HARD_MAX_OUTPUT_TOKENS=128000
readonly HARD_MAX_RESPONSE_BYTES=1048576
readonly HARD_MAX_TIMEOUT_SECONDS=1800
readonly COMPLETION_MARKER='<!-- SECOND_OPINION_COMPLETE -->'
COMPLETION_CONTRACT="Return a complete answer in this response using only the user message. "
COMPLETION_CONTRACT+="Do not announce future inspection or tool use. You have no tools or repository access. "
COMPLETION_CONTRACT+="End only a completed answer with this marker on its own final line: $COMPLETION_MARKER"
readonly COMPLETION_CONTRACT

usage() {
  cat <<'USAGE'
Usage:
  openrouter-panel.sh check [--profile NAME] [--config FILE]
  openrouter-panel.sh completion-contract-bytes|completion-contract-sha256
  openrouter-panel.sh run --confirmed --prompt-file FILE --profile-sha256 DIGEST
                          [--profile NAME] [--config FILE] [--timeout SECONDS]

Configuration defaults to ~/.agents/second-opinion/config.json. A profile contains
1-8 unique OpenRouter models and limits no greater than the compiled safety
ceilings: 4 concurrent requests, 65,536 prompt bytes, 128,000 output tokens per
model, a 1,048,576-byte HTTP response transport cap, and 1,800 seconds per request.
The prompt ceiling includes the fixed completion contract and sanitized user message.

An OpenRouter API key is required only for run. The helper uses
OPENROUTER_API_KEY when set, otherwise secret-api-key with SECRET_API_KEY_PROJECT.
The config contains model identities and limits, never credentials. The helper
adds a fixed completion contract, strips its marker, and returns non-compliant
transport-success responses as status=incomplete. Optional model effort is sent
as reasoning.effort; maxOutputTokens may lower the profile output-token ceiling.
USAGE
}

die() {
  echo "ERROR: $*" >&2
  exit 1
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || die "$1 is required"
}

completion_contract_bytes() {
  printf '%s' "$COMPLETION_CONTRACT" | wc -c | tr -d '[:space:]'
}

load_openrouter_api_key() {
  [[ -z "${OPENROUTER_API_KEY:-}" ]] || return 0
  [[ -n "${SECRET_API_KEY_PROJECT:-}" ]] || return 0
  command -v secret-api-key >/dev/null 2>&1 || return 0
  OPENROUTER_API_KEY="$(secret-api-key lookup openrouter "$SECRET_API_KEY_PROJECT" 2>/dev/null || true)"
}

append_problem() {
  local message="$1"
  PROBLEMS_JSON="$(jq -c --arg message "$message" '. + [$message]' <<< "$PROBLEMS_JSON")"
}

profile_sha256() {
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

completion_contract_sha256() {
  printf '%s' "$COMPLETION_CONTRACT" | profile_sha256
}

profile_binding_sha256() {
  local contract_sha256
  contract_sha256="$(completion_contract_sha256)" || return 1
  jq -cS --arg contract_sha256 "$contract_sha256" \
    '. + {completionContractSha256: $contract_sha256}' <<< "$PROFILE_JSON" |
    profile_sha256
}

parse_location_args() {
  CONFIG_PATH="$DEFAULT_CONFIG_PATH"
  PROFILE_NAME="$DEFAULT_PROFILE"
  REMAINING_ARGS=()

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --config)
        [[ $# -ge 2 ]] || die "--config requires a path"
        CONFIG_PATH="$2"
        shift 2
        ;;
      --profile)
        [[ $# -ge 2 ]] || die "--profile requires a name"
        PROFILE_NAME="$2"
        shift 2
        ;;
      *)
        REMAINING_ARGS+=("$1")
        shift
        ;;
    esac
  done
}

validate_profile() {
  PROFILE_JSON=""

  if [[ ! -f "$CONFIG_PATH" ]]; then
    PROFILE_ERROR="config file not found: $CONFIG_PATH"
    return 1
  fi
  if ! jq -e . "$CONFIG_PATH" >/dev/null 2>&1; then
    PROFILE_ERROR="config is not valid JSON: $CONFIG_PATH"
    return 1
  fi
  if ! jq -e '.version == 1 and (.profiles | type == "object")' "$CONFIG_PATH" >/dev/null 2>&1; then
    PROFILE_ERROR="config must declare version 1 and a profiles object"
    return 1
  fi

  PROFILE_JSON="$(jq -c --arg profile "$PROFILE_NAME" '.profiles[$profile] // empty' "$CONFIG_PATH")"
  if [[ -z "$PROFILE_JSON" ]]; then
    PROFILE_ERROR="profile not found: $PROFILE_NAME"
    return 1
  fi

  if ! jq -e '
    .limits.maxOutputTokensPerModel as $output_ceiling |
    (.models | type == "array") and
    (.models | length >= 1) and
    (.models | length <= 8) and
    (all(.models[];
      (.model | type == "string") and
      (.model | test("^openrouter/~?[A-Za-z0-9][A-Za-z0-9._-]*/.+$")) and
      (.vendor | type == "string") and (.vendor | length > 0) and
      ((has("role") | not) or (.role | type == "string" and length > 0)) and
      ((has("effort") | not) or
        (.effort | type == "string" and test("^(none|minimal|low|medium|high|xhigh|max)$"))) and
      ((has("maxOutputTokens") | not) or
        (.maxOutputTokens | type == "number" and floor == . and . >= 1 and . <= $output_ceiling))
    )) and
    ([.models[].model] | unique | length) == (.models | length)
  ' <<< "$PROFILE_JSON" >/dev/null 2>&1; then
    PROFILE_ERROR="profile models must contain 1-$HARD_MAX_MODELS unique model IDs in canonical form, valid optional role and effort, and maxOutputTokens within the profile ceiling"
    return 1
  fi

  if ! jq -e \
    --argjson hard_parallel "$HARD_MAX_PARALLEL" \
    --argjson hard_prompt "$HARD_MAX_PROMPT_BYTES" \
    --argjson hard_output "$HARD_MAX_OUTPUT_TOKENS" \
    --argjson hard_timeout "$HARD_MAX_TIMEOUT_SECONDS" \
    --argjson contract_bytes "$(completion_contract_bytes)" '
      (.limits | type == "object") and
      (.limits.maxParallel | type == "number" and floor == . and . >= 1 and . <= $hard_parallel) and
      (.limits.maxPromptBytes | type == "number" and floor == . and . > $contract_bytes and . <= $hard_prompt) and
      (.limits.maxOutputTokensPerModel | type == "number" and floor == . and . >= 1 and . <= $hard_output) and
      (.limits.defaultTimeoutSeconds | type == "number" and floor == . and . >= 1 and . <= $hard_timeout)
    ' <<< "$PROFILE_JSON" >/dev/null 2>&1; then
    PROFILE_ERROR="profile limits must be positive integers within compiled safety ceilings; maxPromptBytes must exceed the fixed completion contract"
    return 1
  fi

  PROFILE_JSON="$(jq -c '.models[] |= (.role //= "independent review")' <<< "$PROFILE_JSON")"
  PROFILE_ERROR=""
  return 0
}

check_configuration() {
  parse_location_args "$@"
  [[ ${#REMAINING_ARGS[@]} -eq 0 ]] || die "unknown check argument: ${REMAINING_ARGS[0]}"

  if ! command -v jq >/dev/null 2>&1; then
    printf '%s\n' '{"ready":false,"problems":["jq is not installed; config cannot be parsed"],"auth":"unknown","curl":"unknown","models":[]}'
    return
  fi

  PROBLEMS_JSON='[]'
  local auth_status="missing"
  local curl_status="available"

  command -v curl >/dev/null 2>&1 || {
    curl_status="missing"
    append_problem "curl is not installed"
  }
  load_openrouter_api_key
  if [[ -n "${OPENROUTER_API_KEY:-}" ]]; then
    auth_status="configured (not network-verified)"
  else
    append_problem "OpenRouter API key is not configured"
  fi

  if ! validate_profile; then
    append_problem "$PROFILE_ERROR"
    PROFILE_JSON='{"models":[],"limits":null}'
  fi

  local digest=""
  if ! digest="$(profile_binding_sha256)"; then
    append_problem "a SHA-256 command is required (sha256sum, shasum, or openssl)"
  fi

  jq -n \
    --arg auth "$auth_status" \
    --arg curl "$curl_status" \
    --arg config "$CONFIG_PATH" \
    --arg profile "$PROFILE_NAME" \
    --argjson profile_data "$PROFILE_JSON" \
    --arg profile_sha256 "$digest" \
    --argjson problems "$PROBLEMS_JSON" \
    --argjson hard_max_models "$HARD_MAX_MODELS" \
    --argjson hard_max_parallel "$HARD_MAX_PARALLEL" \
    --argjson hard_max_prompt_bytes "$HARD_MAX_PROMPT_BYTES" \
    --argjson hard_max_output_tokens "$HARD_MAX_OUTPUT_TOKENS" \
    --argjson hard_max_response_bytes "$HARD_MAX_RESPONSE_BYTES" \
    --argjson hard_max_timeout_seconds "$HARD_MAX_TIMEOUT_SECONDS" \
    --argjson completion_contract_bytes "$(completion_contract_bytes)" \
    --arg completion_contract_sha256 "$(completion_contract_sha256)" '
    {
      ready: ($problems | length == 0),
      auth: $auth,
      curl: $curl,
      config: $config,
      profile: $profile,
      profile_sha256: $profile_sha256,
      models: ($profile_data.models | map(. + {provider: (.model | sub("^openrouter/~?"; "") | split("/")[0])})),
      profile_limits: $profile_data.limits,
      hard_limits: {
        max_models: $hard_max_models,
        max_parallel: $hard_max_parallel,
        max_prompt_bytes: $hard_max_prompt_bytes,
        max_output_tokens_per_model: $hard_max_output_tokens,
        max_response_bytes: $hard_max_response_bytes,
        max_timeout_seconds: $hard_max_timeout_seconds
      },
      completion_contract: {
        bytes: $completion_contract_bytes,
        sha256: $completion_contract_sha256
      },
      problems: $problems
    }'
}

write_result() {
  local canonical_model="$1"
  local vendor="$2"
  local provider="$3"
  local role="$4"
  local response_file="$5"
  local curl_status="$6"
  local result_file="$7"

  if [[ "$curl_status" -eq 0 ]] \
    && jq -e '((.choices[0] | type) == "object") or ((.error | type) == "object")' "$response_file" >/dev/null 2>&1; then
    jq -n \
      --arg model "$canonical_model" \
      --arg vendor "$vendor" \
      --arg provider "$provider" \
      --arg role "$role" \
      --arg completion_marker "$COMPLETION_MARKER" \
      --slurpfile response "$response_file" '
      def bounded_string($value; $limit):
        if ($value | type) == "string" then $value[0:$limit] else null end;
      def normalized_finish_reason($value):
        if ($value | type) != "string" then "unknown"
        else
          ($value | ascii_downcase) as $normalized |
          if (["stop", "length", "tool_calls", "function_call", "content_filter", "error"] |
              index($normalized)) != null
          then $normalized
          else "other"
          end
        end;
      ($response[0]) as $raw |
      ($raw.choices[0] // {}) as $choice |
      ($choice.message // {}) as $message |
      ($raw.error // null) as $response_error |
      (if ($message.content | type) == "string" then $message.content else null end) as $content |
      (if ($message.tool_calls | type) == "array" then ($message.tool_calls | length)
       elif ($message.function_call | type) == "object" then 1
       else 0
       end) as $tool_call_count |
      (normalized_finish_reason($choice.finish_reason)) as $finish_reason |
      (($content // "") | sub("[[:space:]]+$"; "")) as $trimmed_content |
      ($trimmed_content | endswith("\n" + $completion_marker)) as $has_completion_marker |
      (if $has_completion_marker
       then ($trimmed_content[0:(-(($completion_marker | length) + 1))] |
             sub("[[:space:]]+$"; ""))
       else $content
       end) as $visible_response |
      ($response_error == null and
       $finish_reason == "stop" and
       $tool_call_count == 0 and
       $has_completion_marker and
       (($visible_response // "") | test("\\S"))) as $completed |
      (if $response_error != null
       then (bounded_string($response_error.message; 1024) // "OpenRouter request failed")
       elif $completed then null
       elif $tool_call_count > 0 or $finish_reason == "tool_calls" or $finish_reason == "function_call"
       then "OpenRouter generation attempted a tool call; panel routes have no tools"
       elif $finish_reason != "stop"
       then "OpenRouter generation was incomplete (finish reason: \($finish_reason))"
       elif $content == null or (($content | test("\\S")) | not)
       then "OpenRouter generation returned no textual response"
       elif ($has_completion_marker | not)
       then "OpenRouter response omitted the required completion marker"
       else "OpenRouter response contained no completed content before the completion marker"
       end) as $result_error |
      {
        model: $model,
        vendor: $vendor,
        provider: $provider,
        role: $role,
        status: (if $response_error != null then "error" elif $completed then "ok" else "incomplete" end),
        response: $visible_response,
        error: $result_error,
        curl_exit_code: (if $response_error != null then 0 else null end),
        usage: ($raw.usage // null),
        termination: {
          finishReason: $finish_reason,
          reportedFinishReason: bounded_string($choice.finish_reason; 128),
          nativeFinishReason: bounded_string(($choice.native_finish_reason // $raw.native_finish_reason); 128),
          responseId: bounded_string(($raw.id // $raw.generation_id); 128),
          responseModel: bounded_string($raw.model; 256),
          responseProvider: bounded_string($raw.provider; 128),
          errorType: bounded_string(($response_error.metadata.error_type // $raw.error_type); 128),
          toolCallCount: $tool_call_count
        }
      }' > "$result_file"
    return
  fi

  local message="OpenRouter request failed"
  if jq -e . "$response_file" >/dev/null 2>&1; then
    message="$(jq -r '.error.message // .message // "OpenRouter request failed"' "$response_file")"
  elif [[ -s "$response_file" ]]; then
    message="OpenRouter returned a non-JSON error response"
  fi

  jq -n \
    --arg model "$canonical_model" \
    --arg vendor "$vendor" \
    --arg provider "$provider" \
    --arg role "$role" \
    --arg message "$message" \
    --argjson exit_code "$curl_status" \
    '{model: $model, vendor: $vendor, provider: $provider, role: $role, status: "error", error: $message, curl_exit_code: $exit_code}' \
    > "$result_file"
}

call_model() {
  local canonical_model="$1"
  local vendor="$2"
  local role="$3"
  local prompt_file="$4"
  local timeout_seconds="$5"
  local max_output_tokens="$6"
  local work_dir="$7"
  local index="$8"
  local effort="${9:-}"
  local api_model="${canonical_model#openrouter/}"
  local provider="${api_model%%/*}"
  provider="${provider#\~}"
  local request_file
  local response_file
  local result_file
  local curl_config
  request_file="$(printf '%s/request-%03d.json' "$work_dir" "$index")"
  response_file="$(printf '%s/response-%03d.json' "$work_dir" "$index")"
  result_file="$(printf '%s/result-%03d.json' "$work_dir" "$index")"
  curl_config="$(printf '%s/curl-%03d.config' "$work_dir" "$index")"

  jq -n \
    --arg model "$api_model" \
    --arg completion_contract "$COMPLETION_CONTRACT" \
    --rawfile prompt "$prompt_file" \
    --arg effort "$effort" \
    --argjson max_tokens "$max_output_tokens" '
    {
      model: $model,
      messages: [
        {role: "system", content: $completion_contract},
        {role: "user", content: $prompt}
      ],
      max_tokens: $max_tokens,
      temperature: 0.2
    } + (if $effort == "" then {} else {reasoning: {effort: $effort}} end)' > "$request_file"

  : > "$response_file"
  local curl_status=0
  # A curl config file keeps the bearer token out of argv and works on versions
  # older than --header @file (introduced in curl 7.55). HTTP error bodies are
  # parsed below, while transport failures still produce a nonzero exit code.
  {
    printf 'silent\nshow-error\nmax-time = %s\nmax-filesize = %s\n' \
      "$timeout_seconds" "$HARD_MAX_RESPONSE_BYTES"
    printf 'header = "Authorization: Bearer %s"\n' "$OPENROUTER_API_KEY"
    printf 'header = "Content-Type: application/json"\n'
    printf 'data-binary = "@%s"\noutput = "%s"\nurl = "%s"\n' \
      "$request_file" "$response_file" "$API_URL"
  } > "$curl_config"
  # --disable stops a user ~/.curlrc from adding trace-ascii or dump-header,
  # which would write the bearer token to disk.
  curl --disable --config "$curl_config" || curl_status=$?

  local response_bytes
  response_bytes="$(wc -c < "$response_file" | tr -d '[:space:]')"
  if (( curl_status == 63 || response_bytes > HARD_MAX_RESPONSE_BYTES )); then
    curl_status=63
    printf '{"error":{"message":"OpenRouter response exceeded the %s-byte transport cap"}}\n' \
      "$HARD_MAX_RESPONSE_BYTES" > "$response_file"
  fi

  write_result "$canonical_model" "$vendor" "$provider" "$role" "$response_file" "$curl_status" "$result_file"
}

run_panel() {
  local confirmed=false
  local prompt_file=""
  local timeout_override=""
  local expected_profile_sha256=""

  parse_location_args "$@"
  if [[ ${#REMAINING_ARGS[@]} -gt 0 ]]; then
    set -- "${REMAINING_ARGS[@]}"
  else
    set --
  fi
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --confirmed)
        confirmed=true
        shift
        ;;
      --prompt-file)
        [[ $# -ge 2 ]] || die "--prompt-file requires a path"
        prompt_file="$2"
        shift 2
        ;;
      --timeout)
        [[ $# -ge 2 ]] || die "--timeout requires seconds"
        timeout_override="$2"
        shift 2
        ;;
      --profile-sha256)
        [[ $# -ge 2 ]] || die "--profile-sha256 requires a digest"
        expected_profile_sha256="$2"
        shift 2
        ;;
      *)
        die "unknown run argument: $1"
        ;;
    esac
  done

  [[ "$confirmed" == true ]] || die "refusing metered requests without --confirmed"
  [[ -n "$prompt_file" ]] || die "--prompt-file is required"
  [[ -f "$prompt_file" ]] || die "prompt file not found: $prompt_file"
  [[ -s "$prompt_file" ]] || die "prompt file is empty; refusing metered requests"
  [[ "$expected_profile_sha256" =~ ^[a-f0-9]{64}$ ]] || die "--profile-sha256 must be the SHA-256 digest from check"

  require_command curl
  require_command jq
  validate_profile || die "$PROFILE_ERROR"
  local actual_profile_sha256
  actual_profile_sha256="$(profile_binding_sha256)" || \
    die "a SHA-256 command is required (sha256sum, shasum, or openssl)"
  [[ "$actual_profile_sha256" == "$expected_profile_sha256" ]] || \
    die "profile changed since check; rerun check and obtain fresh consent"
  load_openrouter_api_key
  [[ -n "${OPENROUTER_API_KEY:-}" ]] || die "OpenRouter API key is not configured"
  case "$OPENROUTER_API_KEY" in
    *$'\n'*|*$'\r'*|*\"*|*\\*) die "OPENROUTER_API_KEY contains unsupported characters" ;;
  esac

  local max_parallel
  local max_prompt_bytes
  local timeout_seconds
  local model_count
  max_parallel="$(jq -r '.limits.maxParallel' <<< "$PROFILE_JSON")"
  max_prompt_bytes="$(jq -r '.limits.maxPromptBytes' <<< "$PROFILE_JSON")"
  timeout_seconds="$(jq -r '.limits.defaultTimeoutSeconds' <<< "$PROFILE_JSON")"
  model_count="$(jq -r '.models | length' <<< "$PROFILE_JSON")"

  if [[ -n "$timeout_override" ]]; then
    [[ "$timeout_override" =~ ^[0-9]+$ ]] || die "timeout must be an integer number of seconds"
    (( timeout_override >= 1 && timeout_override <= HARD_MAX_TIMEOUT_SECONDS )) || \
      die "timeout must be between 1 and $HARD_MAX_TIMEOUT_SECONDS seconds"
    timeout_seconds="$timeout_override"
  fi

  local prompt_bytes contract_bytes request_prompt_bytes
  prompt_bytes="$(wc -c < "$prompt_file" | tr -d '[:space:]')"
  contract_bytes="$(completion_contract_bytes)"
  request_prompt_bytes=$((prompt_bytes + contract_bytes))
  (( request_prompt_bytes <= max_prompt_bytes )) || \
    die "prompt plus completion contract is $request_prompt_bytes bytes; profile maximum is $max_prompt_bytes (summarize before retrying)"

  WORK_DIR="$(mktemp -d)"
  chmod 700 "$WORK_DIR"
  trap 'rm -rf "$WORK_DIR"' EXIT

  # Keep the bearer token out of argv/process listings and curl's config private.
  umask 077

  local index=0
  while (( index < model_count )); do
    local -a pids=()
    local launched=0
    while (( index < model_count && launched < max_parallel )); do
      local canonical_model
      local vendor
      local role effort max_output_tokens
      canonical_model="$(jq -r --argjson index "$index" '.models[$index].model' <<< "$PROFILE_JSON")"
      vendor="$(jq -r --argjson index "$index" '.models[$index].vendor' <<< "$PROFILE_JSON")"
      role="$(jq -r --argjson index "$index" '.models[$index].role' <<< "$PROFILE_JSON")"
      effort="$(jq -r --argjson index "$index" '.models[$index].effort // empty' <<< "$PROFILE_JSON")"
      max_output_tokens="$(jq -r --argjson index "$index" '.models[$index].maxOutputTokens // .limits.maxOutputTokensPerModel' <<< "$PROFILE_JSON")"

      call_model "$canonical_model" "$vendor" "$role" "$prompt_file" "$timeout_seconds" \
        "$max_output_tokens" "$WORK_DIR" "$index" "$effort" &
      pids+=("$!")
      index=$((index + 1))
      launched=$((launched + 1))
    done

    local pid
    for pid in "${pids[@]}"; do
      wait "$pid"
    done
  done

  jq -s '.' "$WORK_DIR"/result-*.json
}

command_name="${1:-help}"
shift || true

case "$command_name" in
  check)
    check_configuration "$@"
    ;;
  completion-contract-bytes)
    [[ $# -eq 0 ]] || die "completion-contract-bytes takes no arguments"
    completion_contract_bytes
    ;;
  completion-contract-sha256)
    [[ $# -eq 0 ]] || die "completion-contract-sha256 takes no arguments"
    completion_contract_sha256 || die "a SHA-256 command is required"
    ;;
  run)
    run_panel "$@"
    ;;
  help|--help|-h)
    usage
    ;;
  *)
    die "unknown command: $command_name"
    ;;
esac
