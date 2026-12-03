# Who started a session: a person typed its messages, or a program (a hook, a script running `claude --print`) sent them.
# Standard library only: python -m unittest discover -s tests   (pytest collects it too)
import json
import sqlite3
import unittest
import zlib

from lucidia import clients
from lucidia.parsers.harness.claude_code import ClaudeCodeParser

PARSER = ClaudeCodeParser()

# What Claude Code 2.1.318 to 2.1.322 writes on a user line (fields trimmed to the ones that matter here).
TYPED = {"type": "user", "turnOrigin": "human", "origin": {"kind": "human"}, "promptSource": "typed", "entrypoint": "cli"}
TYPED_IN_VSCODE = {"type": "user", "turnOrigin": "human", "origin": {"kind": "human"}, "promptSource": "sdk", "entrypoint": "claude-vscode"}
BY_PROGRAM = {"type": "user", "turnOrigin": "sdk", "promptSource": "sdk", "entrypoint": "sdk-cli"}
BY_PROGRAM_IN_VSCODE = {"type": "user", "turnOrigin": "sdk", "promptSource": "sdk", "entrypoint": "claude-vscode"}  # a hook inherits it
TASK_NOTIFICATION = {"type": "user", "turnOrigin": "task_notification", "origin": {"kind": "task-notification"}, "promptSource": "system"}


class StartedByTest(unittest.TestCase):
    def test_typed(self):
        self.assertEqual(PARSER.started_by(TYPED), "person")
        self.assertEqual(PARSER.started_by(TYPED_IN_VSCODE), "person")  # promptSource sdk: the extension drives the SDK

    def test_program_whatever_the_interface(self):
        self.assertEqual(PARSER.started_by(BY_PROGRAM), "program")
        self.assertEqual(PARSER.started_by(BY_PROGRAM_IN_VSCODE), "program")  # entrypoint claude-vscode must not hide it

    def test_origin_kind_when_turn_origin_is_missing(self):
        self.assertEqual(PARSER.started_by({"type": "user", "origin": {"kind": "human"}}), "person")

    def test_says_nothing(self):
        self.assertIsNone(PARSER.started_by(TASK_NOTIFICATION))  # Claude Code restarting itself: neither
        self.assertIsNone(PARSER.started_by({"type": "user", "origin": {"kind": "coordinator"}}))
        self.assertIsNone(PARSER.started_by({"type": "user"}))  # a tool result, or an older release
        self.assertIsNone(PARSER.started_by({"type": "assistant", "turnOrigin": "sdk"}))  # only user lines open a turn


def _database(sessions: dict[str, list[dict]]) -> sqlite3.Connection:
    """events + raw_entries with the columns session_starters reads: one prompt event per entry, in the order given."""
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE events (id TEXT PRIMARY KEY, kind TEXT, source TEXT, started_at TEXT, session_id TEXT,"
                 " raw_ref TEXT UNIQUE, payload TEXT)")
    conn.execute("CREATE TABLE raw_entries (raw_ref TEXT PRIMARY KEY, source TEXT, entry BLOB)")
    n = 0
    for sid, entries in sessions.items():
        for entry in entries:
            n += 1
            ref = f"claude_code:{sid}-{n}"
            conn.execute("INSERT INTO raw_entries VALUES (?, 'log', ?)", (ref, zlib.compress(json.dumps(entry).encode())))
            payload = {"event": "prompt", "subagent": bool(entry.get("isSidechain"))}
            conn.execute("INSERT INTO events VALUES (?, 'harness', 'claude_code', ?, ?, ?, ?)",
                         (f"e{n}", f"2026-11-12T10:00:{n:02d}+00:00", sid, f"{ref}#0", json.dumps(payload)))
    return conn


class SessionStartersTest(unittest.TestCase):
    def test_program_person_and_unknown(self):
        conn = _database({
            "helper": [BY_PROGRAM_IN_VSCODE],                       # one program message
            "typed": [TYPED_IN_VSCODE, TASK_NOTIFICATION],          # a person, then Claude Code restarting itself
            "older": [{"type": "user"}],                            # says nothing of its origin
            "resumed": [BY_PROGRAM, TYPED],                         # a person came in after a program: theirs
            "only_notified": [TASK_NOTIFICATION],                   # neither: nothing is claimed
        })
        self.assertEqual(clients.session_starters(conn),
                         {"helper": "program", "typed": "person", "resumed": "person"})

    def test_side_conversations_are_not_read(self):
        # a subagent's line is a program's message inside a person's session: it must not make the session a program's,
        # and a session with nothing else says nothing
        conn = _database({"s": [{**BY_PROGRAM, "isSidechain": True}]})
        self.assertEqual(clients.session_starters(conn), {})

    def test_limited_to_the_sessions_asked(self):
        conn = _database({"a": [BY_PROGRAM], "b": [TYPED]})
        self.assertEqual(clients.session_starters(conn, ["b"]), {"b": "person"})

    def test_a_harness_that_does_not_say_is_left_out(self):
        conn = _database({"a": [BY_PROGRAM]})
        conn.execute("UPDATE events SET source = 'llama_webui'")  # its parser has no started_by
        self.assertEqual(clients.session_starters(conn), {})


if __name__ == "__main__":
    unittest.main()
