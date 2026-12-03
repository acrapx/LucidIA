# The Mistral parser: a call to Mistral's API seen by the forward listener becomes one LLMContract. The flows are written
# from Mistral's OpenAPI document and its pages on prompt caching and reasoning (2026-11-18), NOT captured: no harness
# here talks to Mistral directly yet. Run: .venv/bin/python -m unittest discover -s tests
import json
import tempfile
import unittest
from pathlib import Path

from mitmproxy.http import Headers
from mitmproxy.test import tflow, tutils

from lucidia import pricing
from lucidia.config import context_window
from lucidia.parsers.llm import CONTEXT_READERS, LLM_PARSERS
from lucidia.parsers.llm.mistral import MistralParser, api_format

PARSER = MistralParser()


def make_flow(path="/v1/chat/completions", request=None, body=b"", content_type="application/json", host="api.mistral.ai",
              method=b"POST", response_headers=None):
    req = tutils.treq(host=host, port=443, scheme=b"https", method=method, path=path.encode(),
                      content=json.dumps(request or {}).encode(), headers=Headers([(b"content-type", b"application/json")]),
                      timestamp_start=1000.0, timestamp_end=1000.1)
    resp = tutils.tresp(status_code=200, content=body, timestamp_start=1000.4, timestamp_end=1001.4,
                        headers=Headers([(k.encode(), v.encode()) for k, v in {"content-type": content_type, **(response_headers or {})}.items()]))
    return tflow.tflow(req=req, resp=resp)


def sse(*events) -> bytes:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode() + b"data: [DONE]\n\n"


ASKED = {"model": "mistral-large-latest", "messages": [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}]}
ANSWER = {"id": "cmpl-1", "object": "chat.completion", "model": "mistral-large-latest",
          "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "hello"}}],
          "usage": {"prompt_tokens": 1013, "completion_tokens": 30, "total_tokens": 1043, "prompt_tokens_details": {"cached_tokens": 1008}}}


class MatchesTest(unittest.TestCase):
    def test_inference_routes(self):
        for path in ("/v1/chat/completions", "/v1/agents/completions", "/v1/fim/completions", "/v1/conversations",
                     "/v1/conversations/conv_1", "/v1/conversations/conv_1/restart"):
            self.assertTrue(PARSER.matches(make_flow(path)), path)
        self.assertTrue(PARSER.matches(make_flow("/v1/fim/completions", host="codestral.mistral.ai")))

    def test_other_routes_hosts_and_reads_are_left(self):
        for path in ("/v1/models", "/v1/embeddings", "/v1/files", "/v1/conversations/conv_1/history", "/v1/ocr"):
            self.assertFalse(PARSER.matches(make_flow(path)), path)
        self.assertFalse(PARSER.matches(make_flow(method=b"GET", path="/v1/conversations/conv_1")))
        self.assertFalse(PARSER.matches(make_flow(host="api.anthropic.com")))

    def test_it_is_tried_by_the_addon(self):
        flow = make_flow(request=ASKED, body=json.dumps(ANSWER).encode())
        self.assertEqual([type(p).__name__ for p in LLM_PARSERS if p.matches(flow)], ["MistralParser"])


class ChatTest(unittest.TestCase):
    def test_counts_with_cache(self):
        call = PARSER.parse(make_flow(request=ASKED, body=json.dumps(ANSWER).encode()))
        self.assertEqual((call.vendor, call.api_format, call.model, call.request_id), ("mistral", "openai_chat", "mistral-large-latest", "cmpl-1"))
        # prompt_tokens holds the cached part: what was computed is the rest
        self.assertEqual((call.tokens_in, call.cache_read_tokens, call.cache_creation_tokens, call.tokens_out), (5, 1008, None, 30))
        self.assertEqual(call.message_count, 2)
        self.assertEqual(call.latency_ms, 1400)

    def test_no_cache_hit(self):
        answer = {**ANSWER, "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15}}
        call = PARSER.parse(make_flow(request=ASKED, body=json.dumps(answer).encode()))
        self.assertEqual((call.tokens_in, call.cache_read_tokens), (12, None))

    def test_stream_with_reasoning_chunks_and_tools(self):
        chunks = [
            {"id": "cmpl-2", "model": "mistral-large-latest", "choices": [{"index": 0, "finish_reason": None,
             "delta": {"role": "assistant", "content": [{"type": "thinking", "thinking": [{"type": "text", "text": "let me "}]}]}}]},
            {"id": "cmpl-2", "model": "mistral-large-latest", "choices": [{"index": 0, "finish_reason": None,
             "delta": {"content": [{"type": "thinking", "thinking": [{"type": "text", "text": "see"}], "closed": True}, {"type": "text", "text": "ok"}]}}]},
            {"id": "cmpl-2", "model": "mistral-large-latest", "choices": [{"index": 0, "finish_reason": "tool_calls",
             "delta": {"tool_calls": [{"id": "call_1", "index": 0, "function": {"name": "read", "arguments": "{}"}}]}}],
             "usage": {"prompt_tokens": 200, "completion_tokens": 40, "total_tokens": 240, "prompt_tokens_details": {"cached_tokens": 128}}},
        ]
        call = PARSER.parse(make_flow(request=ASKED, body=sse(*chunks), content_type="text/event-stream"))
        self.assertTrue(call.streamed)
        self.assertEqual((call.tokens_in, call.cache_read_tokens, call.tokens_out), (72, 128, 40))
        self.assertEqual((call.tool_calls, call.tool_use_ids, call.request_id), (["read"], ["call_1"], "cmpl-2"))

    def test_reasoning_in_the_context(self):
        body = {"model": "mistral-large-latest", "messages": [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": [{"type": "thinking", "thinking": [{"type": "text", "text": "hmm"}]}, {"type": "text", "text": "hello"}]},
            {"role": "user", "content": "again"}]}
        snap = CONTEXT_READERS["openai_chat"](body)
        self.assertEqual([p.kind for p in snap.messages[1].parts], ["thinking", "text"])
        self.assertEqual(snap.messages[1].parts[0].text, "hmm")

    def test_agent_names_the_model_by_its_agent_when_the_answer_does_not(self):
        answer = {**ANSWER, "model": None}
        call = PARSER.parse(make_flow("/v1/agents/completions", request={"agent_id": "ag_1", "messages": [{"role": "user", "content": "x"}]},
                                      body=json.dumps(answer).encode()))
        self.assertEqual(call.model, "ag_1")

    def test_ratelimit_headers_when_present(self):
        call = PARSER.parse(make_flow(request=ASKED, body=json.dumps(ANSWER).encode(), response_headers={
            "x-ratelimit-remaining-tokens-month": "900000", "x-ratelimit-remaining-tokens-minute": "4000"}))
        self.assertEqual(call.ratelimit_tokens_remaining, 4000)


class FimTest(unittest.TestCase):
    def test_fim(self):
        asked = {"model": "codestral-latest", "prompt": "def f(", "suffix": "return x"}
        answer = {"id": "fim-1", "model": "codestral-2508", "choices": [{"index": 0, "message": {"role": "assistant", "content": "x):"}}],
                  "usage": {"prompt_tokens": 8, "completion_tokens": 3, "total_tokens": 11}}
        call = PARSER.parse(make_flow("/v1/fim/completions", request=asked, body=json.dumps(answer).encode(), host="codestral.mistral.ai"))
        self.assertEqual((call.api_format, call.model, call.tokens_in, call.tokens_out, call.message_count), ("mistral_fim", "codestral-2508", 8, 3, 2))
        snap = CONTEXT_READERS["mistral_fim"](asked)
        self.assertEqual([b.label for b in snap.messages], ["prompt", "suffix"])


class ConversationTest(unittest.TestCase):
    ASKED = {"model": "mistral-medium-3-5", "instructions": "be brief", "inputs": [{"role": "user", "content": "hi"}],
             "tools": [{"type": "function", "function": {"name": "read", "description": "read a file", "parameters": {}}}]}

    def test_not_streamed(self):
        answer = {"object": "conversation.response", "conversation_id": "conv_1",
                  "outputs": [{"type": "function.call", "object": "entry", "id": "e1", "tool_call_id": "tc_1", "name": "read", "arguments": "{}"},
                              {"type": "message.output", "object": "entry", "id": "e2", "model": "mistral-medium-3-5", "role": "assistant", "content": "done"}],
                  "usage": {"prompt_tokens": 50, "completion_tokens": 7, "total_tokens": 57}}
        call = PARSER.parse(make_flow("/v1/conversations", request=self.ASKED, body=json.dumps(answer).encode()))
        self.assertEqual((call.api_format, call.model, call.tokens_in, call.tokens_out), ("mistral_conversation", "mistral-medium-3-5", 50, 7))
        self.assertEqual((call.tool_calls, call.tool_use_ids, call.message_count), (["read"], ["tc_1"], 1))
        self.assertEqual(context_window(call.model), 256_000)

    def test_streamed(self):
        body = sse({"type": "conversation.response.started", "conversation_id": "conv_1"},
                   {"type": "message.output.delta", "id": "e2", "model": "mistral-medium-3-5", "content": "do"},
                   {"type": "message.output.delta", "id": "e2", "model": "mistral-medium-3-5", "content": "ne"},
                   {"type": "conversation.response.done", "usage": {"prompt_tokens": 50, "completion_tokens": 2, "total_tokens": 52}})
        call = PARSER.parse(make_flow("/v1/conversations/conv_1", request={"inputs": "go on"}, body=body, content_type="text/event-stream"))
        self.assertEqual((call.model, call.tokens_in, call.tokens_out, call.message_count), ("mistral-medium-3-5", 50, 2, 1))

    def test_tool_result_and_context(self):
        asked = {"inputs": [{"type": "function.result", "tool_call_id": "tc_1", "result": "file text"}]}
        answer = {"conversation_id": "conv_1", "outputs": [], "usage": {"prompt_tokens": 9, "completion_tokens": 1, "total_tokens": 10}}
        call = PARSER.parse(make_flow("/v1/conversations/conv_1", request=asked, body=json.dumps(answer).encode()))
        self.assertEqual(call.tool_result_ids, ["tc_1"])
        snap = CONTEXT_READERS["mistral_conversation"](self.ASKED)
        self.assertEqual(([b.label for b in snap.system], [b.label for b in snap.tools], [b.label for b in snap.messages]),
                         (["system"], ["read"], ["user"]))


class PriceTest(unittest.TestCase):
    def test_price_and_gateway_name(self):
        usage = {"vendor": "mistral", "tokens_in": 1_000_000, "cache_read_tokens": 1_000_000, "tokens_out": 1_000_000}
        direct = pricing.call_cost({**usage, "model": "mistral-large-latest"})
        self.assertAlmostEqual(direct["total"], 0.7 + 0.07 + 2.1)
        via = pricing.call_cost({**usage, "model": "mistral/mistral-large-latest"})  # a gateway's name for it
        self.assertAlmostEqual(via["total"], direct["total"])

    def test_no_guess_for_an_older_model(self):
        self.assertIsNone(pricing.call_cost({"vendor": "mistral", "model": "mistral-large-2411", "tokens_in": 10, "tokens_out": 1}))

    def test_a_gateway_alias_priced_at_the_model_its_routes_send_it_to(self):
        from lucidia.capture.stack.gateways import routed_models
        from lucidia.storage import db

        routes = {"model_list": [
            {"model_name": "mistral-large", "litellm_params": {"model": "mistral/mistral-large-latest"}},
            # two deployments of different models: which one answered is not known, no price
            {"model_name": "mixed", "litellm_params": {"model": "mistral/mistral-large-latest"}},
            {"model_name": "mixed", "litellm_params": {"model": "mistral/mistral-small-latest"}}]}
        self.assertEqual(routed_models(routes), {"mistral-large": "mistral/mistral-large-latest"})
        call = {"vendor": "mistral", "model": "mistral-large", "tokens_in": 1_000_000, "tokens_out": 0}
        with tempfile.TemporaryDirectory() as tmp:
            conn = db.connect(Path(tmp) / "t.sqlite")
            try:
                pricing.load(conn)
                self.assertIsNone(pricing.call_cost(call))  # its routes not read yet: no guess
                pricing.remember_aliases(conn, routed_models(routes))
                self.assertAlmostEqual(pricing.call_cost(call)["total"], 0.7)
                pricing.load(conn)  # kept: the gateway may no longer answer
                self.assertAlmostEqual(pricing.call_cost(call)["total"], 0.7)
            finally:
                pricing.remember_aliases(conn, {})
                pricing._aliases.clear()  # other tests start without it
                conn.close()


if __name__ == "__main__":
    unittest.main()
