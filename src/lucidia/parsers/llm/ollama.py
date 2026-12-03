# Ollama parser. The calls come through Ollama's own reverse listener (parsers/local_server.py marks them). Only what
# Ollama reports is read, nothing is worked out from the model or the server: its counts, its durations, its cache
# count. Checked against the answers in tests/fixtures/ollama/ and the sources of the same version.
# Two families of routes, the same counts in both:
#   native   /api/chat (messages) and /api/generate (a prompt), one JSON object or NDJSON lines (the default: streamed),
#            the counts in the last object (done: true): prompt_eval_count, prompt_eval_cached_count, eval_count, and
#            the durations in nanoseconds (prompt_eval_duration, eval_duration).
#   /v1      /v1/chat/completions and /v1/completions (OpenAI-compatible): usage.prompt_tokens,
#            usage.prompt_tokens_details.cached_tokens, usage.completion_tokens, and `timings` (prompt_ms, predicted_ms).
#            A stream without stream_options.include_usage carries no counts at all.
# prompt_eval_count is the whole prompt, the tokens taken back from the cache included (v0.40.6: llama.cpp runner
# llm/llama_server.go promptEvalCount = cache_n + prompt_n, MLX runner mlxrunner/pipeline.go len(request.Tokens)):
# what the call computed is prompt_eval_count − prompt_eval_cached_count. Without a cached count (an older runner), the
# llama.cpp runner reports prompt_n alone: what it computed.
# Nothing is reported as written to the cache, and where the reuse stops in the prompt is not reported: no cache rule
# (UNREPORTED below), the pages show the counts only. Its other routes (/api/ps, /api/show, embeddings...):
# parsers/server/ollama.py.
from datetime import datetime, timezone

from mitmproxy.http import HTTPFlow

from ... import clients
from ..local_server import OLLAMA, local_server
from ...contract.cache_contract import CacheRule
from ...contract.context_contract import ContextSnapshot
from ...contract.llm_contract import LLMContract
from ._openai_compat import _block, context_snapshot as openai_snapshot, load_json, new_tool_results, read_response
from .llama import read_completion

NAME = "Ollama"  # how the pages name this provider (VENDOR_NAMES)
# Route -> api_format of the record.
ENDPOINTS = {"/api/chat": "ollama_chat", "/api/generate": "ollama_generate",
             "/v1/chat/completions": "openai_chat", "/v1/completions": "openai_completion"}

# The Ollama version this parser was last checked against (GET /api/version), and when.
CHECKED = {"version": "0.40.6", "on": "2026-11-04",
           "what": "native chat and generate, /v1 chat and text completions, streamed or not (fixtures and sources)"}


#### [cache_rule] ####
# Ollama reports how many tokens of the prompt it took back from the cache, not where they stop, nor what it keeps for
# the next call: no rule is applied to its calls, the blocks of a request are not split between read and computed.
UNREPORTED = CacheRule(
    id="unreported", name="not reported", stops="unreported", keeps="unreported", source="the provider",
    explain="The server reports how many tokens of the prompt it took back from its cache, not which ones, nor what it "
            "keeps for the next call: only the counts are shown.")


def cache_rule(call: dict) -> CacheRule:
    return UNREPORTED


#### [OllamaParser] ####
class OllamaParser:
    def matches(self, flow: HTTPFlow) -> bool:
        """A response of one of ENDPOINTS seen on Ollama's reverse listener."""
        return (flow.response is not None and local_server(flow) == OLLAMA
                and flow.request.path.split("?")[0] in ENDPOINTS)

    def parse(self, flow: HTTPFlow) -> LLMContract:
        req, resp = flow.request, flow.response
        api_format = ENDPOINTS[req.path.split("?")[0]]
        body = load_json(req.get_content())
        content_type = resp.headers.get("content-type", "")
        text = resp.get_text()
        if api_format in ("ollama_chat", "ollama_generate"):
            streamed = "ndjson" in content_type
            data = read_native(text, streamed)
            counts = _native_counts(data)
            calls = (data.get("message") or {}).get("tool_calls") or [] if api_format == "ollama_chat" else []
            tools = [_tool(c) for c in calls if isinstance(c, dict)]
        else:
            streamed = "text/event-stream" in content_type
            if api_format == "openai_chat":
                data, tools = read_response(text, streamed)
            else:
                data, tools = read_completion(text, streamed), []
            counts = _v1_counts(data)
        messages = body.get("messages") if isinstance(body.get("messages"), list) else None
        links = clients.wire_fields(req.path, {k.lower(): v for k, v in req.headers.items()}, body,
                                    {} if streamed else data)
        return LLMContract(
            vendor="ollama",
            api_format=api_format,
            raw_ref=flow.id,
            http_method=req.method,
            endpoint=req.path,
            status_code=resp.status_code,
            streamed=streamed,
            request_bytes=len(req.raw_content or b""),
            response_bytes=len(resp.raw_content or b""),
            started_at=datetime.fromtimestamp(req.timestamp_start, tz=timezone.utc),
            latency_ms=round((resp.timestamp_end - req.timestamp_start) * 1000) if resp.timestamp_end else None,
            prefill_ms=counts["prefill_ms"],
            generation_ms=counts["generation_ms"],
            **links,
            request_id=data.get("id") if isinstance(data.get("id"), str) else None,  # /v1 only: chatcmpl-…
            client_request_id=req.headers.get("x-client-request-id"),
            tool_use_ids=[t["id"] for t in tools if t["id"]],
            tool_result_ids=new_tool_results(messages or []),
            model=data.get("model") or body.get("model"),
            tokens_in=counts["computed"],
            tokens_out=counts["out"],
            cache_read_tokens=counts["cached"],
            cache_creation_tokens=None,  # not reported (not zero: Ollama says nothing of what it keeps)
            message_count=len(messages) if messages is not None else None,
            tool_calls=[t["name"] for t in tools],
        )


#### [counts] ####
def _native_counts(data: dict) -> dict:
    """The counts of a native answer, as reported. Without prompt_eval_count (an error, a stream cut short): none."""
    prompt, cached = _int(data.get("prompt_eval_count")), _int(data.get("prompt_eval_cached_count"))
    return {"computed": prompt - (cached or 0) if prompt is not None else None, "cached": cached,
            "out": _int(data.get("eval_count")),
            "prefill_ms": _ns_to_ms(data.get("prompt_eval_duration")), "generation_ms": _ns_to_ms(data.get("eval_duration"))}


def _v1_counts(data: dict) -> dict:
    """The counts of a /v1 answer: usage (prompt_tokens is the whole prompt, as prompt_eval_count), timings for the
    durations. A stream without include_usage: none."""
    usage, timings = data.get("usage") or {}, data.get("timings") or {}
    prompt = _int(usage.get("prompt_tokens"))
    cached = _int((usage.get("prompt_tokens_details") or {}).get("cached_tokens"))
    return {"computed": prompt - (cached or 0) if prompt is not None else None, "cached": cached,
            "out": _int(usage.get("completion_tokens")),
            "prefill_ms": _ms(timings.get("prompt_ms")), "generation_ms": _ms(timings.get("predicted_ms"))}


#### [read_native] ####
def read_native(text: str | None, streamed: bool) -> dict:
    """A native answer as one object: a stream of NDJSON lines folded (the text, thinking and tool calls of every
    line, the other fields from the lines that carry them: the counts come in the last one). /api/chat: in `message`;
    /api/generate: in `response` and `thinking`."""
    if not streamed:
        return load_json(text)
    data, message, calls = {}, {}, []
    response, thinking = None, None
    for line in (text or "").splitlines():
        chunk = load_json(line)
        if not chunk:
            continue
        m = chunk.get("message")
        if isinstance(m, dict):
            for key in ("content", "thinking"):
                if isinstance(m.get(key), str):
                    message[key] = message.get(key, "") + m[key]
            message.setdefault("role", m.get("role"))
            calls += [c for c in m.get("tool_calls") or [] if isinstance(c, dict)]
        if isinstance(chunk.get("response"), str):
            response = (response or "") + chunk["response"]
        if isinstance(chunk.get("thinking"), str):
            thinking = (thinking or "") + chunk["thinking"]
        data.update({k: v for k, v in chunk.items() if k not in ("message", "response", "thinking") and v is not None})
    if message or calls:
        data["message"] = {**message, **({"tool_calls": calls} if calls else {})}
    if response is not None:
        data["response"] = response
    if thinking is not None:
        data["thinking"] = thinking
    return data


def _tool(call: dict) -> dict:
    return {"name": (call.get("function") or {}).get("name"), "id": call.get("id")}


#### [readers] ####
def _as_openai(m: dict) -> dict:
    """A native message in the shape the OpenAI-compatible readers know: thinking as reasoning_content, the tool
    that answered as name. Images: kept as a count (their bytes are not shown)."""
    out = {k: v for k, v in m.items() if k not in ("thinking", "tool_name", "images")}
    if m.get("thinking"):
        out["reasoning_content"] = m["thinking"]
    if m.get("tool_name"):
        out["name"] = m["tool_name"]
    if m.get("images"):
        out["content"] = [{"type": "text", "text": m.get("content") or ""},
                          *({"type": "image"} for _ in m["images"])]
    return out


def chat_context(body: dict) -> ContextSnapshot | None:
    """/api/chat request -> normalized context: its messages and tools, as a chat completion's."""
    if not isinstance(body.get("messages"), list):
        return None
    messages = [_as_openai(m) for m in body["messages"] if isinstance(m, dict)]
    return openai_snapshot({**body, "messages": messages})


def generate_context(body: dict) -> ContextSnapshot | None:
    """/api/generate request -> its system prompt (when the request gives one) and its prompt. `raw`: the prompt as
    the model reads it, no template."""
    prompt = body.get("prompt")
    if not isinstance(prompt, str):
        return None
    system = [_block("system", 0, {"role": "system", "content": body["system"]}, "system")] \
        if isinstance(body.get("system"), str) and body["system"] else []
    if body.get("suffix"):
        prompt = f"{prompt}<fill here>{body['suffix']}"
    return ContextSnapshot(system=system, tools=[], messages=[_block("messages", 0, {"role": "user", "content": prompt}, "prompt")])




#### [helpers] ####
def _int(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _ns_to_ms(value) -> int | None:
    return round(value / 1_000_000) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _ms(value) -> int | None:
    return round(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


#### [integration] ####
from ...contract.integration_contract import Integration  # noqa: E402  (the card reads CHECKED above)

INTEGRATION = Integration(
    id="ollama", name=NAME, category="provider", status="partial",
    summary="Local Ollama: native and OpenAI-compatible calls, through its own reverse listener.",
    captures=(
        "Native chat and generate",
        "OpenAI-compatible calls",
        "Tokens computed, from cache",
        "Prefill and generation time",
        "Tool calls, thinking",
    ),
    connect=(
        "Ollama on :{ollama_target_port}",
        "Client: `OLLAMA_HOST=127.0.0.1:{ollama_port}`",
    ),
    limits=(
        "No price",
        "Cache: counts only",
        "/v1 stream: needs `include_usage`",
        "Not read: `/v1/messages`, `/v1/responses`",
        "Cloud models: seen as local",
    ),
    code=("parsers/llm/ollama.py", "parsers/local_server.py"),
    checked=CHECKED, seen=("provider", "ollama"), version="ollama", logo="ollama.png",
    # the version it gave last (GET /api/version, asked by a harness or by LucidIA after a call)
    version_from={"server": "ollama", "field": "version", "where": "its /api/version"},
)
