# LiteLLM parser. LiteLLM is a gateway: it sits between a harness and the provider that runs the model, and routes the
# call (an alias to a deployment, retries, fallbacks, its own cache, its own price list). Its calls come through its
# own reverse listener (parsers/local_server.py marks them): the record is the harness's leg, what the harness sent
# LiteLLM and what LiteLLM answered. LiteLLM's calls to the providers are not seen; what it says of them is in its
# response headers (x-litellm-*, kept in `gateway_detail`).
# Two families of routes, read as the provider's own parser reads them, so the harness's session, the tokens, the cache
# counts and the prices work as they do without it:
#   /v1/messages          Anthropic format (what Claude Code speaks): the Anthropic parser reads it, whoever runs the model.
#   /v1/chat/completions  OpenAI format: usage.prompt_tokens (the cached part included), prompt_tokens_details.cached_tokens,
#                         and for an Anthropic model LiteLLM's cache_creation_input_tokens / cache_read_input_tokens.
# `vendor` stays who ran the model (the provider the call was routed to), found from what LiteLLM says of the deployment
# (x-litellm-model-api-base), else from the model that answered; "litellm" when none of them tells.
# Checked against the documentation of the response headers and the proxy's own routes, not yet against recorded calls
# (tests/fixtures/litellm/README.md says which fixtures are captured and which are written from the documentation).
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from mitmproxy.http import HTTPFlow

from ... import clients
from ...contract.llm_contract import LLMContract
from ..local_server import LITELLM, gateway
from ._openai_compat import load_json, new_tool_results, read_response
from .anthropic import AnthropicParser

NAME = "LiteLLM"  # how the pages name this gateway
# Route -> api_format of the record. The pass-through routes (/anthropic/..., /openai/...) carry the provider's own format.
ROUTES = ((re.compile(r"(/anthropic)?(/v1)?/messages"), "anthropic_messages"),
          (re.compile(r"(/openai)?(/v1)?/chat/completions"), "openai_chat"))

# The LiteLLM version this parser was last checked against, and when (the version the proxy running here reports).
CHECKED = {"version": "1.108.5", "on": "2026-11-12",
           "what": "the response headers and routes the documentation and the running proxy name (no recorded call yet)"}

# What each field of `gateway_detail` is, for the pages (the keys of the dict below, in the order they are shown).
DETAIL_LABELS = {
    "model_group": "model group", "model_id": "deployment", "api_base": "provider address", "version": "gateway version",
    "provider_request_id": "provider's request id", "response_duration_ms": "its whole time (ms)", "max_retries": "retries allowed",
    "fallback_reason": "why it fell back", "cache_key": "cache key", "key_spend": "spent by the key ($)", "tags": "request tags",
    "cost_input": "input cost ($)", "cost_output": "output cost ($)", "cost_cache_read": "cache read cost ($)",
    "cost_cache_creation": "cache write cost ($)", "cost_reasoning": "reasoning cost ($)", "cost_tool_usage": "tools cost ($)",
    "ratelimit": "rate limits",
}
# Response headers kept as they are: detail key -> (header, how to read it).
_TEXT, _NUMBER = str, float
HEADERS = {
    "model_group": ("x-litellm-model-group", _TEXT), "model_id": ("x-litellm-model-id", _TEXT),
    "api_base": ("x-litellm-model-api-base", _TEXT), "version": ("x-litellm-version", _TEXT),
    "response_duration_ms": ("x-litellm-response-duration-ms", _NUMBER), "max_retries": ("x-litellm-max-retries", _NUMBER),
    "fallback_reason": ("x-litellm-fallback-reason", _TEXT), "cache_key": ("x-litellm-cache-key", _TEXT),
    "key_spend": ("x-litellm-key-spend", _NUMBER),
    "cost_input": ("x-litellm-response-cost-input", _NUMBER), "cost_output": ("x-litellm-response-cost-output", _NUMBER),
    "cost_cache_read": ("x-litellm-response-cost-cache-read", _NUMBER),
    "cost_cache_creation": ("x-litellm-response-cost-cache-creation", _NUMBER),
    "cost_reasoning": ("x-litellm-response-cost-reasoning", _NUMBER), "cost_tool_usage": ("x-litellm-response-cost-tool-usage", _NUMBER),
}
RATELIMITS = ("x-ratelimit-remaining-requests", "x-ratelimit-remaining-tokens", "x-ratelimit-limit-requests",
              "x-ratelimit-limit-tokens")

# Who a provider is, from the host of the address LiteLLM reached (the second-level name, unless listed here).
API_HOSTS = {"googleapis": "google", "amazonaws": "bedrock", "x": "xai"}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal", "host.containers.internal"}
PRIVATE_IP = re.compile(r"(10|127|192\.168|172\.(1[6-9]|2\d|3[01]))(\.\d+){1,3}")
ANY_IP = re.compile(r"\d+(\.\d+){3}|[0-9a-f]*:[0-9a-f:]*")
# Who a provider is, from the model that answered (a prefix), when the address says nothing.
MODEL_PREFIXES = (("claude-", "anthropic"), ("mistral-", "mistral"), ("open-mistral", "mistral"), ("codestral", "mistral"),
                  ("ministral", "mistral"), ("pixtral", "mistral"), ("magistral", "mistral"), ("devstral", "mistral"),
                  ("voxtral", "mistral"), ("gpt-", "openai"), ("chatgpt", "openai"), ("o1", "openai"),
                  ("o3", "openai"), ("o4-", "openai"), ("gemini", "google"), ("deepseek", "deepseek"), ("grok", "xai"))


#### [vendor] ####
def vendor_of(api_base: str | None, model: str | None, fingerprint: str | None = None) -> str | None:
    """The provider LiteLLM routed a call to (the value of LLMContract.vendor), from the address of the deployment it
    reached, else from the model that answered. A local server has no name in its address: llama-server says its build in
    `system_fingerprint` ("b11046-60081bb2b"). None when nothing tells."""
    host = (urlparse(api_base if "//" in (api_base or "") else f"//{api_base or ''}").hostname or "").lower()
    local = host in LOCAL_HOSTS or bool(PRIVATE_IP.fullmatch(host))
    if host and not local and not ANY_IP.fullmatch(host):
        labels = host.split(".")
        name = labels[-2] if len(labels) > 1 else labels[0]
        return API_HOSTS.get(name, name)
    if local and fingerprint and re.match(r"b\d+(-|$)", fingerprint):
        return "llamacpp"
    for prefix, vendor in MODEL_PREFIXES:
        if (model or "").lower().startswith(prefix):
            return vendor
    return None


#### [LiteLLMParser] ####
class LiteLLMParser:
    anthropic = AnthropicParser()

    def matches(self, flow: HTTPFlow) -> bool:
        """An inference call seen on LiteLLM's reverse listener (its other routes, models, keys, health: not stored)."""
        return flow.response is not None and gateway(flow) == LITELLM and api_format(flow.request.path) is not None

    def parse(self, flow: HTTPFlow) -> LLMContract:
        fmt = api_format(flow.request.path)
        body = load_json(flow.request.get_content())
        if fmt == "anthropic_messages":
            call = self.anthropic.parse(flow)  # the same reading as the provider's own parser: it does not look at the host
            data: dict = {}
        else:
            call, data = _chat(flow, body)
        _route(call, flow, body, data)
        return call


def api_format(path: str) -> str | None:
    """The api_format of an inference route of LiteLLM, None for any other route."""
    path = path.split("?")[0]
    return next((fmt for pattern, fmt in ROUTES if pattern.fullmatch(path)), None)


#### [chat] ####
def _chat(flow: HTTPFlow, body: dict) -> tuple[LLMContract, dict]:
    """A chat completion (OpenAI format): the record, and the response as one object (a stream folded)."""
    req, resp = flow.request, flow.response
    streamed = "text/event-stream" in resp.headers.get("content-type", "")
    data, tools = read_response(resp.get_text(), streamed)
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    details = usage.get("prompt_tokens_details") if isinstance(usage.get("prompt_tokens_details"), dict) else {}
    out_details = usage.get("completion_tokens_details") if isinstance(usage.get("completion_tokens_details"), dict) else {}
    # prompt_tokens counts the cached part too; for an Anthropic model LiteLLM adds what was written to the cache and
    # what was read from it as fields of usage of their own.
    read = _int(usage.get("cache_read_input_tokens"))
    read = _int(details.get("cached_tokens")) if read is None else read
    written = _int(usage.get("cache_creation_input_tokens"))
    prompt = _int(usage.get("prompt_tokens"))
    uncached = prompt - (read or 0) - (written or 0) if prompt is not None else None
    messages = body.get("messages") if isinstance(body.get("messages"), list) else None
    links = clients.wire_fields(req.path, {k.lower(): v for k, v in req.headers.items()}, body, {} if streamed else data)
    call = LLMContract(
        vendor=LITELLM, api_format="openai_chat", raw_ref=flow.id, http_method=req.method, endpoint=req.path,
        status_code=resp.status_code, streamed=streamed,
        request_bytes=len(req.raw_content or b""), response_bytes=len(resp.raw_content or b""),
        started_at=datetime.fromtimestamp(req.timestamp_start, tz=timezone.utc),
        latency_ms=round((resp.timestamp_end - req.timestamp_start) * 1000) if resp.timestamp_end else None,
        **links,
        request_id=data.get("id") if isinstance(data.get("id"), str) else None,
        client_request_id=req.headers.get("x-client-request-id"),
        tool_use_ids=[t["id"] for t in tools if t["id"]], tool_result_ids=new_tool_results(messages or []),
        model=data.get("model") or body.get("model"),
        tokens_in=uncached, tokens_out=_int(usage.get("completion_tokens")),
        thinking_tokens=_int(out_details.get("reasoning_tokens")),
        cache_read_tokens=read, cache_creation_tokens=written,
        message_count=len(messages) if messages is not None else None, tool_calls=[t["name"] for t in tools],
    )
    return call, data


#### [route] ####
def _route(call: LLMContract, flow: HTTPFlow, body: dict, data: dict) -> None:
    """What LiteLLM says of the call, written into its record: the model asked for, the provider reached, what it
    cost, the time it added, the retries and fallbacks, its cache."""
    headers = {k.lower(): v for k, v in flow.response.headers.items()}
    detail = {}
    for key, (name, kind) in HEADERS.items():
        value = headers.get(name)
        if value is None or value == "":
            continue
        number = _num(value) if kind is _NUMBER else None
        if kind is _TEXT:
            detail[key] = value
        elif number is not None:
            detail[key] = int(number) if number == int(number) else number  # 2, not 2.0
    limits = {name.removeprefix("x-ratelimit-"): headers[name] for name in RATELIMITS if headers.get(name)}
    if limits:
        detail["ratelimit"] = limits
    provider_id = headers.get("llm_provider-request-id") or headers.get("llm_provider-x-request-id")
    if provider_id:
        detail["provider_request_id"] = provider_id
    if tags := flow.request.headers.get("x-litellm-tags"):
        detail["tags"] = tags
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    cost = _num(headers.get("x-litellm-response-cost"))
    call.gateway = LITELLM
    call.gateway_call_id = headers.get("x-litellm-call-id")
    call.gateway_model = body.get("model") if isinstance(body.get("model"), str) else None
    call.gateway_cost = cost if cost is not None else _num(usage.get("cost"))  # a stream: only when LiteLLM puts it in usage
    overhead = _num(headers.get("x-litellm-overhead-duration-ms"))
    call.gateway_overhead_ms = round(overhead) if overhead is not None else None
    call.gateway_retries = _int(headers.get("x-litellm-attempted-retries"))
    call.gateway_fallbacks = _int(headers.get("x-litellm-attempted-fallbacks"))
    call.gateway_cache_hit = True if headers.get("x-litellm-cache-key") else None  # the marker of a response served from its cache
    call.gateway_detail = detail
    # The provider that ran the model: what the call is counted under (its prices, its cache rule, its context window).
    call.vendor = vendor_of(detail.get("api_base"), call.model, data.get("system_fingerprint")) or LITELLM
    if call.request_id is None:
        call.request_id = provider_id or call.gateway_call_id


#### [helpers] ####
def _int(value) -> int | None:
    """A whole number from a number or its text ("2", "2.0"); None for anything else (a boolean is not one)."""
    number = _num(value)
    return int(number) if number is not None and number == int(number) else None


def _num(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and number not in (float("inf"), float("-inf")) else None  # not NaN, not infinite


#### [integration] ####
from ...contract.integration_contract import Integration  # noqa: E402  (the card reads CHECKED above)

INTEGRATION = Integration(
    id="litellm", name=NAME, category="gateway", status="partial",
    summary="Gateway between a harness and its provider: seen through its own reverse listener.",
    captures=(
        "The call as sent and as answered",
        "Model asked for, model that answered",
        "Provider reached, retries, fallbacks",
        "Price it reports, time it adds",
        "Its call id, cache key, key spend",
        "Who calls it, from its logs (admin key)",
    ),
    connect=(
        "LiteLLM on :{litellm_target_port}",
        "Harness: `ANTHROPIC_BASE_URL` on :{litellm_port}",
        "Or settings, Harnesses: via LiteLLM",
    ),
    limits=(
        "Its calls to the providers: not seen",
        "Not read: `/v1/responses`, embeddings",
        "Price of a stream: only if it sends it",
        "Cache hit: its cache-key header",
        "Not checked against a recorded call yet",
    ),
    code=("parsers/llm/litellm.py", "parsers/local_server.py", "capture/stack/gateways.py"),
    checked=CHECKED, seen=("gateway", "litellm"), version="litellm", logo="litellm.png",
    # the version it reports in each answer (x-litellm-version)
    version_from={"gateway": "litellm", "response_header": "x-litellm-version"},
)
