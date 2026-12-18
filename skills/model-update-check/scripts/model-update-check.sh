#!/usr/bin/env bash
# Read-only audit of configured Pi/router and second-opinion panel model IDs.
set -euo pipefail

readonly DEFAULT_ROUTER_CONFIG="${HOME}/.pi/agent/model-tier-router.json"
readonly DEFAULT_CONSENSUS_CONFIG="${HOME}/.agents/second-opinion/config.json"
readonly MODELS_DEV_URL="${MODELS_DEV_URL:-https://models.dev/api.json}"
readonly OPENROUTER_MODELS_URL="${OPENROUTER_MODELS_URL:-https://openrouter.ai/api/v1/models}"
readonly PI_PACKAGE_URL="${PI_PACKAGE_URL:-https://registry.npmjs.org/@earendil-works%2Fpi-coding-agent/latest}"
readonly PI_BREW_FORMULA="${PI_BREW_FORMULA:-pi-coding-agent}"
readonly PI_BREW_API_URL="${PI_BREW_API_URL:-https://formulae.brew.sh/api/formula/${PI_BREW_FORMULA}.json}"
readonly PI_BREW_CORE_TAP="homebrew/core"
readonly PI_BREW_CORE_REPOSITORY="Homebrew/homebrew-core"

router_config="$DEFAULT_ROUTER_CONFIG"
consensus_config="$DEFAULT_CONSENSUS_CONFIG"
offline=false
billing_policy="${HOME}/.pi/agent/pi-spend-billing-policy.json"
launcher_config="${HOME}/.pi/agent/pl-launcher.json"
settings_config="${PI_CODING_AGENT_DIR:-${HOME}/.pi/agent}/settings.json"
startup_args=()
evidence_args=()
refresh_args=()
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() {
  cat <<'USAGE'
Usage: model-update-check.sh [--offline]
                             [--router-config FILE]
                             [--consensus-config FILE] [--billing-policy FILE]
                             [--launcher-config FILE] [--settings-config FILE]
                             [--evidence FILE|-]
                             [--refresh-models --confirm-refresh] [--refresh-timeout SECONDS]

Default/offline audits are read-only. Emits JSON with config locations, complete
candidate discovery and evidence-backed migration previews. No configuration edits
or inference. Refresh requires separate current-run authorization: Pi natively reads
auth.json/models.json, performs network activity and persists catalogs; auth effects
are version-dependent. Failure can leave partial effects. No package-update fallback.
USAGE
}

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --offline)
      offline=true
      shift
      ;;
    --router-config)
      [[ $# -ge 2 ]] || die "--router-config requires a path"
      router_config="$2"
      shift 2
      ;;
    --consensus-config)
      [[ $# -ge 2 ]] || die "--consensus-config requires a path"
      consensus_config="$2"
      shift 2
      ;;
    --billing-policy)
      [[ $# -ge 2 ]] || die "--billing-policy requires a path"
      billing_policy="$2"
      shift 2
      ;;
    --launcher-config)
      [[ $# -ge 2 ]] || die "--launcher-config requires a path"
      launcher_config="$2"
      startup_args+=(--launcher-required)
      shift 2
      ;;
    --settings-config)
      [[ $# -ge 2 ]] || die "--settings-config requires a path"
      settings_config="$2"
      startup_args+=(--settings-required)
      shift 2
      ;;
    --evidence)
      [[ $# -ge 2 ]] || die "--evidence requires a path"
      evidence_args=(--evidence "$2")
      shift 2
      ;;
    --refresh-models)
      refresh_args+=(--requested)
      shift
      ;;
    --confirm-refresh)
      refresh_args+=(--confirmed)
      shift
      ;;
    --refresh-timeout)
      [[ $# -ge 2 ]] || die "--refresh-timeout requires seconds"
      refresh_args+=(--timeout "$2")
      shift 2
      ;;
    --help|-h)
      usage
      exit 0
      ;;
    *)
      die "unknown argument: $1"
      ;;
  esac
done

command -v jq >/dev/null 2>&1 || die "jq is required"
command -v python3 >/dev/null 2>&1 || die "Python 3.10+ is required"

work_dir="$(mktemp -d)"
trap 'rm -rf "$work_dir"' EXIT

router_entries="$work_dir/router-entries.json"
consensus_entries="$work_dir/consensus-entries.json"
configured_entries="$work_dir/configured-entries.json"
pi_models="$work_dir/pi-models.json"
live_catalog="$work_dir/models-dev.json"
openrouter_catalog="$work_dir/openrouter-models.json"
pi_package="$work_dir/pi-package.json"
brew_info="$work_dir/brew-info.json"
brew_api="$work_dir/brew-api.json"
bump_prs="$work_dir/bump-prs.json"

printf '[]\n' > "$router_entries"
printf '[]\n' > "$consensus_entries"
printf '[]\n' > "$pi_models"
printf '{}\n' > "$live_catalog"
printf '{"data":[]}\n' > "$openrouter_catalog"
printf '{}\n' > "$pi_package"
printf '{}\n' > "$brew_info"

if [[ "${evidence_args[1]:-}" == "-" ]]; then
  python3 -c 'import sys; data = sys.stdin.buffer.read(65537); sys.exit(2) if len(data) > 65536 else sys.stdout.buffer.write(data)' \
    > "$work_dir/evidence.json" || die "stdin evidence exceeds 64 KiB or could not be read"
  evidence_args=(--evidence "$work_dir/evidence.json" --evidence-origin stdin)
fi

refresh_result="$work_dir/refresh.json"
[[ "$offline" == false ]] || refresh_args+=(--offline)
python3 -B "$SCRIPT_DIR/catalog_refresh.py" "${refresh_args[@]}" > "$refresh_result" || {
  jq -e 'type == "object" and has("status")' "$refresh_result" >/dev/null || die "invalid refresh request"
}

router_snapshot="$work_dir/router.json"
panel_snapshot="$work_dir/panel.json"
spend_snapshot="$work_dir/spend.json"
for pair in router panel spend; do
  case "$pair" in
    router) source="$router_config"; destination="$router_snapshot" ;;
    panel) source="$consensus_config"; destination="$panel_snapshot" ;;
    spend) source="$billing_policy"; destination="$spend_snapshot" ;;
  esac
  if [[ -f "$source" ]]; then
    # One private input snapshot shared by validation, digest and preview.
    cp -f -- "$source" "$destination" || die "unable to snapshot $pair config"
  fi
done

router_status="ok"
if [[ ! -f "$router_snapshot" ]]; then
  router_status="missing"
elif ! jq -e '
  (.tiers | type == "object") and
  all(.tiers | to_entries[];
    (.value.candidates | type == "array") and
    all(.value.candidates[]; (.model | type == "string") and (.model | contains("/")))
  )
' "$router_snapshot" >/dev/null 2>&1; then
  router_status="invalid"
else
  jq -c --arg config "$router_config" '
    [
      .tiers | to_entries[] as $tier |
      $tier.value.candidates[] |
      (.model | split("/")) as $parts |
      ($parts[0]) as $pi_provider |
      {
        source: "model-tier-router",
        config: $config,
        usage: $tier.key,
        model: .model,
        metered: (.metered // null),
        piProvider: $pi_provider,
        catalogProvider: (
          if $pi_provider == "openai-codex" then "openai"
          elif $pi_provider == "google-gemini-cli" then "google"
          else $pi_provider
          end
        ),
        catalogModel: ($parts[1:] | join("/"))
      }
    ]
  ' "$router_snapshot" > "$router_entries"
fi

consensus_status="ok"
if [[ ! -f "$panel_snapshot" ]]; then
  consensus_status="missing"
elif ! jq -e \
  --argjson max_routes 8 \
  --argjson max_parallel 8 \
  --argjson max_prompt 65536 \
  --argjson max_output 128000 \
  --argjson max_timeout 1800 '
  def canonical_openrouter:
    type == "string" and test("^openrouter/~?[A-Za-z0-9][A-Za-z0-9._-]*/.+$");
  def valid_limits:
    type == "object" and
    (.maxParallel | type == "number" and floor == . and . >= 1 and . <= $max_parallel) and
    (.maxPromptBytes | type == "number" and floor == . and . >= 1 and . <= $max_prompt) and
    (.maxOutputTokensPerModel | type == "number" and floor == . and . >= 1 and . <= $max_output) and
    (.defaultTimeoutSeconds | type == "number" and floor == . and . >= 1 and . <= $max_timeout);
  def valid_quorum($maximum):
    type == "number" and floor == . and . >= 1 and . <= $maximum;
  def route_provider:
    if .kind == "local" then ({claude:"anthropic",codex:"openai",gemini:"google"}[.agent])
    else (.model | sub("^openrouter/~?"; "") | split("/")[0] | ascii_downcase)
    end;
  def valid_optional_enabled:
    (has("enabled") | not) or (.enabled | type == "boolean");
  def valid_openrouter_options($output_ceiling):
    ((has("effort") | not) or
      (.effort | type == "string" and test("^(none|minimal|low|medium|high|xhigh|max)$"))) and
    ((has("maxOutputTokens") | not) or
      (.maxOutputTokens | type == "number" and floor == . and . >= 1 and . <= $output_ceiling));
  def valid_route($output_ceiling):
    (.id | type == "string" and test("^[A-Za-z0-9][A-Za-z0-9._-]*$")) and
    (.role | type == "string" and length > 0) and
    valid_optional_enabled and
    ((.kind == "local" and
      (has("maxOutputTokens") | not) and
      (.agent == "claude" or .agent == "codex" or .agent == "gemini") and
      ((has("model") | not) or (.model | type == "string" and length > 0)) and
      ((has("effort") | not) or
       (.agent == "claude" and (.effort | test("^(low|medium|high|xhigh|max)$"))) or
       (.agent == "codex" and (.effort | test("^(minimal|low|medium|high|xhigh)$"))))) or
     (.kind == "openrouter" and
      (.model | canonical_openrouter) and
      (.vendor | type == "string" and length > 0) and
      (has("agent") | not) and valid_openrouter_options($output_ceiling)));
  def valid_legacy:
    (.limits.maxOutputTokensPerModel) as $output_ceiling |
    (.models | length >= 1 and length <= $max_routes) and
    all(.models[];
      (.model | canonical_openrouter) and
      (.vendor | type == "string" and length > 0) and
      (.role | type == "string" and length > 0) and
      valid_openrouter_options($output_ceiling)) and
    ([.models[].model] | unique | length) == (.models | length) and
    (
      (.models | length) as $route_count |
      ([.models[].model | sub("^openrouter/~?"; "") | split("/")[0] | ascii_downcase] | unique | length) as $provider_count |
      ((.quorum // ([2, $route_count] | min)) | valid_quorum($route_count)) and
      ((.consensusQuorum // ([((.quorum // ([2, $route_count] | min))), $provider_count] | min)) | valid_quorum($provider_count))
    );
  def valid_routes:
    (.limits.maxOutputTokensPerModel) as $output_ceiling |
    (.routes | length >= 1 and length <= $max_routes) and
    all(.routes[]; valid_route($output_ceiling)) and
    ([.routes[].id] | unique | length) == (.routes | length) and
    ([.routes[] | if .kind == "local" then ("local/" + .agent + "/" + (.model // "native-default")) else .model end] | unique | length) == (.routes | length) and
    (
      ([.routes[] | select(.enabled != false)]) as $enabled_routes |
      ($enabled_routes | length) as $route_count |
      ([$enabled_routes[] | route_provider] | unique | length) as $provider_count |
      (.quorum | valid_quorum($route_count)) and
      ((.consensusQuorum // ([.quorum, $provider_count] | min)) | valid_quorum($provider_count))
    );
  def valid_profile:
    valid_optional_enabled and
    ((((.models | type) == "array") and (has("routes") | not)) or
     (((.routes | type) == "array") and (has("models") | not))) and
    (.limits | valid_limits) and
    (if has("models") then valid_legacy else valid_routes end);
  (.version == 1) and
  (.profiles | type == "object") and
  ((has("modelPolicies") | not) or (.modelPolicies | type == "object" and all(to_entries[];
    (.key | canonical_openrouter) and
    (.value | type == "object" and .metered == true and (.consent == "ask" or .consent == "allow"))))) and
  all(.profiles[]; valid_profile)
' "$panel_snapshot" >/dev/null 2>&1; then
  consensus_status="invalid"
else
  jq -c --arg config "$consensus_config" '
    [
      .profiles | to_entries[] as $profile |
      select($profile.value.enabled != false) |
      (if $profile.value | has("models") then
        $profile.value.models[]
      else
        $profile.value.routes[] | select(.kind == "openrouter" and .enabled != false)
      end) as $entry |
      {
        source: "second-opinion",
        config: $config,
        usage: $profile.key,
        model: $entry.model,
        vendor: $entry.vendor,
        role: $entry.role,
        metered: true,
        piProvider: "openrouter",
        catalogProvider: "openrouter",
        catalogModel: ($entry.model | sub("^openrouter/"; ""))
      }
    ]
  ' "$panel_snapshot" > "$consensus_entries"
fi

jq -s 'add | unique_by([.source, .usage, .model])' \
  "$router_entries" "$consensus_entries" > "$configured_entries"

# One bounded, offline enumeration after any explicitly approved refresh.
python3 -B "$SCRIPT_DIR/catalog_refresh.py" --enumerate > "$work_dir/pi.json" || true
pi_status="$(jq -r '.status' "$work_dir/pi.json")"
pi_version="$(jq -r '.installedVersion // ""' "$work_dir/pi.json")"
jq '.models' "$work_dir/pi.json" > "$pi_models"

brew_status="missing"
brew_formula=""
brew_tap=""
brew_installed_version=""
brew_latest_version=""
brew_update_available=false
if command -v brew >/dev/null 2>&1; then
  brew_status="ok"
  if ! HOMEBREW_NO_AUTO_UPDATE=1 brew info --json=v2 "$PI_BREW_FORMULA" > "$brew_info" 2>/dev/null ||
    ! jq -e '.formulae | type == "array" and length == 1' "$brew_info" >/dev/null 2>&1; then
    brew_status="error"
    printf '{}\n' > "$brew_info"
  else
    brew_formula="$(jq -r '.formulae[0].name // ""' "$brew_info")"
    brew_tap="$(jq -r '.formulae[0].tap // ""' "$brew_info")"
    brew_installed_version="$(jq -r '(.formulae[0].installed // [] | map(.version) | last) // ""' "$brew_info")"
    brew_latest_version="$(jq -r '.formulae[0].versions.stable // ""' "$brew_info")"
    if [[ -z "$brew_installed_version" ]]; then
      brew_status="not-installed"
    else
      brew_update_available="$(jq -r '.formulae[0].outdated // false' "$brew_info")"
    fi
  fi
fi

models_dev_status="skipped"
openrouter_status="skipped"
pi_release_status="skipped"
claude_docs_status="skipped"
claude_docs="$work_dir/claude-model-config.md"
printf '' > "$claude_docs"
if [[ "$offline" == false ]]; then
  if ! command -v curl >/dev/null 2>&1; then
    models_dev_status="missing-curl"
    openrouter_status="missing-curl"
    pi_release_status="missing-curl"
    claude_docs_status="missing-curl"
  else
    models_dev_status="ok"
    if ! curl -q --fail --silent --show-error --location --max-time 30 --max-filesize 16777216 \
      "$MODELS_DEV_URL" --output "$live_catalog" 2>/dev/null ||
      ! jq -e 'type == "object" and all(.[]; type == "object" and ((.models // {}) | type == "object" and all(.[]; type == "object")))' "$live_catalog" >/dev/null 2>&1; then
      models_dev_status="error"
      printf '{}\n' > "$live_catalog"
    fi

    openrouter_status="ok"
    if ! curl -q --fail --silent --show-error --location --max-time 30 --max-filesize 16777216 \
      "$OPENROUTER_MODELS_URL" --output "$openrouter_catalog" 2>/dev/null ||
      ! jq -e '.data | type == "array" and all(.[]; type == "object" and (.id | type == "string"))' "$openrouter_catalog" >/dev/null 2>&1; then
      openrouter_status="error"
      printf '{"data":[]}\n' > "$openrouter_catalog"
    fi

    pi_release_status="ok"
    if ! curl -q --fail --silent --show-error --location --max-time 15 --max-filesize 1048576 \
      "$PI_PACKAGE_URL" --output "$pi_package" 2>/dev/null ||
      ! jq -e '.version | type == "string"' "$pi_package" >/dev/null 2>&1; then
      pi_release_status="error"
      printf '{}\n' > "$pi_package"
    fi
  fi
fi

# Upstream Homebrew evidence applies only to a homebrew-core installation.
brew_api_status="skipped"
brew_public_version=""
printf '{"status":"skipped","mergeQueue":null,"pullRequests":[]}\n' > "$bump_prs"
if [[ "$offline" == false ]]; then
  if [[ "$brew_status" != "ok" || "$brew_tap" != "$PI_BREW_CORE_TAP" ]]; then
    brew_api_status="not-applicable"
    printf '{"status":"not-applicable","mergeQueue":null,"pullRequests":[]}\n' > "$bump_prs"
  else
    if [[ "$models_dev_status" == "missing-curl" ]]; then
      brew_api_status="missing-curl"
    elif curl -q --fail --silent --show-error --location --max-time 15 --max-filesize 1048576 \
      "$PI_BREW_API_URL" --output "$brew_api" 2>/dev/null &&
      jq -e '.versions.stable | type == "string"' "$brew_api" >/dev/null 2>&1; then
      brew_api_status="ok"
      brew_public_version="$(jq -r '.versions.stable' "$brew_api")"
    else
      brew_api_status="error"
    fi
    python3 -B "$SCRIPT_DIR/homebrew_bump_prs.py" --formula "$brew_formula" \
      --repository "$PI_BREW_CORE_REPOSITORY" > "$bump_prs" ||
      printf '{"status":"error","mergeQueue":null,"pullRequests":[]}\n' > "$bump_prs"
  fi
fi

if [[ "$offline" == false && "$claude_docs_status" != "missing-curl" ]]; then
  claude_docs_status="ok"
  if ! curl -q --proto '=https' --fail --silent --show-error --max-time 15 --max-filesize 1048576 \
    "https://code.claude.com/docs/en/model-config.md" --output "$claude_docs" 2>/dev/null; then
    claude_docs_status="error"
  fi
fi
python3 -B "$SCRIPT_DIR/claude_discovery.py" --documentation "$claude_docs" \
  --documentation-status "$claude_docs_status" > "$work_dir/claude.json"

latest_pi_version="$(jq -r '.version // ""' "$pi_package")"
generated_at="$(date -u +'%Y-%m-%dT%H:%M:%SZ')"

jq -n \
  --arg generated_at "$generated_at" \
  --argjson offline "$offline" \
  --arg router_path "$router_config" \
  --arg router_status "$router_status" \
  --arg consensus_path "$consensus_config" \
  --arg consensus_status "$consensus_status" \
  --arg pi_status "$pi_status" \
  --arg pi_version "$pi_version" \
  --arg models_dev_status "$models_dev_status" \
  --arg models_dev_url "$MODELS_DEV_URL" \
  --arg openrouter_status "$openrouter_status" \
  --arg openrouter_url "$OPENROUTER_MODELS_URL" \
  --arg pi_release_status "$pi_release_status" \
  --arg latest_pi_version "$latest_pi_version" \
  --arg brew_status "$brew_status" \
  --arg brew_formula "$brew_formula" \
  --arg brew_tap "$brew_tap" \
  --arg brew_api_status "$brew_api_status" \
  --arg brew_api_url "$PI_BREW_API_URL" \
  --arg brew_public_version "$brew_public_version" \
  --slurpfile bump "$bump_prs" \
  --arg brew_installed_version "$brew_installed_version" \
  --arg brew_latest_version "$brew_latest_version" \
  --argjson brew_update_available "$brew_update_available" \
  --slurpfile configured "$configured_entries" \
  --slurpfile catalog "$live_catalog" \
  --slurpfile openrouter_catalog "$openrouter_catalog" '
  def version_parts:
    split("-")[0] | split(".") | map(tonumber? // 0);
  def newer($candidate; $current):
    if $candidate == "" or $current == "" then null
    else ($candidate | version_parts) > ($current | version_parts) end;
  def recent($models; $count):
    ($models // {}) | to_entries |
    map({
      model: .key,
      name: (.value.name // .key),
      releaseDate: (.value.release_date // null),
      lastUpdated: (.value.last_updated // null),
      reasoning: (.value.reasoning // false),
      context: (.value.limit.context // null),
      output: (.value.limit.output // null),
      cost: (.value.cost // null)
    }) |
    sort_by(.releaseDate // "") | reverse | .[0:$count];

  ($configured[0]) as $configured_models |
  ($catalog[0]) as $live |
  ($openrouter_catalog[0].data // []) as $openrouter_models |
  ($configured_models) as $audited |
  ($audited | map(.catalogProvider) | unique) as $providers |
  ($audited | map(select(.catalogProvider == "openrouter") |
    .catalogModel | split("/")[0] | ltrimstr("~")) | unique) as $openrouter_namespaces |
  (($pi_version != "" and $latest_pi_version != "") and
    (($latest_pi_version | version_parts) > ($pi_version | version_parts))) as $npm_update_available |
  (if $brew_status == "ok" then newer($brew_public_version; $brew_installed_version) else null end) as $behind_public |
  (if $brew_status == "ok" then newer($brew_public_version; $brew_latest_version) else null end) as $local_stale |
  ($brew_status == "ok" and ($brew_update_available or $behind_public == true)) as $brew_any_update |
  (if $local_stale == true then $brew_public_version else $brew_latest_version end) as $brew_candidate |
  (($bump[0].pullRequests // [])[0]) as $latest_bump |
  (if $brew_status == "ok" then $brew_any_update else $npm_update_available end) as $pi_update_available |

  {
    generatedAt: $generated_at,
    mode: (if $offline then "offline" else "hybrid" end),
    readOnly: true,
    sources: {
      routerConfig: {path: $router_path, status: $router_status},
      consensusConfig: {path: $consensus_path, status: $consensus_status},
      piCatalog: {status: $pi_status, installedVersion: (if $pi_version == "" then null else $pi_version end), scope: "offline native catalog/auth scope; extensions disabled; CLI availability not inferred", extensionsEnabled: false},
      modelsDev: {status: $models_dev_status, url: $models_dev_url},
      openRouter: {status: $openrouter_status, url: $openrouter_url},
      piRelease: {status: $pi_release_status, latestVersion: (if $latest_pi_version == "" then null else $latest_pi_version end)},
      homebrew: {
        status: $brew_status,
        formula: (if $brew_formula == "" then null else $brew_formula end),
        installedVersion: (if $brew_installed_version == "" then null else $brew_installed_version end),
        tap: (if $brew_tap == "" then null else $brew_tap end),
        latestVersion: (if $brew_latest_version == "" then null else $brew_latest_version end)
      },
      homebrewFormulaApi: {
        status: $brew_api_status,
        url: $brew_api_url,
        stableVersion: (if $brew_public_version == "" then null else $brew_public_version end)
      },
      homebrewPullRequests: $bump[0]
    },
    piHomebrew: {
      installedVersion: (if $brew_installed_version == "" then null else $brew_installed_version end),
      localStableVersion: (if $brew_latest_version == "" then null else $brew_latest_version end),
      publicStableVersion: (if $brew_public_version == "" then null else $brew_public_version end),
      npmLatestVersion: (if $latest_pi_version == "" then null else $latest_pi_version end),
      behind: (if $brew_status != "ok" then null elif $behind_public != null then $behind_public else $brew_update_available end),
      localMetadataStale: $local_stale,
      latestBumpPullRequest: $latest_bump
    },
    piUpdateAvailable: $pi_update_available,
    piNpmUpdateAvailable: $npm_update_available,
    piHomebrewUpdateAvailable: (if $brew_status == "ok" then $brew_any_update else null end),
    configuredModels: $audited,
    recentByProvider: (reduce $providers[] as $provider ({};
      .[$provider] = recent($live[$provider].models; 8)
    )),
    recentOpenRouterByNamespace: (reduce $openrouter_namespaces[] as $namespace ({};
      .[$namespace] = recent(
        ($live.openrouter.models // {} | with_entries(select(
          .key | startswith($namespace + "/") or startswith("~" + $namespace + "/")
        )));
        8
      )
    )),
    findings: (
      [
        if $router_status != "ok" then
          {severity: "error", kind: "config", source: "model-tier-router", message: ("router config is " + $router_status)}
        else empty end,
        if $consensus_status != "ok" then
          {severity: "error", kind: "config", source: "second-opinion", message: ("panel config is " + $consensus_status)}
        else empty end,
        if $brew_any_update then
          {severity: "review", kind: "pi-update", manager: "homebrew", current: $brew_installed_version, candidate: $brew_candidate, localMetadataStale: $local_stale,
           message: (if $local_stale == true then "a newer Pi formula is published upstream; local Homebrew metadata is older and needs brew update before upgrading" else "a newer Pi version is available from the installed Homebrew formula" end)}
        elif $brew_status != "ok" and $npm_update_available then
          {severity: "review", kind: "pi-update", manager: "npm", current: $pi_version, candidate: $latest_pi_version, message: "a newer Pi npm release may contain fresher built-in model metadata"}
        elif $brew_status == "ok" and $npm_update_available then
          {severity: "review", kind: "pi-npm-ahead-of-homebrew", manager: "homebrew", current: $brew_installed_version, candidate: $latest_pi_version, message: "a newer Pi npm release exists, but Homebrew currently reports no formula update"}
        else empty end,
        if $latest_bump != null and ($latest_bump.state == "open" or $latest_bump.state == "draft") and
          newer($latest_bump.version; $brew_installed_version) == true then
          {severity: "info", kind: "pi-homebrew-bump", manager: "homebrew", current: $brew_installed_version}
          + ($latest_bump | {number, version, state, url, createdAt, updatedAt, mergeQueue, checks, reviewDecision})
          + {message: "a Homebrew bump pull request for a newer Pi is not merged yet"}
        else empty end
      ]
    )
  }
' | python3 -B "$SCRIPT_DIR/migration_audit.py" \
  --router "$router_snapshot" --panel "$panel_snapshot" --billing-policy "$spend_snapshot" \
  --billing-policy-path "$billing_policy" \
  --launcher "$launcher_config" --settings "$settings_config" "${startup_args[@]}" \
  "${evidence_args[@]}" \
  --catalog "$live_catalog" --openrouter "$openrouter_catalog" --pi-catalog "$pi_models" \
  --refresh-result "$refresh_result" --claude-result "$work_dir/claude.json"
