---
name: tracking-sweep
description: Portfolio-wide drift sweep across Jira, beads, and GitHub PRs — flags status drift, orphan work, parent-moved beads, and stale items. Read-only; use for a "where is everything" reconciliation, unlike /landscape's passive snapshot.
allowed-tools: "Bash(git rev-parse:*), Bash(~/.agents/skills/next/scripts/next-select:*), Bash(bd -C * list --readonly:*), Bash(bd -C * stale --readonly:*), Bash(bd -C * orphans --readonly:*), Bash(date:*), Bash(grep:*), Bash(awk:*), Bash(sort:*), Bash(uniq:*), Bash(~/.agents/skills/pr-status/scripts/gh-pr-list-open.sh:*), Bash(~/.agents/skills/pr-status/scripts/gh-pr-list-closed.sh:*), Bash(~/.agents/skills/pr-status/scripts/gh-pr-details.sh:*), Bash(~/.agents/skills/tracking-sweep/scripts/gh-pr-per-ticket.sh:*), Bash(~/.agents/skills/pr-status/scripts/jira-read.py:*), mcp__jira__jira_get"
model-tier: standard
model: sonnet
effort: high
version: "0.2.0"
author: "flurdy"
---

# Tracking Sweep — Portfolio Drift Reconciliation

Cross-reference your **assigned Jira tickets**, **beads**, and **GitHub PRs** to flag drift across the portfolio. Read-only. Recommendations only — never auto-posts comments, never moves Jira status, never closes beads.

## Relationship to other tools

- **`/landscape`** is passive display: lists everything in three sections, side-by-side. Doesn't cross-reference.
- **`tracking-auditor`** (agent) is per-branch depth: "does THIS branch's diff match its ticket?" Used as a PR-boundary gate.
- **`/tracking-sweep`** (this skill) is portfolio breadth: "across everything in flight, where's the drift?" Used ad-hoc.

If a single branch looks suspicious during the sweep, recommend invoking `tracking-auditor` for that branch — don't replicate its logic.

## Usage

```bash
/tracking-sweep              # Full sweep
/tracking-sweep quick        # Skip stale-beads + PR-detail fetches (faster)
```

## Output

A drift report. Items that match across all three systems are NOT listed — only deviations. If there's no drift, the report is short. That's the point.

## Procedure

Run sections 1–3 in parallel (independent data fetches). Sections 4+ are sequential cross-referencing.

### 1. Fetch Jira tickets

Tickets assigned to current user, not Done, read as a **JQL search** under the shared
[Jira read backends](../pr-status/references/read-backends.md). Include the sprint custom field (`customfield_10020`) — the table both displays it and orders by it:

```
mcp__jira__jira_get
  path: /rest/api/3/search/jql
  queryParams:
    jql: assignee = currentUser() AND statusCategory != Done ORDER BY updated DESC
    fields: summary,status,issuetype,priority,updated,parent,resolution,customfield_10020
    maxResults: 50
  jq: issues[*].{key: key, summary: fields.summary, status: fields.status.name, type: fields.issuetype.name, priority: fields.priority.name, updated: fields.updated, parent: fields.parent.key, sprint: fields.customfield_10020}
```

Without an exposed tool, run the helper with the same query, here and for the epic's children below:

```bash
~/.agents/skills/pr-status/scripts/jira-read.py search --jql 'assignee = currentUser() AND statusCategory != Done ORDER BY updated DESC' --fields summary,status,issuetype,priority,updated,parent,resolution,customfield_10020 --max 50
```

The `sprint` field is an array of sprint objects. For each ticket extract the **active** sprint's name (first entry where `state == "active"`), else the most recent. Empty/null → `—` (no sprint — usually backlog).

If the result mentions a parent epic (e.g. `AB-280`), **also fetch its other children** so beads referencing sibling tickets can be resolved:

```
jql: parent = {epic-key}
fields: summary,status,assignee
```

### 2. Fetch beads

Decide which stores are in scope before reading. Never infer it from the cwd: at a validated
workspace root the cwd store is only the workspace store, and "portfolio-wide" means every
registered repository too.

```bash
~/.agents/skills/next/scripts/next-select stores
```

Read-only. In local mode (`workspace: false`) the single `local` store is the portfolio. At a
workspace root iterate every entry with `usable: true` and prefix each bead in the report with
its `repository`; list stores with `usable: false` under Failure modes with their `error` rather
than silently narrowing the sweep. Query each distinct owning `directory` once (workspace-owned
members share the workspace store). In both full and quick mode:

```bash
bd -C <directory> list --readonly --status=in_progress --limit=0 --flat --json
bd -C <directory> list --readonly --status=open --limit=0 --flat --json
bd -C <directory> list --readonly --status=deferred --limit=0 --flat --json
```

A failed read or malformed result is **unknown**, not an empty list. Name the store and
status in the report; retain known rows, but do not infer absence from incomplete coverage.

In full mode only:
```bash
bd -C <directory> stale --readonly
bd -C <directory> orphans --readonly
```

### 3. Fetch PRs (hybrid — org-wide + per-ticket)

Two PR queries serve different purposes. Run both.

**3a — Org-wide list (catches orphans, recent context):**

Reuse `pr-status` scripts (don't re-implement). The closed-list window is **28 days** — long enough that infrequently-touched tickets aren't artificially zeroed, short enough that the orphan-detection pass stays fast:

```bash
~/.agents/skills/pr-status/scripts/gh-pr-list-open.sh
~/.agents/skills/pr-status/scripts/gh-pr-list-closed.sh "" 28   # last 28 days
```

These return PRs across all repos in the org (the script uses `gh search prs --owner $ORG`, so e.g. `yourorg/service-a` PRs come back alongside `yourorg/monorepo`). This list feeds **orphan-PR detection** (Rule B) and the recent-PR context.

**3b — Per-ticket targeted search (accurate PR counts in the table):**

The 28-day window can still miss older PRs that shipped against tickets still in flight (e.g. a PR merged 6 weeks ago for a ticket still in Code Review awaiting verification). For **every Jira ticket from step 1** (your assigned set, status != Done), do a targeted search by key — no time limit, all repos in the org:

```bash
~/.agents/skills/tracking-sweep/scripts/gh-pr-per-ticket.sh AB-649 AB-1107 AB-1121 ...
```

Pass all non-Done Jira ticket keys as arguments. The script searches each key across the org with no time limit and outputs one JSON line per key: `{"key":"AB-649","open":1,"merged":7,"prs":[...]}`. Use `open` and `merged` counts directly for the table column.

Cost: one `gh search prs` per ticket. ~9 calls in a typical sweep, ~5–10s total. Worth it for accuracy.

In `quick` mode, **skip 3b** — fall back to whatever's in 3a's 28-day window. Counts may under-report; warn in the report header.

### 4. Extract ticket keys

For each PR from step 3a (title + branch name where available) and each bead (Jira external reference, title and description), extract Jira keys with regex `[A-Z]+-[0-9]+`. Build three maps:

- `pr_by_key`: ticket-key → list of PRs. **Merge** the per-ticket results from 3b (authoritative for counts) with any extra PRs from 3a not yet captured.
- `bead_by_key`: ticket-key → list of beads
- `jira_by_key`: ticket-key → ticket (your assigned set + sibling-epic children fetched in step 1)

PRs from 3a with no extractable key go into `orphans` (used by Rule B). Beads with no extractable key likewise.

### 5. Identify deferred work

Use the stored `deferred` status, not a date or a memory keyword. For parking, require an
explicit ticket link: a matching Jira key or browse URL in `external_ref`, or a title or
description identifying the ticket as the work this bead tracks. Match whole keys; a mention
of another ticket as a blocker, a shared parent, or a similar title is not a parking link.

Report the owning repository, bead ID and `defer_until` when present. Undated deferrals
are still deferred. An elapsed timezone-aware wake date is a reminder to review the awaited
event, not evidence it happened. Never wake, close or reclassify the bead.

### 6. Detect drift

Apply each rule. For each finding, record severity (❌ blocker / ⚠️ warning / ℹ️ info) and a concrete recommendation.

#### Rule A — Status mismatch (Jira ↔ reality)

For each Jira ticket assigned to you:

- Evaluate absence-based rules only with complete relevant reads and apply Rule E to linked deferred work before recommending any transition.
- Status is **In Progress** but **all** linked PRs are merged AND **no** in_progress bead references it AND **no** open bead references remaining work → ⚠️ "Likely complete; transition to Test/Review or Done."
- Status is **In Progress** but no PRs and no in_progress beads reference it → ⚠️ "Marked In Progress but no active work — start, reassign, or move back to Ready."
- Status is **Backlog / Ready to Work** but a bead is `in_progress` for it OR a PR is open for it → ⚠️ "Move to In Progress."
- Status is **Code Review** but no PR is open AND no PR was recently merged for it → ⚠️ "Code Review without an open PR — was it merged? May need transition."
- Status is **Code Review / Test/Review** with all PRs merged AND no follow-up beads open → ⚠️ "Ready for Done?"
- Status is **Done** but a bead is still `in_progress` or `open` for it → ⚠️ "Jira closed but bead still active — close bead or split off the remainder."

#### Rule B — Orphan PRs

PRs (open OR recently merged) with no extractable Jira key in title/branch → ❌ "Untracked PR — link to a ticket or document why it's unticketed."

PRs with a Jira key that isn't in your assigned set or your epic's siblings → ℹ️ "PR references {key} which isn't yours — may be cross-team work, OK if intentional."

#### Rule C — Orphan beads

Open beads with no extractable Jira key → ⚠️ "Bead has no Jira link — add one or document intentional local-only scope."

Open beads referencing a Jira key that resolves to **Done** → ⚠️ "Parent {key} is Done; close this bead or re-link to a follow-up ticket."

Open beads referencing a Jira key that doesn't exist (404) → ❌ "Bead references {key} which doesn't exist — fix or close."

#### Rule D — Stale work (skipped in quick mode)

`bd stale` output → ℹ️ "Bead has had no activity in N days — close, defer, or progress."

`bd orphans` output → ℹ️ "A commit references this unfinished bead — check whether work remains." A commit reference is not proof of completion.

#### Rule E — Parking suppression

A linked deferred bead is unfinished work, not an active claim. If it explains an apparent
lack of activity or remaining work, show it under **Honoured parking** instead of recommending
a restart or completion. Apply this to the explained finding only: an open PR against a
Ready ticket, for example, is still drift even if a follow-up is deferred. A Done ticket
with a deferred remainder needs reconciliation, not automatic closure.

Memory keywords alone never suppress or downgrade drift. If a needed Beads read is unknown,
withhold absence-based findings rather than reporting parking or alignment.

### 7. Render report

Keep it tight. Skip empty sections. Order by severity.

Always render the **assigned-tickets reference table first**, then the drift sections. The table is a baseline so the user can sanity-check what was scoped and visually correlate drift findings against their full ticket list.

```markdown
## Tracking Sweep — {YYYY-MM-DD HH:MM}

**Scope:** {N} Jira tickets · {M} beads (in_progress/open/deferred) · {K} PRs (open + last 28d, plus per-ticket history in full mode)

### 📋 Assigned Jira tickets

Mirror the column style of `/landscape`'s Jira table, extended with two cross-reference columns — **PRs** and **Beads** — which are the unique value of this skill.

| Sprint | Key | Type | Pri | Status | Updated | PRs (open/merged) | Beads (in_p/open/deferred) | Summary |
|--------|-----|------|-----|--------|---------|-------------------|-------------------|---------|
| Sprint 42 | [AB-649](…) | Task | P3 | Code Review | 2h | 1 / 9 | 0 / 0 / 0 | FE \| Ensure Session Id… |
| Sprint 42 | [AB-1107](…) | Task | P1 | In Progress | 3h | 0 / 3 | 0 / 0 / 0 | FE \| Add analytics events… |
| Sprint 41 | [AB-1121](…) | Task | P2 | Code Review | 7d | 0 / 0 | 0 / 0 / 0 | FE \| Send Device ID & Session ID… |
| — | [AB-678](…) | Task | P2 | Ready to Work | 4d | 0 / 0 | 0 / 0 / 0 | BE \| Update API Headers |
```

Table rules:
- **Sprint**: active sprint name. Truncate purely-numeric names to `S{N}` if the column gets wide. `—` if none.
- **Key**: markdown link to Jira (e.g. `https://yourorg.atlassian.net/browse/{key}`).
- **Type**: Jira issuetype name (Task / Story / Bug / Sub-task).
- **Pri**: shortened — `P1 Critical` → `P1`, `P2 High` → `P2`, etc.
- **Updated**: relative time (`2h`, `4d`).
- **PRs (open/merged)**: all PRs filed against this ticket key across the org (per-ticket search in step 3b — no time limit; in `quick` mode falls back to the 28-day window).
- **Beads (in_p/open/deferred)**: beads referencing this key; mark incomplete counts unknown rather than zero.
- **Summary**: truncated to ~50 chars.
- Rows whose counts are all zero are still listed — often where drift hides.

**Ordering** (primary → secondary):

1. **Sprint group**: current/active sprint first, then older sprints in descending order, then `—` (no sprint) last. Older-sprint rows are themselves a drift signal — carryover work.
2. **Within each sprint, by status group**: In Progress → Code Review → Test/Review → Backlog → Ready to Work.
3. **Within status, by priority** (P0 → P4), then by `updated` descending.

After the table, add a one-line sprint summary like `/landscape` does: `_All 6 in Sprint 42._` or `_Spans 2 sprints: Sprint 42 (4), Sprint 41 (2), no-sprint (1)._` — answers "is this portfolio focused or scattered?" at a glance.

After the table, render drift findings:

```markdown
---

### ❌ Blockers ({count})
- **{KEY}** — {one-line description}
  → _Recommendation:_ {concrete action}

### ⚠️ Drift ({count})
Group by category if more than 3 items:

**Status mismatches**
- **AB-1107** (In Progress) — all 3 linked PRs merged ≥10d ago, no in_progress bead.
  → _Recommendation:_ comment summarising shipped scope, transition to Test/Review (or confirm parking).

**Orphan beads**
- `myrepo-xyz` — no Jira link.
  → _Recommendation:_ link to a ticket or document local-only scope.

**Parent moved**
- `myrepo-abc` → AB-999 (Done).
  → _Recommendation:_ close bead.

### ℹ️ Info ({count})
- {Lower-priority observations.}

### ✅ Honoured parking
- **ABC-123** — `example:example-xyz` is deferred pending vendor confirmation; no wake date.

---

**Summary:** {N drift items} · {N blockers} · {N parked correctly}
**Suggested next step:** {one concrete action — usually the highest-severity item or a /tracking-auditor invocation for a suspicious branch}
```

Drift findings should reference the table by key (e.g. "AB-1121"), letting the user glance up to see the full row rather than restating context.

Only when coverage is complete and there are no drift findings or parking reminders:

```markdown
## Tracking Sweep — {YYYY-MM-DD HH:MM}

✅ No drift. Jira, beads, and PRs are aligned across {N} tickets, {M} beads, {K} PRs.
```

## Operating rules

- **Read-only.** Never call `mcp__jira__jira_post`, `bd close`, `bd update`, or `gh pr edit`. The skill recommends; the user acts.
- **Store-qualified.** Every `bd` read names its store with `-C <directory>`; a recommendation that names a bead names its repository too, so the user acts in the right store.
- **Don't restate matches.** A ticket whose status matches its beads/PRs is uninteresting. Skip it.
- **Don't speculate beyond the data.** "Marked In Progress but no work" is fine. "User abandoned this" is not.
- **Honour explicit deferrals.** Use the linked lifecycle records from step 5.
- **Defer to tracking-auditor for branch-level depth.** If a single branch looks suspicious (e.g. an open PR with significant scope concerns), suggest invoking `tracking-auditor` rather than analysing the diff here.
- **Be fast.** This is a sweep, not an investigation. If a check needs >30s of digging (e.g. fetching every PR's individual reviews), defer it to `/pr-status`.
- **Each section is independent.** A failed Jira fetch must not break the beads or PR sections. Render `_Jira unavailable_` and continue.

## Failure modes

- **No Jira reader** (no exposed Jira tool, and the helper reports `unavailable`): skip Rules A and the parking-suppression check that depends on it. Render `_No Jira reader is available — skipping Jira drift checks._`. Beads and PR drift checks still run.
- **Unavailable Beads data**: disclose the gap. Skip findings that need missing data, including claims of no active or deferred work; independent checks can still run.
- **Not in a git repo / no `gh`**: skip Rule B and PR-related parts of Rule A. Run Jira+beads checks only.
