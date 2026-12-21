---
name: herdr-core
description: Operate Herdr persistent terminals (`hc`) and desktop window controls (`herdr-app`) using their version-matched bundled guides. Respects harness delegation, approval, and billing policy; never uses the legacy `herdr` multiplexer.
allowed-tools: "Read,AskUserQuestion,Bash(hc --skill),Bash(hc -V),Bash(hc --help),Bash(herdr-app --skill),Bash(herdr-app --version),Bash(herdr-app --help)"
model-tier: standard
model: sonnet
effort: medium
version: "1.0.0"
author: "flurdy"
---

# Herdr Core and App

Discovery stub for **herdr-core** (`hc`) and **herdr-app**. It loads the version-matched guides from the installed executables rather than duplicating their command reference here.

Use `hc` and `herdr-app` here — **never** `herdr`, which is an older terminal multiplexer with a different CLI and skill.

## Requirements and failure behaviour

- Requires `hc` on `PATH` for terminal and agent operations, and `herdr-app` on `PATH` for window operations (spaces, tabs, layouts, mods, screenshots).
- If the needed binary is missing or exits non-zero, report the exact error and stop. Do not install, update, start, or restart the core or app, and do not fall back to `herdr`.

## Session check

- If `$HC_TERMINAL_ID` is set, this session is running inside herdr-core and that variable is its terminal address (not a pane ID).
- If `$HC_TERMINAL_ID` is unset, ask the user once this session before starting or targeting Herdr terminals, unless they explicitly asked to use Herdr.

## Load the version-matched guides first

Run the relevant bundled guide before invoking commands, and check `hc <command> --help` or `herdr-app commands` for exact arguments:

```text
hc --skill          # persistent terminals, background runs, wait, read, send, remote machines
herdr-app --skill   # spaces, tabs, panes, layouts, mods, window status and screenshots
```

Do not run bare `herdr-app` to inspect state; it opens or raises the window. Use `herdr-app ls`, `herdr-app status`, or `herdr-app commands` instead.

## Boundaries with shared skills and policy

The bundled guides supply CLI syntax, not extra authority:

- **Delegation:** Keep using the harness's native subagent lane and [delegate-work](../delegate-work/SKILL.md) for ordinary subagents. Use `hc run` for persistent interactive terminals or agents only when the user asks for Herdr or needs a watchable, persistent terminal that survives this session. Do not treat upstream advice to prefer `hc` over native subagents as overriding harness policy.
- **Messaging existing peers:** For attended one-off asks or instructions to another live session, follow [peer-session](../peer-session/SKILL.md) (exact recipient/message approval, preflight checks, no automatic retries or spawning).
- **Approvals, scope, and billing:** Preserve repository rules, write/worktree guards, remote/destructive confirmations, and metered-model billing consent when launching agents or running commands on another machine (`--on`).
- **Window and mod changes:** Creating spaces/tabs, editing layouts or keys, and modifying live `~/.config/herdr-app` files require user intent and any applicable install/update confirmation.
