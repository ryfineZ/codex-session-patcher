import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codex_session_patcher.core.sqlite_adapter import OpenCodeDBAdapter
from web.backend import api


class OpenCodeScanTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = str(Path(temp.name) / "opencode.db")
        self.adapter = OpenCodeDBAdapter(self.path)
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE project (id TEXT, name TEXT, worktree TEXT);
            INSERT INTO project VALUES ('p', 'demo', '/root/demo');
            CREATE TABLE session_v2 (
                id TEXT, title TEXT, directory TEXT, time_created INTEGER,
                time_updated INTEGER, project_id TEXT
            );
            INSERT INTO session_v2 VALUES ('s', 'demo', '/dir', 1, 2000000000000, 'p');
            CREATE TABLE session_message (
                id TEXT, session_id TEXT, type TEXT, seq INTEGER, data TEXT
            );
            INSERT INTO session_message VALUES
                ('a', 's', 'assistant', 2, '{"content":[{"type":"text","text":"end"}]}'),
                ('u', 's', 'user', 1, '{"text":"hello"}'),
                ('i', 's', 'idle', 3, '{}'),
                ('other', 'elsewhere', 'assistant', 1, '{}');
        """)

    def test_scan_inline_messages_through_web(self):
        with patch.object(api, "OpenCodeDBAdapter", return_value=self.adapter):
            for fast in (True, False):
                with self.subTest(fast=fast):
                    sessions = api.list_sessions(api.SessionFormat.OPENCODE, skip_refusal_check=fast)
                    self.assertEqual([(s.id, s.project_path) for s in sessions], [("s", "/root/demo")])
        messages = self.adapter.load_session_messages("s")
        self.assertEqual([m["type"] for m in messages], ["user", "assistant"])
        self.assertEqual([m["message"]["content"][0]["text"] for m in messages], ["hello", "end"])
        self.assertEqual(self.adapter.get_session_message_count("s"), 2)

    def test_split_parts_precede_inline_content(self):
        self.db.executescript("""
            CREATE TABLE session_part (
                session_id TEXT, message_id TEXT, ordinal INTEGER, type TEXT, data TEXT
            );
            INSERT INTO session_part VALUES
                ('s', 'a', 1, 'text', '{"text":"middle"}'),
                ('s', 'a', 0, 'reasoning', '{"text":"first"}');
        """)
        parts = self.adapter.load_session_messages("s")[1]["message"]["content"]
        self.assertEqual([(p["type"], p["text"]) for p in parts],
                         [("thinking", "first"), ("text", "middle"), ("text", "end")])

    def test_v2_save_leaves_database_untouched(self):
        original = Path(self.path).read_bytes()
        with self.assertRaisesRegex(ValueError, "OpenCode v2"):
            self.adapter.save_session_messages("s", [])
        self.assertEqual(Path(self.path).read_bytes(), original)

    def test_unknown_database_and_legacy_session_listing(self):
        self.db.execute("ALTER TABLE session_v2 RENAME TO session")
        self.assertEqual(self.adapter.list_sessions()[0]["session_id"], "s")
        self.db.execute("DROP TABLE session")
        with self.assertLogs("codex_session_patcher.core.sqlite_adapter", level="WARNING"):
            self.assertEqual(self.adapter.list_sessions(), [])
