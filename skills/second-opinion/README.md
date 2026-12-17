# Second opinion

`/second-opinion` obtains an independent review of a pull request, plan, bug report, or
technical question. It is for improving a decision, not outsourcing it: review findings still
need checking against the repository before action.

[`SKILL.md`](SKILL.md) is the operational contract for an agent. This README is the human
quick-start and deliberately links to the detailed policy rather than reproducing it.

## Choose a review mode

| Need | Command | What happens |
|---|---|---|
| A quick independent perspective | `/second-opinion ask "…"` | Uses `peer`, the default single route chosen to differ from the current model vendor. |
| Review an open pull request | `/second-opinion review-pr 123` | Uses a qualified, pinned review-pr snapshot, then asks an eligible independent peer. |
| Challenge an implementation plan | `/second-opinion validate-plan "…"` | Reviews feasibility, gaps, risks, dependencies, and simpler alternatives. |
| Structure a bug investigation | `/second-opinion triage-bug "…"` | Requests root-cause hypotheses and falsification steps. |
| Ask a specific provider | `/second-opinion ask "…" --agent codex` | Runs exactly the named local CLI route. |
| Check panel coverage | `/second-opinion review-pr 123 --agent quorum --panel focused` | Runs a named panel and reports whether enough configured routes returned. |
| Compare panel claims | `/second-opinion validate-plan "…" --agent consensus --panel extreme` | Runs a named panel, then compares claims only if its consensus threshold is met. |
| Hear an occasional different voice | `/second-opinion ask "…" --agent quorum --panel large --sample 1` | Randomly picks one eligible route from that panel, independent of the session's provider. |
| Validate the panel configuration | `/second-opinion check-config` | Checks every configured profile offline, or one with `--panel`. Runs no model and spends nothing. |

Use one peer for ordinary decisions. Use a panel when different provider perspectives are
material enough to justify the extra time, review effort, and—where configured—cost.
In guarded Pi plan/file-only sessions, direct read-only routes remain eligible. Named panels use
an installed [private stdin helper](references/panel-stdin.md) with a supporting guard, without
source leases or general temporary-file grants. See the [support matrix](references/guarded-plan.md).
Claude Code pre-approves only the documented read-only invocations; see
[permissions and portability](references/permissions.md).

## Direct peer review

`peer` is both the default and the recommended ordinary path. The skill prefers a provider
different from the one that produced the work:

- Claude session → Codex first, then Gemini.
- GPT/Codex session → Claude first, then Gemini.
- Other sessions → the best available Claude or Codex route.

You can choose a direct route explicitly with `--agent claude`, `--agent codex`, or
`--agent gemini`. Direct Claude routes default to `opus`; Codex and Gemini retain their installed
CLI's model defaults. An explicit `--model <id>` overrides this; use `--model smart` to retain the
Claude CLI-native default. Direct Claude routes accept `--effort low|medium|high|xhigh|max`; omitted
effort retains the Claude CLI-native setting. Codex and Gemini do not accept this direct flag.

For direct Claude or Codex reviews, `subscriptionRoutes` can save a repeated billing prompt.
The requested model must match exactly, the CLI must confirm a subscription login, and no
API override may be active. Otherwise the skill asks for current-run confirmation.

Examples:

```text
/second-opinion review-pr 123
/second-opinion validate-plan "Move the cache invalidation to the write path..."
/second-opinion triage-bug "Checkout intermittently returns 500 after a retry"
/second-opinion ask "What edge cases are missing from this migration?" --agent claude
/second-opinion ask "Challenge this architecture plan" --agent claude --model fable --effort xhigh
```

## Panels: quorum and consensus

A panel is a configured set of local and optionally OpenRouter routes. `quorum` and `consensus`
run the same enabled routes exactly once; they differ only in interpretation thresholds:

- **Quorum** is mechanical coverage: did `quorum` configured routes return successfully? Distinct
  models from one provider count separately.
- **Consensus** is claim comparison only after route quorum is met and `consensusQuorum` distinct
  providers return. When omitted, that threshold defaults to the smaller of `quorum` and the enabled
  unique-provider count. It must distinguish supported
  agreements, disagreements, repeated assumptions, same-provider corroboration, and unavailable or
  disabled routes.

Neither a vote count nor agreement proves a finding is correct. Verify each material finding in the
repository.

Useful commands:

```text
/second-opinion review-pr 123 --agent quorum
/second-opinion review-pr 123 --agent quorum --panel focused
/second-opinion validate-plan "..." --agent consensus --panel extreme
/second-opinion review-pr 123 --agent quorum --panel large \
  --route-model claude-fable=opus --route-effort claude-fable=max
```

Unqualified `quorum` requests and `/ask-quorum` default to the configured `premium` panel, just like
`/ask-premium`. Say "focused quorum" (or "focussed quorum"), or pass `--panel focused`, for the small
local Claude-and-Codex built-in; a local profile may override it. Premium must be configured and is
never silently replaced by focused. A plain "second opinion" still defaults to one independent
`peer`; `consensus` still defaults to `extreme`.

Say "flash quorum", use `/ask-flash`, or pass `--panel flash` for a fast, low-cost check across three
OpenRouter flash routes (route quorum 2, three providers). Like premium, flash is user-configured:
if it is missing or disabled the request fails without falling back to another panel.
Direct `peer` remains dynamic and is not a panel route. Timeouts default to 10 minutes and can be set
from 1 to 30 minutes with `--timeout <minutes>`.

Add `--sample <n>` to run only *n* routes chosen once from the selected panel, preferring distinct
providers and skipping disabled, denied and same-as-session providers. The reported seed reproduces
the choice (`--sample-seed`); failed routes are not replaced and one route is never consensus. See
[route sampling](references/review-panels.md#opt-in-route-sampling).

## Setup

For a direct route, install and authenticate the relevant CLI:

- `claude`
- `codex`
- `gemini`

For panels, `jq` and the included coordinator are also required; the private stdin transport
additionally needs Python 3.10+. Local panel profiles and any
OpenRouter routes live in:

```text
~/.agents/second-opinion/config.json
```

The configuration contains route identities, `quorum`/`consensusQuorum` thresholds, optional
profile/route `enabled` switches, limits, and optional user-local consent policies—not credentials.
In this version 1 file, `subscriptionRoutes` lists direct CLI preferences; `modelPolicies`
controls OpenRouter spend separately. See the [Claude and Codex JSON example](references/billing-evidence.md#direct-cli-subscriptions).
The skill never creates either policy. Disabled profiles fail when selected; disabled routes
remain visible but are not run or counted. See
[review-panels.md](references/review-panels.md) for the supported schema, built-ins, per-route
model/effort overrides, and limits.

After editing panels, run `/second-opinion check-config`. This checks panels, not direct CLI
subscription authorization. It reports each profile as valid,
invalid or disabled, its routes with availability and OpenRouter consent basis, whether its
thresholds are reachable on this machine, and `modelPolicies` entries no profile uses. It does not
check that a model still exists; use `/model-update-check` for that.

To keep particular models or local agents out of reviews for chosen directories, add an optional
user-owned deny policy at `~/.agents/disabled-models.json`. Denied direct agents stop, `peer` skips
them, and denied panel routes are reported but never run; they still count towards thresholds. See
[disabled-models.md](references/disabled-models.md). Every route needs Python 3.10+ to evaluate it.

OpenRouter panels additionally require `curl` and either `OPENROUTER_API_KEY` or `secret-api-key` with `SECRET_API_KEY_PROJECT` in your shell or secret
manager. Put exact OpenRouter model IDs in the local configuration, never in this shared README.

## OpenRouter reasoning and output budgets

Reasoning and the visible answer share the output-token allowance. A small allowance
can be exhausted entirely by reasoning, producing no answer. OpenRouter routes can
set `effort` (sent as `reasoning.effort`) and `maxOutputTokens` to lower the profile's
`limits.maxOutputTokensPerModel`. The hard ceiling is 128,000 tokens; existing profiles
keep their configured limits. Omitted effort preserves the model's native behavior.

`check` shows each effective cap/effort and the total OpenRouter token allowance.
A larger allowance or lower effort does not guarantee completion or answer quality;
verify model support and measure real responses. See [the panel schema](references/review-panels.md)
before changing settings. Profile changes and live trials retain their confirmation gates.

## Cost, privacy, and consent

Local CLI routes are read-only reviewers and may inspect readable files in the current repository.
Only run them where that repository is safe to share with their providers. PR mode additionally
requires the invoking directory to already be the verified clean PR-head checkout; otherwise local
routes are unavailable, never silently redirected. Remote packet routes need no checkout.
See [PR evidence and stale-safety](references/pr-evidence.md) for the original-identity and local
rechecks required before assessment. These are stale checks, not immutable filesystem isolation. The skill removes obvious
secrets from assembled context, but you remain responsible for not requesting review of credentials,
private keys, `.env` contents, or sensitive personal data.

OpenRouter routes receive the sanitized prompt plus a fixed, non-secret completion contract—no tools
or repository access—but consume credits. The contract marker is removed from completed output; hidden
reasoning and tool arguments are not retained. They prompt for approval immediately before requests by
default. A user may opt in an
exact configured model with `consent: "allow"`; it is never inferred from provider, panel, or prior
spend. Every other route in a selected subset still requires approval. Declining retains any local
results and records the OpenRouter routes as declined.

The skill never silently retries failed routes, substitutes models, expands a panel, or treats an
unknown model as pre-authorized. A declared subscription route accepts the normal CLI's model selection and possible usage-credit
behavior; it does not authorize API/BYOK credentials or a broader task. See [openrouter-consensus.md](references/openrouter-consensus.md)
for the full safety boundary.

## Reading the result

Expect the result to include each route's status and effective model/effort, followed by the raw
successful opinions or explicit incomplete responses, failures, timeouts, and declines. OpenRouter
termination diagnostics include bounded response identity, normalized/native finish reason, and
tool-call count. `incomplete` routes never contribute route quorum; the completion contract checks
transport completion, not correctness or semantic consensus.

PR opinions whose final identity/state or checkout check fails are preserved as stale/unvalidated,
with no current PR assessment or merge verdict. Successful transport or quorum cannot override that.

Treat an eligible final assessment as a review checklist:

1. Check each actionable finding against the code, diff, tests, or primary documentation.
2. Keep independently evidenced concerns, including a single strong concern.
3. Reject unsupported repetition; several models repeating an assumption is not evidence.
4. Record unresolved disagreement as uncertainty, not a majority decision.
5. Fix, defer, or track only findings that remain valid after verification.

For model and effort precedence—including the direct-Claude `opus` skill default and when omitted
settings are reported as `native-default`—see
[external-model-resolution.md](references/external-model-resolution.md).

## Troubleshooting

| Symptom | What to do |
|---|---|
| `peer` route is unavailable | Install/authenticate another supported local CLI, or select an available route explicitly. The skill does not silently substitute one. |
| A panel falls short of quorum | Read disabled/unavailable route statuses; partial results remain useful but are not complete coverage. |
| Quorum passes but consensus is ineligible | Preserve individual opinions; the stricter `consensusQuorum` threshold was not met, so do not synthesize agreement. |
| An OpenRouter route is `incomplete` | Inspect its visible partial response and termination diagnostics. It intentionally does not count toward quorum. |
| OpenRouter routes were not run | Check the displayed prerequisite or consent status. Declining consent is expected to leave those routes as declined. |
| A panel configuration is rejected | Run `/second-opinion check-config` to see which profile fails and why, then check route IDs/models for uniqueness against the schema in [review-panels.md](references/review-panels.md). |
| Result has conflicting recommendations | Verify the disputed claims in the repository; use consensus as a structured comparison, not a tie-breaker. |
| Context is too large or sensitive | Provide a focused, sanitized summary. Do not paste secrets or rely on silent truncation. |

## Further reading

- [Operational instructions](SKILL.md)
- [Panel configuration and execution](references/review-panels.md)
- [OpenRouter safety and consent](references/openrouter-consensus.md)
- [Model and effort resolution](references/external-model-resolution.md)
- [Disabled-model policy](references/disabled-models.md)
