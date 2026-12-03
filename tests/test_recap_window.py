# The context of the last call of a session (analysis/recap.py, "now"): how that call split it between the cache and
# the rest, and where the window it is set against comes from: its server for this call (a local server), the table of
# the provider's models, or nowhere.
# Run: .venv/bin/python -m unittest discover -s tests
import json
import sqlite3
import unittest

from lucidia.analysis.recap import session_recap

CALL = {"message_count": 3, "request_class": "main", "status_code": 200}


def _database(calls: list[dict]) -> sqlite3.Connection:
    """events as list_session_calls reads them: one LLM call per payload, in the order given, all of session s1."""
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE events (id TEXT PRIMARY KEY, kind TEXT, source TEXT, started_at TEXT, session_id TEXT,"
                 " raw_ref TEXT UNIQUE, payload TEXT)")
    for n, payload in enumerate(calls):
        at = f"2026-11-14T10:00:{n:02d}+00:00"
        conn.execute("INSERT INTO events VALUES (?, 'llm', ?, ?, 's1', ?, ?)",
                     (f"c{n}", payload["vendor"], at, f"r{n}", json.dumps({**payload, "started_at": at})))
    return conn


class RecapWindowTest(unittest.TestCase):
    def test_split_of_the_last_call(self):
        now = session_recap(_database([
            {**CALL, "vendor": "anthropic", "model": "claude-opus-5-5", "tokens_in": 500, "cache_creation_tokens": 500},
            {**CALL, "vendor": "anthropic", "model": "claude-opus-5-5", "tokens_in": 2, "cache_read_tokens": 900, "cache_creation_tokens": 98},
        ]), "s1")["now"]
        self.assertEqual((now["context"], now["read"], now["write"], now["uncached"]), (1000, 900, 98, 2))

    def test_window_from_the_table(self):
        now = session_recap(_database([{**CALL, "vendor": "anthropic", "model": "claude-opus-5-5", "context_window": 1_000_000,
                                         "tokens_in": 10}]), "s1")["now"]
        self.assertEqual((now["window"], now["window_from"]), (1_000_000, "table"))

    def test_window_from_the_server(self):
        # a local server says its own for each call (llama.cpp: n_ctx), and it can change from one run to the next
        now = session_recap(_database([{**CALL, "vendor": "llamacpp", "model": "unsloth/gemma-4-26B-A4B-it-GGUF", "context_window": 4096,
                                         "tokens_in": 10}]), "s1")["now"]
        self.assertEqual((now["window"], now["window_from"]), (4096, "server"))

    def test_window_unknown(self):
        now = session_recap(_database([{**CALL, "vendor": "ollama", "model": "gemma4", "tokens_in": 10}]), "s1")["now"]
        self.assertEqual((now["window"], now["window_from"]), (None, None))


if __name__ == "__main__":
    unittest.main()
