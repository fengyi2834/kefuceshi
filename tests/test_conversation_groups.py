from __future__ import annotations

import unittest

import app as app_module


class ConversationGroupTests(unittest.TestCase):
    def test_groups_by_first_seen_user_order(self) -> None:
        convs = [
            {"user_id": "u-b", "conversation_id": "c2", "last_at": "2026-01-02", "message_count": 1},
            {"user_id": "u-a", "conversation_id": "c1", "last_at": "2026-01-03", "message_count": 2},
            {"user_id": "u-a", "conversation_id": "c3", "last_at": "2026-01-01", "message_count": 3},
        ]
        flat, groups = app_module._conversation_groups_by_user(convs)
        self.assertEqual([g["user_id"] for g in groups], ["u-b", "u-a"])
        self.assertEqual([c["conversation_id"] for c in groups[0]["conversations"]], ["c2"])
        self.assertEqual([c["conversation_id"] for c in groups[1]["conversations"]], ["c1", "c3"])
        self.assertEqual([c["conversation_id"] for c in flat], ["c2", "c1", "c3"])
