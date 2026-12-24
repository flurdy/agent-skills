# Attended local Dolt recovery

`/next recover <repository>` is a skill workflow, not an executable collector flag.
Use the exact repository name from an unavailable-store notice (`local` outside a
workspace). It requests an eligibility check and confirmation, **not permission to
start a server**. A user may also explicitly accept the recovery offer after a failed
list or resolution. Recover one named store; never batch-start workspace stores.

The listing notice offers recovery only for stores the same read-only check finds
eligible; other unreachable stores show the first refusal reason instead. A refusal
is not a request to work around it: report it and leave the lifecycle to the owner.

## Why not auto-start on read?

In bd 1.3.x and 1.4.1, strict `--readonly` disables both server auto-start and maintenance.
Dropping it enables more than startup. A stopped bd-owned server therefore stays
down after a reboot until something starts it; ordinary bd commands may auto-start
it, but `/next` reads never do.

`bd dolt start` is not a side-effect-free start-only primitive: it may clean up
orphan processes, initialise missing storage or identity, and reclaim a port.
The installed CLI has no no-kill/no-init switch. Therefore **never remove
`--readonly`**, hide a start inside `collect.load_issues`, or advertise a no-kill
promise for this command. Shared/external lifecycle ownership still rules it out.

Source contracts (re-checked for 1.3.4): bd's
[`effectiveRootStorePolicy`](https://github.com/steveyegge/beads/blob/v1.3.4/cmd/bd/main.go),
[`dolt start`](https://github.com/steveyegge/beads/blob/v1.3.4/cmd/bd/dolt.go), and
[`Start`](https://github.com/steveyegge/beads/blob/v1.3.4/internal/doltserver/doltserver.go).

Re-checked for **1.4.1**: [strict read policy and store-free commands](https://github.com/gastownhall/beads/blob/v1.4.1/cmd/bd/main.go),
[version output](https://github.com/gastownhall/beads/blob/v1.4.1/cmd/bd/version.go),
[explicit start](https://github.com/gastownhall/beads/blob/v1.4.1/cmd/bd/dolt.go) and
[managed startup](https://github.com/gastownhall/beads/blob/v1.4.1/internal/doltserver/doltserver.go).
`version` and `dolt start` skip normal store initialization. Start still takes the
lifecycle lock, checks for a running server, cleans up orphans and can adopt a
server or choose a new port. It generates a server config with `secure_file_priv`.
Never use `--force` or treat bd's own guards as a replacement for the checks below.

Listing and `recover-check` share one eligibility check. After the local checks pass,
`bd version --json --readonly` must report a numeric 1.3.x release or exactly 1.4.1.
A failed, timed-out (5 seconds), malformed or unreviewed version means no recovery
offer and no start command. Review startup semantics before adding another release.

## 1. Reproduce the failure and run the eligibility check, read-only

Retain the failed invocation's cwd, mode and qualified selector (if any). Require a
fresh strict read failure containing **both** `Dolt server unreachable` and
`connection refused` at a numeric loopback endpoint, using the original collector or
resolver with `--readonly` kept. A successful read needs no recovery. Timeout,
authentication, schema, corruption and malformed output do not qualify.

Then, from the original listing cwd, run once:

```text
~/.agents/skills/next/scripts/next-select recover-check <repository>
```

It resolves the store through validated topology (workspace-owned members map to the
workspace owner) and prints JSON. Act only on its status: `eligible` (exit 0) carries
`directory`, `port`, `bd_version` and the exact `command`; `ineligible` (exit 8) lists
`reasons`; `not-found` (exit 4) means no such store. Never choose a store by bead
prefix, partial path or stderr prose, and never substitute your own inspection for an
`ineligible` verdict. The check never runs `bd dolt` or connects to a database.

## 2. What eligibility proves (unknown means ineligible)

The helper ([`scripts/dolt_recovery.py`](../scripts/dolt_recovery.py)) reads files,
environment variable names, one loopback TCP connect and the CLI version. It never prints credentials
or configuration values, only key names and paths. It requires all of:

- A canonical Git root (no worktree indirection) with its own regular, non-symlink
  `.beads` directory and readable `metadata.json`: Dolt backend, explicit
  `dolt_mode: server`, existing repo-local `.beads/dolt` storage, and no
  `dolt_server_*` or `dolt_data_dir` pin. No `.beads/redirect` or `.beads/.env`.
- bd's own bookkeeping: a PID record and a port record. A Dolt server
  `.beads/dolt/config.yaml` whose only active settings are scalar `log_level` or
  `log_format`, a loopback `listener.host` and a `listener.port`
  **equal to bd's port record** is bd's own
  pin, not an operator endpoint: bd-created server stores carry exactly that listener.
  Any other setting, non-loopback host or mismatched port is ineligible.
- No shared-server, proxied-server, team-server or externally managed route, and no
  other explicitly pinned host, port, socket or TLS endpoint, even on localhost.
- No routing environment: `BEADS_DIR`, `BEADS_DB`, `BD_DB`, any `BEADS_DOLT_*`,
  `BD_DOLT_*` or `BEADS_PROXIED_SERVER_*` (only `BEADS_DOLT_READY_TIMEOUT` is
  neutral). `BEADS_DOLT_AUTO_START` is accepted only when explicitly true; a
  disable or unrecognised value refuses. Never override a disable setting.
- bd configuration is not interpreted with a partial YAML parser: any active `dolt`
  mention in project `config.yaml`, `config.local.yaml`, or global/user configuration
  (`$XDG_CONFIG_HOME/bd`, `~/.config/bd`, legacy `~/.beads`) refuses recovery.
- The recorded PID is not a live Dolt process and the port refuses connections.

Do not initialise, migrate, repair, stop, restart or kill any server yourself. Do
not follow repair commands printed by bd. These checks reduce accidental targeting;
they cannot turn bd's lifecycle routine into an atomic start-only operation.

## 3. Fresh confirmation and one visible command

Immediately before confirmation, rerun `recover-check` and use its fresh `command`.
Show the canonical directory and this exact command (the one `shell` value):

```text
cd <directory> && bd --sandbox dolt start
```

It runs from the store's own repository so a worktree guard attributes the effect to
that repository; never send it through an administrative runner that refuses
repository paths, a codemode batch or another checkout.

Disclose: this starts a background local process and writes runtime state under
`.beads/`; bd may also clean up orphan processes, reclaim a port or initialise
storage/identity. On 1.4.1 it can also rotate logs, change the port, write
`.beads/dolt-server-config.yaml` and create a private directory under `~/.beads`
for `secure_file_priv`. `--sandbox` disables Dolt auto-push, **not** those lifecycle
effects. No remote sync, publication, migration or repair is requested. Starting
does not claim a bead or acquire a source lease. Obtain fresh explicit approval for
this one command.

Declined, abandoned or unclear confirmation means **no start and no retry**.
A changed target, verdict or configuration invalidates confirmation.
Session guards remain binding: if blocked, stop; never use another tool, subprocess wrapper,
disabled protection or alternate checkout to bypass it.

Execute the exact approved command as a standalone visible tool call, at most once
for this store in this recovery invocation, with a 60-second timeout. Do not hide it
in the collector, codemode batch or test command. Report a nonzero exit, timeout or
unknown outcome and stop: **never retry a failed start** or claim it did nothing
(a background child may already exist). Do not stop it as automatic cleanup.

## 4. One strict retry, then stop

Only after exit zero, report `start command succeeded; read still unverified`, then
rerun the original read-only invocation once, with the same cwd/options/qualified
selector. This is a new collection with ordinary deadlines, not a retry loop. Show
its complete output and preserve machine diagnostics; report start/retry status
separately, never inject prose into JSON stdout. A successful start alone is not a
healthy-store result. A failed read remains unavailable, even after a successful start.

For `next_safe`, use the native list/recheck tool again, not a replacement observer.
Reproduce list Markdown verbatim. Recheck eligibility, occupancy and tracker-overlap
rules are unchanged. Do not restart `next-select start`, mark work in progress, or
claim write authority as part of recovery. Successful recovery returns to the picker;
a selected-bead workflow needs fresh ownership/handoff and (for safe work) recheck
before a separately requested claim. A successful read is not permission to select
the next bead automatically.

A standalone `/next recover <repository>` without an earlier failed invocation uses
`next-bd --list` once after a successful start. No other store is started if that
retry reveals another failure. Store startup notices are operational evidence, not
Beads mutations; no issue needs to be created merely for a normal recovery.
