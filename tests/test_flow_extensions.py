# The extensions a session used (analysis/flow.py: extensions), as the session page lists them: the skill or agent a
# tool runs, the MCP server of a tool, the other tools, the hooks; each with its uses, failures, run time and rounds.
# A session tree built by hand, the knowledge of Claude Code.
# The list of sessions filters on them (session_extensions): read from the events of each session, without its tree.
# Run: .venv/bin/python -m unittest discover -s tests
import json
import sqlite3
import unittest
import zlib

from lucidia.analysis.flow import extension_of, extensions, session_extensions
from lucidia.clients.claude_code.knowledge import KNOWLEDGE


def node(kind, children=(), **fields):
    return {"node": kind, "children": list(children), **fields}


def tool(name, ok=True, ms=10, target=None, seq=None):
    return node("tool_call", [node("tool_result", ok=ok, ms=ms)], name=name, target=target, seq=seq)


class ExtensionsTest(unittest.TestCase):
    def test_kind_and_name(self):
        self.assertEqual(extension_of(KNOWLEDGE, "Skill", "Research"), ("skill", "Research"))
        self.assertEqual(extension_of(KNOWLEDGE, "Agent", "Explore"), ("agent", "Explore"))
        self.assertEqual(extension_of(KNOWLEDGE, "mcp__playwright__browser_click", None), ("mcp_server", "playwright"))
        self.assertEqual(extension_of(KNOWLEDGE, "mcp__claude_ai_Google_Drive__search", None), ("mcp_server", "claude.ai Google Drive"))
        self.assertEqual(extension_of(KNOWLEDGE, "Bash", "ls"), ("tool", "Bash"))

    def test_session_recap(self):
        exchange = node("exchange", [
            node("prompt", [node("hook", name="FormatReminder", ok=True, ms=5)]),
            node("call", [tool("Bash", ms=30, seq=101), tool("mcp__playwright__browser_click", ok=False, ms=200),
                          node("hook", name="async Stop")], seq=10),
            node("call", [tool("Bash", ms=20, seq=105), tool("Skill", target="Research")], seq=11),
        ])
        rows = {(r["kind"], r["name"]): r for r in extensions([exchange], KNOWLEDGE)}
        self.assertEqual(rows[("tool", "Bash")], {"kind": "tool", "name": "Bash", "uses": 2, "failed": 0, "ms": 50, "rounds": [10, 11],
                                                  "events": [101, 105]})  # each use's line, in the order of the session
        self.assertEqual(rows[("mcp_server", "playwright")]["failed"], 1)
        self.assertEqual(rows[("skill", "Research")]["rounds"], [11])
        self.assertIsNone(extensions([node("exchange", [node("call", [tool("Read", ms=None)], seq=1)])], KNOWLEDGE)[0]["ms"])
        self.assertEqual(rows[("hook", "FormatReminder")]["rounds"], [])  # with your message: no round
        self.assertNotIn(("hook", "async Stop"), rows)  # an async reply names no script
        kinds = [r["kind"] for r in extensions([exchange], KNOWLEDGE)]
        self.assertEqual(kinds, sorted(kinds, key=["skill", "agent", "mcp_server", "tool", "hook"].index))

    def test_opening_hooks_count(self):
        # a hook of the session's opening (SessionStart) is used in the session as well: the filter of the list says so
        opening = node("opening", [node("hook", name="LoadContext", ok=True, ms=40)])
        rows = {(r["kind"], r["name"]): r for r in extensions([opening, node("exchange", [])], KNOWLEDGE)}
        self.assertEqual(rows[("hook", "LoadContext")]["rounds"], [])


def _database(events: list[tuple[str, dict, dict | None]]) -> sqlite3.Connection:
    """events + raw_entries as session_extensions reads them: (session id, payload, the log entry it was read from)."""
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE events (id TEXT PRIMARY KEY, kind TEXT, source TEXT, started_at TEXT, session_id TEXT,"
                 " raw_ref TEXT UNIQUE, payload TEXT)")
    conn.execute("CREATE TABLE raw_entries (raw_ref TEXT PRIMARY KEY, source TEXT, entry BLOB)")
    for n, (sid, payload, entry) in enumerate(events):
        ref = f"claude_code:entry-{n}"
        if entry is not None:
            conn.execute("INSERT INTO raw_entries VALUES (?, 'log', ?)", (ref, zlib.compress(json.dumps(entry).encode())))
        conn.execute("INSERT INTO events VALUES (?, 'harness', 'claude_code', ?, ?, ?, ?)",
                     (f"e{n}", f"2026-11-14T10:00:{n:02d}+00:00", sid, f"{ref}#0", json.dumps(payload)))
    return conn


class SessionExtensionsTest(unittest.TestCase):
    def test_per_session(self):
        skill_entry = {"type": "assistant", "uuid": "u-skill", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "toolu_1", "name": "Skill", "input": {"skill": "Research"}}]}}
        conn = _database([
            ("s1", {"event": "tool_call", "name": "Bash", "subagent": False}, None),
            ("s1", {"event": "tool_call", "name": "Bash", "subagent": False}, None),
            ("s1", {"event": "tool_call", "name": "mcp__playwright__browser_click", "subagent": False}, None),
            ("s1", {"event": "tool_call", "name": "Skill", "subagent": False}, skill_entry),
            ("s1", {"event": "hook", "name": "VoiceCompletion", "subagent": False}, None),
            ("s1", {"event": "hook", "name": "async Stop", "subagent": False}, None),  # names no script
            ("s1", {"event": "tool_call", "name": "Grep", "subagent": True}, None),  # a subagent's: not in the tree
            ("s1", {"event": "prompt", "name": None, "subagent": False}, None),
            ("s2", {"event": "tool_call", "name": "Read"}, None),  # no subagent field: the session's own
        ])
        used = session_extensions(conn)
        self.assertEqual(used["s1"], {"tool": ["Bash"], "mcp_server": ["playwright"], "skill": ["Research"], "hook": ["VoiceCompletion"]})
        self.assertEqual(used["s2"], {"tool": ["Read"]})


if __name__ == "__main__":
    unittest.main()
