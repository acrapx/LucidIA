# One name, one number: every page that shows a figure of the glossary (analysis/metrics.py) gives the same value for
# the same data. A temporary database mixing calls, telemetry, harness events and a session of hook runs only.
# Run: .venv/bin/python -m unittest discover -s tests
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from lucidia.analysis import metrics
from lucidia.analysis import stats as usage_stats
from lucidia.contract.harness_contract import HarnessContract
from lucidia.contract.llm_contract import LLMContract
from lucidia.storage import db, repository

AT = datetime(2026, 11, 13, 9, 0, tzinfo=timezone.utc)


def request(n: int, session: str, messages: int | None) -> LLMContract:
    """A call (messages: how many it carried) or, with messages None, a request that is none (telemetry)."""
    return LLMContract(vendor="anthropic", api_format="anthropic_messages", raw_ref=f"flow-{n}", http_method="POST",
                       endpoint="/v1/messages" if messages else "/api/event_logging/batch", status_code=200, streamed=False,
                       request_bytes=10, response_bytes=10, started_at=AT.replace(minute=n), latency_ms=100 * n,
                       session_id=session, message_count=messages, model="claude-x" if messages else None)


def event(n: int, session: str, kind: str) -> HarnessContract:
    return HarnessContract(client="claude_code", raw_ref=f"claude_code:e{n}#0", event=kind, started_at=AT.replace(minute=n),
                           session_id=session, name=kind)


class GlossaryTest(unittest.TestCase):
    """2 calls and 3 requests that are not (session A, and T: telemetry only); events in A, in B (a message, no call
    captured), in H (hook runs only) and in I (an injection only). Sessions: A and B. T has no call, H and I nothing of
    the conversation: none of them is a session."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.conn = db.connect(Path(cls.tmp.name) / "lucidia.sqlite")
        for record in [request(1, "A", 3), request(2, "A", 5), request(3, "A", None), request(4, "T", None), request(5, "T", None)]:
            repository.insert_llm_contract(cls.conn, record)
        for record in [event(6, "A", "prompt"), event(7, "B", "prompt"), event(8, "H", "hook"), event(9, "H", "hook"),
                       event(10, "I", "injection")]:
            repository.insert_harness_contract(cls.conn, record)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls.tmp.cleanup()

    def test_totals(self):
        t = metrics.totals(self.conn)
        self.assertEqual((t["requests"], t["calls"], t["events"], t["sessions"]), (5, 2, 5, 2))

    def test_stack_counts_sessions_the_same(self):
        records = [*(("llm", c) for c in repository.list_llm_calls(self.conn)),
                   *(("harness", e) for e in repository.list_harness_events(self.conn))]
        self.assertEqual(metrics.session_count(records), metrics.totals(self.conn)["sessions"])

    def test_stats_page_counts_the_same(self):
        overview = usage_stats.compute(self.conn)["overview"]
        totals = metrics.totals(self.conn)
        self.assertEqual(overview["sessions"], totals["sessions"])
        self.assertEqual(overview["inference"], totals["calls"])
        self.assertEqual(overview["calls_stored"], totals["requests"])


if __name__ == "__main__":
    unittest.main()
