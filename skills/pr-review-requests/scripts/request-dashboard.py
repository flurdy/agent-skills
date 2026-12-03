#!/usr/bin/env python3
"""Collect and render the pr-review-requests dashboard in one read-only run.

Runs the review-request collector, the team-chat channel helper and the feedback helper itself,
then prints markdown (one summary line, headings and tables only), a STATE_MARKER line, and
one line of JSON state to pass back on the next run with --state-stdin. No state on stdin means
a fresh baseline. Policy comes from the enclosing workspace.json `reviewPolicy`:
{"minApprovals": N, "repositories": {"host/owner/repo": N}, "automationReviewers": [login]}.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic
from typing import Any, Callable

SCRIPTS = Path(__file__).resolve().parent
SETTLED_SECONDS = 3 * 24 * 3600
TITLE_WIDTH, GIST_WIDTH, DETAIL_WIDTH, NAME_LIMIT = 25, 60, 90, 2
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
MERGE = {"CLEAN": "✅ Clean", "BEHIND": "🔶 Behind", "DIRTY": "💥 Conflict", "BLOCKED": "🚧 Blocked",
         "UNSTABLE": "Unstable", "UNKNOWN": "?", None: "?"}
DECIDING = {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}
REVIEW_COLUMNS = ["PR", "Title", "Author", "Requested", "Updated", "CI", "Merge", "Reviews", "Feedback", "Next"]
ASK_COLUMNS = ["PR", "Title", "Author", "Asked", "Updated", "CI", "Merge", "Reviews", "Ask", "Next"]
CHANGE_COLUMNS = ["PR", "Change", "Detail"]
READY_TRANSITIONS = {"newly_requested", "re_requested", "head_changed", "ready"}
STATE_MARKER = "<!-- request-dashboard-state -->"
STATE_SCHEMA = 1
COLLECTOR_SCRIPT = SCRIPTS.parents[1] / "pr-status/scripts/gh-pr-review-requests.py"
CHANNEL_SCRIPT = SCRIPTS / "channel-requests.py"
FEEDBACK_SCRIPT = SCRIPTS / "request-feedback.py"
GRACE_SECONDS = 30
FEEDBACK_SECONDS = 900


def load(name: str, filename: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


TABLES = load("format_pr_tables", SCRIPTS.parents[1] / "pr-status/scripts/format-pr-tables.py")
CHANNEL = load("channel_requests", SCRIPTS / "channel-requests.py")


def text(value: Any, width: int) -> str:
    return TABLES.cell(TABLES.truncate(CONTROL.sub(" ", str(value or "")), width)[0])


def repository_of(key: str) -> str:
    return key.rsplit("#", 1)[0]


def link(row: dict[str, Any]) -> str:
    label = f'{str(row.get("repository") or "").rsplit("/", 1)[-1]}#{row.get("number")}'
    return f'[{label}]({row["url"]})' if row.get("url") else label


def table(columns: list[str], rows: list[list[str]]) -> list[str]:
    return ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns),
            *("| " + " | ".join(row) + " |" for row in rows)]


class Policy:
    def __init__(self, config: dict[str, Any] | None):
        config = config or {}
        self.default = max(1, int(config.get("minApprovals") or 1))
        self.repositories = {key: max(1, int(value)) for key, value in (config.get("repositories") or {}).items()}
        self.automation = {login.casefold() for login in config.get("automationReviewers") or []}

    def minimum(self, key: str) -> int:
        return self.repositories.get(repository_of(key), self.default)

    def is_automation(self, login: str | None) -> bool:
        return (login or "").casefold() in self.automation


def latest_reviews(reviews: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Latest review per author; a later comment does not replace a deciding review, as on GitHub."""
    latest: dict[str, dict[str, Any]] = {}
    for review in sorted(reviews, key=lambda item: item.get("submittedAt") or ""):
        author = review.get("author")
        previous = latest.get(author)
        if previous and previous.get("state") in DECIDING and review.get("state") not in DECIDING:
            continue
        latest[author] = review
    return latest


class Reviews:
    def __init__(self, row: dict[str, Any], policy: Policy):
        self.known = row.get("otherReviews") is not None
        self.by_state: dict[str, list[str]] = {}
        self.bots: list[str] = []
        head = row.get("headSha")
        for author, review in latest_reviews(row.get("otherReviews") or []).items():
            state = review.get("state")
            if state == "APPROVED" and review.get("headSha") != head:
                state = "STALE"
            if policy.is_automation(author):
                self.bots.append(f"{icon(state)} {author}")
            else:
                self.by_state.setdefault(state, []).append(author)
        self.live = len(self.by_state.get("APPROVED", []))

    def blocking(self) -> bool:
        return bool(self.by_state.get("CHANGES_REQUESTED") or self.by_state.get("STALE"))

    def cell(self, prior: dict[str, Any] | None) -> str:
        mine = icon(prior.get("state")) if prior else "—"
        if not self.known:
            return f"You: {mine} · others: —"
        parts = []
        for state, label in (("APPROVED", "approved"), ("STALE", "stale"),
                             ("CHANGES_REQUESTED", "changes"), ("COMMENTED", "commented")):
            authors = self.by_state.get(state)
            if authors:
                parts.append(f"{icon(state)} {len(authors)} {label} ({names(authors)})")
        if self.by_state.get("DISMISSED"):
            parts.append(f'{len(self.by_state["DISMISSED"])} dismissed')
        if self.bots:
            parts.append("🤖 " + ", ".join(self.bots))
        return f'You: {mine} · others: {" · ".join(parts) or "🔔 Awaiting review"}'


def icon(state: str | None) -> str:
    return {"APPROVED": "✅", "STALE": "🔄", "CHANGES_REQUESTED": "👎", "COMMENTED": "💬",
            "DISMISSED": "🚫"}.get(state or "", "—")


def names(authors: list[str]) -> str:
    shown = ", ".join(authors[:NAME_LIMIT])
    return shown + (f" +{len(authors) - NAME_LIMIT}" if len(authors) > NAME_LIMIT else "")


def ci_cell(row: dict[str, Any]) -> str:
    if row.get("ciHeadSha") != row.get("headSha") or not row.get("headSha"):
        return "?"
    return TABLES.CI.get(row.get("checksState"), "?")


def merge_cell(row: dict[str, Any]) -> str:
    if row.get("isDraft"):
        return "🚧 Draft"
    return MERGE.get(row.get("mergeState"), "Checking")


def age(now: Any, value: Any) -> str:
    return TABLES.relative(now, value)


def settled(now: Any, row: dict[str, Any], reviews: Reviews, policy: Policy) -> bool:
    updated = TABLES.parse_time(row.get("updatedAt"))
    return bool(
        row.get("available", True) and reviews.known and updated is not None
        and (now - updated).total_seconds() >= SETTLED_SECONDS and not row.get("isDraft")
        and row.get("reviewDecision") == "APPROVED" and not reviews.blocking()
        and reviews.live >= policy.minimum(row["key"]))


def blocked_next(row: dict[str, Any]) -> str | None:
    if row.get("isDraft"):
        return "Wait for ready"
    if not row.get("available", True):
        return "Recheck"
    if ci_cell(row) in {"❌", "⏳"}:
        return "⏳ Wait for CI"
    if row.get("mergeState") in {"DIRTY", "BEHIND"}:
        return "📝 Await author"
    return None


def feedback_cell(now: Any, summary: dict[str, Any] | None) -> str:
    if not summary:
        return "?"
    parts = []
    if summary.get("threads"):
        parts.append(f'💬 {summary["threads"]} open')
    if summary.get("conversationCount"):
        parts.append(f'{summary["conversationCount"]} comments')
    latest = summary.get("latestConversation")
    if latest:
        parts.append(f'{text(latest.get("author"), 20)}, {age(now, latest.get("updatedAt"))}')
    if not summary.get("complete"):
        return "? ≥" + (" · ".join(parts) or "0")
    return " · ".join(parts) or "—"


def direct_next(row: dict[str, Any], reviews: Reviews, summary: dict[str, Any] | None) -> str:
    blocked = blocked_next(row)
    if blocked:
        return blocked
    if not reviews.known or not summary or not summary.get("complete"):
        return "Recheck"
    if reviews.by_state.get("CHANGES_REQUESTED") or summary.get("threads"):
        return "💬 Resolve discussion"
    prior = row.get("priorReview") or {}
    if (prior.get("state") == "APPROVED" and prior.get("headSha") == row.get("headSha")
            and row.get("reviewDecision") == "APPROVED" and row.get("mergeState") == "CLEAN"
            and ci_cell(row) == "✅" and not summary.get("conversationCount")):
        return "🚀 Await merge"
    return "🔎 Review"


def ask_next(row: dict[str, Any], reviews: Reviews, policy: Policy) -> str:
    prior = row.get("priorReview") or {}
    if prior.get("state") == "APPROVED" and prior.get("headSha") == row.get("headSha"):
        return "✅ You approved"
    blocked = blocked_next(row)
    if blocked:
        return blocked
    if (row.get("reviewDecision") == "APPROVED" and not reviews.blocking()
            and reviews.live >= policy.minimum(row["key"])):
        return "👥 Covered"
    return "🔎 Review"


def request_cells(now: Any, row: dict[str, Any], reviews: Reviews) -> list[str]:
    requested = age(now, (row.get("requestEvent") or {}).get("createdAt"))
    return [text(row.get("title"), TITLE_WIDTH), text(row.get("author"), 20),
            ("↻ " if row.get("explicitReRequest") else "") + requested, age(now, row.get("updatedAt")),
            ci_cell(row), merge_cell(row), text(reviews.cell(row.get("priorReview")), 200)]


def describe_transition(transition: dict[str, Any]) -> str:
    kind = transition.get("transition")
    event = transition.get("requestEvent") or {}
    details = []
    if kind in {"newly_requested", "re_requested", "team_requested"} and event.get("requester"):
        details.append(f'by {event["requester"]}')
        details.extend(transition.get("requestReviewers") or [])
    if kind == "head_changed" and transition.get("headSha"):
        details.append(f'head → {transition["headSha"][:7]}')
    if transition.get("changedFields"):
        details.append("changed: " + ", ".join(transition["changedFields"]))
    return " ".join(details)


def failures(collector: dict[str, Any], channel: dict[str, Any] | None,
             feedback: dict[str, Any] | None) -> list[str]:
    notes = []
    for error in collector.get("errors") or []:
        if error.get("kind") == "unreachable":
            notes.append(f'⚠ {error.get("key") or error.get("host") or "host"} unreachable (network/VPN?)')
        else:
            notes.append(f'⚠ {error.get("source") or "requests"} failed')
    if collector.get("failedRepositories"):
        notes.append(f'⚠ {len(collector["failedRepositories"])} repositories failed')
    if collector.get("status") == "failed":
        notes.append("⚠ requests failed")
    elif collector.get("status") not in {"complete", None} and not notes:
        notes.append("⚠ requests partial")
    for error in (channel or {}).get("errors") or []:
        if error.get("kind") == "unreachable":
            notes.append(f'⚠ {error.get("key")} unreachable (network/VPN?)')
        else:
            notes.append(f'⚠ {error.get("label") or error.get("source") or "channel"} failed')
    if (feedback or {}).get("errors"):
        notes.append(f'⚠ feedback failed ({len(feedback["errors"])})')
    return list(dict.fromkeys(notes))


def render(payload: dict[str, Any], policy: Policy) -> str:
    now = TABLES.parse_time(payload.get("now"))
    if now is None:
        raise ValueError("now must be an ISO-8601 timestamp")
    collector = payload.get("collector") or {}
    channel = payload.get("channel")
    feedback = payload.get("feedback") or {}
    summaries = feedback.get("summaries") or {}
    baseline = bool(payload.get("baseline"))
    hidden: set[str] = set()
    direct, team, rows_by_key = [], [], {}

    for row in collector.get("requests") or []:
        reviews = Reviews(row, policy)
        rows_by_key[row["key"]] = row
        team_only = row.get("requestSource") == "team"
        if team_only and settled(now, row, reviews, policy):
            hidden.add(row["key"])
            continue
        summary = summaries.get(row["key"])
        cells = [link(row), *request_cells(now, row, reviews), feedback_cell(now, summary)]
        if team_only:
            team.append((row, cells + ["Informational"]))
        else:
            direct.append((row, cells + [direct_next(row, reviews, summary)]))

    direct_keys = {row["key"] for row, _ in direct}
    asks_by_channel: dict[str, list] = {}
    own = 0
    for ask in (channel or {}).get("asks") or []:
        if ask.get("own"):
            own += 1
            continue
        rows_by_key.setdefault(ask["key"], ask)
        if ask["key"] in direct_keys:
            continue
        reviews = Reviews(ask, policy)
        if settled(now, ask, reviews, policy):
            hidden.add(ask["key"])
            continue
        asked = ("↩ " if ask.get("previous") else "") + age(now, ask.get("lastAskedAt"))
        if (ask.get("askCount") or 0) > 1:
            asked += f' ×{ask["askCount"]}'
        gist = ("👍 " if ask.get("reactedByMe") else "") + str(ask.get("gist") or "")
        cells = [link(ask), text(ask.get("title"), TITLE_WIDTH), text(ask.get("author"), 20), asked,
                 age(now, ask.get("updatedAt")), ci_cell(ask), merge_cell(ask),
                 text(reviews.cell(ask.get("priorReview")), 200), text(gist, GIST_WIDTH),
                 ask_next(ask, reviews, policy)]
        for label in ask.get("channels") or [None]:
            asks_by_channel.setdefault(label, []).append((ask, cells))

    next_by_key = {row["key"]: cells[-1] for row, cells in direct + team}
    next_by_key.update({ask["key"]: cells[-1] for rows in asks_by_channel.values() for ask, cells in rows})
    changes = [] if baseline else change_rows(collector, channel, feedback, hidden, next_by_key, rows_by_key)

    open_keys = {row["key"] for row in collector.get("requests") or []}
    open_keys |= {ask["key"] for ask in (channel or {}).get("asks") or [] if not ask.get("own")}
    segments = [f'_Checked at {payload.get("checkedAt") or "?"}', f"{len(open_keys)} open"]
    for count, label in ((len(hidden), "settled hidden"), (own, "own"),
                         (len((channel or {}).get("ended") or []), "merged/closed"),
                         (len(changes), "changes")):
        if count:
            segments.append(f"{count} {label}")
    if baseline:
        segments.append("baseline")
    segments.extend(failures(collector, channel, feedback))
    lines = ["## PR review requests", "", " · ".join(segments) + "_", ""]
    lines += section("Direct requests", REVIEW_COLUMNS, [cells for _, cells in direct])
    lines += section("Team requests — informational", REVIEW_COLUMNS, [cells for _, cells in team])
    if channel and channel.get("configured"):
        lines += thread_sections(channel, asks_by_channel)
    if changes:
        lines += section("Changes", CHANGE_COLUMNS, changes)
    return "\n".join(lines).rstrip() + "\n"


def section(title: str, columns: list[str], rows: list[list[str]], empty: str = "_None._") -> list[str]:
    return [f"### {title}", "", *(table(columns, rows) if rows else [empty]), ""]


def thread_sections(channel: dict[str, Any], asks_by_channel: dict[str, list]) -> list[str]:
    lines = []
    unlabeled = asks_by_channel.pop(None, [])
    for index, summary in enumerate(channel.get("channels") or []):
        label = summary.get("label") or "Thread"
        rows = asks_by_channel.get(label, []) + (unlabeled if index == 0 else [])
        today = next((thread for thread in summary.get("threads") or [] if not thread.get("previous")), None)
        title = f'Thread asks — [{label}]({today["messageLink"]})' if today else f"Thread asks — {label}"
        if not summary.get("complete"):
            empty = "_? Incomplete fetch._"
        else:
            empty = "_None._" if today else "_No thread yet today._"
        lines += section(title, ASK_COLUMNS, [cells for _, cells in rows], empty)
    return lines


def change_rows(collector: dict[str, Any], channel: dict[str, Any] | None, feedback: dict[str, Any],
                hidden: set[str], next_by_key: dict[str, str], rows_by_key: dict[str, Any]) -> list[list[str]]:
    rows = []

    def add(key: str, change: str, detail: str, ready: bool = False) -> None:
        if key in hidden:
            return
        if ready and next_by_key.get(key) == "🔎 Review":
            detail += f" → /review-pr {key}"
        source = rows_by_key.get(key) or {"key": key}
        rows.append([link(source) if source.get("url") else text(key, 60), change, text(detail, DETAIL_WIDTH)])

    for transition in collector.get("transitions") or []:
        rows_by_key.setdefault(transition["key"], transition)
        kind = transition.get("transition")
        add(transition["key"], text(kind, 30), describe_transition(transition), kind in READY_TRANSITIONS)
    for delta in feedback.get("deltas") or []:
        detail = f'{delta.get("source")} by {delta.get("author")}: {delta.get("gist") or "—"}'
        add(delta["key"], f'feedback {delta.get("change")}', detail)
    for ask in (channel or {}).get("newAsks") or []:
        add(ask["key"], "thread ask", "asked by " + ", ".join(ask.get("askers") or ["?"]), True)
    return rows


Runner = Callable[[Path, list[str], str | None, float], str]


def run_helper(script: Path, arguments: list[str], stdin: str | None, timeout: float) -> str:
    completed = subprocess.run([sys.executable, str(script), *arguments], input=stdin, text=True,
                               capture_output=True, timeout=timeout, check=False)
    return completed.stdout


def call(runner: Runner, script: Path, arguments: list[str], stdin: Any,
         timeout: float) -> dict[str, Any] | None:
    """Run one helper; None when it produced no JSON, which callers report as a failed source."""
    try:
        output = runner(script, arguments, None if stdin is None else json.dumps(stdin), timeout)
        result = json.loads(output)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return result if isinstance(result, dict) else None


def failed(source: str) -> dict[str, Any]:
    return {"status": "failed", "errors": [{"source": source, "message": "helper failed"}]}


def collect(prior: dict[str, Any] | None, runner: Runner, timeout: float,
            deadline: str | None, started: float) -> tuple[dict[str, Any], dict[str, Any]]:
    prior = prior or {}

    def remaining() -> float:
        return max(1.0, timeout - (monotonic() - started))

    def stateful(state: Any) -> tuple[list[str], Any]:
        return (["--state-stdin"], state) if state is not None else ([], None)

    arguments, stdin = stateful(prior.get("collector"))
    collector = call(runner, COLLECTOR_SCRIPT, [*arguments, "--timeout", f"{remaining():.0f}"],
                     stdin, remaining() + GRACE_SECONDS)
    collector_state = prior.get("collector")
    if collector and collector.get("status") != "failed" and collector.get("state") is not None:
        collector_state = collector["state"]
    collector = collector or failed("requests")

    arguments, stdin = stateful(prior.get("channel"))
    channel = call(runner, CHANNEL_SCRIPT, [*arguments, "--timeout", f"{remaining():.0f}"],
                   stdin, remaining() + GRACE_SECONDS)
    channel_state = channel["state"] if channel and channel.get("state") is not None else prior.get("channel")
    if channel is None:
        channel = {"configured": True, "channels": [], "asks": [], "ended": [], "newAsks": [],
                   "errors": [{"source": "channel", "message": "helper failed"}]}

    keys = [row["key"] for row in collector.get("requests") or [] if row.get("available", True)]
    previous_feedback = prior.get("feedback") or {}
    feedback_state = {key: previous_feedback[key] for key in keys if key in previous_feedback}
    feedback = None
    if keys:
        arguments = ["--collect", *(["--deadline", deadline] if deadline else [])]
        feedback = call(runner, FEEDBACK_SCRIPT, arguments,
                        {"keys": keys, "previous": feedback_state}, FEEDBACK_SECONDS)
        if feedback and isinstance(feedback.get("state"), dict):
            feedback_state = feedback["state"]
        feedback = feedback or {"summaries": {}, "deltas": [], "errors": [{"source": "feedback"}]}

    payload = {"baseline": not prior, "collector": collector,
               "channel": channel if channel.get("configured") else None, "feedback": feedback}
    state = {"schemaVersion": STATE_SCHEMA, "collector": collector_state, "channel": channel_state,
             "feedback": feedback_state,
             "deadlineReached": bool((feedback or {}).get("deadlineReached"))}
    return payload, state


def load_policy(start: Path) -> Policy:
    manifest = CHANNEL.find_workspace(start)
    return Policy(json.loads(manifest.read_text()).get("reviewPolicy") if manifest else None)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-stdin", action="store_true", help="read the prior run's state JSON")
    parser.add_argument("--timeout", type=float, default=60.0, help="collector and channel budget, seconds")
    parser.add_argument("--deadline", help="immutable watch deadline (ISO-8601 with timezone)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, runner: Runner = run_helper) -> int:
    started = monotonic()
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        prior = json.load(sys.stdin) if args.state_stdin else None
        if prior is not None and (not isinstance(prior, dict) or prior.get("schemaVersion") != STATE_SCHEMA):
            raise ValueError("state is not request-dashboard state; run without --state-stdin for a new baseline")
        timeout = args.timeout
        if args.deadline:
            end = datetime.fromisoformat(args.deadline)
            timeout = min(timeout, (end - datetime.now(end.tzinfo)).total_seconds())
            if timeout <= 0:
                print(json.dumps({"deadlineReached": True}))
                return 0
        payload, state = collect(prior, runner, timeout, args.deadline, started)
        now = datetime.now(timezone.utc)
        payload["now"] = now.isoformat()
        payload["checkedAt"] = now.astimezone().strftime("%H:%M:%S")
        sys.stdout.write(render(payload, load_policy(Path.cwd())))
        print(STATE_MARKER)
        print(json.dumps(state, separators=(",", ":")))
    except (ValueError, KeyError, TypeError) as error:
        print(f"request-dashboard: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
