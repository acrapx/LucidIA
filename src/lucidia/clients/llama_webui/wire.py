# The web UI llama-server serves (a page in the browser): it keeps its conversations in the browser, so LucidIA
# rebuilds its log from its traffic (Client.wire_log). Read in its code (the bundle llama-server b11046 serves) and on
# the wire. What it sends:
#   POST /v1/chat/completions   one turn of the model, with the X-Conversation-Id header and the whole history. Its
#                               tools: two of its own, run in the page (get_datetime, get_info), plus the server's
#                               tools when llama-server runs with --agent or --tools (read_file, exec_shell_command...)
#   POST /tools                 runs one of the server's tools: {"tool", "params"}, header x-tool-cwd. Answers
#                               {"error"} | {"plain_text_response"} | any JSON. Carries no conversation id.
#   POST /cors-proxy?url=...    a request to an MCP server, through llama-server (JSON-RPC; tools/call runs a tool)
# A tool run carries no id: it is joined to the call the model made just before, same tool name and same arguments.
import hashlib
import json
import re
import sqlite3
from urllib.parse import parse_qs, urlparse

from ...contract.wire_contract import WireExchange
from ...parsers.harness.llama_webui import CLIENT, args_key
from ...parsers.llm._openai_compat import read_response
CHAT = ("/v1/chat/completions", "/chat/completions")
CONVERSATION = "x-conversation-id"
SYSTEM_ROLES = ("system", "developer")
DATA_URL = re.compile(r"^data:([\w/+.-]+);base64,", re.IGNORECASE)
RECENT_CALLS = 50  # most recent tool calls a tool run is looked for among


#### [wire_fields] ####
def wire_fields(path: str, headers: dict[str, str], request: dict, response: dict) -> dict:
    """Its turns of the model name their conversation in a header: the session of the call."""
    if path.split("?")[0] in CHAT and headers.get(CONVERSATION):
        return {"session_id": headers[CONVERSATION], "session_source": "header"}
    return {}


#### [wire_log] ####
def wire_log(conn: sqlite3.Connection, ex: WireExchange) -> list[dict]:
    """Its log entries in one exchange: what is new in a turn (your message, tool results, the system prompt) and
    what the model returned; a tool the server ran; a tool an MCP server ran. [] for anything else."""
    if ex.method != "POST":
        return []
    if ex.route in CHAT and ex.headers.get(CONVERSATION):
        return _turn(ex)
    # The other requests carry no id: only those its own page sends (same origin as llama-server) are read.
    if ex.headers.get("sec-fetch-site") != "same-origin":
        return []
    if ex.route == "/tools" and isinstance(ex.request.get("tool"), str):
        return [_server_tool(conn, ex)]
    if ex.route == "/cors-proxy" and ex.request.get("method") == "tools/call":
        return [_mcp_tool(conn, ex)]
    return []


#### [turn] ####
def _turn(ex: WireExchange) -> list[dict]:
    """The request resends the whole conversation: only what follows the last assistant message is new. The system
    prompt comes first every time: its id is its text, so it is kept once per conversation and once per change."""
    conv = ex.headers[CONVERSATION]
    messages = [m for m in ex.request.get("messages") or [] if isinstance(m, dict)]
    last = max((i for i, m in enumerate(messages) if m.get("role") == "assistant"), default=-1)
    names = {c.get("id"): (c.get("function") or {}).get("name") for m in messages for c in m.get("tool_calls") or []
             if isinstance(c, dict)}
    data, _ = read_response(ex.response_text, ex.response_text.lstrip().startswith("data:"))
    common = {"conversation": conv, "version": _build(data)}
    at = ex.started_at.isoformat()
    entries = []
    for i, m in enumerate(messages):
        role, content = m.get("role"), _light(m.get("content"))
        if role in SYSTEM_ROLES and all(p.get("role") in SYSTEM_ROLES for p in messages[:i]):  # the leading ones
            entries.append({"type": "system", "id": f"system:{conv}:{_digest(content)}", "timestamp": at, **common,
                            "content": content})
        elif i <= last:
            continue
        elif role == "user":
            entries.append({"type": "user", "id": f"user:{conv}:{i}:{_digest(content)}", "timestamp": at, **common,
                            "content": content})
        elif role == "tool" and m.get("tool_call_id"):
            entries.append({"type": "tool_result", "id": f"result:{m['tool_call_id']}", "timestamp": at, **common,
                            "tool_call_id": m["tool_call_id"], "name": names.get(m["tool_call_id"]), "content": content,
                            "via": "page"})
    message = ((data.get("choices") or [{}])[0] or {}).get("message") or {}
    if ex.status < 400 and (message.get("content") or message.get("reasoning_content") or message.get("tool_calls")):
        entries.append({
            "type": "assistant", "id": f"turn:{data.get('id') or ex.id}", "timestamp": (ex.ended_at or ex.started_at).isoformat(),
            **common, "request_id": data.get("id"), "model": data.get("model"),
            "reasoning": message.get("reasoning_content"), "content": message.get("content"),
            "tool_calls": [{"id": c.get("id"), "name": (c.get("function") or {}).get("name"),
                            "arguments": (c.get("function") or {}).get("arguments")} for c in message.get("tool_calls") or []],
        })
    return entries


#### [server tool] ####
def _server_tool(conn: sqlite3.Connection, ex: WireExchange) -> dict:
    """A tool llama-server ran for the page. Its result goes into the next turn: same entry id as the tool message
    of that turn, so the run (with its duration) is the one kept."""
    tool, params = ex.request["tool"], ex.request.get("params") if isinstance(ex.request.get("params"), dict) else {}
    answer = ex.response
    if "error" in answer:
        content, error = str(answer["error"]), True
    elif "plain_text_response" in answer:
        content, error = str(answer["plain_text_response"]), False
    else:  # any JSON, or a streamed run (body "stream": true): kept as sent
        content, error = (json.dumps(answer, ensure_ascii=False) if answer else ex.response_text), False
    return _run(conn, ex, tool, params, content, error or ex.status >= 400, via="server", cwd=ex.headers.get("x-tool-cwd"))


#### [mcp tool] ####
def _mcp_tool(conn: sqlite3.Connection, ex: WireExchange) -> dict:
    """A tools/call sent to an MCP server through llama-server's CORS proxy. The answer is JSON-RPC, as one JSON
    object or as server-sent events."""
    params = ex.request.get("params") if isinstance(ex.request.get("params"), dict) else {}
    answer = ex.response or next((d for d in map(_json, _sse_data(ex.response_text)) if "result" in d or "error" in d), {})
    result = answer.get("result") if isinstance(answer.get("result"), dict) else {}
    parts = [p.get("text", f"<{p.get('type')}>") for p in result.get("content") or [] if isinstance(p, dict)]
    content = "\n".join(parts) if parts else json.dumps(answer.get("error") or result, ensure_ascii=False)
    error = bool(answer.get("error")) or bool(result.get("isError")) or ex.status >= 400
    server = urlparse((parse_qs(urlparse(ex.path).query).get("url") or [""])[0]).netloc or None
    args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
    return _run(conn, ex, str(params.get("name") or "?"), args, content, error, via="mcp", server=server)


def _run(conn, ex: WireExchange, tool: str, params: dict, content: str, error: bool, **where) -> dict:
    call_id, conv = _pending_call(conn, tool, params)
    return {"type": "tool_result", "id": f"result:{call_id}" if call_id else f"run:{ex.id}",
            "timestamp": ex.started_at.isoformat(), "conversation": conv, "tool_call_id": call_id, "name": tool,
            "content": content, "error": error, "duration_ms": ex.duration_ms, "params": params,
            **{k: v for k, v in where.items() if v}}


def _pending_call(conn: sqlite3.Connection, tool: str, params: dict) -> tuple[str | None, str | None]:
    """The most recent tool call of the model this run answers: same tool (an MCP tool may be named with a prefix of
    its server), same arguments, not answered yet. (None, None) when there is none."""
    key = args_key(params)
    rows = conn.execute(
        "SELECT json_extract(payload, '$.tool_use_id'), session_id, json_extract(payload, '$.name') FROM events"
        " WHERE kind = 'harness' AND source = ? AND json_extract(payload, '$.event') = 'tool_call'"
        " AND json_extract(payload, '$.detail.args_key') = ? ORDER BY rowid DESC LIMIT ?", (CLIENT, key, RECENT_CALLS))
    for call_id, conv, name in rows:
        if call_id and (name == tool or (name or "").endswith(tool)) and not conn.execute(
                "SELECT 1 FROM raw_entries WHERE raw_ref = ?", (f"{CLIENT}:result:{call_id}",)).fetchone():
            return call_id, conv
    return None, None


#### [helpers] ####
def _build(data: dict) -> str | None:
    """llama-server's build, from its responses: system_fingerprint "b11046-60081bb2b" -> "b11046"."""
    found = re.match(r"b\d+", str(data.get("system_fingerprint") or ""))
    return found.group(0) if found else None


def _light(content):
    """Message content without the bytes of its images and files (a data URL: its type and size only)."""
    if not isinstance(content, list):
        return content
    light = []
    for part in content:
        url = ((part.get("image_url") or {}).get("url") if isinstance(part, dict) and isinstance(part.get("image_url"), dict) else None)
        if url and (m := DATA_URL.match(url)):
            part = {**part, "image_url": {**part["image_url"], "url": f"<{m.group(1)}, {len(url) - m.end()} base64 characters>"}}
        light.append(part)
    return light


def _digest(content) -> str:
    return hashlib.sha1(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def _sse_data(text: str) -> list[str]:
    return [line[5:].strip() for line in (text or "").splitlines() if line.startswith("data:")]


def _json(raw) -> dict:
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
