# What the pages read of a call that went through a gateway: the session list and the head of a session name it (with the
# provider that ran the model), the stack groups what went through it, System › Integrations counts it and says its version.
# A database of its own in a temporary folder. Run: .venv/bin/python -m unittest discover -s tests
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from lucidia import integrations
from lucidia.analysis import flow, profile, sessions, versions
from lucidia.contract.llm_contract import LLMContract
from lucidia.contract.raw_contract import RawContract
from lucidia.storage import db, repository

NOW = datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc)


def call(n: int, session: str, **fields) -> LLMContract:
    base = dict(vendor="anthropic", api_format="anthropic_messages", raw_ref=f"flow-{n}", http_method="POST",
                endpoint="/v1/messages?beta=true", status_code=200, streamed=True, request_bytes=100, response_bytes=200,
                started_at=NOW + timedelta(seconds=n), session_id=session, session_source="header", request_id=f"req-{n}",
                model="claude-haiku-4-5-20251001", tokens_in=10, tokens_out=5, cache_read_tokens=90, message_count=1)
    return LLMContract(**{**base, **fields})


def through_litellm(n: int, session: str, **fields) -> LLMContract:
    said = dict(gateway="litellm", gateway_call_id=f"call-{n}", gateway_model="claude-haiku-4-5", gateway_overhead_ms=12,
                gateway_cost=0.0004, request_id=f"call-{n}")
    return call(n, session, **{**said, **fields})


class GatewayViewsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = db.connect(Path(self.tmp.name) / "test.sqlite")
        self.addCleanup(self.conn.close)
        for c in (through_litellm(1, "A"), through_litellm(2, "A", gateway_retries=1),
                  through_litellm(3, "A", model="mistral-small-latest", vendor="mistral", gateway_model="mistral-small", gateway_cost=0.0001),
                  call(4, "B")):
            repository.insert_llm_contract(self.conn, c)
        repository.insert_raw_contract(self.conn, RawContract(
            raw_ref="flow-1", request_headers=[], response_headers=[("x-litellm-version", "1.108.5"), ("x-litellm-call-id", "call-1")],
            request_body=b"{}", response_body=b"{}", request_line="POST http://127.0.0.1:4000/v1/messages HTTP/1.1", response_line="HTTP/1.1 200 OK"))

    def test_the_session_list_names_the_gateway_and_the_provider(self):
        seen = {s["session_id"]: s for s in sessions.seen(self.conn)}
        self.assertEqual(seen["A"]["gateways"], ["litellm"])
        self.assertEqual(seen["A"]["vendors"], ["anthropic", "mistral"])  # who ran the model stays the provider
        self.assertEqual(seen["B"]["gateways"], [])  # straight to its provider

    def test_the_head_of_a_session(self):
        sources = sessions.sources(self.conn, "A")
        self.assertEqual(sources["gateways"], ["litellm"])
        self.assertEqual({m["model"]: m["gateways"] for m in sources["models"]},
                         {"claude-haiku-4-5-20251001": ["litellm"], "mistral-small-latest": ["litellm"]})
        self.assertEqual(sessions.sources(self.conn, "B")["gateways"], [])

    def test_a_round_carries_what_the_gateway_said(self):
        node = flow._call_node(repository.get_llm_call(self.conn, 2), "call-2", NOW.isoformat())
        self.assertEqual((node["gateway"], node["gateway_model"], node["gateway_retries"], node["gateway_overhead_ms"], node["vendor"]),
                         ("litellm", "claude-haiku-4-5", 1, 12, "anthropic"))
        direct = flow._call_node(repository.get_llm_call(self.conn, 4), "req-4", NOW.isoformat())
        self.assertNotIn("gateway", direct)  # a call straight to its provider: nothing added

    def test_the_stack_groups_what_went_through_it(self):
        items = profile._gateways(repository.list_llm_calls(self.conn))
        head = next(i for i in items if i.kind == "gateway")
        self.assertEqual((head.group, head.uses, head.family, head.sources), ("litellm", 3, "gateways", ["api"]))
        self.assertEqual(head.detail["retries"], 1)
        self.assertAlmostEqual(head.detail["cost reported"], 0.0009)
        models = {i.name: i for i in items if i.kind == "model"}
        self.assertEqual(set(models), {"claude-haiku-4-5", "mistral-small"})  # by what the harness asked for
        self.assertEqual(models["mistral-small"].detail["answered by"], [{"model": "mistral-small-latest", "provider": "mistral", "calls": 1}])
        self.assertEqual(models["claude-haiku-4-5"].uses, 2)

    def test_the_integrations_page_counts_it_and_reads_its_version(self):
        live = integrations.live(self.conn, lambda event: None)["litellm"]
        self.assertEqual(live["count"], 3)
        status = {i["id"]: i for i in versions.parser_status(self.conn)["items"]}["litellm"]
        self.assertEqual(status["seen"]["version"], "1.108.5")  # x-litellm-version, in the answers
        self.assertFalse(status.get("newer"))
        self.assertEqual(status["checked"]["version"], "1.108.5")

    def test_every_card_is_complete(self):
        self.assertEqual(integrations.check(), [])


if __name__ == "__main__":
    unittest.main()
