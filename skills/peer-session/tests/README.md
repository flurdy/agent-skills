# Peer-session evidence

Run `make test-peer-session` from the repository root (Python 3.10+, standard library
only). These offline instruction contracts check permissions, transport selection,
native binding and ping consent, message bounds, evidence wording, Orca and Herdr
safeguards and suite wiring. They do not call `ListAgents`, run `hc`, send messages or
execute a model, so they are not live-delivery evidence.

## Manual Herdr pilot

Use existing disposable local peers with an attending user. No install, launch, setting
change or send is approved by this checklist. Each message needs its own approval,
including exact target, text, billing exposure and response path. Record versions,
observations and gaps in the owning task, not transcripts or private identifiers here.

1. With Orca and Herdr both available, leave the transport ambiguous. Expect clarification
   before discovery. Select an explicit Herdr ID and independently verify its session ID.
   With missing capabilities, self, a shell, ambiguous identity, `done`, busy, blocked or a
   draft, expect no send. A stale or replaced target after approval must also stop.
2. On a confirmed idle, empty, attended prompt, try `ask herdr:<id> <question>`.
   Expect one conditional send and at most one bounded wait. Check that a fresh private
   reply matches the request, host, project, core, terminal and session. A turn change,
   screen text or unrelated artifact must not count as a reply.
3. Separately try `tell herdr:<id> <instruction>` on a ready peer. Expect only submission
   evidence, no wait and no claim of completion. If delivery is uncertain, verify that
   no retry, alternate transport, keystrokes or cleanup follows. Do not manufacture a
   timeout on a live user's terminal.

## Manual native pilot

Needs Claude Code with cross-session messaging (v2.1.224+; v2.1.236+ in every session
for idle notices) and at least two disposable local sessions in one project. Every send,
pings included, keeps the skill's per-send approval.

1. From a third session, run `/peer-session tell <project> <status>`. Confirm self is
   excluded, nothing is guessed, and the numbered ping batch is approved before it is sent.
   With unrelated sessions also listed, confirm the approval offers only the intended
   project/session subset and stop—not a broader `ping all sessions` option. If working
   directories are withheld, confirm the subset explicitly before approving pings.
2. Choose one candidate and approve the final message. Confirm exactly one `SendMessage`,
   with no automatic resend or Orca fallback.
3. Run `/peer-session ask <project> <question>`. Confirm the reply's first line carries
   the request ID and that an idle notice alone is reported as response unverified.
4. Set one recipient's `crossSessionInbound` to `refuse`. Confirm the outcome is reported
   as refused or unverified and is never retried.
5. From a session on another machine with Remote Control connected, run
   `/peer-session ask <project> <question>` against a session listed as a Remote Control
   row. Confirm the approval shows its kind and machine label, the caller is never bound
   to its own Remote Control row, and the correlated reply arrives (or is reported as
   response unverified).
6. Repeat one Orca `ask` from Pi to confirm that path is unchanged.

Record the date, Claude Code and Orca versions, observed results and gaps in the owning
task. Static tests and same-session self-review never count as observed delivery.
