# Jira read backends

Skills that read Jira name an **operation**, not a transport, and link here at the read. Pick one
backend per run: the first one below that the session actually has for that operation. Never call a
tool the session does not list, and never run a Jira CLI directly or probe for one.

| Order | Backend | Use when |
|---|---|---|
| 1 | Exposed Jira read tool | The session lists one for the operation (a deferred tool counts once its schema loads) |
| 2 | [`scripts/jira-read.py`](../scripts/jira-read.py) | No such tool, and the operation has a helper below |
| 3 | Unavailable | Neither exists: report the lookup as unavailable, never as empty or zero |

Native readers such as `jira_get_issue` or `jira_search_issues` are exposed tools too: inspect their
schema and use one adequate reader. The `mcp__jira__jira_get` requests consumers show are verified
for that generic adapter only; they are not arguments for a native tool.

The choice is by availability, not by retry. A backend that exists but fails for a key is a failed
lookup: do not repeat it through another backend, which may be signed in to a different site.

## Operations

| Operation | Generic adapter request (`mcp__jira__jira_get`) | Helper | Result |
|---|---|---|---|
| Newest comment | `/rest/api/3/issue/{key}/comment`, `orderBy: -created`, `maxResults: 1` | `jira-read.py latest-comment KEY [KEY ...]` | `{total, latest: {author, accountId, created} \| null}` |
| Issue fields | `/rest/api/3/issue/{key}` with the consumer's fields | None yet | The consumer's projection |
| Current user | `/rest/api/3/myself` | None yet | `accountId` |
| JQL search | `/rest/api/3/search/jql` with the consumer's JQL, fields and paging | None yet | The consumer's projection |

Each consumer keeps its own request details, projection and rendering. Without an exposed tool, an
operation that has no helper is unavailable: the consumer renders its documented unavailable state
and continues or stops as it says. That gap is never an empty result and never a reason to improvise
a CLI call.

Out of scope: writes (posting comments, transitions), which stay on their confirmed flows, and
Confluence reads through the adapter's `/wiki` paths, which follow the
[confluence](../../confluence/SKILL.md) reader rules.

## The helper

`pr-status` ships the helper with its own skill so the fallback does not depend on which
`jira-ticket` or `jira-cli` skill a client installs.

```bash
~/.agents/skills/pr-status/scripts/jira-read.py latest-comment ABC-123 ABC-456
```

- **CLI:** the single executable named by `JIRA_READ_CLI`, else `jira` on `PATH`. Point the variable
  at a workspace's own wrapper when that wrapper supplies the sign-in. It is a path or command
  name, never a command line.
- **Expected CLI contract:** global `--read-only` and `--agent` flags, and a JSON envelope on stdout:
  `{status: "success", data, metadata}` or `{status: "error", error_code, error_message}` with a
  nonzero exit. Any other program fails closed as `failed`.
- **Read-only by construction:** every call is `--read-only --agent --no-cache` plus a fixed read
  operation. Arguments must be issue keys; no caller flag reaches the CLI.
- **Output:** one JSON object keyed by issue key. Comment bodies and email addresses are dropped.
- **Requires** Python 3.10+, standard library only.

| Entry | Meaning |
|---|---|
| `{"total": 0, "latest": null}` | Read succeeded; the issue has no comments |
| `{"total": N, "latest": {...}}` | Read succeeded; `latest` is the newest comment by creation time |
| `{"error": "unavailable", "detail"}` | No runnable CLI; every key gets this entry and nothing is called |
| `{"error": "auth", "detail"}` | The CLI refused the sign-in; later keys get the same entry without another call |
| `{"error": "failed", "detail"}` | This key only: missing or inaccessible issue, timeout, or output that is not the expected shape |

Exit status is 0 when every key was read, 1 when any was not (the JSON is still complete) and 2 for
a usage error. An `error` entry is never a count: render it as unavailable. Do not retry it.

## Permissions

Grant the helper, `Bash(~/.agents/skills/pr-status/scripts/jira-read.py:*)`, and nothing wider.
Never grant the Jira CLI itself (`Bash(jira:*)`): that also allows writes.

## Adding an operation

Capture real read-only CLI output first, for success, an empty result, a missing issue and a
refused sign-in. Sanitise it into [`tests/fixtures/jira-cli/`](../tests/fixtures/jira-cli/README.md), then add the
operation with fixed arguments and a normalised result that existing consumers already use.
