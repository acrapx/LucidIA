# The consumption strip (analysis/usage.py): tokens by period, the plan windows a provider reports, and what a provider
# with nothing of that shows. Run: .venv/bin/python -m unittest discover -s tests
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from lucidia.analysis import usage
from lucidia.contract.llm_contract import LLMContract
from lucidia.storage import db, repository

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)


def call(n: int, vendor: str, model: str, ago: timedelta, tokens_in=0, tokens_out=0, messages: int | None = 3, **fields) -> LLMContract:
    return LLMContract(vendor=vendor, api_format="x", raw_ref=f"flow-{n}", http_method="POST", endpoint="/v1/x", status_code=200,
                       streamed=False, request_bytes=1, response_bytes=1, started_at=NOW - ago, model=model, tokens_in=tokens_in,
                       tokens_out=tokens_out, message_count=messages, **fields)


class UsageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "lucidia.sqlite")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def add(self, *records: LLMContract):
        for r in records:
            repository.insert_llm_contract(self.conn, r)

    def provider(self, id: str) -> dict:
        return next(p for p in usage.compute(self.conn, NOW)["providers"] if p["id"] == id)

    def test_plan_windows_are_the_headline_and_a_reset_window_reads_zero(self):
        h = timedelta(hours=1)
        self.add(call(1, "anthropic", "claude-sonnet-5-5", 6 * h, 10, 20, ratelimit_5h_utilization=0.9, ratelimit_7d_utilization=0.2,
                      ratelimit_5h_reset_at=NOW - h, ratelimit_7d_reset_at=NOW + timedelta(days=3)),
                 call(2, "anthropic", "claude-sonnet-5-5", 5 * h, 5, 5, ratelimit_7d_utilization=0.3,
                      ratelimit_7d_reset_at=NOW + timedelta(days=3)))
        p = self.provider("anthropic")
        meters = {m["id"]: m for m in p["meters"]}
        self.assertEqual(meters["5h"]["used"], 0.0)  # its window ended an hour ago: a new one starts at the next call
        self.assertTrue(meters["5h"]["expired"])
        self.assertAlmostEqual(meters["7d"]["used"], 0.3)  # the last reading wins
        self.assertEqual(meters["7d"]["resets_at"], (NOW + timedelta(days=3)).astimezone().isoformat())
        self.assertEqual([m["id"] for m in p["meters"] if m["headline"]], ["5h", "7d"])
        self.assertFalse(meters["cost"]["headline"])  # a subscription's price is what the same traffic would cost, not what is paid

    def test_a_window_with_no_reset_ends_after_its_length(self):
        self.add(call(1, "anthropic", "claude-sonnet-5-5", timedelta(hours=6), ratelimit_5h_utilization=0.5),
                 call(2, "anthropic", "claude-sonnet-5-5", timedelta(hours=1), ratelimit_7d_utilization=0.4))
        meters = {m["id"]: m for m in self.provider("anthropic")["meters"]}
        self.assertTrue(meters["5h"]["expired"])
        self.assertFalse(meters["7d"]["expired"])

    def test_tokens_by_period_and_cache_apart(self):
        day = timedelta(days=1)
        self.add(call(1, "anthropic", "claude-sonnet-5-5", timedelta(minutes=30), 100, 50, cache_read_tokens=1000, cache_creation_tokens=10),
                 call(2, "anthropic", "claude-sonnet-5-5", 3 * day, 7, 3),
                 call(3, "anthropic", "claude-sonnet-5-5", 12 * day, 1, 1),  # this month, not this week
                 call(4, "anthropic", "claude-sonnet-5-5", 40 * day, 99, 99),  # last month: out
                 call(5, "anthropic", "claude-sonnet-5-5", timedelta(minutes=20), 500, 500, messages=None))  # telemetry: not a call
        t = self.provider("anthropic")["tokens"]
        self.assertEqual(t["day"], {"new": 160, "input": 100, "output": 50, "cache_read": 1000, "cache_write": 10})
        self.assertEqual(t["week"]["new"], 160 + 10)
        self.assertEqual(t["month"]["new"], 160 + 10 + 2)
        self.assertEqual(self.provider("anthropic")["calls"], 2)

    def test_a_priced_provider_without_a_call_is_listed_not_in_the_strip(self):
        p = self.provider("mistral")  # no call stored: its cost is nothing yet
        self.assertFalse(p["strip"])
        self.assertEqual(p["cost"]["month"], 0)

    def test_the_cost_is_the_headline_of_a_provider_without_window(self):
        self.add(call(1, "mistral", "mistral-large-latest", timedelta(hours=1), 1_000_000, 0),
                 call(2, "mistral", "an-unpriced-model", timedelta(hours=1), 5, 5))
        p = self.provider("mistral")
        self.assertEqual([m["id"] for m in p["meters"] if m["headline"]], ["cost"])
        self.assertAlmostEqual(p["cost"]["month"], 0.7)
        self.assertEqual(p["cost"]["unpriced"], 1)  # said, never guessed

    def test_a_local_provider_shows_its_tokens_only(self):
        self.add(call(1, "llamacpp", "gemma", timedelta(hours=1), 300, 40))
        p = self.provider("llamacpp")
        self.assertEqual((p["cost"], p["meters"]), (None, []))
        self.assertEqual(p["tokens"]["day"]["new"], 340)
        self.assertTrue(p["strip"])

    def test_a_provider_unused_this_week_is_not_in_the_strip(self):
        self.add(call(1, "llamacpp", "gemma", timedelta(days=10), 300, 40))
        self.assertFalse(self.provider("llamacpp")["strip"])

    def test_names_come_from_the_providers_and_providers_are_ordered_by_what_they_used(self):
        self.add(call(1, "llamacpp", "gemma", timedelta(hours=1), 10, 10), call(2, "anthropic", "claude-sonnet-5-5", timedelta(hours=1), 1000, 1000))
        names = {p["id"]: p["name"] for p in usage.compute(self.conn, NOW)["providers"]}
        self.assertEqual(names["anthropic"], "Anthropic")
        self.assertEqual([p["id"] for p in usage.compute(self.conn, NOW)["providers"]][:2], ["anthropic", "llamacpp"])

    def test_nothing_is_declared_and_no_credit_is_offered(self):
        self.add(call(1, "mistral", "mistral-large-latest", timedelta(hours=1), 1_000_000, 0))
        p = self.provider("mistral")
        self.assertNotIn("budget", p)
        self.assertEqual([m["id"] for m in p["meters"]], ["cost"])


class UsageRoutesTest(unittest.TestCase):
    """The route, called as a function (no HTTP client here)."""

    def setUp(self):
        from types import SimpleNamespace
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "lucidia.sqlite"
        db.connect(self.path).close()
        self.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(db_path=self.path)))

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_priced_providers_are_listed_with_no_call_and_out_of_the_strip(self):
        from lucidia.dashboard import routes
        view = routes.usage_view(self.request)
        self.assertEqual(view["providers"][0]["id"], "anthropic")
        self.assertFalse(any(p["strip"] for p in view["providers"]))

    def test_the_credit_route_is_gone(self):
        from lucidia.dashboard import routes
        self.assertFalse(hasattr(routes, "usage_credit"))


if __name__ == "__main__":
    unittest.main()
