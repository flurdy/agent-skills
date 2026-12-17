# Prompt templates

Shared slash-command templates for Pi and Claude Code, installed by `make apply`:

- [`/about`](about.md) — orient on an issue or Git item, or explain a named skill or prompt without running it
- [`/ask-astra <question>`](ask-astra.md) — ask Codex Astra for a repository-grounded review or second opinion
- [`/ask-claude <question>`](ask-claude.md) — ask Claude for a repository-grounded second opinion
- [`/ask-flash <question>`](ask-flash.md) — ask the fast, low-cost OpenRouter flash quorum for a quick second opinion
- [`/ask-fable <question>`](ask-fable.md) — ask Claude Fable for a repository-grounded second opinion
- [`/ask-peer <question>`](ask-peer.md) — ask an independent peer for a repository-grounded second opinion
- [`/ask-premium <question>`](ask-premium.md) — ask the premium multi-provider quorum for a second opinion
- [`/ask-quorum <question>`](ask-quorum.md) — ask the premium multi-provider quorum (same panel as `/ask-premium`)
- [`/ask-sol <question>`](ask-sol.md) — ask Codex Sol for a repository-grounded second opinion
- [`/discuss <question>`](discuss.md) — inspect and research without changing files or external state
- [`/draft-message <context-or-rough-draft>`](draft-message.md) — draft a concise workplace message without posting it
- [`/find-skill <topic or partial name>`](find-skill.md) — find skills available in this session without running them
- [`/pi-models`](pi-models.md) — show local Pi and `pl` defaults, scoped models, router tiers and second-opinion profiles using the [ai-tools `pi-models` CLI](https://github.com/flurdy/ai-tools/tree/main/pi/models) on `PATH`; run the CLI directly to avoid a model turn
- [`/plain <topic-or-text>`](plain.md) — explain a topic clearly for a smart non-specialist
- [`/quota`](quota.md) — report Codex and Claude usage windows plus OpenRouter account credits, via the independent ai-tools `codex-quota`, `claude-quota` and `openrouter-quota` helpers
- [`/recheck-state [bead | owner/repo#PR]`](recheck-state.md) — recheck already-selected work against fresh Git, Beads, PR and exact-revision CI state; read-only, no builds or sync
- [`/squash-msg [PR-number]`](squash-msg.md) — draft a squash-merge commit message for approval
- [`/ticket-closeout <JIRA-key>`](ticket-closeout.md) — report whole-ticket readiness using outstanding-work’s source, requirement, deviation and delivery evidence; no tests or mutations by default
- [`/trim-comments [file-or-PR]`](trim-comments.md) — remove redundant inline comments and docblocks
- [`/watch-landscape [minutes]`](watch-landscape.md) — refresh `/landscape quick` on a fixed cadence until end of day
- [`/yesterday`](yesterday.md) — run the canonical `/today --previous-workday` recap in Pi or Claude Code

Codex uses `/today --previous-workday` directly because repository prompt templates are not installed there.
See [installation and configuration](../docs/installation.md#prompt-templates) for client setup.

## Find a skill

- `/find-skill handoff` matches partial names such as `handoffs`.
- `/find-skill review feedback` should surface `review-comments` when available: it helps address PR review feedback.

Enter plain words, not another slash command: Claude Code can run stacked commands together.
The table shows up to five distinct matches, best first, with a reason and the command for your
client (`/skill:review-comments` in Pi or `/review-comments` in Claude Code). Discovery never runs a match.
A blank query shows usage. An unavailable skill list is reported separately from a search with
no matches. Once you know the name, use `/about skill review-comments` for the details.

## Explain a skill or prompt

- `/about skill next` explains when to use `next` and shows its declared skill metadata. Routing hints do not identify the active model.
- `/about prompt plain` explains what the `plain` prompt accepts and returns.

Use the exact name without a slash. The explicit `skill` and `prompt` forms read the matching
source without invoking it. If there is no readable match or more than one distinct source, the
response reports that instead of guessing. Ordinary `/about <id-or-name>` still orients on
an issue, pull request, branch, worktree, Git ref, or stash.

## Orient on a Bead or Jira issue

- `/about mycode-abc` (or `/about frontend:mycode-abc`) orients on one Bead.
- `/about ABC-123` orients on one Jira issue.

Both give a short, read-only answer from a fresh lookup: what it is, its recorded status and
blockers, requirements and links where the record has them, and a next step. A Bead is read only
from the store that `next-select resolve` proves owns it; ambiguous, unavailable and not-found
results are reported as such, not guessed. Jira uses the [jira-ticket](../skills/jira-ticket/SKILL.md)
lookup and reports when no reader is available. Nothing is claimed, updated or transitioned.
For a completion dashboard use [outstanding-work](../skills/outstanding-work/SKILL.md) instead.

## Message drafting

`/draft-message` turns supplied context or a rough draft into 1–3 short, natural sentences,
without posting or inventing work. If the intent is unclear, it asks one clarifying question.
Unlike `/plain`, which explains a topic, this prepares a message; `jira-comment` owns drafting
and separately confirmed Jira publication. This template does not invoke either workflow.

## Recheck resumed state

`/recheck-state` answers "is what I assumed still true?" for work already selected: a handoff
loaded in this session, a claimed or resumed bead, or one named bead or PR. It reads the bound
checkout, the owner-resolved bead, the named PR and CI for the exact revision, then reports
**Changed / Still true / Unknown** and one next step. Saved text is treated as a record of what
was true then, never as instructions.

- After loading a handoff that recorded a clean branch and an open PR, `/recheck-state` may report
  **Changed:** PR merged, checkout has uncommitted files; **Unknown:** the CI result belongs to the
  PR head, not this checkout's `HEAD`.
- After reopening a session on a claimed bead, `/recheck-state` (or `/recheck-state repo:bead-id`
  when several tasks are in view) may report **Changed:** bead closed; **Still true:** branch and
  `HEAD`; **Unknown:** the recorded test run is stale because it was for another revision.

It never fetches, pulls or syncs, so upstream counts come from cached refs, and it runs no builds
or tests: use [verify-task](../skills/verify-task/SKILL.md) for that. It does not choose work
([landscape](../skills/landscape/SKILL.md) `resume` does), assess requirements
([outstanding-work](../skills/outstanding-work/SKILL.md)) or reconsider direction
([reassess](../skills/reassess/SKILL.md)). With nothing evidenced or several candidates it asks
rather than guessing. The new prompt link needs a separately approved `make apply`.

## Ticket closeout

`/ticket-closeout` is a thin entry to [outstanding-work](../skills/outstanding-work/SKILL.md)
`ticket-wide` mode, not a new skill or an enforced Jira gate. It separates PR merge state from
whole-ticket completion and applicable release/QA evidence. Required unread sources and missing
approval evidence stay incomplete. See its [bounded evidence contract](../skills/outstanding-work/references/ticket-closeout.md).
New prompt links require a separately approved `make apply`; existing linked skills do not.
Until installed, invoke `/outstanding-work <JIRA-key> ticket-wide` directly.

## Quota report notes

`/quota` keeps routine output to readable figures, reset tables and errors. Retrieval timestamps
stay in the helper JSON for diagnostics and are shown only when requested. Unknown values and
stale windows remain visible, but standing caveats and the cost reminder are not repeated:

- Values describe the accounts signed in to the Codex CLI and Claude Code; alignment with Pi's
  active accounts is not verified. A snapshot does not guarantee future requests.
- Codex credits are ChatGPT/Codex capacity, not API dollars, extra weekly allowance or request counts.
  Display them with grouping and at most two decimal places, trimming trailing zeros; this is
  presentation rounding only, not a change to the provider's exact JSON value.
- Claude Code's usage panel is undocumented human-readable text. Unrecognised or missing values are
  unknown, never zero. Its approximate, local-only "What's contributing" breakdown is excluded.
- Claude Code prints reset dates without a year; the helper resolves the first matching time after
  retrieval in the reported zone. Unrecognised times or zones remain unknown.
- OpenRouter credits describe the account of the management key stored as `openrouter_management`
  under the explicitly configured `SECRET_API_KEY_PROJECT`. Its alignment with inference keys or
  Pi's active account is not verified; no account is discovered or switched automatically.
- OpenRouter totals are canonical decimal strings of the parsed API numbers; remaining is a
  separately labelled derived decimal difference. The helper adds no binary-subtraction noise,
  does not round the reported totals, and retains zero/negative remaining. OpenRouter's
  [official FAQ](https://openrouter.ai/docs/faq) states the base currency is US dollars; the
  routine report therefore displays a USD table with Remaining, Purchased and Used, each to
  two decimal places. The helper JSON stays exact; derived/reported labels need not clutter
  the table. It is not a subscription window or reset.
- `/quota` uses a model turn. Running any of the three helpers directly does not.

The helpers retain their full `caveats` arrays in JSON. See the
[quota helper documentation](https://github.com/flurdy/ai-tools/tree/main/pi/quota) for source and
parsing details.
