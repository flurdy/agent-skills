#!/usr/bin/env python3
"""Read Jira through a configured Jira CLI and print normalised JSON. Read-only by construction.

Usage: jira-read.py latest-comment KEY [KEY ...]

The CLI is the executable named by JIRA_READ_CLI, else `jira` on PATH. It must accept the global
flags `--read-only --agent` and answer with a `{status, data, metadata}` JSON envelope. Every call
passes `--read-only`, and no operation here writes or forwards caller-supplied flags.

Output is one JSON object keyed by issue key. A value is either the answer,
`{"total": N, "latest": {"author", "accountId", "created"} | null}`, or
`{"error": "unavailable" | "auth" | "failed", "detail": text}`. Exit status: 0 when every key was
read, 1 when any was not (the JSON is still complete), 2 for a usage error.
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
TIMEOUT_SECONDS = 60
DETAIL_WIDTH = 200
NO_CLI = f"no Jira CLI found: set {CLI_ENV} to one executable, or put jira on PATH"
BAD_SHAPE = "the comment list had an unexpected shape"


class ReadError(Exception):
    def __init__(self, kind, detail):
        super().__init__(detail)
        self.kind = kind
        self.detail = " ".join(str(detail).split())[:DETAIL_WIDTH]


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
        raise ReadError("failed", BAD_SHAPE)
    if not comments:
        return {"total": 0, "latest": None}
    try:
        newest = max(comments, key=created_at)
        author = newest.get("author") or {}
        latest = {"author": author.get("displayName"), "accountId": author.get("accountId"),
                  "created": newest["created"]}
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ReadError("failed", BAD_SHAPE) from error
    return {"total": total, "latest": latest}


def latest_comments(cli, keys):
    results = {}
    blocker = None if cli else ReadError("unavailable", NO_CLI)
    for key in keys:
        try:
            if blocker:
                raise blocker
            results[key] = latest_comment(cli, key)
        except ReadError as error:
            results[key] = {"error": error.kind, "detail": error.detail}
            if error.kind != "failed":
                blocker = error  # refused credentials or a missing CLI fail every key alike
    return results


def issue_key(value):
    if not ISSUE_KEY.fullmatch(value):
        raise argparse.ArgumentTypeError(f"not an issue key: {value!r}")
    return value


def main():
    parser = argparse.ArgumentParser(description="Read Jira through a configured Jira CLI, read-only.")
    operations = parser.add_subparsers(dest="operation", required=True, metavar="OPERATION")
    latest = operations.add_parser("latest-comment", help="comment count and newest comment per issue")
    latest.add_argument("keys", nargs="+", metavar="KEY", type=issue_key)
    args = parser.parse_args()

    cli = shutil.which(os.environ.get(CLI_ENV) or "jira")
    results = latest_comments(cli, dict.fromkeys(args.keys))
    print(json.dumps(results, indent=2))
    return 1 if any("error" in result for result in results.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
