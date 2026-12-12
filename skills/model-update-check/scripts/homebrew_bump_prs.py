#!/usr/bin/env python3
"""Read-only Homebrew bump PR evidence through the user's existing gh login.

One bounded GraphQL query; credentials are never read, printed or persisted.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil

from catalog_refresh import run_native

MAX_PULL_REQUESTS = 3
MAX_OUTPUT_BYTES = 1024 * 1024
FORMULA = re.compile(r"^[a-z0-9][a-z0-9@._+-]*$")
REPOSITORY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+$")
QUERY = """query($owner: String!, $name: String!, $q: String!) {
  repository(owner: $owner, name: $name) { mergeQueue { url } }
  search(query: $q, type: ISSUE, first: 10) {
    nodes { ... on PullRequest {
      number title url state isDraft createdAt updatedAt closedAt mergedAt reviewDecision
      mergeQueueEntry { state position enqueuedAt }
      commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }
    } }
  }
}"""


def lower(value):
    return value.lower() if isinstance(value, str) else None


def queue_status(node, queue_enabled):
    if not queue_enabled or node["state"] != "OPEN":
        return {"status": "not-applicable"}
    entry = node.get("mergeQueueEntry")
    if not entry:
        return {"status": "not-queued"}
    return {"status": "queued", "state": lower(entry.get("state")),
            "position": entry.get("position"), "enqueuedAt": entry.get("enqueuedAt")}


def normalize(node, title, queue_enabled):
    state = "draft" if node["state"] == "OPEN" and node.get("isDraft") else node["state"].lower()
    commits = (node.get("commits") or {}).get("nodes") or [{}]
    rollup = ((commits[-1] or {}).get("commit") or {}).get("statusCheckRollup") or {}
    return {"number": node["number"], "title": node["title"], "version": title[1], "url": node.get("url"),
            "state": state, "createdAt": node.get("createdAt"), "updatedAt": node.get("updatedAt"),
            "closedAt": node.get("closedAt"), "mergedAt": node.get("mergedAt"),
            "reviewDecision": lower(node.get("reviewDecision")), "checks": lower(rollup.get("state")),
            "mergeQueue": queue_status(node, queue_enabled)}


def parse(output, formula):
    data = json.loads(output)
    if data.get("errors") or not isinstance(data.get("data"), dict):
        raise ValueError("graphql error")
    queue_enabled = (data["data"].get("repository") or {}).get("mergeQueue") is not None
    title_pattern = re.compile(rf"^{re.escape(formula)} (\S+)$")
    pulls = []
    for node in data["data"]["search"]["nodes"]:
        title = title_pattern.match(node.get("title") or "") if isinstance(node, dict) else None
        if title and isinstance(node.get("number"), int) and node.get("state") in {"OPEN", "CLOSED", "MERGED"}:
            pulls.append(normalize(node, title, queue_enabled))
    pulls.sort(key=lambda pull: pull["createdAt"] or "", reverse=True)
    return ("enabled" if queue_enabled else "not-configured"), pulls[:MAX_PULL_REQUESTS]


def collect(formula, repository, gh="gh", timeout=20):
    if not FORMULA.match(formula) or not REPOSITORY.match(repository):
        raise ValueError("invalid formula or repository")
    result = {"status": "ok", "repository": repository, "formula": formula,
              "scope": "Authenticated read-only GitHub search; not proof the bump will merge or when bottles publish.",
              "mergeQueue": None, "pullRequests": []}
    executable = shutil.which(gh)
    if executable is None:
        result["status"] = "missing-gh"
        return result
    owner, name = repository.split("/")
    search = f'repo:{repository} is:pr in:title "{formula}" sort:created-desc'
    argv = [gh, "api", "graphql", "-f", f"query={QUERY}", "-f", f"owner={owner}",
            "-f", f"name={name}", "-f", f"q={search}"]
    status, output = run_native(argv, timeout, max_bytes=MAX_OUTPUT_BYTES, exit_statuses={4: "unauthenticated"})
    if status != "ok":
        result["status"] = status if status in {"unauthenticated", "timeout"} else "error"
        return result
    try:
        result["mergeQueue"], result["pullRequests"] = parse(output, formula)
    except (ValueError, KeyError, TypeError, AttributeError):
        result["status"] = "error"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--formula", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--gh", default="gh")
    parser.add_argument("--timeout", type=int, default=20)
    args = parser.parse_args()
    print(json.dumps(collect(args.formula, args.repository, args.gh, args.timeout)))


if __name__ == "__main__":
    main()
