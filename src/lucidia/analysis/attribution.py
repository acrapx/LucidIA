# Who put each block of a request there, since when, and what the prompt cache did with it.
#
# Every block of one LLM call (tool definitions, system blocks, each content block of each message) gets:
#   author     human | model | client | <layer> (a name of the layer rules) | tool | mcp:<server>
#   certainty  "certain": proven by the client's own log (same text, same tool id, same request id) or by the API
#              contract (only the client fills `system`); "inferred": deduced from a tag or a position
#   evidence   one sentence saying how the author was found
#   born       seq of the first call of the session that carried this message (append-only history; wrong once the
#              client continues a server-side thread and sends only what is new: the session page does not use it)
#   event      seq of the client's log entry the block was built from (on each part of an assembled block too), when
#              found: the session page links each block of a request to the line of the round it comes from
#   cache      read | write | uncached | absent, what the prompt cache did with the block (analysis/cache.py)
#   tokens     estimated: the tokens the API reported for the block's cache zone, shared pro rata of characters
#
# The cache: the provider takes back the start of the prompt an earlier call left in its cache (read), and computes
# the rest. Where the read stopped is not reported: the provider's cache rule says where it may stop and what a call
# keeps, analysis/cache.py applies it to the blocks.
#
# A request is not always the whole context: a client may continue a server-side thread and send only what is new
# (`delta`). The model still reads everything, but the blocks the API holds are not in the request: only the new
# ones are listed, all below the cache border, next to the predecessor's reply (held by the API too).
import json
import re
import sqlite3
from datetime import datetime, timedelta

from .. import bodies, clients
from ..clients.base import Client
from ..config import call_cost
from ..parsers.llm import CONTEXT_READERS, PREFIX_ORDER
from ..storage import repository
from ..storage.layers import LayerMatcher
from . import cache as prompt_cache
from .flow import event_text
from .harness import link_requests

PREVIEW = 140
SYSTEM_ROLES = ("system", "developer")  # roles of the messages that hold the system prompt, in a format without a system field
MIN_PART = 20       # shortest log injection searched inside an assembled block
PROVEN_SHARE = 0.9  # an assembled block is "certain" when log entries cover this share of it
# The client's log and the proxy stamp separately: a log entry may carry a time a little after the request it went with.
SLACK = timedelta(seconds=2)
# product/version (comment): the User-Agent of a request, read as on the stack page (profile.UA). A product may name
# the program built on it before the version (an SDK inside a harness: sdk/Program/1.2.3 -> product "sdk/Program").
UA = re.compile(r"^(?P<product>[\w.-]+(?:/(?!\d)[\w.-]+)*)/(?P<version>[\w.-]+)(?:\s*\((?P<comment>[^)]*)\))?")


#### [call_attribution] ####
def call_attribution(conn: sqlite3.Connection, matcher: LayerMatcher, seq: int) -> dict | None:
    call = repository.get_llm_call(conn, seq)
    if call is None:
        return None
    raw = repository.get_raw_contract(conn, call["raw_ref"])
    request = bodies.decode_body(raw.request_body) if raw else None
    if not isinstance(request, dict) or not isinstance(request.get("messages"), list):
        return {"call": _call(call), "missing": "No conversation stored for this call."}
    client = clients.of_session(conn, call.get("session_id"))  # its envelope, how it names MCP tools
    log = _Log(conn, matcher, call.get("session_id"), client)
    earlier = _earlier_calls(conn, call)
    births = _births(earlier + [call])
    seq_of = {c["request_id"]: c["seq"] for c in earlier if c.get("request_id")}
    blocks = []  # flat, in prefix order: what the model reads
    snapshot = CONTEXT_READERS[call["api_format"]](request) if call.get("api_format") in CONTEXT_READERS else None
    delta = bool(snapshot and snapshot.continues)
    # When each message was first sent: the same text may be logged again later (a reminder repeated at each message),
    # so a block is matched to the entry logged by then. A delta request only carries what is new: this call.
    start_of = {c["seq"]: _time(c) for c in earlier + [call]}
    messages = [m if isinstance(m, dict) else {} for m in request["messages"]]
    # A format without a system field (chat completions) opens its messages with the system prompt: drawn where the
    # vendor reads the system prompt, before the tools when its prefix order says so.
    lead = 0 if "system" in request else next((i for i, m in enumerate(messages) if m.get("role") not in SYSTEM_ROLES), len(messages))

    def message_blocks(i: int, m: dict) -> list[dict]:
        content = m.get("content")
        content = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        at = start_of[call["seq"]] if delta else start_of.get(births.get(i)) or start_of[call["seq"]]
        mine = [{**_message_block(log, m.get("role"), b, client, at), "section": "messages", "message": i,
                 "role": m.get("role"), "index": j, "born": births.get(i)}
                for j, b in enumerate(c for c in content if isinstance(c, dict))]
        if m.get("role") == "assistant":
            log.place_thinking(mine)
        for block in mine:
            if block.get("request_id") in seq_of:  # the call whose answer this block is
                block["produced_by"] = seq_of[block["request_id"]]
        return mine

    for section in PREFIX_ORDER.get(call.get("api_format"), ("tools", "system", "messages")):
        if section == "tools":
            loaded = {b.index for b in snapshot.tools if b.in_context} if snapshot else None
            blocks += [_tool(i, t, loaded, client) for i, t in enumerate(request.get("tools") or []) if isinstance(t, dict)]
        elif section == "system":
            system = request.get("system")
            system = [{"type": "text", "text": system}] if isinstance(system, str) else system or []
            blocks += [_system(i, b) for i, b in enumerate(system) if isinstance(b, dict)]
            blocks += [b for i, m in enumerate(messages[:lead]) for b in message_blocks(i, m)]
        else:
            blocks += [b for i, m in enumerate(messages) if i >= lead for b in message_blocks(i, m)]
    rule = prompt_cache.rule_of(call)
    previous = prompt_cache.predecessor(earlier, call, rule)
    cache = prompt_cache.zones(blocks, call, previous, delta, rule)
    cache["memory"] = prompt_cache.memory(call)  # by kind of memory, when the provider can tell
    cache["layout"] = repository.prompt_layout(conn, call["raw_ref"])  # in tokens, when the server was asked
    held_reply = (previous.get("tokens_out") or 0) if delta and previous else 0
    _estimate_tokens(blocks, call, held_reply)
    # The other fields of the request (model, limits, thinking, thread...), and the order of all the keys of its body.
    params = {k: v for k, v in request.items() if k not in ("tools", "system", "messages")}
    return {"call": _call(call), "blocks": blocks, "messages": len(request["messages"]), "cache": cache, "delta": delta,
            "previous": previous["seq"] if previous else None, "held_reply_tokens": held_reply if delta and previous else None,
            "log_events": log.size, "summary": _summary(blocks), "params": params, "body_order": list(request),
            "client_version": _client_version(raw, client) or log.version, "record": _record(log, call)}


def _record(log: "_Log", call: dict) -> dict | None:
    """The harness's own record of this request, when its log has one joined to the call: the line of its parameters
    (event), which fields it logged, and the line of its system prompt and tools (shape_event, written once per shape)."""
    record = log.requests.get(call.get("request_id"))
    if record is None:
        return None
    detail = record.get("detail") or {}
    shape = log.shapes.get(detail.get("shape"))
    return {"event": record["seq"], "fields": detail.get("fields") or [], "shape_event": shape["seq"] if shape else None}


def _client_version(raw, client: Client | None) -> str | None:
    """The version of the harness that sent the request, from its User-Agent when the harness recognises itself in it:
    what a harness logs of its requests may depend on it. None otherwise (the caller then takes its log's word)."""
    agent = next((v for k, v in (raw.request_headers if raw else []) if k.lower() == "user-agent"), "")
    match = UA.match(agent)
    if not match or not client or not client.user_agent:
        return None
    comment = [p.strip() for p in (match.group("comment") or "").split(",")]
    return match.group("version") if client.user_agent(match.group("product"), comment) else None


#### [block_content] ####
def block_content(conn: sqlite3.Connection, seq: int, section: str, index: int, message: int | None = None) -> dict | None:
    """One block of a call in full: its JSON as sent (cache marker included) and its readable text."""
    call = repository.get_llm_call(conn, seq)
    raw = repository.get_raw_contract(conn, call["raw_ref"]) if call else None
    request = bodies.decode_body(raw.request_body) if raw else None
    if not isinstance(request, dict):
        return None
    try:
        if section == "messages":
            content = request["messages"][message]["content"]
            content = [{"type": "text", "text": content}] if isinstance(content, str) else [c for c in content if isinstance(c, dict)]
            block = content[index]
        else:
            items = request.get(section)
            items = [{"type": "text", "text": items}] if isinstance(items, str) else items
            block = items[index]
    except (KeyError, IndexError, TypeError):
        return None
    text = block.get("text") or block.get("thinking") or (_result_text(block.get("content")) if block.get("type") == "tool_result" else None)
    if text is None:
        text = json.dumps(block.get("input") if "input" in block else block, ensure_ascii=False, indent=2)
    return {"json": block, "text": text}


def _call(call: dict) -> dict:
    keys = ("seq", "started_at", "session_id", "model", "request_class", "tokens_in", "cache_read_tokens",
            "cache_creation_tokens", "cache_write_1h_tokens", "tokens_out", "message_count", "request_id", "raw_ref")
    return {**{k: call.get(k) for k in keys}, "cost": call_cost(call)}


#### [Log] ####
class _Log:
    """The harness's own record of the session (collected transcript), indexed to prove who wrote what."""

    def __init__(self, conn: sqlite3.Connection, matcher: LayerMatcher, session_id: str | None, client: Client | None):
        events = repository.list_harness_events(conn, session_id) if session_id else []
        self.client = client
        self.size = len(events)
        # A text may be logged several times (a reminder repeated at each message): every entry is kept, in time order.
        self.by_text: dict[str, list[dict]] = {}
        injections: dict[str, list[dict]] = {}
        self.tool_calls: dict[str, dict] = {}
        self.tool_results: dict[str, dict] = {}
        self.thinking: dict[str, list[dict]] = {}  # request id -> its thinking entries: logged without their text
        # The client's record of each request (its parameters), joined to its call, and of each shape (system, tools).
        if session_id:
            link_requests(conn, events, repository.list_session_calls(conn, session_id))
        self.requests = {e["request_id"]: e for e in events if e["event"] == "request" and e.get("request_id")}
        # The harness's version, as its log states it at the start of the session (when it does).
        self.version = next((str((e.get("detail") or {}).get("version")) for e in events if e["event"] == "session"
                             and e.get("name") == "start" and (e.get("detail") or {}).get("version")), None)
        self.shapes: dict[str, dict] = {}
        for e in events:
            if e["event"] == "request" and e.get("name") == "api-request-shape":
                self.shapes.setdefault((e.get("detail") or {}).get("shape"), e)
        for e in events:
            e["layer"] = matcher.layer(e)
            if e["event"] == "model_turn" and e.get("name") == "thinking" and e.get("request_id"):
                self.thinking.setdefault(e["request_id"], []).append(e)
            if e["event"] == "tool_call" and e.get("tool_use_id"):
                self.tool_calls[e["tool_use_id"]] = e
            elif e["event"] == "tool_result" and e.get("tool_use_id"):
                self.tool_results[e["tool_use_id"]] = e
            if e["event"] in ("prompt", "injection", "model_turn"):
                text = _unwrap(client, event_text(conn, e))
                if text:
                    self.by_text.setdefault(text, []).append(e)
                    if e["event"] == "injection" and len(text) >= MIN_PART:
                        injections.setdefault(text, []).append(e)
        # (unwrapped text, its entries), largest first, for assembled blocks
        self.injections = sorted(injections.items(), key=lambda x: -len(x[0]))

    def text(self, value: str, at: datetime | None = None) -> dict | None:
        return _pick(self.by_text.get(_unwrap(self.client, value)), at)

    def parts(self, value: str, at: datetime | None = None) -> tuple[list[dict], float]:
        """Log injections found inside one block the harness assembled from several (a system message holding the
        environment, the skill list, the agent list...). Returns the parts in the block's order and the share of
        the block they cover."""
        text, found, covered = _unwrap(self.client, value), [], 0
        for part, entries in self.injections:
            start = text.find(part)
            if start >= 0 and not any(start < f["end"] and start + len(part) > f["start"] for f in found):
                e = _pick(entries, at)
                found.append({"start": start, "end": start + len(part), "name": e.get("name"), "layer": e.get("layer"),
                              "trigger": _trigger(e), "chars": len(part), "event": e.get("seq")})
                covered += len(part)
        found.sort(key=lambda f: f["start"])
        return found, covered / len(text) if text else 0.0

    def place_thinking(self, blocks: list[dict]) -> None:
        """The thinking blocks of one reply sent back: the API withholds their text, so the log has none to match.
        They belong to the request the other blocks of the reply were logged with, in order."""
        rid = next((b["request_id"] for b in blocks if b.get("request_id")), None)
        entries = iter(self.thinking.get(rid, []))
        for b in blocks:
            if b["type"] == "thinking" and b.get("event") is None and (e := next(entries, None)):
                b["event"], b["request_id"] = e["seq"], rid


def _time(item: dict) -> datetime | None:
    """When a log entry was written, or a call left."""
    try:
        return datetime.fromisoformat(item["started_at"])
    except (KeyError, TypeError, ValueError):
        return None


def _pick(entries: list[dict] | None, at: datetime | None) -> dict | None:
    """Among the log entries holding the same text, the one a block was built from: the last one written by the time
    the request left (SLACK: the log and the proxy stamp separately), else the first one."""
    if not entries:
        return None
    if at is not None:
        before = [e for e in entries if (t := _time(e)) is not None and t <= at + SLACK]
        if before:
            return max(before, key=_time)
    return entries[0]


#### [blocks] ####
def _tool(i: int, t: dict, loaded: set | None, client: Client | None) -> dict:
    fn = t.get("function") if isinstance(t.get("function"), dict) else {}  # chat completions: {type: function, function}
    name = t.get("name") or fn.get("name") or t.get("type") or "?"
    server = client.mcp_server(name) if client else None
    if server:
        author, evidence = f"mcp:{server}", f"Tool of the MCP server {server}, declared by the harness (name prefix {client.mcp_prefix(server)})."
    elif t.get("type") and t.get("type") not in ("custom", "function"):
        author, evidence = "client", f"Tool defined by the provider ({t['type']}), declared by the harness."
    else:
        author, evidence = "client", "Tool definition sent by the harness: only the harness fills tools."
    return {"section": "tools", "index": i, "type": "tool_definition", "label": name, "author": author,
            "certainty": "certain", "evidence": evidence, "chars": _chars(t),
            "in_context": loaded is None or i in loaded, "cache_marker": _marker(t),
            "preview": (t.get("description") or fn.get("description") or "")[:PREVIEW]}


def _system(i: int, b: dict) -> dict:
    return {"section": "system", "index": i, "type": "text", "label": f"system block {i + 1}", "author": "client",
            "certainty": "certain", "evidence": "System parameter: only the harness fills it (the API adds nothing visible).",
            "chars": _chars(b), "in_context": True, "cache_marker": _marker(b), "preview": _preview(b.get("text"))}


def _message_block(log: _Log, role: str | None, b: dict, client: Client | None, at: datetime | None = None) -> dict:
    """`at`: when the message holding the block was first sent, to tell apart log entries with the same text."""
    kind = b.get("type") or "?"
    base = {"type": kind, "chars": _chars(b), "in_context": True, "cache_marker": _marker(b)}
    if role == "assistant":
        found = log.tool_calls.get(b.get("id")) if kind == "tool_use" else log.text(b.get(kind) if kind in b else "", at)
        return {**base, "label": b.get("name") or kind, "author": "model", "certainty": "certain",
                "evidence": "Assistant turn: a reply of the model, sent back as is."
                + (f" Logged by the harness with request {found.get('request_id')}." if found and found.get("request_id") else ""),
                "preview": _preview(b.get("text") or b.get("thinking") or json.dumps(b.get("input"), ensure_ascii=False)),
                "request_id": found.get("request_id") if found else None, "event": found.get("seq") if found else None}
    if kind == "tool_result":
        call = log.tool_calls.get(b.get("tool_use_id"))
        result = log.tool_results.get(b.get("tool_use_id"))
        name = call.get("name") if call else "?"
        return {**base, "label": f"result of {name}", "author": "tool",
                "certainty": "certain" if result else "inferred",
                "evidence": (f"Output of the tool {name}, run by the harness: same tool id in the harness's log."
                             if result else "Tool result block, rendered by the harness (not found in the collected log)."),
                "preview": _preview(_result_text(b.get("content"))), "event": result.get("seq") if result else None}
    text = b.get("text") if kind == "text" else None
    found = log.text(text, at) if text else None
    if found:
        who = "human" if found["event"] == "prompt" else "model" if found["event"] == "model_turn" else found.get("layer") or "client"
        what = "your message" if found["event"] == "prompt" else found.get("name") or found["event"]
        return {**base, "label": what, "author": who, "certainty": "certain", "trigger": _trigger(found),
                "evidence": f"Same text as the harness's log entry: {found['event']} {found.get('name') or ''}".rstrip() + "."
                + (f" Layer {who} from the layer rules." if found["event"] == "injection" else ""),
                "preview": _preview(text), "event": found.get("seq")}
    wrapped = bool(text) and client is not None and client.wrapped(text)
    parts, share = log.parts(text, at) if text and (role == "system" or wrapped) else ([], 0)
    if parts:
        authors: dict[str, int] = {}
        for f in parts:
            authors[f["layer"] or "client"] = authors.get(f["layer"] or "client", 0) + f["chars"]
        names = ", ".join(f"{f['name']} ({f['chars']})" for f in parts[:8]) + (" ..." if len(parts) > 8 else "")
        return {**base, "label": parts[0]["name"] if len(parts) == 1 else f"{len(parts)} injections",
                "trigger": parts[0]["trigger"] if len(parts) == 1 else None, "author": max(authors, key=authors.get), "authors": authors, "parts": parts,
                "event": parts[0]["event"] if len(parts) == 1 else None,
                "certainty": "certain" if share >= PROVEN_SHARE else "inferred",
                "evidence": f"Assembled by the harness from {len(parts)} log entr{'y' if len(parts) == 1 else 'ies'} covering "
                            f"{share:.0%} of the text: {names}.",
                "preview": _preview(text)}
    if role == "system":
        return {**base, "label": "system message", "author": "client", "certainty": "certain",
                "evidence": "Message with role system: inserted by the harness (the API adds nothing). Its exact source is not in the collected log.",
                "preview": _preview(text)}
    if wrapped:
        tag = client.envelope[0].strip("<>")
        return {**base, "label": tag, "author": "client", "certainty": "inferred",
                "evidence": f"Wrapped in a {tag} tag: text the harness adds to your turn. Not found in the collected log.",
                "preview": _preview(text)}
    return {**base, "label": kind, "author": "human" if kind in ("text", "image", "document") else "client",
            "certainty": "inferred", "evidence": "User turn content not found in the collected log: assumed typed or attached by you.",
            "preview": _preview(text or kind)}


#### [births] ####
def _earlier_calls(conn: sqlite3.Connection, call: dict) -> list[dict]:
    """Model calls of the same session and class sent before this one, oldest first."""
    if not call.get("session_id"):
        return []
    calls = [c for c in repository.list_session_calls(conn, call["session_id"])
             if c.get("message_count") is not None and c.get("request_class") == call.get("request_class")
             and (c["started_at"], c["seq"]) < (call["started_at"], call["seq"])]
    return sorted(calls, key=lambda c: (c["started_at"], c["seq"]))


def _births(calls: list[dict]) -> dict[int, int]:
    """Message index -> seq of the first call that carried it. The history only grows (append-only), so message i
    first appears on the first call with more than i messages. Inferred from position: a compaction or a
    client-side edit would break it."""
    births, known = {}, 0
    for c in calls:
        for i in range(known, c["message_count"] or 0):
            births[i] = c["seq"]
        known = max(known, c["message_count"] or 0)
    return births


#### [estimate_tokens] ####
def _estimate_tokens(blocks: list[dict], call: dict, held_reply: int = 0) -> None:
    """Tokens of each block, estimated: the API only reports tokens per call, split by cache zone. Each zone's
    reported tokens are shared among its blocks pro rata of their characters, so the blocks of a zone add up to
    what the API reported for it. A zone with characters but no reported tokens (border off) uses the call's
    overall ratio. `held_reply`: tokens of the written zone that are not in the request (delta request: the
    predecessor's reply, held by the API, about its output tokens)."""
    reported = {"read": call.get("cache_read_tokens") or 0,
                "write": max((call.get("cache_creation_tokens") or 0) - held_reply, 0), "uncached": call.get("tokens_in") or 0}
    shown = [b for b in blocks if b["in_context"]]
    if any(b["cache"] == "unplaced" for b in shown):  # a provider that does not say which blocks it read: one zone
        reported = {"unplaced": reported["read"] + reported["uncached"]}
    chars = {z: sum(b["chars"] for b in shown if b["cache"] == z) for z in reported}
    overall = sum(reported.values()) / (sum(chars.values()) or 1)
    for b in blocks:
        z = b.get("cache")
        if not b["in_context"] or z not in reported:
            b["tokens"] = 0
            continue
        ratio = reported[z] / chars[z] if reported[z] and chars[z] else overall
        b["tokens"] = round(b["chars"] * ratio)


#### [summary] ####
def _summary(blocks: list[dict]) -> dict:
    """Characters and estimated tokens in the prompt per author, and per cache zone."""
    by_author: dict[str, int] = {}
    by_cache: dict[str, int] = {}
    tokens_by_author: dict[str, int] = {}
    for b in blocks:
        if not b["in_context"]:
            continue
        by_author[b["author"]] = by_author.get(b["author"], 0) + b["chars"]
        by_cache[b["cache"]] = by_cache.get(b["cache"], 0) + b["chars"]
        tokens_by_author[b["author"]] = tokens_by_author.get(b["author"], 0) + b.get("tokens", 0)
    return {"chars_by_author": by_author, "chars_by_cache": by_cache, "tokens_by_author": tokens_by_author,
            "certain": sum(1 for b in blocks if b["certainty"] == "certain"), "blocks": len(blocks)}


def _unwrap(client: Client | None, text: str | None) -> str:
    """A harness may log an added text wrapped in its envelope, while the wire carries it bare (a system message)."""
    return client.unwrap(text) if client else (text or "").strip()


def _trigger(event: dict) -> str | None:
    """The harness event that ran a hook (UserPromptSubmit, PostToolUse:Bash): what a hook output links to on the
    session page, since the log does not name the script that wrote it."""
    return (event.get("detail") or {}).get("trigger")


def _chars(value: dict) -> int:
    return len(json.dumps({k: v for k, v in value.items() if k != "cache_control"}, ensure_ascii=False))


def _marker(value: dict) -> str | None:
    cc = value.get("cache_control")
    return (cc.get("ttl") or "5m") if isinstance(cc, dict) else None


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    return " ".join(c.get("text", f"<{c.get('type')}>") for c in content or [] if isinstance(c, dict))


def _preview(text) -> str:
    return " ".join(str(text or "").split())[:PREVIEW]
