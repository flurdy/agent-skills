# Optional checkout for a manual PR review

The snapshot collector never prepares or removes worktrees. Do not enter this procedure from a
watch, automation, verify-only run, stale snapshot or failed identity check. A verified existing
checkout needs no new worktree. Only offer preparation when the caller and repository permit all
selected steps. A refusal or unavailable guard is not permission to use another route.

1. Bind the snapshot's host, base repository, PR number, full base and head object IDs and node ID.
   Require a known trusted local clone whose fetch origin resolves to that exact host/base repo
   (including for fork PRs). Do not discover a clone by searching unrelated directories. Verify
   noninteractive authentication and effective URL/protocol policy without printing credentials.
   Use a fresh nonexistent absolute destination under an approved private worktree parent, outside
   existing worktrees. Do not use a shared temp path, symlink, alternate remote or branch name.
2. **Ask once per manual run:** show the clone, origin identity, PR, exact revisions, destination,
   fetch and detached-add operations, and normal removal at review end. Choices: prepare and
   remove after review, continue with API evidence, or stop. Do not treat the original review
   request as approval. A stricter per-command, lease, destructive-action or native approval still
   applies; if the route is unavailable, leave the workspace alone. Never run both actions inside
   a shell chain. Do not add a permanent grant for Git commands.
3. With approval, fetch only the disclosed objects, for example `git -C CLONE -c core.hooksPath=/dev/null
   fetch --no-tags --no-recurse-submodules --no-auto-maintenance --no-write-fetch-head --refmap=
   origin refs/pull/N/head BASE_SHA` (one command with concrete validated arguments). No branch,
   tag or remote-tracking destination ref. Verify both expected commit objects exist locally without
   lazy fetching. Refuse partial clones, active checkout filters or unreviewed hooks/configuration
   that could run programs or widen the fetch/materialization. Inspect these **before** approval;
   never change Git settings or enroll credentials to make the procedure work.
4. Run `git -C CLONE -c core.hooksPath=/dev/null -c submodule.recurse=false worktree add --detach
   DEST HEAD_SHA` as a separate visible operation. Recheck the exact destination is unused first.
   Never build, import or run code from the PR. Collect again from the installed helper with
   `--checkout DEST --expected-head HEAD_SHA --expected-base BASE_SHA` and the remaining deadline.
   Require the same PR identity and the existing clean-tree, origin and exact-HEAD checks. Report
   `checkout.path` and `evidence.diffSource`; only read files inside the verified checkout. Do not
   follow symlinks out of it. Unknown identity, changed revisions or a failed check stops local use.
5. On **every exit** after creation, including partial/stale/error or cancellation, remove only
   this invocation's worktree. Verify its registered path, detached expected HEAD, clone identity,
   and absence of changed, untracked **or ignored** files first. Use one visible, non-force
   `git -C CLONE worktree remove DEST`, with fresh destructive-action confirmation where required.
   Keep it by choice only with explicit approval. If cleanup is unsafe, blocked or interrupted,
   report the retained exact path and reason. Never remove a supplied checkout, use `rm`, force or
   prune, or retry automatically. Removing the worktree does not delete fetched commit objects.
