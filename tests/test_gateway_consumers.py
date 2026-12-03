# Who calls a gateway (System › Running): rows of LiteLLM's spend logs grouped by harness or program and key, and whether
# they went through LucidIA. Hand-written rows in the shape of /spend/logs/v2 (LiteLLM 1.108.5), no real call.
# Run: .venv/bin/python -m unittest discover -s tests
import unittest

from lucidia.capture.stack.gateways import group_consumers

UA_VSCODE = ["User-Agent: claude-cli", "User-Agent: claude-cli/2.1.323 (external, claude-vscode, agent-sdk/0.3.323)"]


def row(call_id, tags, key="hash-a", ip="172.26.0.1", model="mistral/mistral-large-latest", at="2026-11-13T15:00:00+00:00",
        session="s1", spend=0.01):
    return {"litellm_call_id": call_id, "request_id": call_id, "request_tags": tags, "api_key": key, "requester_ip_address": ip,
            "model_group": model, "startTime": at, "session_id": session, "spend": spend}


class ConsumersTest(unittest.TestCase):
    def test_a_harness_by_its_user_agent_one_consumer_per_way(self):
        rows = [row("c1", UA_VSCODE), row("c2", UA_VSCODE, at="2026-11-13T16:00:00+00:00", session="s2"), row("c3", UA_VSCODE)]
        through, direct = group_consumers(rows, {"hash-a": "Abonnement"}, seen_ids={"c1", "c2"})
        self.assertEqual((through["harness"], through["name"], through["key"], through["calls"], through["through_lucidia"]),
                         ("claude_code", "Claude Code", "Abonnement", 2, True))
        self.assertEqual((through["interface"], through["program"], through["sessions"], through["last_at"]),
                         (["VS Code"], "claude-cli/2.1.323", 2, "2026-11-13T16:00:00+00:00"))
        self.assertAlmostEqual(through["spend"], 0.02)
        # the call LucidIA did not capture went straight to the gateway: a consumer of its own
        self.assertEqual((direct["calls"], direct["through_lucidia"]), (1, False))
        self.assertNotEqual(through["id"], direct["id"])

    def test_a_program_no_harness_knows_and_keys_apart(self):
        rows = [row("p1", ["User-Agent: python-httpx/0.28.1"], key="hash-b"), row("p2", ["User-Agent: python-httpx/0.28.1"], key="hash-b"),
                row("p3", ["User-Agent: curl/8.14.1"], key="hash-unknown"), row("p4", [], key="")]
        found = {c["name"]: c for c in group_consumers(rows, {"hash-b": "n8n"}, seen_ids=set())}
        script = found["Python script"]
        self.assertEqual((script["harness"], script["program"], script["key"], script["calls"], script["through_lucidia"]),
                         (None, "python-httpx/0.28.1", "n8n", 2, False))
        self.assertEqual(found["curl"]["key"], "key not listed")
        self.assertEqual(found["no User-Agent"]["key"], "no key")
        self.assertEqual(list(found), ["Python script", "curl", "no User-Agent"])  # the most calls first

    def test_same_program_two_keys_two_consumers(self):
        rows = [row("a", UA_VSCODE, key="k1"), row("b", UA_VSCODE, key="k2")]
        self.assertEqual(sorted(c["key"] for c in group_consumers(rows, {"k1": "one", "k2": "two"}, set())), ["one", "two"])


if __name__ == "__main__":
    unittest.main()
