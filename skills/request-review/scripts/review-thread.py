#!/usr/bin/env python3
"""Find today's team-chat PR review thread for each workspace review channel; read-only.

Usage: review-thread.py [start-dir]  (default: the current directory)

Channels come from the enclosing `workspace.json` `reviewChannels`, the same config
/pr-review-requests reads. Prints JSON: per channel its label, the --team-id/--channel-id
taken from its message command, today's matching thread root (or null), the text of the
latest earlier root to reuse when today's thread has to be started, and whether posting is
safe. A truncated fetch or several matching roots today is never treated as "no thread".
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

HELPER = Path(__file__).resolve().parents[2] / "pr-review-requests/scripts/channel-requests.py"
TIMEOUT_SECONDS = 60.0


def load_helper() -> Any:
    spec = importlib.util.spec_from_file_location("channel_requests", HELPER)
    if spec is None or spec.loader is None:
        sys.exit(f"channel helper is unavailable: {HELPER}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def flag_value(command: list[str], flag: str) -> str | None:
    return command[command.index(flag) + 1] if flag in command[:-1] else None


def blocker(team_id: str | None, channel_id: str | None, truncated: bool, todays: int) -> str | None:
    if not team_id or not channel_id:
        return "channel command has no --team-id/--channel-id"
    if truncated:
        return "message list was truncated; today's thread cannot be ruled out"
    if todays > 1:
        return f"{todays} matching threads today; choose one manually"
    return None


def thread_for(helper: Any, channel: dict[str, Any], today: date) -> dict[str, Any]:
    pattern = re.compile(channel["threadPattern"], re.IGNORECASE)
    messages, truncated = helper.fetch_messages(channel, today, TIMEOUT_SECONDS)
    roots = sorted(
        (
            message
            for message in messages
            if message.get("id") is not None
            and message.get("id") == message.get("threadRootId")
            and pattern.search(helper.plain_text(message.get("content")))
        ),
        key=lambda message: str(message.get("timestamp")),
    )
    todays = [root for root in roots if helper.local_day(root.get("timestamp")) == today]
    earlier = [root for root in roots if root not in todays]
    command = channel["command"]
    team_id = flag_value(command, "--team-id")
    channel_id = flag_value(command, "--channel-id")
    reason = blocker(team_id, channel_id, truncated, len(todays))
    return {
        "label": channel["label"],
        "teamId": team_id,
        "channelId": channel_id,
        "today": today.isoformat(),
        "todayRoot": (
            {"id": todays[0]["id"], "text": helper.plain_text(todays[0].get("content"))}
            if len(todays) == 1
            else None
        ),
        "todayRootCount": len(todays),
        "latestRootText": helper.plain_text(earlier[-1].get("content")) if earlier else None,
        "truncated": truncated,
        "postable": reason is None,
        "blocker": reason,
    }


def main(argv: list[str]) -> int:
    start = Path(argv[0]).resolve() if argv else Path.cwd()
    helper = load_helper()
    today = datetime.now().astimezone().date()
    try:
        channels = helper.load_channels(helper.find_workspace(start))
        result = [thread_for(helper, channel, today) for channel in channels]
    except helper.ChannelError as error:
        print(json.dumps({"error": str(error)}))
        return 1
    print(json.dumps({"configured": bool(channels), "channels": result}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
