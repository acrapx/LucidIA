# What the network map (System › Running) is given of each recent call (repository.recent_calls): its row, its end (a
# call counts by its end), the way it took, and the token counts its price is computed from (pricing.call_cost).
# Hand-written calls, no real session. Run: .venv/bin/python -m unittest discover -s tests
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from lucidia import pricing
from lucidia.contract.harness_contract import HarnessContract
from lucidia.contract.llm_contract import LLMContract
from lucidia.contract.raw_contract import RawContract
from lucidia.storage import db, repository


class RecentCallsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "lucidia.sqlite")
        self.now = datetime.now(timezone.utc)
        self.model = next(r["model"] for p in pricing.providers() if p["provider"] == "anthropic" for r in p["rows"])

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def add(self, n: int, started: datetime, latency: int, model: str | None, line: str, session: str | None = None):
        repository.insert_llm_contract(self.conn, LLMContract(
            vendor="anthropic", api_format="anthropic_messages", raw_ref=f"flow-{n}", http_method="POST", endpoint="/v1/messages",
            status_code=200, streamed=True, request_bytes=10, response_bytes=10, started_at=started, latency_ms=latency,
            session_id=session, message_count=3, model=model, tokens_in=100, tokens_out=50, cache_read_tokens=1000,
            cache_creation_tokens=0))
        repository.insert_raw_contract(self.conn, RawContract(raw_ref=f"flow-{n}", request_headers=[], response_headers=[],
                                                              request_body=b"{}", response_body=b"{}", request_line=line,
                                                              response_line="HTTP/1.1 200 OK"))

    def test_a_call_counts_by_its_end_with_its_tokens_and_harness(self):
        repository.insert_harness_contract(self.conn, HarnessContract(client="claude_code", raw_ref="claude_code:e1#0", event="prompt",
                                                                      started_at=self.now, session_id="s1"))
        # started 60 s ago, answered 55 s later: in a 10 s window by its end
        self.add(1, self.now - timedelta(seconds=60), 55_000, self.model, "POST https://api.anthropic.com/v1/messages HTTP/1.1", "s1")
        # ended 30 s ago: out of the window
        self.add(2, self.now - timedelta(seconds=31), 1_000, self.model, "POST https://api.anthropic.com/v1/messages HTTP/1.1")
        calls = repository.recent_calls(self.conn, (self.now - timedelta(seconds=10)).isoformat())
        self.assertEqual(len(calls), 1)
        c = calls[0]
        self.assertIsInstance(c["seq"], int)
        self.assertEqual(datetime.fromisoformat(c["end"]), self.now - timedelta(seconds=5))
        self.assertEqual((c["harness"], c["to"]), ("claude_code", "https://api.anthropic.com"))
        self.assertEqual({k: c["usage"][k] for k in ("tokens_in", "tokens_out", "cache_read_tokens", "cache_creation_tokens")},
                         {"tokens_in": 100, "tokens_out": 50, "cache_read_tokens": 1000, "cache_creation_tokens": 0})
        self.assertGreater(pricing.call_cost(c["usage"])["total"], 0)

    def test_the_providers_the_forward_listener_reached(self):
        # two calls to a provider over HTTPS from one harness's session, one to a local server (http): only the first
        # address is a provider, grouped with its model and the harness seen calling it
        repository.insert_harness_contract(self.conn, HarnessContract(client="claude_code", raw_ref="claude_code:e1#0", event="prompt",
                                                                      started_at=self.now, session_id="s1"))
        for n in (1, 2):
            self.add(n, self.now - timedelta(minutes=n), 500, self.model, "POST https://api.anthropic.com/v1/messages?beta=true HTTP/1.1", "s1")
        self.add(3, self.now - timedelta(minutes=3), 500, "qwen", "POST http://127.0.0.1:11434/api/chat HTTP/1.1")
        rows = repository.direct_calls(self.conn, (self.now - timedelta(days=1)).isoformat())
        self.assertEqual([(r["url"], r["model"], r["harness"], r["calls"]) for r in rows],
                         [("https://api.anthropic.com", self.model, "claude_code", 2)])

    def test_a_model_with_no_price_has_none(self):
        self.add(1, self.now - timedelta(seconds=2), 500, "no-such-model", "POST http://127.0.0.1:11434/api/chat HTTP/1.1")
        c = repository.recent_calls(self.conn, (self.now - timedelta(seconds=10)).isoformat())[0]
        self.assertIsNone(pricing.call_cost(c["usage"]))
        self.assertEqual((c["harness"], c["to"]), (None, "http://127.0.0.1:11434"))


if __name__ == "__main__":
    unittest.main()
