# Review panel configuration and execution

Review panels are policy-neutral route sets. `quorum` and `consensus` execute the same enabled routes
from the selected panel exactly once; only interpretation differs. Quorum asks whether `quorum`
routes returned successfully. Consensus comparison additionally requires `consensusQuorum` unique
providers. Neither route count nor agreement establishes correctness.

## Configuration

The local, credential-free configuration remains:

```text
~/.agents/second-opinion/config.json
```

It stays at schema version 1. Each entry under `profiles` contains exactly one of:

- legacy `models`: the existing OpenRouter-only shape; or
- `routes`: the policy-neutral panel shape below.

A route profile requires `quorum`, measured in **successful routes**, and the existing bounded
`limits` object. Optional `consensusQuorum` is measured in **unique successful providers** and
defaults to the smaller of `quorum` and the enabled unique-provider count. Each threshold must fit
its own unit. Routes from the same provider count separately toward quorum but remain
same-provider corroboration for consensus interpretation.

Local and OpenRouter routes, including legacy `models` entries, may omit `role`.
Reports and consent prompts use `independent review` when it is absent. A supplied
label must be a non-empty string. It is display-only: it never becomes a reviewer
instruction or affects model selection, consent requirements or quorum.

Optional `enabled` defaults to `true` on profiles and routes. Selecting a disabled profile fails
without fallback. Disabled routes remain visible in check/evaluation output with status `disabled`,
but are never invoked and never count toward a threshold. The optional root-level `modelPolicies`
object remains exact OpenRouter spend authority; it is separate from profile/route availability and
does not accept `enabled`.

```json
{
  "version": 1,
  "modelPolicies": {
    "openrouter/moonshotai/<configured-model-id>": {
      "metered": true,
      "consent": "allow"
    }
  },
  "profiles": {
    "focused": {
      "enabled": true,
      "quorum": 2,
      "consensusQuorum": 2,
      "routes": [
        {
          "id": "claude",
          "kind": "local",
          "agent": "claude",
          "enabled": true
        },
        {
          "id": "codex",
          "kind": "local",
          "agent": "codex",
          "enabled": true,
          "role": "independent review"
        }
      ],
      "limits": {
        "maxParallel": 2,
        "maxPromptBytes": 65536,
        "maxOutputTokensPerModel": 2000,
        "defaultTimeoutSeconds": 600
      }
    },
    "extreme": {
      "enabled": true,
      "quorum": 2,
      "consensusQuorum": 4,
      "routes": [
        {
          "id": "qwen",
          "kind": "openrouter",
          "model": "openrouter/qwen/<configured-model-id>",
          "vendor": "Qwen",
          "role": "independent reasoning"
        },
        {
          "id": "grok",
          "kind": "openrouter",
          "model": "openrouter/x-ai/<configured-model-id>",
          "vendor": "xAI",
          "role": "adversarial critique"
        },
        {
          "id": "deepseek",
          "kind": "openrouter",
          "model": "openrouter/deepseek/<configured-model-id>",
          "vendor": "DeepSeek",
          "role": "technical verification"
        },
        {
          "id": "kimi",
          "kind": "openrouter",
          "model": "openrouter/moonshotai/<configured-model-id>",
          "vendor": "Moonshot AI",
          "role": "long-context review"
        }
      ],
      "limits": {
        "maxParallel": 4,
        "maxPromptBytes": 65536,
        "maxOutputTokensPerModel": 2000,
        "defaultTimeoutSeconds": 600
      }
    }
  }
}
```

Replace every `<configured-model-id>` locally with a current exact OpenRouter identity. Provider
namespaces may use OpenRouter's single leading `~` alias form, such as
`openrouter/~google/gemini-flash-latest`; provider-diversity accounting normalizes that namespace to
`google`, while model identity and consent matching remain exact. Exact IDs stay out of the shared
skill. `model` is optional for local routes and means the CLI-native default
when omitted. `effort` is optional and route-specific:

- Claude: `low`, `medium`, `high`, `xhigh`, `max`;
- Codex: `minimal`, `low`, `medium`, `high`, `xhigh`;
- OpenRouter: `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`;
- Gemini: unsupported and rejected.

OpenRouter effort is sent literally as `reasoning.effort`. These are gateway values,
not a promise that every model accepts them or reserves a fixed answer-token budget.
Check current model support before configuration; provider rejections remain errors,
never retries or silent downgrades. Omitted effort sends no `reasoning` field.

Set `limits.maxParallel` to an integer from 1 to 8. Each runner waits for its current
batch to finish before starting the next. The limit does not change the route count or quorum.

For OpenRouter only, optional route `maxOutputTokens` may lower
`limits.maxOutputTokensPerModel`; it cannot exceed that profile ceiling or the
compiled 128,000-token ceiling. Without it, the route inherits the profile ceiling.
Both limits must be positive integers. Existing profiles and the built-in default
remain unchanged at their configured caps (the built-in is 2,000). Local CLI output
continues to use its separate byte bound.

For example, a profile with a 64,000-token ceiling may give a reasoning route
`"effort": "high"` and leave its cap inherited, while another OpenRouter route uses
`"maxOutputTokens": 2000`. The total includes reasoning **and** visible answer tokens.
Changing the profile ceiling affects every inheriting OpenRouter route; preserve
unrelated budgets with explicit lower route caps. Legacy `models` entries accept
these same optional fields. `check`, results, and declines report `effectiveEffort`,
`effortSource`, `effectiveMaxOutputTokens`, and `outputTokensSource` (`route` or
`profile`); `check.openrouter.maxOutputTokensTotal` sums enabled OpenRouter caps.
Both settings are included in the panel, subset, and helper profile digests.

The coordinator derives local providers (`anthropic`, `openai`, `google`) and the OpenRouter provider
namespace, without a leading OpenRouter alias `~`. Route IDs and model identities must be unique. Repeated provider namespaces are allowed
but cannot inflate either threshold. `peer` remains a direct-route convenience selected from the
current session provider; panel configuration intentionally uses explicit `claude`, `codex`, or
`gemini` local routes.

### Configured OpenRouter consent

OpenRouter routes are metered by default and prompt before each run. To suppress that prompt for one
exact model, add a root-level policy to the user-local config:

```json
{
  "modelPolicies": {
    "openrouter/moonshotai/kimi-k3": {
      "metered": true,
      "consent": "allow"
    }
  }
}
```

`metered` must be `true`; `consent` is either `ask` (the default) or `allow`. Policies are matched by
full canonical model ID, not provider or panel name. An absent, invalid, or non-matching policy is
`ask`. A mixed subset prompts if any selected OpenRouter route is not `allow`. Effective policy and
basis (`configured` or `confirmation-required`) are included in the check and route results. Policy
values are included in the panel and OpenRouter subset digests. The OpenRouter subset digest also binds
the fixed completion contract, so a policy or contract change invalidates a prior check.

### Default and built-in panels

Unqualified quorum requests and omitted coordinator/transport panel fields select `premium`.
Premium is user-configured: missing or disabled configuration fails without a focused fallback.
"Focused quorum" and "focussed quorum" explicitly select `focused`; a plain second opinion remains
one independent `peer`. `consensus` continues to default to `extreme` at the skill layer.

`focused` provides local Claude + Codex with route quorum and provider consensus threshold 2. Local
config may override it.

`flash` is a user-configured fast, low-cost panel of three OpenRouter flash routes (Gemini, DeepSeek and
GLM flash-latest) with route quorum 2 and provider consensus threshold 2; it is consensus-eligible and has no
repository access. It is selected only by an explicit `--panel flash` ("flash quorum", `/ask-flash`).
Missing or disabled configuration fails without falling back to another panel.

A legacy profile with `models` remains valid and normalizes to enabled OpenRouter routes. Its route
quorum defaults to `min(2, enabled routes)` and its provider consensus threshold defaults to the
smaller of quorum and enabled unique providers.
Modernize actively maintained profiles to `routes`; `--agent consensus` continues to default to the
configured `extreme` profile.

### Migrating a legacy profile

For each legacy `models` entry, add a stable `id`, set `kind: "openrouter"`, and move it unchanged
into `routes`. Add explicit `quorum` and, when consensus should be stricter, `consensusQuorum`.
Optional `enabled` switches belong on the profile or routes. Leave root `modelPolicies` unchanged:
they authorize exact OpenRouter spend and are not route-selection configuration. Run `check` against
the migrated profile before invoking any route; `legacy: false`, the intended thresholds, and the
expected enabled route/request counts prove the migration took effect.

### Checking the whole configuration

`review-panel.sh check-config [--panel NAME] [--config FILE]` runs `check`, without a prompt, for
every profile under `profiles` in file order, or only the named one. It adds no validation rules of
its own, launches no route and sends no request. The JSON report contains:

| Field | Meaning |
|---|---|
| `ok`, `invalidProfiles` | `ok` is false when any profile is invalid; the command then exits 1 and names them on stderr |
| `profiles[].status` | `valid`, `invalid` (with the `check` error in `error`) or `disabled`; disabled profiles are validated but cannot run |
| `profiles[].thresholds` | `quorum` with `enabledRoutes` and `runnableRoutes`; `consensusQuorum` with `enabledProviders` and `runnableProviders`; `quorumReachable` and `consensusReachable` |
| `profiles[].routes` | Per route: `id`, `kind`, `agent`, `provider`, `role`, `enabled`, effective model, effort and max output tokens, `availability`, `consentBasis`, `policyReasons` |
| `profiles[].openrouter` | `auth` and `curl` prerequisites, explaining an `unavailable` OpenRouter route |
| `orphanedModelPolicies` | `modelPolicies` entries whose exact model no profile references, including disabled profiles and routes |

A route is runnable when it is enabled, not denied by the disabled-model policy for the current
directory, and its CLI or OpenRouter prerequisites appear present. `keyring-unchecked` routes
count as potentially runnable if `curl` and a keyring helper/project are present; the keyring is
never queried and those routes are not verified. An unreachable threshold or an
orphaned policy is reported without failing the command: the first depends on this machine, the
second is unused configuration. A file rejected as a whole (invalid JSON, version, or
`modelPolicies`) fails before any profile is read. With `--panel`, a missing config file still
allows the built-in `focused`; without it, a missing file is an error. Model existence, catalog and
successor checks are out of scope here and belong to `/model-update-check`.

## Route overrides

Panel routes use unambiguous per-route overrides:

```text
--route-model claude-fable=opus
--route-effort claude-fable=max
--route-model codex=<native-model-id>
--route-effort codex=xhigh
```

Repeat flags as needed. Unknown route IDs, OpenRouter model overrides, unsupported effort values, and
Gemini effort are rejected. `--route-effort` also supports OpenRouter routes and is
included in consent binding. Generic `--model` remains for a single direct agent only and
is invalid with `quorum` or `consensus`.

## Opt-in route sampling

Without `--sample`, panels run every enabled route as before. With it, the coordinator chooses a
fixed number of routes from the selected profile once, before any launch:

```text
--sample 2 [--sample-seed SEED] [--sample-quorum N] [--exclude-provider anthropic]...
```

- **Pool:** enabled routes of the selected profile only, after disabled routes, directory-denied
  routes and every `--exclude-provider` match are removed. Profiles are never merged; route IDs and
  model identities are already unique, so no model gains extra weight.
- **Choice:** routes are ranked by SHA-256 of the seed and route ID (`sha256-rank-v1`). The first
  route of each provider is taken in rank order, then same-provider routes fill any remainder;
  `sameProviderFill` discloses that fill. Route role, model, effort, output caps and consent policy
  are unchanged. Availability is reported by `check`, not used to choose.
- **Insufficient pool:** fewer eligible routes than the count fails with the reason. Nothing widens.
- **Reproducibility:** `check` generates a 16-hex-digit seed when none is given and reports it in
  `sampling`, together with the pool, selected IDs and each ineligible route's reason (`disabled`,
  `disabled-by-policy`, `excluded-provider`). Every later stage must repeat the same sampling options
  and that seed; a run stage without a seed fails.
- **Binding:** only selected routes stay in the panel, and the sampling record is part of it, so the
  panel, OpenRouter subset and consent digests bind the exact choice. A different seed, count,
  quorum, exclusion, pool or policy is a stale check. Failed, declined, denied or timed-out sampled
  routes are never replaced.
- **Thresholds:** route `quorum` defaults to the sample count; `--sample-quorum` may lower it to
  1..count. `consensusQuorum` becomes the smaller of that quorum and the sampled unique providers;
  the profile's own thresholds do not apply. Consensus additionally needs at least two successful
  providers, so one sampled opinion is never consensus.

Sampling selects routes; it never authorizes them. Subscription checks, configured or fresh
OpenRouter consent, and read-only/sanitization rules apply to the sampled routes as usual.

## Coordinator protocol

The skill invokes `scripts/review-panel.sh` in four bounded stages. Guarded Pi sessions use the
[path-free stdin transport](panel-stdin.md) around the same coordinator; only file ownership and
transport change, not the stages, hashes or consent:


1. `check` rejects a disabled profile, normalizes its routes and thresholds, applies overrides, checks
   enabled-route availability, and binds the canonical panel, OpenRouter subset, and exact prompt with
   SHA-256 digests.
2. `run-local` verifies the panel and prompt digests and executes only enabled local routes. Every
   enabled local route receives the same private prompt through stdin, runs at most once, and is
   read-only/sandboxed.
3. If OpenRouter routes exist and prerequisites are available, the skill discloses **only the routes
   whose exact policies remain `ask`** and asks for fresh metered consent. If every selected route is
   explicitly `allow`, it invokes `run-openrouter --configured-consent`; otherwise it invokes
   `run-openrouter --confirmed` only after approval. Both paths verify all three digests and delegate
   the exact subset once to `openrouter-panel.sh`. The OpenRouter helper adds a fixed completion
   contract, strips its marker from completed output, and classifies missing markers, non-stop
   termination, or tool-call attempts as `incomplete`. Declining uses `decline-openrouter` and makes
   no request.
4. `evaluate` preserves route order, disabled evidence, and failures; counts successful routes and
   unique successful providers; and reports route-based `quorumMet` plus provider-based
   `consensusEligible` against their configured thresholds. It reports same-provider corroboration
   separately and does no semantic consensus analysis.

Every result reports route ID, kind, provider, role, effective model and effort, their source (`panel`,
`override`, or `native-default`), effective OpenRouter consent policy/basis when applicable, status,
and the bound panel and prompt digests. OpenRouter results also retain bounded response ID/model/provider,
normalized and native finish reasons, usage, and tool-call count while discarding tool arguments and
hidden reasoning text. An `incomplete` route remains visible but cannot count toward quorum; completion
marker compliance is not semantic validation. Local CLIs receive a
minimal environment containing native config locations but not arbitrary inherited secrets or API
keys. Their stdout (65,536 bytes) and stderr (8,192 bytes) are bounded while streaming; empty or
oversized output is a route error. Local routes are approved read-only repository reviewers and may
inspect readable repository files, so the repository itself remains a trust boundary and must not
contain shareable secrets. OpenRouter receives the sanitized user prompt plus the bounded fixed
completion contract and no tools. Their combined bytes stay within `maxPromptBytes`. Missing CLIs,
timeouts, incomplete responses, declined metered routes, and model errors remain explicit; routes are
never retried or substituted.

For consensus, the caller may synthesize agreements only when route quorum is met, the successful
unique-provider count meets `consensusQuorum`, and `consensusEligible` is true. Falling short can
still meet ordinary quorum; in that case preserve the individual opinions but make no consensus
assessment. The synthesis must
separately report evidence-backed agreements, disagreements, shared assumptions, same-provider
corroboration, and unavailable or disabled routes. Material claims still require repository-grounded
verification.
