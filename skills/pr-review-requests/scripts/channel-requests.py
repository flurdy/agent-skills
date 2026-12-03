#!/usr/bin/env python3
"""Collect PR review asks from today's team-chat threads; read-only, no files written.

Channels come from the enclosing workspace's `workspace.json` `reviewChannels` list. Each
entry runs a configured message-list command (argv, no shell) and reads its JSON. Thread
roots whose text matches `threadPattern`, posted today or on the latest earlier day within
`lookbackDays`, are scanned for pull request URLs, which are then enriched with the shared
review-request collector's GitHub snapshot.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import html
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic
from typing import Any

SCHEMA_VERSION = 1
DEFAULT_TIMEOUT_SECONDS = 60.0
DEFAULT_LIMIT = 500
DEFAULT_LOOKBACK_DAYS = 4
MAX_LOOKBACK_DAYS = 14
MAX_OUTPUT_BYTES = 8_000_000
MAX_PULL_REQUESTS = 50
MAX_SEEN_MESSAGES = 500
GIST_LENGTH = 80
PR_URL = re.compile(r"https://([A-Za-z0-9.-]+)/([\w.-]+)/([\w.-]+)/pull/(\d+)")
DECIDING = {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}
TAG = re.compile(r"<[^>]+>")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
COLLECTOR = Path(__file__).resolve().parents[2] / "pr-status/scripts/gh-pr-review-requests.py"


class ChannelError(RuntimeError):
    pass


def load_collector() -> Any:
    spec = importlib.util.spec_from_file_location("gh_pr_review_requests", COLLECTOR)
    if spec is None or spec.loader is None:
        raise ChannelError("review-request collector is unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def find_workspace(start: Path) -> Path | None:
    for directory in (start, *start.parents):
        manifest = directory / "workspace.json"
        if manifest.is_file() and not manifest.is_symlink():
            return manifest
    return None


def load_channels(manifest: Path | None) -> list[dict[str, Any]]:
    if manifest is None:
        return []
    try:
        config = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ChannelError(f"workspace manifest is unreadable: {error}") from error
    channels = config.get("reviewChannels", []) if isinstance(config, dict) else []
    if not isinstance(channels, list):
        raise ChannelError("reviewChannels must be a list")
    for channel in channels:
        command = channel.get("command") if isinstance(channel, dict) else None
        if (not isinstance(command, list) or not isinstance(channel.get("label"), str)
                or not isinstance(channel.get("threadPattern"), str)
                or not isinstance(command, list) or not command
                or not all(isinstance(part, str) and part for part in command)):
            raise ChannelError("each reviewChannels entry needs label, threadPattern and command argv")
        re.compile(channel["threadPattern"])
        minimum = channel.get("minApprovals", 1)
        if not isinstance(minimum, int) or isinstance(minimum, bool) or minimum < 1:
            raise ChannelError("minApprovals must be a positive integer")
        lookback = channel.get("lookbackDays", DEFAULT_LOOKBACK_DAYS)
        if not isinstance(lookback, int) or isinstance(lookback, bool) or not 0 <= lookback <= MAX_LOOKBACK_DAYS:
            raise ChannelError(f"lookbackDays must be an integer from 0 to {MAX_LOOKBACK_DAYS}")
    return channels


class Policy:
    """Workspace `reviewPolicy`: approval minimums and automation reviewers, shared with the formatter."""

    def __init__(self, config: dict[str, Any] | None):
        config = config or {}
        self.default = max(1, int(config.get("minApprovals") or 1))
        self.repositories = {key: max(1, int(value)) for key, value in (config.get("repositories") or {}).items()}
        self.automation = {login.casefold() for login in config.get("automationReviewers") or []}

    def minimum(self, key: str) -> int:
        return self.repositories.get(key.rsplit("#", 1)[0], self.default)

    def is_automation(self, login: str | None) -> bool:
        return (login or "").casefold() in self.automation


def load_policy(manifest: Path | None) -> Policy:
    try:
        config = json.loads(manifest.read_text(encoding="utf-8")) if manifest else {}
        return Policy(config.get("reviewPolicy"))
    except (OSError, ValueError, TypeError, AttributeError) as error:
        raise ChannelError(f"reviewPolicy is invalid: {error}") from error


def required_approvals(row: dict[str, Any], policy: Policy) -> int:
    """The stricter of the row's own minimum (a thread ask's channels) and the repository policy."""
    return max(policy.minimum(row["key"]), int(row.get("minApprovals") or 1))


def latest_reviews(reviews: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Latest review per author; a later comment does not replace a deciding review, as on GitHub."""
    latest: dict[str, dict[str, Any]] = {}
    for review in sorted((item for item in reviews if isinstance(item, dict)),
                         key=lambda item: item.get("submittedAt") or ""):
        author = review.get("author")
        previous = latest.get(author)
        if previous and previous.get("state") in DECIDING and review.get("state") not in DECIDING:
            continue
        latest[author] = review
    return latest


class ReviewTally:
    """Other reviewers' latest reviews by state; an approval on another head is STALE.

    The one approval rule for keeping a previous ask, Covered and hiding settled rows.
    """

    def __init__(self, row: dict[str, Any], policy: Policy):
        self.known = row.get("otherReviews") is not None
        self.approved = row.get("reviewDecision") == "APPROVED"
        self.by_state: dict[str, list[str]] = {}
        self.automation: list[tuple[str, str]] = []
        head = row.get("headSha")
        for author, review in latest_reviews(row.get("otherReviews") or []).items():
            state = review.get("state")
            if state == "APPROVED" and review.get("headSha") != head:
                state = "STALE"
            if policy.is_automation(author):
                self.automation.append((state, author))
            else:
                self.by_state.setdefault(state, []).append(author)
        self.live = len(self.by_state.get("APPROVED", []))

    def blocking(self) -> bool:
        return bool(self.by_state.get("CHANGES_REQUESTED") or self.by_state.get("STALE"))

    def covered(self, minimum: int) -> bool:
        """Aggregate-approved with enough current-head human approvals and nothing blocking."""
        return self.known and self.approved and not self.blocking() and self.live >= minimum

    def summary(self) -> dict[str, int] | None:
        if not self.known:
            return None
        return {"live": self.live, "stale": len(self.by_state.get("STALE", [])),
                "dismissed": len(self.by_state.get("DISMISSED", []))}


def plain_text(content: Any) -> str:
    text = html.unescape(TAG.sub(" ", content if isinstance(content, str) else ""))
    return " ".join(CONTROL.sub(" ", text).split())


def gist(text: str) -> str:
    stripped = " ".join(PR_URL.sub(" ", text).split()).strip(" -:")
    return stripped if len(stripped) <= GIST_LENGTH else stripped[: GIST_LENGTH - 1] + "…"


def local_day(timestamp: Any) -> date | None:
    if not isinstance(timestamp, str):
        return None
    try:
        return datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone().date()
    except ValueError:
        return None


def fetch_messages(channel: dict[str, Any], today: date, timeout: float) -> tuple[list[dict], bool]:
    limit = channel.get("limit", DEFAULT_LIMIT)
    since = today - timedelta(days=channel.get("lookbackDays", DEFAULT_LOOKBACK_DAYS))
    command = [*channel["command"], "--since", since.isoformat(), "--limit", str(limit)]
    try:
        completed = subprocess.run(command, check=False, capture_output=True, text=True,
                                   timeout=max(0.1, timeout))
    except FileNotFoundError as error:
        raise ChannelError(f"message command not found: {command[0]}") from error
    except subprocess.TimeoutExpired as error:
        raise ChannelError("message command deadline exceeded") from error
    if len(completed.stdout.encode()) + len(completed.stderr.encode()) > MAX_OUTPUT_BYTES:
        raise ChannelError("message command exceeded the output limit")
    if completed.returncode != 0:
        detail = (completed.stderr.strip() or completed.stdout.strip() or "failed")[:300]
        raise ChannelError(f"message command failed: {detail}")
    try:
        result = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise ChannelError("message command returned invalid JSON") from error
    messages = result.get("data") if isinstance(result, dict) else None
    if not isinstance(messages, list):
        raise ChannelError("message command returned no data list")
    metadata = result.get("metadata") if isinstance(result.get("metadata"), dict) else {}
    return [message for message in messages if isinstance(message, dict)], bool(metadata.get("has_more"))


def thread_asks(channel: dict[str, Any], messages: list[dict], today: date) -> tuple[list, list]:
    """Select today's and the latest earlier day's matching roots and their PR mentions."""
    pattern = re.compile(channel["threadPattern"], re.IGNORECASE)
    oldest = today - timedelta(days=channel.get("lookbackDays", DEFAULT_LOOKBACK_DAYS))
    candidates = {}
    for message in messages:
        identity = message.get("id")
        day = local_day(message.get("timestamp"))
        if (identity and identity == message.get("threadRootId") and day
                and oldest <= day <= today
                and pattern.search(plain_text(message.get("content")))):
            candidates[identity] = (day, message)
    earlier = [day for day, _ in candidates.values() if day < today]
    previous_day = max(earlier, default=None)
    roots = {identity: (day < today, message) for identity, (day, message) in candidates.items()
             if day in (today, previous_day)}
    mentions = []
    for message in messages:
        root = roots.get(message.get("threadRootId"))
        if root is None:
            continue
        text = plain_text(message.get("content"))
        reactions = [reaction for reaction in message.get("reactions") or []
                     if isinstance(reaction, dict)]
        for host, owner, repo, number in dict.fromkeys(PR_URL.findall(text)):
            mentions.append({
                "host": host.lower(), "repository": f"{owner}/{repo}", "number": int(number),
                "messageId": message.get("id"), "threadRootId": message.get("threadRootId"),
                "previous": root[0],
                "at": message.get("timestamp"), "sender": message.get("sender") or None,
                "fromMe": bool(message.get("fromMe")), "messageLink": message.get("messageLink"),
                "gist": gist(text), "reactionCount": len(reactions),
                "reactedByMe": any(reaction.get("fromMe") for reaction in reactions),
            })
    threads = [{"rootId": identity, "postedAt": root.get("timestamp"), "previous": previous,
                "sender": root.get("sender") or None, "fromMe": bool(root.get("fromMe")),
                "messageLink": root.get("messageLink")}
               for identity, (previous, root) in roots.items()]
    return threads, mentions


def group_mentions(mentions: list[dict], qualify: Any) -> dict[str, dict[str, Any]]:
    asks: dict[str, dict[str, Any]] = {}
    for mention in sorted(mentions, key=lambda item: item["at"] or ""):
        key = f'{qualify(mention["host"], mention["repository"])}#{mention["number"]}'
        ask = asks.setdefault(key, {
            "key": key, "host": mention["host"], "repository": mention["repository"],
            "number": mention["number"], "firstAskedAt": mention["at"], "askers": [],
            "askCount": 0, "postedByMe": False, "messageIds": [], "previous": True, "channels": [],
        })
        ask["previous"] = ask["previous"] and mention["previous"]
        ask["askCount"] += 1
        ask["lastAskedAt"] = mention["at"]
        ask["postedByMe"] = ask["postedByMe"] or mention["fromMe"]
        if mention["sender"] and mention["sender"] not in ask["askers"]:
            ask["askers"].append(mention["sender"])
        if mention.get("channel") and mention["channel"] not in ask["channels"]:
            ask["channels"].append(mention["channel"])
        ask["messageIds"].append(mention["messageId"])
        for field in ("messageLink", "gist", "reactionCount", "reactedByMe"):
            ask[field] = mention[field]
    return asks


def latest_viewer_review(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    reviews = sorted(snapshot.get("viewerReviews") or [], key=lambda review: review.get("submittedAt") or "")
    if not reviews:
        return None
    latest = reviews[-1]
    return {"state": latest.get("state"), "headSha": latest.get("headSha"),
            "submittedAt": latest.get("submittedAt")}


SNAPSHOT_FIELDS = (
    "title", "author", "url", "state", "isDraft", "merged", "headSha", "ciHeadSha",
    "checksState", "mergeState", "reviewDecision", "otherReviews", "updatedAt",
)


def enrich(asks: dict[str, dict], collector: Any, deadline: float) -> list[dict[str, Any]]:
    known = collector.known_github_hosts()
    by_target: dict[tuple[str, str], list[dict]] = {}
    for ask in asks.values():
        by_target.setdefault((ask["host"], ask["repository"]), []).append(ask)
    errors = []
    logins: dict[str, str] = {}
    unreachable: set[str] = set()
    for (host, repository), group in sorted(by_target.items()):
        for ask in group:
            ask["available"] = False
        if host not in known:
            errors.append({"source": "github", "key": f"{host}/{repository}",
                           "message": "host is not authenticated in gh"})
            continue
        if host in unreachable:
            continue
        remaining = deadline - monotonic()
        if remaining <= 0:
            errors.append({"source": "github", "key": f"{host}/{repository}",
                           "message": "GitHub collection deadline exceeded"})
            continue
        client = collector.GhClient(host=None if host == collector.DEFAULT_HOST else host,
                                    timeout=remaining)
        try:
            login = logins.get(host) or client.viewer_login()
            logins[host] = login
            client._viewer_login = login
            snapshots = client.fetch_repository(
                repository, [ask["number"] for ask in group],
                page_size=50, max_history=200, max_prs_per_query=20,
            )
        except collector.HostUnreachable as error:
            unreachable.add(host)
            errors.append({"source": "github", "key": host, "kind": "unreachable",
                           "message": str(error)})
            continue
        except collector.CollectionError as error:
            errors.append({"source": "github", "key": f"{host}/{repository}", "message": str(error)})
            continue
        numbered = {snapshot["number"]: snapshot for snapshot in snapshots}
        for ask in group:
            snapshot = numbered.get(ask["number"])
            if snapshot is None:
                continue
            ask.update({field: snapshot.get(field) for field in SNAPSHOT_FIELDS})
            ask["priorReview"] = latest_viewer_review(snapshot)
            ask["own"] = (snapshot.get("author") or "").casefold() == login.casefold()
            ask["available"] = True
    return errors


def settled(ask: dict[str, Any], ended: bool, covered: bool) -> bool:
    """An earlier-thread ask no longer needs you: yours, ended, covered, or approved by you."""
    review = ask.get("priorReview") or {}
    mine = review.get("state") == "APPROVED" and review.get("headSha") == ask.get("headSha")
    return bool(ask.get("available") and (ended or ask.get("own") or mine or covered))


def collect(previous: dict[str, Any] | None, timeout: float, start: Path) -> dict[str, Any]:
    deadline = monotonic() + max(0.1, timeout)
    today = datetime.now().astimezone().date()
    result: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION, "configured": False, "date": today.isoformat(),
        "channels": [], "asks": [], "ended": [], "newAsks": [], "errors": [],
        "previousSettled": 0, "baseline": previous is None, "state": {"seenMessages": []},
    }
    manifest = find_workspace(start)
    channels = load_channels(manifest)
    if not channels:
        return result
    policy = load_policy(manifest)
    result["configured"] = True
    collector = load_collector()
    mentions = []
    for channel in channels:
        summary = {"label": channel["label"], "threads": [], "complete": False}
        result["channels"].append(summary)
        try:
            messages, truncated = fetch_messages(channel, today, deadline - monotonic())
        except ChannelError as error:
            result["errors"].append({"source": "channel", "label": channel["label"], "message": str(error)})
            continue
        summary["threads"], found = thread_asks(channel, messages, today)
        summary["complete"] = not truncated
        if truncated:
            result["errors"].append({"source": "channel", "label": channel["label"],
                                     "message": "message list truncated; raise limit"})
        mentions.extend({**mention, "channel": channel["label"]} for mention in found)
    asks = group_mentions(mentions, collector.qualified)
    if len(asks) > MAX_PULL_REQUESTS:
        result["errors"].append({"source": "channel", "message": f"more than {MAX_PULL_REQUESTS} PRs; extra ignored"})
        asks = dict(list(asks.items())[:MAX_PULL_REQUESTS])
    result["errors"].extend(enrich(asks, collector, deadline))
    minimums = {channel["label"]: channel.get("minApprovals", 1) for channel in channels}
    seen = set((previous or {}).get("seenMessages") or [])
    for ask in asks.values():
        ask["minApprovals"] = max(policy.minimum(ask["key"]), *(minimums[label] for label in ask["channels"]))
        tally = ReviewTally(ask, policy)
        ask["approvals"] = tally.summary()
        ask["belowMinimum"] = tally.known and tally.live < ask["minApprovals"]
        ended = ask.get("available") and (ask.get("merged") or ask.get("state") == "CLOSED")
        if ask["previous"] and settled(ask, ended, tally.covered(ask["minApprovals"])):
            result["previousSettled"] += 1
            continue
        (result["ended"] if ended else result["asks"]).append(ask)
        if previous is not None and not ask.get("own") and not ended:
            fresh = [identity for identity in ask["messageIds"] if identity not in seen]
            if fresh:
                result["newAsks"].append({"key": ask["key"], "messageIds": fresh,
                                          "askers": ask["askers"], "lastAskedAt": ask["lastAskedAt"]})
    result["asks"].sort(key=lambda ask: ask["previous"])
    current = [identity for ask in asks.values() for identity in ask["messageIds"]]
    result["state"]["seenMessages"] = list(dict.fromkeys(current))[-MAX_SEEN_MESSAGES:]
    return result


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-stdin", action="store_true",
                        help="read prior {\"seenMessages\": [...]} state JSON from stdin")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    arguments = parse_args(argv)
    previous = None
    if arguments.state_stdin:
        try:
            previous = json.loads(sys.stdin.read(1_000_000))
        except json.JSONDecodeError:
            previous = None
        if not isinstance(previous, dict) or not isinstance(previous.get("seenMessages", []), list):
            print(json.dumps({"schemaVersion": SCHEMA_VERSION, "errors": [
                {"source": "state", "message": "invalid prior channel state"}]}))
            return 2
    start = Path(os.environ.get("PWD") or os.getcwd())
    try:
        result = collect(previous, arguments.timeout, start)
    except (ChannelError, re.error) as error:
        print(json.dumps({"schemaVersion": SCHEMA_VERSION, "errors": [
            {"source": "config", "message": str(error)}]}))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
