# Jira read helper tests

Run `make test-jira-ticket` from the repository root (Python 3.10+, standard library only). The
suite drives `scripts/jira-read.py` against a stub CLI that replays the fixtures. It never runs a
real Jira CLI, reads credentials or contacts a network.

## Fixtures

Each file in `fixtures/cli/` is one CLI call: its `exit_code` and its `stdout`.

| Fixture | Source call | Notes |
|---|---|---|
| `comment-list-zero.json` | `comment list` on an issue without comments | As captured |
| `comment-list-several.json` | `comment list` on an issue with seven comments | Shortened to three, counts adjusted to match |
| `missing-issue.json` | `issue get` on a key that does not exist | Exit 4; the error code was not captured |
| `auth-rejected.json` | `user me` with a refused sign-in | Exit 3; the error code and message are real |

They are sanitised captures of real output from `--read-only --agent --no-cache` calls. Envelopes,
field names, value types, date format and exit codes are real. Every key, identifier, name, email,
date, comment body and free-text string is a placeholder; angle-bracket values mark redacted text.
Variants such as a partial page or malformed output are derived in the test, not captured.

Keep it that way: never commit a real site, project key, ticket, person or comment.
