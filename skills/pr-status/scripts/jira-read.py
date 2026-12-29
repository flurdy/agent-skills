#!/usr/bin/env python3
"""Read Jira through a configured Jira CLI and print normalised JSON. Read-only by construction.

Usage:
  jira-read.py latest-comment KEY [KEY ...]
  jira-read.py issue KEY [KEY ...] --fields FIELD[,FIELD ...]
  jira-read.py search --jql JQL --fields FIELD[,FIELD ...] [--max N]
  jira-read.py current-user

The CLI is the executable named by JIRA_READ_CLI, else `jira` on PATH. It must accept the global
flags `--read-only --agent` and answer with a `{status, data, metadata}` JSON envelope. Every call
passes `--read-only`, and no operation here writes or forwards caller-supplied flags.

Output is one JSON object. `latest-comment` and `issue` key it by issue, each value being
`{"total": N, "latest": {"author", "accountId", "created"} | null}` or `{"key", "self", "fields"}`.
`search` prints `{"isLast": bool, "issues": [{"key", "self", "fields"}]}`; `isLast` is false when
--max stopped it early. `current-user` prints `{"accountId"}`. A failed key, or a failed search or
user read as a whole, is `{"error": "unavailable" | "auth" | "failed", "detail": text}` instead.
Exit status: 0 when everything was read, 1 when anything was not (the JSON is still complete), 2
for a usage error.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime

CLI_ENV = "JIRA_READ_CLI"
READ_ONLY_FLAGS = ("--read-only", "--agent", "--no-cache")
ISSUE_KEY = re.compile(r"[A-Z][A-Z0-9_]*-[0-9]+")
COMPACT_OFFSET = re.compile(r"([+-]\d{2})(\d{2})$")
FIELD = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
NOISE = {"avatarUrls", "emailAddress", "iconUrl", "self"}
TIMEOUT_SECONDS = 60
PAGE_SIZE = 100
MAX_ISSUES = 500
DETAIL_WIDTH = 200
NO_CLI = f"no Jira CLI found: set {CLI_ENV} to one executable, or put jira on PATH"


class ReadError(Exception):
    def __init__(self, kind, detail):
        super().__init__(detail)
        self.kind = kind
        self.detail = " ".join(str(detail).split())[:DETAIL_WIDTH]


def bad_shape(what):
    return ReadError("failed", f"the {what} had an unexpected shape")


def run(cli, *operation):
    """Run one read operation and return its success envelope."""
    try:
        done = subprocess.run([cli, *READ_ONLY_FLAGS, *operation], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=TIMEOUT_SECONDS, check=False)
    except subprocess.TimeoutExpired as error:
        raise ReadError("failed", f"the Jira CLI timed out after {TIMEOUT_SECONDS}s") from error
    except OSError as error:
        raise ReadError("unavailable", f"the Jira CLI could not be run: {error.strerror}") from error
    try:
        envelope = json.loads(done.stdout)
    except ValueError:
        envelope = None
    if not isinstance(envelope, dict):
        raise ReadError("failed", f"exit {done.returncode}: output was not a JSON object")
    if envelope.get("status") == "error":
        code = str(envelope.get("error_code") or "error")
        kind = "auth" if code.startswith("AUTH") else "failed"
        raise ReadError(kind, f"exit {done.returncode}: {code}: {envelope.get('error_message') or ''}")
    if done.returncode != 0 or envelope.get("status") != "success":
        raise ReadError("failed", f"exit {done.returncode}: status {envelope.get('status')!r}")
    return envelope


def has_more(envelope):
    metadata = envelope.get("metadata")
    return isinstance(metadata, dict) and metadata.get("has_more") is True


def created_at(comment):
    moment = datetime.fromisoformat(COMPACT_OFFSET.sub(r"\1:\2", comment["created"].replace("Z", "+00:00")))
    if moment.tzinfo is None:
        raise ValueError("created has no UTC offset")
    return moment


def latest_comment(cli, key):
    envelope = run(cli, "comment", "list", key)
    if has_more(envelope):
        envelope = run(cli, "--page-all", "comment", "list", key)
        if has_more(envelope):
            raise ReadError("failed", "the comment list was still incomplete with --page-all")
    comments, metadata = envelope.get("data"), envelope.get("metadata")
    total = metadata.get("total") if isinstance(metadata, dict) else None
    if not isinstance(comments, list) or type(total) is not int or (total > 0) != bool(comments):
        raise bad_shape("comment list")
    if not comments:
        return {"total": 0, "latest": None}
    try:
        newest = max(comments, key=created_at)
        author = newest.get("author") or {}
        latest = {"author": author.get("displayName"), "accountId": author.get("accountId"),
                  "created": newest["created"]}
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise bad_shape("comment list") from error
    return {"total": total, "latest": latest}


def without_noise(value):
    if isinstance(value, dict):
        return {name: without_noise(item) for name, item in value.items() if name not in NOISE}
    if isinstance(value, list):
        return [without_noise(item) for item in value]
    return value


def nested(row, fields):
    """Rebuild Jira's {key, self, fields}: the CLI merges the fields into the issue itself."""
    if not isinstance(row, dict) or not ISSUE_KEY.fullmatch(str(row.get("key"))):
        raise bad_shape("issue")
    return {"key": row["key"], "self": row.get("self"),
            "fields": {name: without_noise(row[name]) for name in fields if name in row}}


def issue_fields(cli, key, fields):
    # --full keeps empty fields as null; by default the CLI drops them like unknown ones.
    envelope = run(cli, "--full", "--fields", ",".join(["key", "self", *fields]), "issue", "get", key)
    issue = nested(envelope.get("data"), fields)
    if issue["key"] != key:
        raise ReadError("failed", f"the CLI answered with {issue['key']}")
    return issue


def check_jql(cli, jql):
    """Refuse JQL that Jira cannot resolve: the CLI answers it with a successful, empty search."""
    data = run(cli, "issue", "validate-jql", "--jql", jql).get("data")
    queries = data.get("queries") if isinstance(data, dict) else None
    if not isinstance(queries, list) or len(queries) != 1 or not isinstance(queries[0], dict):
        raise bad_shape("JQL validation")
    if queries[0].get("errors"):
        raise ReadError("failed", f"invalid JQL: {queries[0]['errors']}")
    if not queries[0].get("structure"):
        raise bad_shape("JQL validation")


def search(cli, jql, fields, limit):
    check_jql(cli, jql)
    issues, cursors = {}, []
    while True:
        page = run(cli, "--full", "issue", "search", "--jql", jql, "--search-fields", ",".join(fields),
                   "--max-results", str(min(PAGE_SIZE, limit - len(issues))),
                   *(["--cursor", cursors[-1]] if cursors else []))
        rows, metadata = page.get("data"), page.get("metadata")
        if not isinstance(rows, list) or not isinstance(metadata, dict) or metadata.get("count") != len(rows):
            raise bad_shape("search page")
        issues.update((issue["key"], issue) for issue in (nested(row, fields) for row in rows))
        more, cursor = metadata.get("has_more"), metadata.get("cursor")
        if not isinstance(more, bool):
            raise bad_shape("search page")
        if not more or len(issues) >= limit:
            return {"isLast": not more, "issues": list(issues.values())}
        if not isinstance(cursor, str) or cursor in cursors:
            raise ReadError("failed", "the search has more pages but no new cursor")
        cursors.append(cursor)


def current_user(cli):
    user = run(cli, "user", "me").get("data")
    if not isinstance(user, dict) or not isinstance(user.get("accountId"), str) or not user["accountId"]:
        raise bad_shape("current user")
    return {"accountId": user["accountId"]}


def failure(error):
    return {"error": error.kind, "detail": error.detail}


def whole(cli, read):
    """Run one read whose failure is the whole answer."""
    try:
        if not cli:
            raise ReadError("unavailable", NO_CLI)
        return read(cli)
    except ReadError as error:
        return failure(error)


def per_key(cli, keys, read):
    results = {}
    blocker = None if cli else ReadError("unavailable", NO_CLI)
    for key in keys:
        try:
            if blocker:
                raise blocker
            results[key] = read(cli, key)
        except ReadError as error:
            results[key] = failure(error)
            if error.kind != "failed":
                blocker = error  # refused credentials or a missing CLI fail every key alike
    return results


def issue_key(value):
    if not ISSUE_KEY.fullmatch(value):
        raise argparse.ArgumentTypeError(f"not an issue key: {value!r}")
    return value


def field_list(value):
    fields = value.split(",")
    if not all(FIELD.fullmatch(field) for field in fields):
        raise argparse.ArgumentTypeError(f"not a comma-separated list of field IDs: {value!r}")
    return list(dict.fromkeys(fields))


def jql_text(value):
    if not value.strip() or value.lstrip().startswith("-"):
        raise argparse.ArgumentTypeError(f"not a JQL query: {value!r}")
    return value


def issue_limit(value):
    if not value.isascii() or not value.isdigit() or not 1 <= int(value) <= MAX_ISSUES:
        raise argparse.ArgumentTypeError(f"not a number from 1 to {MAX_ISSUES}: {value!r}")
    return int(value)


def main():
    parser = argparse.ArgumentParser(description="Read Jira through a configured Jira CLI, read-only.")
    operations = parser.add_subparsers(dest="operation", required=True, metavar="OPERATION")
    latest = operations.add_parser("latest-comment", help="comment count and newest comment per issue")
    latest.add_argument("keys", nargs="+", metavar="KEY", type=issue_key)
    issue = operations.add_parser("issue", help="selected fields per issue")
    issue.add_argument("keys", nargs="+", metavar="KEY", type=issue_key)
    find = operations.add_parser("search", help="selected fields of every issue matching a JQL query")
    find.add_argument("--jql", required=True, type=jql_text)
    find.add_argument("--max", type=issue_limit, default=50, metavar="N", help="stop after N issues (default 50)")
    for operation in (issue, find):
        operation.add_argument("--fields", required=True, type=field_list, metavar="FIELD[,FIELD ...]")
    operations.add_parser("current-user", help="account ID of the signed-in user")
    args = parser.parse_args()

    cli = shutil.which(os.environ.get(CLI_ENV) or "jira")
    if args.operation == "latest-comment":
        results = per_key(cli, dict.fromkeys(args.keys), latest_comment)
    elif args.operation == "issue":
        results = per_key(cli, dict.fromkeys(args.keys), lambda cli, key: issue_fields(cli, key, args.fields))
    elif args.operation == "search":
        results = whole(cli, lambda cli: search(cli, args.jql, args.fields, args.max))
    else:
        results = whole(cli, current_user)
    print(json.dumps(results, indent=2))
    failed = "error" in results or any(isinstance(entry, dict) and "error" in entry for entry in results.values())
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
