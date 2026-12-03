# Explorer (analysis/explorer.py): tabs are the glossary's definitions, filters and sorts run in SQL, counters count
# exactly the rows a view keeps and agree with the glossary (metrics.totals) and with Stats.
# Run: .venv/bin/python -m unittest discover -s tests
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from lucidia import pricing
from lucidia.analysis import explorer, metrics
from lucidia.analysis import stats as usage_stats
from lucidia.contract.harness_contract import HarnessContract
from lucidia.contract.llm_contract import LLMContract
from lucidia.contract.raw_contract import RawContract, RawEntryContract
from lucidia.storage import db, repository

AT = datetime(2026, 11, 13, 9, 0, tzinfo=timezone.utc)


def call(n: int, session: str, messages: int | None, latency: int, status: int = 200, cache_read: int | None = None,
         tokens_in: int | None = None, model: str | None = "claude-x") -> LLMContract:
    return LLMContract(vendor="anthropic", api_format="anthropic_messages", raw_ref=f"flow-{n}", http_method="POST",
                       endpoint="/v1/messages" if messages else "/api/event_logging/batch", status_code=status,
                       streamed=False, request_bytes=10, response_bytes=10, started_at=AT.replace(minute=n),
                       latency_ms=latency, session_id=session, message_count=messages, model=model if messages else None,
                       tokens_in=tokens_in, cache_read_tokens=cache_read)


def event(n: int, session: str, kind: str) -> HarnessContract:
    return HarnessContract(client="claude_code", raw_ref=f"claude_code:e{n}#0", event=kind, started_at=AT.replace(minute=n),
                           session_id=session, name=kind)


class ExplorerTest(unittest.TestCase):
    """3 calls (one failed), 2 requests that are not calls, 3 events. Sessions: A (calls and a message) and B."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.conn = db.connect(Path(cls.tmp.name) / "lucidia.sqlite")
        for record in [call(1, "A", 3, 100, cache_read=900, tokens_in=100), call(2, "A", 5, 300, cache_read=0, tokens_in=50),
                       call(3, "B", 2, 2000, status=529), call(4, "A", None, 10), call(5, "T", None, 20)]:
            repository.insert_llm_contract(cls.conn, record)
        for record in [event(6, "A", "prompt"), event(7, "B", "tool_call"), event(8, "H", "hook")]:
            repository.insert_harness_contract(cls.conn, record)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls.tmp.cleanup()

    def view(self, tab="calls", **kw):
        clause, args = explorer.where(tab, **kw)
        return clause, args, explorer.counters(self.conn, tab, clause, args)

    def test_tabs_are_the_glossary(self):
        t = metrics.totals(self.conn)
        tabs = explorer.tabs(self.conn)
        self.assertEqual((tabs["calls"], tabs["events"], tabs["all"], tabs["other"]), (t["calls"], t["events"], 8, 2))

    def test_calls_counters(self):
        _, _, f = self.view()
        self.assertEqual((f["rows"], f["calls"], f["errors"], f["sessions"]), (3, 3, 1, 2))
        self.assertEqual((f["latency_p50"], f["latency_p95"]), (300, 2000))
        self.assertEqual(f["context"], 1050)
        self.assertAlmostEqual(f["cache_share"], 900 / 1050)

    def test_other_requests_add_rows_not_calls(self):
        _, _, f = self.view(other=True)
        self.assertEqual((f["rows"], f["calls"]), (5, 3))

    def test_column_filters(self):
        self.assertEqual(self.view(filters={"latency_ms": ">200"})[2]["rows"], 2)
        self.assertEqual(self.view(filters={"latency_ms": "100..300"})[2]["rows"], 2)
        self.assertEqual(self.view(filters={"status_code": "!=200"})[2]["rows"], 1)
        self.assertEqual(self.view(filters={"session_id": "B"})[2]["rows"], 1)
        self.assertEqual(self.view(filters={"session_id": "!B"})[2]["rows"], 2)
        self.assertEqual(self.view(filters={"ctx_tokens": "null"})[2]["rows"], 1)
        self.assertEqual(self.view(filters={"ctx_tokens": ">=1000"})[2]["rows"], 1)

    def test_a_filter_narrows_its_counters(self):
        _, _, f = self.view(filters={"session_id": "A"})
        self.assertEqual((f["calls"], f["sessions"], f["errors"]), (2, 1, 0))

    def test_sort_and_pages(self):
        clause, args, _ = self.view()
        slowest = explorer.rows(self.conn, clause, args, sort="latency_ms", desc=True, size=2)
        self.assertEqual([r["latency_ms"] for r in slowest], [2000, 300])
        second = explorer.rows(self.conn, clause, args, sort="latency_ms", desc=True, page=2, size=2)
        self.assertEqual([r["latency_ms"] for r in second], [100])
        self.assertEqual(slowest[1]["ctx_tokens"], 50)  # worked out here, not by the page

    def test_live_rows_after_a_seq(self):
        clause, args, _ = self.view("all")
        newest = explorer.rows(self.conn, clause, args, size=1)[0]["seq"]
        self.assertEqual(explorer.rows(self.conn, clause, args, after=newest), [])
        self.assertEqual(len(explorer.rows(self.conn, clause, args, after=newest - 2)), 2)

    def test_events_and_sources(self):
        _, _, f = self.view("events")
        self.assertEqual((f["events"], f["sessions"]), (3, 2))
        self.assertEqual([s["id"] for s in explorer.sources(self.conn, "calls")], ["anthropic"])
        self.assertEqual(explorer.sources(self.conn, "all"), [])

    def test_stats_counts_the_same(self):
        overview = usage_stats.compute(self.conn)["overview"]
        self.assertEqual(self.view()[2]["calls"], overview["inference"])
        self.assertEqual(self.view("all")[2]["sessions"], overview["sessions"])
        self.assertEqual(self.view(other=True)[2]["rows"], overview["calls_stored"])

    def test_unknown_names_are_refused(self):
        with self.assertRaises(explorer.BadQuery):
            explorer.where("nope")
        with self.assertRaises(explorer.BadQuery):
            explorer.where("calls", filters={"payload; DROP": "1"})
        with self.assertRaises(explorer.BadQuery):
            explorer.where("calls", filters={"latency_ms": "fast"})

    def test_values_picked_in_a_menu(self):
        self.assertEqual(self.view(filters={"session_id": {"in": ["A", "B"]}})[2]["rows"], 3)
        self.assertEqual(self.view(filters={"session_id": {"out": ["A"]}})[2]["rows"], 1)
        self.assertEqual(self.view(filters={"status_code": {"in": [529]}})[2]["rows"], 1)
        self.assertEqual(self.view(other=True, filters={"model": {"in": [None]}})[2]["rows"], 2)  # no value
        self.assertEqual(self.view(other=True, filters={"model": {"out": [None]}})[2]["rows"], 3)
        self.assertEqual(self.view(other=True, filters={"model": {"out": ["claude-x"]}})[2]["rows"], 2)  # nulls kept
        for bad in ({"in": []}, {"in": "A"}, {"maybe": ["A"]}, {"in": [{"x": 1}]}):
            with self.assertRaises(explorer.BadQuery):
                explorer.where("calls", filters={"session_id": bad})

    def test_dates(self):
        # the calls start at 09:01, 09:02, 09:03 UTC; b is left out, an end may be missing, a zone is converted
        self.assertEqual(self.view(filters={"started_at": "2026-11-13T09:02..2026-11-13T09:03"})[2]["rows"], 1)
        self.assertEqual(self.view(filters={"started_at": "2026-11-13T09:02.."})[2]["rows"], 2)
        self.assertEqual(self.view(filters={"started_at": "..2026-11-13T09:02:00+00:00"})[2]["rows"], 1)
        self.assertEqual(self.view(filters={"started_at": "2026-11-13T10:02+01:00.."})[2]["rows"], 2)
        self.assertEqual(self.view(filters={"started_at": "2026-11-13..2026-11-14"})[2]["rows"], 3)
        self.assertEqual(self.view(filters={"started_at": "-1h"})[2]["rows"], 0)  # the last hour: long after AT
        self.assertEqual(self.view(filters={"started_at": "-5200w"})[2]["rows"], 3)
        for bad in ("yesterday", "..", "2026-13-40..", "-3y"):
            with self.assertRaises(explorer.BadQuery):
                explorer.where("calls", filters={"started_at": bad})
        clause, args, _ = self.view()
        when = explorer.values(self.conn, "started_at", clause, args)
        self.assertEqual(when["values"], [])  # its first and last, not the list of its instants
        self.assertTrue(when["min"].startswith("2026-11-13T09:01") and when["max"].startswith("2026-11-13T09:03"))

    def test_what_a_column_menu_offers(self):
        clause, args, _ = self.view()
        sessions = explorer.values(self.conn, "session_id", clause, args)
        self.assertEqual([(v["value"], v["rows"]) for v in sessions["values"]], [("A", 2), ("B", 1)])
        self.assertEqual(explorer.values(self.conn, "session_id", clause, args, search="b")["values"][0]["value"], "B")
        latency = explorer.values(self.conn, "latency_ms", clause, args)
        self.assertEqual((latency["min"], latency["max"], latency["values"]), (100, 2000, []))  # a range, not a list
        self.assertEqual(len(explorer.values(self.conn, "status_code", clause, args)["values"]), 2)
        self.assertEqual(explorer.values(self.conn, "source", clause, args)["values"][0]["label"], "Anthropic API")

    def test_a_bad_filter_names_its_column(self):
        # the page marks the filter of that column, not the whole view
        with self.assertRaises(explorer.BadQuery) as bad:
            explorer.where("calls", filters={"latency_ms": "fast"})
        self.assertEqual(bad.exception.field, "latency_ms")
        clause, args, _ = self.view()
        with self.assertRaises(explorer.BadQuery) as bad:
            explorer.rows(self.conn, clause, args, sort="nope")
        self.assertEqual(bad.exception.field, "nope")


def priced_model() -> str:
    """A model of the shipped price list, so that its calls have an API price."""
    return next(r["model"] for p in pricing.providers() if p["provider"] == "anthropic" for r in p["rows"])


class PriceAndBodiesTest(unittest.TestCase):
    """The API price sorts and filters like a stored field; text is found in the raw content (bodies, log entries)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.conn = db.connect(Path(cls.tmp.name) / "lucidia.sqlite")
        model = priced_model()
        for n, tokens, body in [(1, 1_000, b'{"messages": [{"content": "the word quokka"}]}'), (2, 100_000, b'{"messages": []}'),
                                (3, 10_000, b'{"messages": []}')]:
            repository.insert_llm_contract(cls.conn, call(n, "A", 2, 100, tokens_in=tokens, model=model))
            repository.insert_raw_contract(cls.conn, RawContract(raw_ref=f"flow-{n}", request_headers=[], response_headers=[],
                                                                 request_body=body, response_body=b"{}"))
        repository.insert_llm_contract(cls.conn, call(4, "A", 2, 100, tokens_in=50, model="no-such-model"))
        repository.insert_harness_contract(cls.conn, event(5, "A", "prompt"))
        repository.insert_raw_entry(cls.conn, RawEntryContract(raw_ref="claude_code:e5", source="log.jsonl",
                                                               entry=b'{"text": "a Quokka in the log"}'))

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls.tmp.cleanup()

    def test_sort_on_the_price(self):
        clause, args = explorer.where("calls")
        found = explorer.rows(self.conn, clause, args, sort="cost", desc=True)
        self.assertEqual([r["tokens_in"] for r in found], [100_000, 10_000, 1_000, 50])  # no price: last
        prices = [pricing.call_cost(r)["total"] for r in found[:3]]
        self.assertEqual(prices, sorted(prices, reverse=True))

    def test_filter_on_the_price(self):
        cheapest = pricing.call_cost({"vendor": "anthropic", "model": priced_model(), "tokens_in": 1_000})["total"]
        clause, args = explorer.where("calls", filters={"cost": f">{cheapest}"})
        self.assertEqual(explorer.count(self.conn, clause, args), 2)
        clause, args = explorer.where("calls", filters={"cost": "null"})
        self.assertEqual(explorer.count(self.conn, clause, args), 1)

    def test_text_in_the_bodies(self):
        self.assertEqual(explorer.count(self.conn, *explorer.where("all", q="quokka")), 0)  # not in the fields
        self.assertEqual(explorer.find_in_bodies(self.conn, "quokka"), 2)  # a request body, a log entry
        clause, args = explorer.where("all", q="quokka", bodies=True)
        self.assertEqual({r["kind"] for r in explorer.rows(self.conn, clause, args)}, {"llm", "harness"})

    def test_the_bodies_found_are_brought_up_to_date(self):
        explorer.find_in_bodies(self.conn, "wallaby")
        repository.insert_llm_contract(self.conn, call(6, "A", 2, 100, tokens_in=10, model=priced_model()))
        repository.insert_raw_contract(self.conn, RawContract(raw_ref="flow-6", request_headers=[], response_headers=[],
                                                              request_body=b'{"messages": ["wallaby"]}', response_body=None))
        self.assertEqual(explorer.find_in_bodies(self.conn, "wallaby"), 1)


if __name__ == "__main__":
    unittest.main()
