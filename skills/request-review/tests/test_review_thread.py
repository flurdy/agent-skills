from __future__ import annotations

from datetime import date, datetime
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest import mock

SCRIPT = Path(__file__).parents[1] / "scripts/review-thread.py"
SPEC = importlib.util.spec_from_file_location("review_thread", SCRIPT)
THREAD = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = THREAD
SPEC.loader.exec_module(THREAD)
HELPER = THREAD.load_helper()

TODAY = date(2026, 7, 30)
CHANNEL = {
    "label": "Squad",
    "threadPattern": "^example PR",
    "command": ["chat", "messages", "--team-id", "T1", "--channel-id", "C1"],
}


def message(identity, root, content, day=30, hour=9):
    return {"id": identity, "threadRootId": root, "content": content,
            "timestamp": datetime(2026, 7, day, hour).astimezone().isoformat()}


EARLIER = [
    message("1", "1", "example PR 🧵", day=28),
    message("2", "2", "<p>example PR thread</p>", day=29),
    message("3", "2", "example PR reply, not a root", day=30),
    message("4", "4", "lunch?", day=30),
]


def thread(messages, truncated=False, channel=CHANNEL):
    with mock.patch.object(HELPER, "fetch_messages", return_value=(messages, truncated)):
        return THREAD.thread_for(HELPER, channel, TODAY)


class ReviewThreadTest(unittest.TestCase):
    def test_replies_to_the_single_root_today(self):
        result = thread([*EARLIER, message("5", "5", "example PR today", hour=8)])
        self.assertEqual({"id": "5", "text": "example PR today"}, result["todayRoot"])
        self.assertEqual(("T1", "C1", True, None),
                         (result["teamId"], result["channelId"], result["postable"], result["blocker"]))

    def test_no_root_today_reuses_the_latest_earlier_root_text(self):
        result = thread(EARLIER)
        self.assertIsNone(result["todayRoot"])
        self.assertEqual(0, result["todayRootCount"])
        self.assertEqual("example PR thread", result["latestRootText"])
        self.assertTrue(result["postable"])

    def test_truncated_fetch_is_never_no_thread(self):
        result = thread(EARLIER, truncated=True)
        self.assertFalse(result["postable"])
        self.assertIn("truncated", result["blocker"])

    def test_several_roots_today_are_ambiguous(self):
        result = thread([*EARLIER, message("5", "5", "example PR"), message("6", "6", "example PR", hour=10)])
        self.assertIsNone(result["todayRoot"])
        self.assertEqual(2, result["todayRootCount"])
        self.assertFalse(result["postable"])

    def test_missing_channel_id_blocks_posting(self):
        result = thread(EARLIER, channel={**CHANNEL, "command": ["chat", "messages"]})
        self.assertFalse(result["postable"])
        self.assertIn("--channel-id", result["blocker"])


if __name__ == "__main__":
    unittest.main()
