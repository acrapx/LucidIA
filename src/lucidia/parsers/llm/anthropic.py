import hashlib
import json
import re
from datetime import datetime, timezone

from mitmproxy.http import HTTPFlow

from ... import clients
from ...contract.cache_contract import CacheRule
from ...contract.context_contract import ContextBlock, ContextPart, ContextSnapshot
from ...contract.llm_contract import LLMContract

HOST = "api.anthropic.com"

# How this API's prompt cache reuses an earlier call (contract/cache_contract.py, applied by analysis/cache.py): the
# client marks blocks with cache_control, the API keeps the prompt up to the last mark (written, 5 min or 1 h) and
# computes the rest without keeping it; a later call takes back a marked start it still holds. Same for every model.
CACHE_RULE = CacheRule(
    id="markers", name="cache marks placed by the harness", stops="marker", keeps="marked", source="the provider",
    explain="The client marks blocks of its request: the API keeps the prompt up to the last mark (5 min or 1 h) "
            "and a later call takes back a marked start it still holds. Past the last mark, nothing is kept.")


def cache_rule(call: dict) -> CacheRule:
    return CACHE_RULE
ENDPOINTS: list[str | re.Pattern] = ["/v1/messages",re.compile(r"/.*")]

# What this parser was last checked against, and when: the API version the requests ask for (anthropic-version
# header) and the betas they turn on (anthropic-beta). A newer version or a beta not listed here is flagged
# (analysis/versions.py): check the parser (a beta may change the body or the stream), then update this.
# The provider's price list, in $ per million tokens, matched on the longest model id prefix: the one shipped with
# LucidIA, until System › Prices reads the provider's page again (fetch_prices, pricing.py). A tier ("above"): a
# request whose prompt (input + cache read + cache write) is over `tokens` pays its prices, the whole request. On a
# subscription these are what the same traffic would cost through the API.
NAME = "Anthropic API"  # how the pages name this provider (VENDOR_NAMES)
PRICES_URL = "https://platform.claude.com/docs/en/about-claude/pricing.md"
PRICES_CHECKED = "2026-10-30"


def _price(model, name, base, w5, w1h, read, out, above=None):
    row = {"model": model, "name": name, "input": base, "cache_write": w5, "cache_write_1h": w1h, "cache_read": read, "output": out}
    return row | ({"above": above} if above else {})


PRICES = [
    _price("claude-fable-5-1", "Claude Fable 5.1", 10, 12.5, 20, 0.25, 50),
    _price("claude-mythos-5-1", "Claude Mythos 5.1", 10, 12.5, 20, 0.25, 50),
    _price("claude-fable-5", "Claude Fable 5", 10, 12.5, 20, 1, 50),
    _price("claude-mythos-5", "Claude Mythos 5", 10, 12.5, 20, 1, 50),
    _price("claude-opus-5-5", "Claude Opus 5.5", 4, 5, 8, 0.20, 20),
    _price("claude-opus-5", "Claude Opus 5", 5, 6.25, 10, 0.50, 25),
    _price("claude-opus-4-8", "Claude Opus 4.8", 5, 6.25, 10, 0.50, 25),
    _price("claude-opus-4-7", "Claude Opus 4.7", 5, 6.25, 10, 0.50, 25),
    _price("claude-opus-4-6", "Claude Opus 4.6", 5, 6.25, 10, 0.50, 25),
    _price("claude-opus-4-5", "Claude Opus 4.5", 5, 6.25, 10, 0.50, 25),
    _price("claude-opus-4-1", "Claude Opus 4.1", 15, 18.75, 30, 1.50, 75),
    _price("claude-opus-4", "Claude Opus 4", 15, 18.75, 30, 1.50, 75),
    _price("claude-sonnet-5-5", "Claude Sonnet 5.5", 2, 2.5, 4, 0.10, 10),
    _price("claude-sonnet-5", "Claude Sonnet 5", 2, 2.5, 4, 0.20, 10),
    _price("claude-sonnet-4-6", "Claude Sonnet 4.6", 3, 3.75, 6, 0.30, 15),
    _price("claude-sonnet-4-5", "Claude Sonnet 4.5", 3, 3.75, 6, 0.30, 15),
    _price("claude-sonnet-4", "Claude Sonnet 4", 3, 3.75, 6, 0.30, 15),
    _price("claude-haiku-5-5", "Claude Haiku 5.5", 0.10, 0.125, 0.20, 0.01, 0.50,
           above={"tokens": 100_000, "input": 0.50, "cache_write": 0.625, "cache_write_1h": 1, "cache_read": 0.05, "output": 2.50}),
    _price("claude-haiku-4-5", "Claude Haiku 4.5", 1, 1.25, 2, 0.10, 5),
    _price("claude-3-5-haiku", "Claude Haiku 3.5", 0.80, 1, 1.60, 0.08, 4),
]

#### [fetch_prices] ####
def fetch_prices(timeout: int = 30) -> list[dict]:
    """The price list read again from the provider's page (PRICES_URL, markdown): its "Model pricing" table, one row per
    model, a model priced by prompt size as one row and its tier. Raises ValueError when the page is not the expected
    shape, rather than return a wrong list."""
    import urllib.request

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # a check of this dashboard, not a call to capture
    request = urllib.request.Request(PRICES_URL, headers={"User-Agent": "LucidIA price check", "Accept": "text/markdown"})
    with opener.open(request, timeout=timeout) as response:
        page = response.read().decode("utf-8", errors="replace")
    return parse_prices(page)


_TIER = re.compile(r"\(for prompts (up to|over) ([\d,]+) tokens\)", re.I)
_DOLLARS = re.compile(r"\$\s*([\d.]+)")


def parse_prices(page: str) -> list[dict]:
    lines = page.splitlines()
    start = next((n for n, line in enumerate(lines) if line.strip().lower() == "## model pricing"), None)
    if start is None:
        raise ValueError("the page has no \"Model pricing\" section any more")
    table = []
    for line in lines[start + 1:]:
        if line.startswith("|"):
            table.append(line)
        elif table:
            break
    known = {row["name"].lower(): row["model"] for row in PRICES}
    rows: dict[str, dict] = {}
    for line in table[2:]:  # past the header and its separator
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 6:
            continue
        label = re.sub(r"<[^>]+>", "", cells[0])
        tier = _TIER.search(label)
        name = re.sub(r"\s*\(.*$", "", label).strip()  # "Claude Opus 4.1 ([retired…](…))" -> "Claude Opus 4.1"
        prices = []
        for cell in cells[1:6]:
            found = _DOLLARS.search(re.sub(r"<sup>.*?</sup>", "", cell))
            if not found:
                raise ValueError(f"no price in a cell of the row of {name}: {cell!r}")
            prices.append(float(found.group(1)))
        model = known.get(name.lower()) or _model_id(name)
        if tier and tier.group(1).lower() == "over":
            if model in rows:
                rows[model]["above"] = {"tokens": int(tier.group(2).replace(",", "")),
                                        **dict(zip(("input", "cache_write", "cache_write_1h", "cache_read", "output"), prices))}
            continue
        rows[model] = _price(model, name, *prices)
    if len(rows) < 5:
        raise ValueError(f"only {len(rows)} models read from the page: its table changed shape")
    return list(rows.values())


def _model_id(name: str) -> str:
    """"Claude Opus 5.5" -> claude-opus-5-5; before the 4 family the version came first: "Claude Haiku 3.5" ->
    claude-3-5-haiku."""
    parts = name.lower().split()
    family, version = parts[1], "-".join(parts[2:]).replace(".", "-")
    major = int(re.match(r"\d+", version).group()) if re.match(r"\d+", version) else 4
    return f"claude-{family}-{version}" if major >= 4 else f"claude-{version}-{family}"


# Context window (max input tokens) per model, matched on the longest prefix of the model id so dated snapshots
# (claude-haiku-4-5-20251001) resolve too. Source: Anthropic models table, 2026-09-25.
CONTEXT_WINDOWS = {
    "claude-fable-5": 1_000_000,
    "claude-mythos-5": 1_000_000,
    "claude-opus-5": 1_000_000,
    "claude-opus-4-8": 1_000_000,
    "claude-opus-4-7": 1_000_000,
    "claude-opus-4-6": 1_000_000,
    "claude-sonnet-5": 1_000_000,
    "claude-sonnet-4-6": 1_000_000,
    "claude-haiku-4-5": 200_000,
}

CHECKED = {
    "version": "2023-06-01", "on": "2026-10-28", "what": "the Messages API: request body, SSE and JSON responses, usage, rate-limit headers",
    "label": "API 2023-06-01",  # how System › Integrations shows the version: an API version, not a day
    "betas": ["advanced-tool-use-2025-11-20", "advisor-tool-2026-03-01", "afk-mode-2026-01-31", "cache-diagnosis-2026-04-07",
              "claude-code-20250219", "context-management-2025-06-27", "dangerous-tool-use-2026-09-03", "effort-2025-11-24",
              "extended-cache-ttl-2025-04-11", "fallback-credit-2026-06-01", "inline-tools-2026-09-15",
              "interleaved-thinking-2025-05-14", "message-threads-2026-08-12", "mid-conversation-system-clear-at-2026-08-21",
              "mid-conversation-tool-changes-2026-07-01", "oauth-2025-04-20", "per-turn-control-2026-07-01",
              "prompt-caching-scope-2026-01-05", "structured-outputs-2025-12-15", "thinking-binding-controls-2026-08-01",
              "thinking-display-updates-2026-08-18", "thinking-token-count-2026-05-13", "token-counting-2024-11-01"],
}


#### [AnthropicParser] ####
class AnthropicParser:
    def matches(self, flow: HTTPFlow) -> bool:
        """Paths listed in ENDPOINTS only. By default inference calls: telemetry, OAuth, sessions and count_tokens are ignored."""
        return (
            flow.response is not None
            and flow.request.pretty_host == HOST
            and _endpoint_matches(flow.request.path.split("?")[0])
        )

    def parse(self, flow: HTTPFlow) -> LLMContract:
        req, resp = flow.request, flow.response
        body = _load_json(req.get_content())
        is_sse = "text/event-stream" in resp.headers.get("content-type", "")
        model, usage, tools = _read_sse(resp.get_text()) if is_sse else _read_json(resp.get_text())
        messages = body.get("messages") if isinstance(body.get("messages"), list) else None
        # What the client that sent it says about it (session, role of the call...): the clients know their headers.
        links = clients.wire_fields(req.path, {k.lower(): v for k, v in req.headers.items()}, body,
                                    {} if is_sse else _load_json(resp.get_text()))

        return LLMContract(
            vendor="anthropic",
            api_format="anthropic_messages",
            raw_ref=flow.id,
            http_method=req.method,
            endpoint=req.path,
            status_code=resp.status_code,
            streamed=is_sse,
            request_bytes=len(req.raw_content or b""),   # on-the-wire size (may be compressed)
            response_bytes=len(resp.raw_content or b""),
            started_at=datetime.fromtimestamp(req.timestamp_start, tz=timezone.utc),
            latency_ms=round((resp.timestamp_end - req.timestamp_start) * 1000) if resp.timestamp_end else None,
            **links,  # session_id, session_source, remote_session_id, linked_request_ids, request_class, prev_tool_durations_ms
            request_id=resp.headers.get("request-id"),
            client_request_id=req.headers.get("x-client-request-id"),
            tool_use_ids=[t["id"] for t in tools if t["id"]],
            tool_result_ids=_new_tool_results(messages or []),
            model=model or body.get("model"),
            tokens_in=usage.get("input_tokens"),
            tokens_out=usage.get("output_tokens"),
            thinking_tokens=(usage.get("output_tokens_details") or {}).get("thinking_tokens"),
            cache_read_tokens=usage.get("cache_read_input_tokens"),
            cache_creation_tokens=usage.get("cache_creation_input_tokens"),
            cache_write_1h_tokens=_dict(usage.get("cache_creation")).get("ephemeral_1h_input_tokens"),
            message_count=len(messages) if messages is not None else None,
            tool_calls=[t["name"] for t in tools],
            ratelimit_tokens_remaining=_int_header(resp.headers, "anthropic-ratelimit-tokens-remaining"),
            ratelimit_requests_remaining=_int_header(resp.headers, "anthropic-ratelimit-requests-remaining"),
            ratelimit_5h_utilization=_float_header(resp.headers, "anthropic-ratelimit-unified-5h-utilization"),
            ratelimit_7d_utilization=_float_header(resp.headers, "anthropic-ratelimit-unified-7d-utilization"),
            ratelimit_reset_at=(_date_header(resp.headers, "anthropic-ratelimit-tokens-reset")
                                or _epoch_header(resp.headers, "anthropic-ratelimit-unified-reset")),
            ratelimit_5h_reset_at=_epoch_header(resp.headers, "anthropic-ratelimit-unified-5h-reset"),
            ratelimit_7d_reset_at=_epoch_header(resp.headers, "anthropic-ratelimit-unified-7d-reset"),
        )


#### [_read_sse] ####
def _read_sse(text: str | None) -> tuple[str | None, dict, list[dict]]:
    """Rebuild model, usage and tool calls ({name, id}) from a full SSE body."""
    model, usage, tools = None, {}, []
    for line in (text or "").splitlines():
        if not line.startswith("data:"):
            continue
        event = _load_json(line[5:])
        kind = event.get("type")
        message, block = _dict(event.get("message")), _dict(event.get("content_block"))  # other endpoints: anything goes
        if kind == "message_start":
            model = message.get("model")
            usage.update(_dict(message.get("usage")))
        elif kind == "message_delta":
            usage.update(_dict(event.get("usage")))
        elif kind == "content_block_start" and (block.get("type") or "").endswith("tool_use"):
            tools.append(_tool(block))
    return model, usage, tools


#### [response_usage] ####
def response_usage(body: bytes | None) -> dict:
    """Usage fields of a stored response (SSE or JSON), as the contract names them. For `lucidia relink`."""
    text = (body or b"").decode("utf-8", errors="replace")
    _, usage, _ = _read_sse(text) if text.lstrip().startswith(("event:", "data:")) else _read_json(text)
    return {"cache_write_1h_tokens": _dict(usage.get("cache_creation")).get("ephemeral_1h_input_tokens")}


#### [_read_json] ####
def _read_json(text: str | None) -> tuple[str | None, dict, list[dict]]:
    """Same as _read_sse for a non-streamed response (also covers error bodies: usage stays empty)."""
    data = _load_json(text)
    content = data.get("content") if isinstance(data.get("content"), list) else []  # other endpoints: anything goes
    tools = [_tool(b) for b in content if isinstance(b, dict) and (b.get("type") or "").endswith("tool_use")]
    return data.get("model"), _dict(data.get("usage")), tools


def _tool(block: dict) -> dict:
    """tool_use, server_tool_use, mcp_tool_use...: name and id (the id comes back in a later tool_result)."""
    return {"name": block.get("name"), "id": block.get("id")}


#### [_new_tool_results] ####
def _new_tool_results(messages: list) -> list[str]:
    """tool_use ids answered by this request. The request resends the whole history: only the messages after the
    last assistant turn are new, so older results (already linked to earlier calls) are left out."""
    last_assistant = max((i for i, m in enumerate(messages) if isinstance(m, dict) and m.get("role") == "assistant"),
                         default=-1)
    return [
        b.get("tool_use_id")
        for m in messages[last_assistant + 1:] if isinstance(m, dict) and isinstance(m.get("content"), list)
        for b in m["content"] if isinstance(b, dict) and (b.get("type") or "").endswith("tool_result") and b.get("tool_use_id")
    ]


#### [context_snapshot] ####
def context_snapshot(body: dict) -> ContextSnapshot | None:
    """Messages API request body -> normalized context. None when the body holds no conversation."""
    if not isinstance(body.get("messages"), list):
        return None
    system = body.get("system")
    system = [{"type": "text", "text": system}] if isinstance(system, str) else system if isinstance(system, list) else []
    edits = _dict(body.get("context_management")).get("edits")
    thread = _dict(body.get("thread"))  # not documented (message-threads beta): "create", or "continue" + the last message id
    # A deferred tool (defer_loading) is only declared; its definition enters the context once a tool search result
    # references it (tool_reference block). Checked on real traffic: the token jump matches the referenced schemas.
    loaded = _referenced_tools(body["messages"])
    return ContextSnapshot(
        system=[_block("system", i, b, "system") for i, b in enumerate(system) if isinstance(b, dict)],
        tools=[_block("tools", i, t, name := t.get("name") or t.get("type") or "?",
                      in_context=not t.get("defer_loading") or name in loaded)
               for i, t in enumerate(body.get("tools") or []) if isinstance(t, dict)],
        messages=[_block("messages", i, _message(m), m.get("role") or "?")
                  for i, m in enumerate(body["messages"]) if isinstance(m, dict)],
        context_edits=[e.get("type", "?") for e in edits if isinstance(e, dict)] if isinstance(edits, list) else [],
        continues=(thread.get("previous_message_id") or "?") if thread.get("type") == "continue" else None,
    )


#### [wire_facts] ####
def wire_facts(headers: dict[str, str]) -> list[tuple[str, str, str]]:
    """What the request headers say of this API: the betas turned on (anthropic-beta), and a subscription's OAuth token
    (an Authorization header, no API key, with an oauth beta)."""
    beta_header = headers.get("anthropic-beta") or ""
    facts = [("betas", "beta", b.strip()) for b in beta_header.split(",") if b.strip()]
    if "x-api-key" not in headers and "authorization" in headers and "oauth" in beta_header:
        facts.append(("auth", "auth", "subscription, OAuth token"))
    return facts


#### [reply_blocks] ####
def reply_blocks(body: bytes | None) -> list[dict]:
    """What the model returned on this call as the API's own content blocks (text, thinking and its signature,
    tool_use and its input...), from a JSON response or rebuilt from a streamed one: what a later request sends back
    as the assistant turn."""
    text = (body or b"").decode("utf-8", errors="replace")
    data = _load_json(text)
    if isinstance(data.get("content"), list):
        return [b for b in data["content"] if isinstance(b, dict)]
    blocks: dict[int, dict] = {}
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        event = _load_json(line[5:])
        kind, index = event.get("type"), event.get("index")
        if kind == "content_block_start" and isinstance(index, int):
            blocks[index] = dict(_dict(event.get("content_block")))
            blocks[index]["_json"] = ""
        elif kind == "content_block_delta" and index in blocks:
            delta, block = _dict(event.get("delta")), blocks[index]
            if delta.get("type") == "text_delta":
                block["text"] = (block.get("text") or "") + (delta.get("text") or "")
            elif delta.get("type") == "thinking_delta":
                block["thinking"] = (block.get("thinking") or "") + (delta.get("thinking") or "")
            elif delta.get("type") == "signature_delta":
                block["signature"] = (block.get("signature") or "") + (delta.get("signature") or "")
            elif delta.get("type") == "input_json_delta":
                block["_json"] += delta.get("partial_json") or ""
    out = []
    for _, block in sorted(blocks.items()):
        if block["_json"]:
            block["input"] = _load_json(block["_json"]) or block["_json"]
        del block["_json"]
        out.append(block)
    return out


def response_id(body: bytes | None) -> str | None:
    """The id of the message a call returned (msg_...): what a later request names to continue its thread."""
    text = (body or b"").decode("utf-8", errors="replace")
    data = _load_json(text)
    if data.get("id"):
        return data["id"]
    for line in text.splitlines()[:6]:
        if line.startswith("data:"):
            event = _load_json(line[5:])
            if event.get("type") == "message_start":
                return _dict(event.get("message")).get("id")
    return None


def _referenced_tools(messages: list) -> set[str]:
    return {
        ref.get("tool_name")
        for m in messages if isinstance(m, dict) and isinstance(m.get("content"), list)
        for part in m["content"] if isinstance(part, dict) and isinstance(part.get("content"), list)
        for ref in part["content"] if isinstance(ref, dict) and ref.get("type") == "tool_reference"
    }


def _message(m: dict) -> dict:
    """String content and a one-text-block list are the same message: a client may switch between both forms."""
    content = m.get("content")
    return {**m, "content": [{"type": "text", "text": content}] if isinstance(content, str) else content}


def _block(section: str, index: int, value: dict, label: str, in_context: bool = True) -> ContextBlock:
    breakpoint = '"cache_control"' in json.dumps(value)
    normalized = json.dumps(_without_cache_control(value), sort_keys=True, ensure_ascii=False)
    parts = value.get("content") if section == "messages" else [value]
    parts = [p for p in parts if isinstance(p, dict)] if isinstance(parts, list) else []
    readable = [_tool_definition(value)] if section == "tools" else [_part(p) for p in parts]
    return ContextBlock(
        section=section, index=index, label=label,
        fingerprint=hashlib.sha1(normalized.encode()).hexdigest()[:16],
        chars=len(normalized),
        kinds=[p.get("type") or "?" for p in parts] if section == "messages" else [],
        preview=_preview(parts) if section != "tools" else (value.get("description") or "")[:120],
        description=(value.get("description") or "") if section == "tools" else "",
        cache_breakpoint=breakpoint,
        in_context=in_context,
        parts=readable,
    )


def _part(p: dict) -> ContextPart:
    """Messages API content block -> readable part. Server tools (server_tool_use, web_search_tool_result...) included."""
    kind = p.get("type") or ""
    if kind == "text":
        return ContextPart("text", p.get("text") or "")
    if kind in ("thinking", "redacted_thinking"):
        return ContextPart("thinking", p.get("thinking") or "")  # empty when the API omits the reasoning (display omitted)
    if kind.endswith("tool_use"):
        return ContextPart("tool_call", json.dumps(p.get("input"), ensure_ascii=False, indent=2), p.get("name"))
    if kind.endswith("tool_result"):
        inner = p.get("content")
        text = inner if isinstance(inner, str) else "\n".join(
            c.get("text", f"<{c.get('type')}>") for c in inner or [] if isinstance(c, dict))
        return ContextPart("tool_result", text, "error" if p.get("is_error") else None)
    return ContextPart("other", json.dumps(_without_cache_control(p), ensure_ascii=False, indent=2), kind or None)


def _tool_definition(t: dict) -> ContextPart:
    schema = t.get("input_schema")
    text = (t.get("description") or "") + ("\n\n" + json.dumps(schema, ensure_ascii=False, indent=2) if schema else "")
    return ContextPart("tool_definition", text, t.get("name") or t.get("type"))


def _without_cache_control(value):
    if isinstance(value, dict):
        return {k: _without_cache_control(v) for k, v in value.items() if k != "cache_control"}
    if isinstance(value, list):
        return [_without_cache_control(v) for v in value]
    return value


def _preview(parts: list[dict], limit: int = 160) -> str:
    """First readable thing of a message: text, thinking, tool call or tool result."""
    for p in parts:
        kind = p.get("type") or ""
        if kind == "text" and p.get("text"):
            text = p["text"]
        elif kind == "thinking" and p.get("thinking"):
            text = f"(thinking) {p['thinking']}"
        elif kind.endswith("tool_use"):
            text = f"{p.get('name')}({json.dumps(p.get('input'), ensure_ascii=False)})"
        elif kind.endswith("tool_result"):
            inner = p.get("content")
            inner = inner if isinstance(inner, str) else " ".join(
                c.get("text", f"<{c.get('type')}>") for c in inner or [] if isinstance(c, dict))
            text = f"→ {inner}"
        else:
            continue
        return " ".join(text.split())[:limit]
    return ""


#### [helpers] ####
def _endpoint_matches(path: str) -> bool:
    """True if `path` equals one of the ENDPOINTS strings or fully matches one of its patterns."""
    return any(e.fullmatch(path) if isinstance(e, re.Pattern) else e == path for e in ENDPOINTS)


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _load_json(raw) -> dict:
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _int_header(headers, name: str) -> int | None:
    value = headers.get(name)
    return int(value) if value and value.isdigit() else None


def _float_header(headers, name: str) -> float | None:
    try:
        return float(headers[name]) if name in headers else None
    except ValueError:
        return None


def _epoch_header(headers, name: str) -> datetime | None:
    value = headers.get(name)
    return datetime.fromtimestamp(int(value), tz=timezone.utc) if value and value.isdigit() else None


def _date_header(headers, name: str) -> datetime | None:
    value = headers.get(name)
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


#### [integration] ####
from ...contract.integration_contract import Integration  # noqa: E402  (the card reads CHECKED above)

INTEGRATION = Integration(
    id="anthropic", name=NAME, category="provider", status="done",
    summary="Messages API, through the forward proxy.",
    captures=(
        "Calls (credentials blanked)",
        "Tokens by cache status",
        "Latency, model, price",
        "Quota left",
        "Exact token counts",
    ),
    connect=(
        "`HTTPS_PROXY=http://127.0.0.1:{forward_port}`",
    ),
    limits=(
        "Prices: set in settings",
        "Context window: `config.py`",
        "Telemetry kept: filter with labels",
    ),
    code=("parsers/llm/anthropic.py", "counting/anthropic.py", "pricing.py"),
    checked=CHECKED, seen=("provider", "anthropic"), version="anthropic", logo="anthropic.svg",
    # the API version the requests ask for, and the betas they turn on (those not in CHECKED["betas"] are unknown)
    version_from={"calls": "anthropic", "request_header": "anthropic-version",
                  "unknown_values": {"header": "anthropic-beta", "known": "betas", "kind": "API beta"}},
)
