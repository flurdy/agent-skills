# Ticket workflow

Which skills to run, in what order, from an assigned Jira ticket to a merged PR. Each skill's
own `SKILL.md` stays authoritative; this page only orders them.

## Find your next ticket

Run [`/landscape quick`](../skills/landscape/SKILL.md) at session start. It lists your assigned
tickets ordered by sprint and priority, with latest discussion, beads and working-copy state,
and skips the slower PR sections. Use full `/landscape` when you also want PRs and review
requests.

## Per ticket

| # | Skill | When | Purpose |
|---|-------|------|---------|
| 1 | [`/start-ticket KEY`](../skills/start-ticket/SKILL.md) | Always | Create the branch with a conventional prefix |
| 2 | [`/breakdown KEY`](../skills/breakdown/SKILL.md) | Always | Read-only problem, solution, steps and open questions |
| 2a | [`/architect`](../skills/architect/SKILL.md) | Complex or high-blast-radius work | Decisions, reviewable slices and acceptance evidence |
| 2b | [`/do-i-need-this`](../skills/do-i-need-this/SKILL.md) | Necessity is in doubt | Weigh doing nothing or a smaller change |
| 3 | [`/triage KEY`](../skills/triage/SKILL.md) | Durable tracking wanted | Create or refine beads from the ticket |
| 3a | [`/refine <bead>`](../skills/refine/SKILL.md) | Bead looks too large | Keep whole, clarify or split |
| 3b | [`/plan-to-backlog`](../skills/plan-to-backlog/SKILL.md) | After an approved architect plan | Materialize the plan as beads |
| 4 | [`/next`](../skills/next/SKILL.md) | Beads exist | Claim the bead and continue into its work |
| 5 | [`/develop`](../skills/develop/SKILL.md) | Coding | Entry point; escalates to [`/implement-solution`](../skills/implement-solution/SKILL.md) for non-trivial logic |
| 6 | [`/verify-task`](../skills/verify-task/SKILL.md) | Before committing | Check requirements and repository gates |
| 7 | [`/complete-task`](../skills/complete-task/SKILL.md) | After verification | Clean, stage and commit |
| 8 | [`/create-pr`](../skills/create-pr/SKILL.md) | Ready to publish | Push and open the PR |
| 9 | [`/pr-status`](../skills/pr-status/SKILL.md), [`/review-comments`](../skills/review-comments/SKILL.md), [`/ready-to-merge`](../skills/ready-to-merge/SKILL.md) | PR lifecycle | Track, address feedback, merge on approval |

At any point, [`/outstanding-work KEY`](../skills/outstanding-work/SKILL.md) shows what remains
for the ticket. Before closing it, the [`/ticket-closeout`](../prompts/ticket-closeout.md)
prompt runs its ticket-wide mode.

## Outside a single ticket

| Skill | When |
|-------|------|
| [`/plan-day`](../skills/plan-day/SKILL.md) | Daily plan, when a My PA workspace is configured |
| [`/pickup`](../skills/pickup/SKILL.md) | Looking for unassigned team work |
| [`/today`](../skills/today/SKILL.md) | Recap of today's or the previous workday's activity |
| [`/tracking-sweep`](../skills/tracking-sweep/SKILL.md) | Periodic Jira, beads and PR drift reconciliation |
| [`/project-brief`](../skills/project-brief/SKILL.md) | Workspace-level project and coordination view |
| [`/wrap-up`](../skills/wrap-up/SKILL.md) | End of session; saves a handoff |
| [`/handoffs`](../skills/handoffs/SKILL.md) | Resume a saved handoff |
