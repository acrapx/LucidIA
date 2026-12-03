# The LiteLLM parser: a call that came in on its reverse listener becomes one LLMContract, vendor = the provider LiteLLM
# routed it to, what LiteLLM says of the call (model asked for, price, time added, retries...) in `gateway_*`.
# The flows are written from LiteLLM's documented response headers and the providers' own formats, NOT captured:
# tests/fixtures/litellm/README.md says what a recorded call must confirm. Run: .venv/bin/python -m unittest discover -s tests
import json
import unittest

from mitmproxy.http import Headers
from mitmproxy.proxy.mode_specs import ProxyMode
from mitmproxy.test import tflow, tutils

from lucidia.parsers import local_server
from lucidia.parsers.llm import LLM_PARSERS
from lucidia.parsers.llm.litellm import LiteLLMParser, api_format, vendor_of

PARSER = LiteLLMParser()
LITELLM_HEADERS = {
    "x-litellm-call-id": "call-1234", "x-litellm-model-id": "dep-abc", "x-litellm-model-group": "claude-haiku-4-5",
    "x-litellm-model-api-base": "https://api.anthropic.com", "x-litellm-version": "1.108.5",
    "x-litellm-response-cost": "0.00042", "x-litellm-overhead-duration-ms": "12.6", "x-litellm-response-duration-ms": "900.2",
    "x-litellm-attempted-retries": "1", "x-litellm-key-spend": "1.5",
}


def make_flow(path="/v1/messages", request=None, request_headers=None, status=200, response_headers=None, body=b"",
              through_gateway=True, content_type="application/json") -> object:
    """A reverse-listener flow as the capture addon marks it."""
    req = tutils.treq(host="127.0.0.1", port=4000, method=b"POST", path=path.encode(), content=json.dumps(request or {}).encode(),
                      headers=Headers([(k.encode(), v.encode()) for k, v in (request_headers or {}).items()]),
                      timestamp_start=1000.0, timestamp_end=1000.2)
    resp = tutils.tresp(status_code=status, content=body, timestamp_start=1000.5, timestamp_end=1001.5,
                        headers=Headers([(k.encode(), v.encode()) for k, v in {"content-type": content_type, **(response_headers or {})}.items()]))
    flow = tflow.tflow(req=req, resp=resp)
    flow.client_conn.proxy_mode = ProxyMode.parse("reverse:http://127.0.0.1:4000@127.0.0.1:9086")
    if through_gateway:
        flow.metadata[local_server.KEY] = local_server.LITELLM
    return flow


MESSAGE = {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-haiku-4-5-20251001",
           "content": [{"type": "text", "text": "hello"}],
           "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 20}}
ASKED = {"model": "claude-haiku-4-5", "max_tokens": 64, "messages": [{"role": "user", "content": "hi"}]}
SESSION = {"x-claude-code-session-id": "session-1", "x-litellm-api-key": "Bearer sk-AbCdEfGhIjKlMnOpQrStUv"}


class MatchesTest(unittest.TestCase):
    def test_inference_routes_on_its_listener(self):
        for path in ("/v1/messages", "/v1/messages?beta=true", "/v1/chat/completions", "/chat/completions", "/messages",
                     "/anthropic/v1/messages", "/openai/v1/chat/completions"):
            self.assertTrue(PARSER.matches(make_flow(path)), path)

    def test_its_other_routes_are_left(self):
        for path in ("/v1/messages/count_tokens", "/v1/models", "/health/liveliness", "/key/info", "/v1/embeddings",
                     "/v1/responses", "/ui/"):
            self.assertFalse(PARSER.matches(make_flow(path)), path)

    def test_only_its_own_listener(self):
        unmarked = make_flow(through_gateway=False)  # an unmarked reverse flow is the first server's
        self.assertEqual(local_server.local_server(unmarked), local_server.LLAMACPP)  # as before there were gateways
        self.assertIsNone(local_server.gateway(unmarked))
        self.assertFalse(PARSER.matches(unmarked))
        forward = make_flow()
        forward.client_conn.proxy_mode = ProxyMode.parse("regular")
        self.assertFalse(PARSER.matches(forward))

    def test_no_other_parser_takes_its_calls(self):
        flow = make_flow(request=ASKED, body=json.dumps(MESSAGE).encode())
        self.assertEqual([type(p).__name__ for p in LLM_PARSERS if p.matches(flow)], ["LiteLLMParser"])

    def test_the_gateway_is_not_a_local_server(self):
        flow = make_flow()
        self.assertEqual(local_server.gateway(flow), "litellm")
        self.assertIsNone(local_server.local_server(flow))  # so no server parser, no after-call reading, takes it

    def test_formats(self):
        self.assertEqual(api_format("/v1/messages?beta=true"), "anthropic_messages")
        self.assertEqual(api_format("/v1/chat/completions"), "openai_chat")
        self.assertIsNone(api_format("/v1/messages/count_tokens"))


class AnthropicFormatTest(unittest.TestCase):
    def test_a_claude_call(self):
        call = PARSER.parse(make_flow(request=ASKED, request_headers=SESSION, response_headers=LITELLM_HEADERS,
                                      body=json.dumps(MESSAGE).encode()))
        self.assertEqual((call.vendor, call.api_format), ("anthropic", "anthropic_messages"))  # who ran the model
        self.assertEqual((call.gateway, call.gateway_call_id), ("litellm", "call-1234"))
        self.assertEqual((call.gateway_model, call.model), ("claude-haiku-4-5", "claude-haiku-4-5-20251001"))  # asked, answered
        self.assertEqual((call.tokens_in, call.cache_read_tokens, call.cache_creation_tokens, call.tokens_out), (10, 100, 20, 5))
        self.assertEqual((call.session_id, call.session_source), ("session-1", "header"))  # the harness's own header, as direct
        self.assertEqual((call.gateway_cost, call.gateway_overhead_ms, call.gateway_retries), (0.00042, 13, 1))
        self.assertIsNone(call.gateway_fallbacks)
        self.assertIsNone(call.gateway_cache_hit)
        self.assertEqual(call.message_count, 1)
        self.assertEqual(call.request_id, "call-1234")  # no provider id in the answer: the gateway's
        self.assertEqual(call.gateway_detail, {
            "model_group": "claude-haiku-4-5", "model_id": "dep-abc", "api_base": "https://api.anthropic.com",
            "version": "1.108.5", "response_duration_ms": 900.2, "key_spend": 1.5})

    def test_a_streamed_claude_call(self):
        events = [
            {"type": "message_start", "message": {"id": "msg_1", "model": "claude-haiku-4-5-20251001",
                                                  "usage": {"input_tokens": 12, "cache_read_input_tokens": 50}}},
            {"type": "content_block_start", "content_block": {"type": "tool_use", "id": "toolu_1", "name": "Bash"}},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 7}},
        ]
        sse = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
        call = PARSER.parse(make_flow(request={**ASKED, "stream": True}, response_headers=LITELLM_HEADERS, body=sse,
                                      content_type="text/event-stream"))
        self.assertTrue(call.streamed)
        self.assertEqual((call.vendor, call.tokens_in, call.cache_read_tokens, call.tokens_out), ("anthropic", 12, 50, 7))
        self.assertEqual((call.tool_use_ids, call.tool_calls), (["toolu_1"], ["Bash"]))
        self.assertEqual(call.gateway_cost, 0.00042)

    def test_the_provider_request_id_wins(self):
        call = PARSER.parse(make_flow(request=ASKED, body=json.dumps(MESSAGE).encode(),
                                      response_headers={**LITELLM_HEADERS, "llm_provider-request-id": "req_011C"}))
        self.assertEqual(call.request_id, "req_011C")
        self.assertEqual(call.gateway_detail["provider_request_id"], "req_011C")

    def test_a_refusal(self):
        error = {"error": {"message": "Authentication Error, Invalid proxy server token passed", "type": "auth_error", "code": "401"}}
        call = PARSER.parse(make_flow(request=ASKED, status=401, body=json.dumps(error).encode()))
        self.assertEqual((call.status_code, call.gateway, call.tokens_in, call.tokens_out), (401, "litellm", None, None))
        self.assertEqual(call.vendor, "anthropic")  # nothing says otherwise: the model asked for does
        self.assertIsNone(call.gateway_call_id)


class ChatFormatTest(unittest.TestCase):
    CHAT = {"model": "mistral-small", "messages": [{"role": "user", "content": "dis bonjour"}]}

    def completion(self, **usage):
        return {"id": "chatcmpl-1", "object": "chat.completion", "model": "mistral-small-latest",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "bonjour"}, "finish_reason": "stop"}],
                "usage": usage}

    def test_mistral(self):
        body = self.completion(prompt_tokens=30, completion_tokens=8, prompt_tokens_details={"cached_tokens": 10},
                               completion_tokens_details={"reasoning_tokens": 3})
        call = PARSER.parse(make_flow("/v1/chat/completions", self.CHAT, body=json.dumps(body).encode(), response_headers={
            **LITELLM_HEADERS, "x-litellm-model-api-base": "https://api.mistral.ai/v1/"}))
        self.assertEqual((call.vendor, call.api_format), ("mistral", "openai_chat"))
        self.assertEqual((call.tokens_in, call.cache_read_tokens, call.tokens_out, call.thinking_tokens), (20, 10, 8, 3))
        self.assertEqual((call.gateway_model, call.model, call.request_id), ("mistral-small", "mistral-small-latest", "chatcmpl-1"))

    def test_claude_asked_in_the_openai_format(self):
        # LiteLLM gives an Anthropic model's cache counts as fields of usage of their own; prompt_tokens holds them all
        body = self.completion(prompt_tokens=150, completion_tokens=5, cache_read_input_tokens=100, cache_creation_input_tokens=20,
                               prompt_tokens_details={"cached_tokens": 100})
        call = PARSER.parse(make_flow("/v1/chat/completions", {**self.CHAT, "model": "claude-haiku-4-5"},
                                      body=json.dumps({**body, "model": "claude-haiku-4-5-20251001"}).encode(),
                                      response_headers=LITELLM_HEADERS))
        self.assertEqual((call.vendor, call.tokens_in, call.cache_read_tokens, call.cache_creation_tokens), ("anthropic", 30, 100, 20))

    def test_a_local_llama_server_behind_it(self):
        body = {**self.completion(prompt_tokens=12, completion_tokens=4), "model": "llama.cpp", "system_fingerprint": "b11046-60081bb2b"}
        call = PARSER.parse(make_flow("/v1/chat/completions", {**self.CHAT, "model": "llama.cpp"}, body=json.dumps(body).encode(),
                                      response_headers={"x-litellm-model-api-base": "http://host.docker.internal:8080/v1"}))
        self.assertEqual((call.vendor, call.tokens_in, call.tokens_out), ("llamacpp", 12, 4))

    def test_a_stream_with_its_usage_chunk(self):
        chunks = [
            {"id": "chatcmpl-2", "model": "mistral-small-latest", "choices": [{"delta": {"role": "assistant", "content": "bon"}}]},
            {"id": "chatcmpl-2", "model": "mistral-small-latest", "choices": [{"delta": {"content": "jour"}}]},
            {"id": "chatcmpl-2", "model": "mistral-small-latest", "choices": [],
             "usage": {"prompt_tokens": 9, "completion_tokens": 2, "cost": 0.0001}},
        ]
        sse = ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode()
        call = PARSER.parse(make_flow("/v1/chat/completions", {**self.CHAT, "stream": True}, body=sse, content_type="text/event-stream",
                                      response_headers={"x-litellm-model-api-base": "https://api.mistral.ai/v1"}))
        self.assertTrue(call.streamed)
        self.assertEqual((call.vendor, call.tokens_in, call.tokens_out), ("mistral", 9, 2))
        self.assertEqual(call.gateway_cost, 0.0001)  # no header on a stream: usage.cost, when LiteLLM puts it there

    def test_a_cache_hit_and_a_fallback(self):
        call = PARSER.parse(make_flow("/v1/chat/completions", self.CHAT, body=json.dumps(self.completion(prompt_tokens=1)).encode(),
                                      response_headers={"x-litellm-cache-key": "abc123", "x-litellm-attempted-fallbacks": "1",
                                                        "x-litellm-fallback-reason": "rate_limit:key", "x-ratelimit-remaining-tokens": "900"}))
        self.assertTrue(call.gateway_cache_hit)
        self.assertEqual(call.gateway_fallbacks, 1)
        self.assertEqual(call.gateway_detail, {"cache_key": "abc123", "fallback_reason": "rate_limit:key", "ratelimit": {"remaining-tokens": "900"}})

    def test_the_provider_is_not_known(self):
        call = PARSER.parse(make_flow("/v1/chat/completions", {**self.CHAT, "model": "my-alias"},
                                      body=json.dumps({**self.completion(prompt_tokens=1), "model": "my-alias"}).encode()))
        self.assertEqual(call.vendor, "litellm")  # shown as the gateway, not guessed


class VendorTest(unittest.TestCase):
    def test_from_the_address(self):
        self.assertEqual(vendor_of("https://api.anthropic.com/v1/messages", "x"), "anthropic")
        self.assertEqual(vendor_of("https://api.mistral.ai/v1/", "x"), "mistral")
        self.assertEqual(vendor_of("api.openai.com", None), "openai")
        self.assertEqual(vendor_of("https://my-resource.openai.azure.com/", None), "azure")
        self.assertEqual(vendor_of("https://bedrock-runtime.us-east-1.amazonaws.com", None), "bedrock")
        self.assertEqual(vendor_of("https://generativelanguage.googleapis.com", None), "google")

    def test_a_local_address_says_nothing_by_itself(self):
        self.assertIsNone(vendor_of("http://host.docker.internal:8080/v1", "llama.cpp"))
        self.assertEqual(vendor_of("http://host.docker.internal:8080/v1", "llama.cpp", "b11046-60081bb2b"), "llamacpp")
        self.assertEqual(vendor_of("http://192.168.1.20:11434/v1", None, "fp_ollama"), None)

    def test_a_public_ip_says_nothing_either_but_the_model_does(self):
        self.assertEqual(vendor_of("https://34.1.2.3/v1", "claude-opus-5"), "anthropic")

    def test_from_the_model(self):
        self.assertEqual(vendor_of(None, "claude-opus-5-5"), "anthropic")
        self.assertEqual(vendor_of(None, "mistral-small-latest"), "mistral")
        self.assertEqual(vendor_of(None, "gpt-5"), "openai")
        self.assertIsNone(vendor_of(None, "my-alias"))


if __name__ == "__main__":
    unittest.main()
