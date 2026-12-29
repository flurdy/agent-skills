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
| Issue fields | `/rest/api/3/issue/{key}` with the consumer's fields | `jira-read.py issue KEY [KEY ...] --fields F[,F ...]` | `{key, self, fields}` per issue |
| Current user | `/rest/api/3/myself` | `jira-read.py current-user` | `{accountId}` |
| JQL search | `/rest/api/3/search/jql` with the consumer's JQL, fields and paging | `jira-read.py search --jql JQL --fields F[,F ...] [--max N]` | `{isLast, issues: [{key, self, fields}]}` |

Each consumer keeps its own request details, projection and rendering. The helper keeps Jira's own
`fields` nesting, so a consumer's field paths (`fields.status.name`) apply to either backend: run it
with the consumer's JQL and fields, then read those paths. Without an exposed tool or a usable
helper the operation is unavailable: the consumer renders its documented unavailable state and
continues or stops as it says. That gap is never an empty result and never a reason to improvise a
CLI call.

These consumers still need an exposed tool, because the helper cannot give them what they read:

| Consumer | Why |
|---|---|
| [pickup](../../pickup/SKILL.md) | Its requests are JMESPath projections with paging, written by its own script for the generic adapter |
| [jira-comment](../../jira-comment/SKILL.md) | Needs comment bodies, which the helper drops |
| [complete-task](../../complete-task/references/jira-review.md) Jira review | Needs transitions and the raw issue response, in a flow that then writes |

Out of scope: writes (posting comments, transitions), which stay on their confirmed flows, and
Confluence reads through the adapter's `/wiki` paths, which follow the
[confluence](../../confluence/SKILL.md) reader rules.

## The helper

`pr-status` ships the helper with its own skill so the fallback does not depend on which
`jira-ticket` or `jira-cli` skill a client installs.

```bash
~/.agents/skills/pr-status/scripts/jira-read.py latest-comment ABC-123 ABC-456
~/.agents/skills/pr-status/scripts/jira-read.py issue ABC-123 --fields summary,status,issuetype
~/.agents/skills/pr-status/scripts/jira-read.py search --jql 'assignee = currentUser()' --fields summary,status --max 20
~/.agents/skills/pr-status/scripts/jira-read.py current-user
```

- **CLI:** the single executable named by `JIRA_READ_CLI`, else `jira` on `PATH`. Point the variable
  at a workspace's own wrapper when that wrapper supplies the sign-in. It is a path or command
  name, never a command line.
- **Expected CLI contract:** global `--read-only` and `--agent` flags, and a JSON envelope on stdout:
  `{status: "success", data, metadata}` or `{status: "error", error_code, error_message}` with a
  nonzero exit. Any other program fails closed as `failed`.
- **Read-only by construction:** every call is `--read-only --agent --no-cache` plus a fixed read
  operation. Arguments must be issue keys, field IDs, a limit of 1 to 500 or one JQL query; no caller
  flag reaches the CLI. Single-quote the JQL.
- **Output:** one JSON object, keyed by issue key for `latest-comment` and `issue`. Comment bodies,
  email addresses and avatar or icon links are dropped.
- **Fields:** a field Jira returns empty is `null`. A requested field that is absent from `fields` has
  no value there or is unknown to the site. `description` is text, not the document tree the REST v3
  API returns.
- **Search:** the JQL is validated first, because the CLI answers an unknown field, status or project
  with a successful empty result. Pages are followed up to `--max` (default 50); `isLast: false`
  means more issues match than were returned. In `key in (...)`, a deleted or hidden issue is left
  out without an error unless every key is, so compare the keys you asked for.
- **Requires** Python 3.10+, standard library only.

| Entry | Meaning |
|---|---|
| `{"total": 0, "latest": null}` | Read succeeded; the issue has no comments |
| `{"total": N, "latest": {...}}` | Read succeeded; `latest` is the newest comment by creation time |
| `{"key", "self", "fields"}` | Read succeeded; `self` is the issue's API URL |
| `{"isLast": true, "issues": []}` | The search succeeded; nothing matches |
| `{"error": "unavailable", "detail"}` | No runnable CLI; every key gets this entry and nothing is called |
| `{"error": "auth", "detail"}` | The CLI refused the sign-in; later keys get the same entry without another call |
| `{"error": "failed", "detail"}` | This key only: missing or inaccessible issue, timeout, or output that is not the expected shape. For a search, also invalid JQL or a failed later page |

`search` and `current-user` print an `error` entry as the whole object. Exit status is 0 when
everything was read, 1 when anything was not (the JSON is still complete) and 2 for a usage error. An `error` entry is never a count: render it as unavailable. Do not retry it.

## Permissions

Grant the helper, `Bash(~/.agents/skills/pr-status/scripts/jira-read.py:*)`, and nothing wider.
Never grant the Jira CLI itself (`Bash(jira:*)`): that also allows writes.

## Adding an operation

Capture real read-only CLI output first, for success, an empty result, a missing issue and a
refused sign-in. Sanitise it into [`tests/fixtures/jira-cli/`](../tests/fixtures/jira-cli/README.md), then add the
operation with fixed arguments and a normalised result that existing consumers already use.
