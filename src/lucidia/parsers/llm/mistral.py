# Mistral parser: the calls a harness sends straight to Mistral's API (api.mistral.ai, codestral.mistral.ai), seen by
# the forward listener. Through a gateway, the gateway's parser reads them (parsers/llm/litellm.py names Mistral as the
# vendor); the prices, the cache rule and the name below serve both.
# Read on 2026-11-18 in Mistral's OpenAPI document (docs.mistral.ai/openapi.yaml) and its pages on prompt caching,
# reasoning and pricing, not yet against a recorded call (no harness here talks to Mistral directly):
#   /v1/chat/completions, /v1/agents/completions   chat completions (an agent: agent_id in place of model)
#   /v1/fim/completions                            fill-in-the-middle: a prompt and a suffix, answered as a chat completion
#   POST /v1/conversations[/{id}[/restart]]        Conversations API: the history is kept by Mistral, a request carries
#                                                  its new `inputs` only; the answer is `outputs` (entries) and `usage`
# usage: prompt_tokens (the cached part included), completion_tokens, and prompt_tokens_details.cached_tokens when part
# of the prompt was taken back from the cache. A stream (data: lines, ended by [DONE]) carries usage in its last chunk,
# with no option to ask for it. Reasoning: the assistant's content is a list of chunks, a `thinking` chunk (itself a
# list of text chunks) then text; in a stream, delta.content is such a list until the answer starts. No reasoning token
# count is given. Nothing is reported as written to the cache. Rate-limit and request-id headers are not documented:
# the remaining tokens and requests are read when a response carries x-ratelimit-remaining-* headers.
import re
from datetime import datetime, timezone

from mitmproxy.http import HTTPFlow

from ... import clients
from ...contract.cache_contract import CacheRule
from ...contract.context_contract import ContextSnapshot
from ...contract.llm_contract import LLMContract
from ._openai_compat import context_snapshot as openai_snapshot, load_json, new_tool_results, read_response

NAME = "Mistral API"  # how the pages name this provider (VENDOR_NAMES)
HOSTS = ("api.mistral.ai", "codestral.mistral.ai")
# Route -> api_format of the record (POST only: a GET of a conversation reads its history, it calls no model).
ROUTES = ((re.compile(r"/v1/(chat|agents)/completions"), "openai_chat"),
          (re.compile(r"/v1/fim/completions"), "mistral_fim"),
          (re.compile(r"/v1/conversations(/[^/]+(/restart)?)?"), "mistral_conversation"))

# What this parser was last checked against, and when. Mistral's answers say no version: the API's own (v1) is shown.
CHECKED = {"version": "v1", "on": "2026-11-18", "label": "API v1",
           "what": "chat, agents and FIM completions, Conversations API, streamed or not (OpenAPI document and docs, "
                   "no recorded call yet)"}

# The price list, $ per million tokens (docs.mistral.ai/inference/pricing, read on 2026-11-18, the page has no date),
# by model id prefix, the longest that matches wins. Cached input is billed at its own price (a tenth of the input);
# nothing is billed for writing to the cache: a write is priced as input. Only the ids the docs give, and the -latest
# aliases of the models in the table: an older model of the same family has other prices, so it has none here.
PRICES_URL = "https://docs.mistral.ai/inference/pricing"
PRICES_CHECKED = "2026-11-18"


def _price(model, name, base, read, out):
    return {"model": model, "name": name, "input": base, "cache_write": base, "cache_write_1h": base, "cache_read": read, "output": out}


PRICES = [
    _price("mistral-large-latest", "Mistral Large 4", 0.7, 0.07, 2.1),
    _price("mistral-large-4", "Mistral Large 4", 0.7, 0.07, 2.1),
    _price("mistral-small-latest", "Mistral Small 4", 0.15, 0.015, 0.6),
    _price("mistral-small-2603", "Mistral Small 4", 0.15, 0.015, 0.6),
    _price("ministral-14b-latest", "Ministral 3 14B", 0.2, 0.02, 0.2),
    _price("ministral-8b-latest", "Ministral 3 8B", 0.15, 0.015, 0.15),
    _price("ministral-3b-latest", "Ministral 3 3B", 0.1, 0.01, 0.1),
    _price("codestral-latest", "Codestral 25.08", 0.3, 0.03, 0.9),
    _price("codestral-2508", "Codestral 25.08", 0.3, 0.03, 0.9),
    # The ids Mistral's own coding agent asks for, priced in its model table (mistral-vibe 3.1.3,
    # vibe/core/config/vibe_schema.py and vibe/core/llm/utility_completion.py, read on 2026-11-18): Medium 3.5 under its
    # agent alias and the alias the API's model catalog gives it, and its fast model for side calls (no cached price:
    # billed as input).
    _price("mistral-vibe-cli-latest", "Mistral Medium 3.5", 1.5, 0.15, 7.5),
    _price("mistral-medium-latest", "Mistral Medium 3.5", 1.5, 0.15, 7.5),
    _price("mistral-vibe-cli-fast", "Mistral Small (agent fast model)", 0.1, 0.1, 0.3),
]

# Context window by model id prefix: what a model card states (Medium 3.5: 256k), then the windows of the same model
# table and of the API's model catalog (max_context_length, 2026-11-18).
CONTEXT_WINDOWS = {"mistral-medium-3-5": 256_000, "mistral-vibe-cli-latest": 262_144, "mistral-medium-latest": 262_144,
                   "mistral-large-4": 1_048_576}


#### [cache_rule] ####
# How Mistral's prompt cache reuses an earlier call (docs.mistral.ai, prompt caching, 2026-11-18): the API takes back
# the longest start a prompt shares with one it still holds, in blocks of 64 tokens; `prompt_cache_key` in the request
# raises the chance of a hit, never guarantees one. Nothing is reported as written.
CACHE_RULE = CacheRule(
    id="blocks64", name="shared start, 64-token blocks", stops="token", keeps="all", source="the provider",
    explain="The API takes back the longest start a prompt shares with an earlier one it still holds, in blocks of 64 "
            "tokens. A prompt_cache_key in the request raises the chance of a hit. Nothing is reported as written.")


def cache_rule(call: dict) -> CacheRule:
    return CACHE_RULE


#### [MistralParser] ####
class MistralParser:
    def matches(self, flow: HTTPFlow) -> bool:
        """A POST to one of ROUTES on Mistral's hosts (its other routes, models, files, batch: not stored)."""
        return (flow.response is not None and flow.request.method == "POST"
                and flow.request.pretty_host in HOSTS and api_format(flow.request.path) is not None)

    def parse(self, flow: HTTPFlow) -> LLMContract:
        req, resp = flow.request, flow.response
        fmt = api_format(req.path)
        body = load_json(req.get_content())
        streamed = "text/event-stream" in resp.headers.get("content-type", "")
        if fmt == "mistral_conversation":
            data, tools, usage = read_conversation(resp.get_text(), streamed)
            inputs = body.get("inputs")
            messages = inputs if isinstance(inputs, list) else [inputs] if isinstance(inputs, str) else None
            answered = new_tool_results(_conversation_messages(messages or []))
        else:
            data, tools = read_response(resp.get_text(), streamed)
            usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            messages = body.get("messages") if isinstance(body.get("messages"), list) else None
            if fmt == "mistral_fim":
                messages = [m for m in (body.get("prompt"), body.get("suffix")) if isinstance(m, str) and m]
            answered = new_tool_results(messages or []) if fmt == "openai_chat" else []
        details = usage.get("prompt_tokens_details") if isinstance(usage.get("prompt_tokens_details"), dict) else {}
        read = _int(details.get("cached_tokens"))
        prompt = _int(usage.get("prompt_tokens"))
        headers = {k.lower(): v for k, v in resp.headers.items()}
        links = clients.wire_fields(req.path, {k.lower(): v for k, v in req.headers.items()}, body, {} if streamed else data)
        return LLMContract(
            vendor="mistral", api_format=fmt, raw_ref=flow.id, http_method=req.method, endpoint=req.path,
            status_code=resp.status_code, streamed=streamed,
            request_bytes=len(req.raw_content or b""), response_bytes=len(resp.raw_content or b""),
            started_at=datetime.fromtimestamp(req.timestamp_start, tz=timezone.utc),
            latency_ms=round((resp.timestamp_end - req.timestamp_start) * 1000) if resp.timestamp_end else None,
            **links,
            request_id=(data.get("id") if isinstance(data.get("id"), str) else None)
            or headers.get("mistral-correlation-id") or headers.get("x-request-id"),
            client_request_id=req.headers.get("x-client-request-id"),
            tool_use_ids=[t["id"] for t in tools if t.get("id")], tool_result_ids=answered,
            model=data.get("model") or body.get("model") or body.get("agent_id"),
            tokens_in=prompt - (read or 0) if prompt is not None else None,
            tokens_out=_int(usage.get("completion_tokens")),
            cache_read_tokens=read,
            message_count=len(messages) if messages is not None else None,
            tool_calls=[t["name"] for t in tools if t.get("name")],
            ratelimit_tokens_remaining=_limit(headers, "tokens"),
            ratelimit_requests_remaining=_limit(headers, "req"),
        )


def api_format(path: str) -> str | None:
    """The api_format of an inference route of Mistral, None for any other route."""
    path = path.split("?")[0]
    return next((fmt for pattern, fmt in ROUTES if pattern.fullmatch(path)), None)


#### [conversations] ####
def read_conversation(text: str | None, streamed: bool) -> tuple[dict, list[dict], dict]:
    """A Conversations API answer -> ({id, model}, its tool calls as {name, id}, usage). Not streamed: one object with
    `outputs` (entries: message.output, function.call, tool.execution...) and `usage`. Streamed: events, the entries
    in pieces (message.output.delta, function.call.delta), usage in conversation.response.done."""
    if not streamed:
        data = load_json(text)
        entries = [e for e in data.get("outputs") or [] if isinstance(e, dict)]
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    else:
        entries, usage, data = [], {}, {}
        for line in (text or "").splitlines():
            if not line.startswith("data:"):
                continue
            event = load_json(line[5:])
            kind = event.get("type")
            if kind == "conversation.response.started":
                data["conversation_id"] = event.get("conversation_id")
            elif kind == "conversation.response.done" and isinstance(event.get("usage"), dict):
                usage = event["usage"]
            elif kind in ("message.output.delta", "function.call.delta"):
                entries.append({**event, "type": kind.removesuffix(".delta")})
    model = next((e.get("model") for e in entries if e.get("model")), None)
    calls: dict[str, dict] = {}
    for e in entries:
        if e.get("type") == "function.call":
            key = e.get("tool_call_id") or e.get("id") or str(len(calls))
            calls.setdefault(key, {"name": e.get("name"), "id": e.get("tool_call_id")})
    return {"id": None, "model": model, "conversation_id": data.get("conversation_id")}, list(calls.values()), usage


def _conversation_messages(inputs: list) -> list[dict]:
    """The inputs of a conversation request as chat messages (role, content), a tool result as a tool message."""
    out = []
    for i in inputs:
        if isinstance(i, str):
            out.append({"role": "user", "content": i})
        elif isinstance(i, dict) and i.get("type") == "function.result":
            out.append({"role": "tool", "tool_call_id": i.get("tool_call_id"), "content": i.get("result")})
        elif isinstance(i, dict):
            out.append({"role": i.get("role") or "user", "content": i.get("content")})
    return out


def conversation_context(body: dict) -> ContextSnapshot | None:
    """A Conversations request -> normalized context: `instructions` as the system prompt, `tools`, and its `inputs`
    (the new turn only: the rest of the history is kept by Mistral, not sent)."""
    inputs = body.get("inputs")
    if not isinstance(inputs, (list, str)):
        return None
    system = [{"role": "system", "content": body["instructions"]}] if isinstance(body.get("instructions"), str) else []
    return openai_snapshot({"messages": system + _conversation_messages(inputs if isinstance(inputs, list) else [inputs]),
                            "tools": body.get("tools") or []})


def fim_context(body: dict) -> ContextSnapshot | None:
    """A fill-in-the-middle request -> normalized context: the prompt (the code before) and the suffix (the code after)."""
    if not isinstance(body.get("prompt"), str):
        return None
    parts = [{"role": "prompt", "content": body["prompt"]}]
    if isinstance(body.get("suffix"), str) and body["suffix"]:
        parts.append({"role": "suffix", "content": body["suffix"]})
    return openai_snapshot({"messages": parts})


#### [helpers] ####
def _limit(headers: dict[str, str], what: str) -> int | None:
    """Remaining tokens or requests, from the first x-ratelimit-remaining-<what>* header the response carries (the
    per-minute one first)."""
    names = sorted((n for n in headers if n.startswith(f"x-ratelimit-remaining-{what}")), key=lambda n: "minute" not in n)
    return next((v for v in (_int(headers[n]) for n in names) if v is not None), None)


def _int(value) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value) if value is not None and float(value) == int(float(value)) else None
    except (TypeError, ValueError):
        return None


#### [integration] ####
from ...contract.integration_contract import Integration  # noqa: E402  (the card reads CHECKED above)

INTEGRATION = Integration(
    id="mistral", name=NAME, category="provider", status="partial",
    summary="Mistral's API, through the forward proxy (or a gateway).",
    captures=(
        "Chat, agents and FIM completions",
        "Conversations API",
        "Tokens computed, from cache",
        "Latency, model, price",
        "Tool calls, thinking",
    ),
    connect=(
        "`HTTPS_PROXY=http://127.0.0.1:{forward_port}`",
    ),
    limits=(
        "No recorded call yet",
        "Quota headers: not documented",
        "No reasoning token count",
        "Not read: `/v1/responses`, embeddings, OCR",
        "Context window: Medium 3.5 and Large 4 only",
    ),
    code=("parsers/llm/mistral.py", "parsers/llm/_openai_compat.py", "pricing.py"),
    checked=CHECKED, seen=("provider", "mistral"), logo="mistral.svg",
)
