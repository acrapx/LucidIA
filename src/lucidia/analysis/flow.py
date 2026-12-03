# Session flow (flow page): one session as a tree a reader can follow. Built from the client-side events, in the
# order the client chained them (each log entry names the one before it), joined to the LLM calls through request_id
# and to tool calls through tool_use_id.
#
#   opening               the session opens: new, resumed, cleared, compacted (the client's opening hooks ran)
#   exchange (one per human message)
#   ├── prompt            your message, with what the client added to it (UserPromptSubmit hooks, reminders)
#   ├── call              one LLM call: what was added to the context since the previous call (inputs), then what
#   │   │                 the model returned (thinking, text, tool calls)
#   │   └── tool_call     the tool run: Pre/PostToolUse hooks, its result, text its hooks injected
#   ├── side_calls        calls of this session that are not part of the conversation (auxiliary, or no client log)
#   └── end               end of turn: Stop hooks...
#
# Every node says whether it enters the model's context (in_context) or happens beside it (hooks, session records),
# and its place in the chain (order): the pages show the events in that order, their time beside them.
import heapq
import json
import sqlite3
from dataclasses import fields
from datetime import datetime

from ..config import call_cost
from ..contract.llm_contract import LLMContract
from ..storage import repository
from ..storage.layers import LayerMatcher
from . import cache as prompt_cache
from .harness import events_with_layers

IN_CONTEXT = {"prompt", "injection", "model_turn", "tool_call", "tool_result"}
# What a gateway says of a call (the fields of the contract that name it): carried by the call's node, as the page shows them.
GATEWAY_FIELDS = tuple(f.name for f in fields(LLMContract) if f.name.startswith("gateway"))
EXCERPT = 200  # characters of your message shown on an exchange line


#### [session_flow] ####
def session_flow(conn: sqlite3.Connection, matcher: LayerMatcher, session_id: str) -> dict:
    from .. import clients
    events = events_with_layers(conn, matcher, session_id)
    subagent = sum(1 for e in events if e.get("subagent"))
    client = clients.get(events[0]["client"]) if events else None
    calls = [c for c in repository.list_session_calls(conn, session_id) if c.get("message_count") is not None]
    builder = _Builder({c["request_id"]: c for c in calls if c.get("request_id")}, (client.knowledge if client else {}).get("opening"))
    main = chain_order([e for e in events if not e.get("subagent")])  # subagents: their own thread, not drawn yet
    if client and client.knowledge.get("joins") == "time":
        _join_by_time(main, calls)
    for order, event in enumerate(main):
        builder.add({**event, "order": order})
    items = builder.finish()
    exchanges = [x for x in items if x["node"] == "exchange"]
    _place_side_calls(exchanges, [c for c in calls if c.get("request_id") not in builder.used], builder.take_request)
    for exchange in exchanges:
        _group(exchange)
        _summarize(conn, exchange)
        for node in _walk(exchange):
            if node["node"] == "tool_call":
                node["target"] = event_target(conn, node)
    _place_openings(items)
    # the extensions: the hooks of the openings too, as the filter of the session list counts them (session_extensions)
    return {"session_id": session_id, "client": clients.page(client), "exchanges": items, "events": len(events) - subagent,
            "subagent_events": subagent, "calls": len(calls), "calls_joined": len(builder.used),
            "extensions": extensions(items, client.knowledge if client else {})}


#### [extensions] ####
EXTENSION_KINDS = ("skill", "agent", "mcp_server", "tool", "hook")  # in the order the page lists them


def extension_of(knowledge: dict, name: str, target: str | None) -> tuple[str, str]:
    """What a tool call uses, as the stack page names it: (kind, name). A tool that runs a skill or an agent is that
    skill or agent (its target); a tool of an MCP server is that server, named as the harness writes it
    (knowledge "mcp": mcp__<server>__<tool>, aliases); any other is the tool itself."""
    runs = (knowledge.get("tool_runs") or {}).get(name)
    if runs and target:
        return runs, target
    mcp = knowledge.get("mcp")
    if mcp and name.startswith(mcp["prefix"]):
        raw = name[len(mcp["prefix"]):].split(mcp["separator"])[0]
        for alias, shown in (mcp.get("aliases") or {}).items():
            if raw.startswith(alias):
                return "mcp_server", shown + raw[len(alias):].replace("_", " ")
        return "mcp_server", raw
    return "tool", name


def extensions(exchanges: list[dict], knowledge: dict) -> list[dict]:
    """Every extension the session used, once: [{kind, name, uses, failed, ms, rounds, events}]. uses: tool calls, or
    hook runs; failed: a tool result or a hook run that says it failed; ms: their run time, when the harness reports it;
    rounds: the seq of the calls they belong to (a hook run of your message or of a turn's end belongs to no call), to
    show only those rounds; events: the seq of each use (its line in the session), in the order of the session. A hook
    is named by its script, else by the event that ran it."""
    found: dict[tuple[str, str], dict] = {}

    def add(kind: str, name: str, failed: bool, ms: int | None, call: dict | None, seq: int | None) -> None:
        row = found.setdefault((kind, name), {"kind": kind, "name": name, "uses": 0, "failed": 0, "ms": None, "rounds": [], "events": []})
        row["uses"] += 1
        row["failed"] += failed
        if ms is not None:  # None when the harness reported no run time at all: shown ∅, never 0
            row["ms"] = (row["ms"] or 0) + ms
        if call is not None and call.get("seq") is not None and call["seq"] not in row["rounds"]:
            row["rounds"].append(call["seq"])
        if seq is not None:
            row["events"].append(seq)

    def walk(node: dict, call: dict | None) -> None:
        for child in node["children"]:
            here = child if child["node"] == "call" else call
            if child["node"] == "tool_call" and child.get("name"):
                result = next((c for c in child["children"] if c["node"] == "tool_result"), None)
                add(*extension_of(knowledge, child["name"], child.get("target")), bool(result and result.get("ok") is False),
                    result.get("ms") if result else None, here, child.get("seq"))
            elif child["node"] == "hook" and child.get("name") and not child["name"].startswith("async "):
                add("hook", child["name"], child.get("ok") is False, child.get("ms"), here, child.get("seq"))
            walk(child, here)

    for exchange in exchanges:
        walk(exchange, None)
    order = {k: i for i, k in enumerate(EXTENSION_KINDS)}
    return sorted(found.values(), key=lambda r: (order.get(r["kind"], len(order)), -r["uses"], r["name"]))


_RUN_TARGETS: dict[str, str | None] = {}  # raw_ref of a tool call that runs a skill or an agent -> what it runs: a log entry never changes


def session_extensions(conn: sqlite3.Connection) -> dict[str, dict[str, list[str]]]:
    """Per session, the extensions it used, named as extensions() names them, without building its tree: {session id:
    {kind: [names]}}, for the filters of the session list. Its events say it all, but for a tool that runs a skill or
    an agent: what it runs is read again from its log entry (event_target), once per entry. The events of a subagent
    are left out, as the tree leaves them out."""
    from .. import clients  # the clients use this engine: imported on call
    rows = conn.execute(
        "SELECT session_id, source, json_extract(payload, '$.event'), json_extract(payload, '$.name'), raw_ref FROM events"
        " WHERE kind = 'harness' AND session_id IS NOT NULL AND json_extract(payload, '$.event') IN ('tool_call', 'hook')"
        " AND json_extract(payload, '$.name') IS NOT NULL AND IFNULL(json_extract(payload, '$.subagent'), 0) = 0")
    found: dict[str, dict[str, dict[str, None]]] = {}
    for sid, source, event, name, raw_ref in rows:
        if event == "hook":
            if name.startswith("async "):  # an async reply names no script
                continue
            kind, shown = "hook", name
        else:
            client = clients.get(source)
            knowledge = client.knowledge if client else {}
            target = None
            if (knowledge.get("tool_runs") or {}).get(name):
                if raw_ref not in _RUN_TARGETS:
                    _RUN_TARGETS[raw_ref] = event_target(conn, {"raw_ref": raw_ref, "client": source})
                target = _RUN_TARGETS[raw_ref]
            kind, shown = extension_of(knowledge, name, target)
        found.setdefault(sid, {}).setdefault(kind, {})[shown] = None
    return {sid: {kind: list(names) for kind, names in kinds.items()} for sid, kinds in found.items()}


#### [chain_order] ####
def chain_order(events: list[dict]) -> list[dict]:
    """The events in the order the harness chained them: each log entry names the entry before it (parent_id), and
    always comes after it here, whatever their times. The chain is a tree, not a line (two tools asked at once both
    follow the same entry, so do their results): between entries the chain does not order, the time does. The events
    of one entry keep their order; an entry whose parent is not among these events is placed by its time alone.
    Why: the harness may stamp a text it prepared just before your message, then chain it after it."""
    entries: dict[str, list[dict]] = {}
    for e in events:  # events come by time: the rank of an entry is the one of its first event
        entries.setdefault(e.get("event_id") or f"seq:{e['seq']}", []).append(e)
    rank = {key: i for i, key in enumerate(entries)}
    children: dict[str, list[str]] = {}
    ready = []
    for key, group in entries.items():
        parent = group[0].get("parent_id")
        if parent in entries and parent != key:
            children.setdefault(parent, []).append(key)
        else:
            ready.append((rank[key], key))
    heapq.heapify(ready)
    out, done = [], set()
    while ready:
        _, key = heapq.heappop(ready)
        done.add(key)
        out.extend(entries[key])
        for child in children.get(key, []):
            heapq.heappush(ready, (rank[child], child))
    for key, group in entries.items():  # a loop in the chain (never seen): its entries at the end, by time
        if key not in done:
            out.extend(group)
    return out


#### [event_text] ####
def event_text(conn: sqlite3.Connection, event: dict) -> str | None:
    """Readable text of one harness event (client, raw_ref), read again from its stored log entry by the
    client's parser."""
    return _from_entry(conn, event, "texts")


def event_target(conn: sqlite3.Connection, event: dict) -> str | None:
    """What one harness event acts on (the file a tool call reads or writes, the command it runs...), read the
    same way."""
    return _from_entry(conn, event, "targets")


def event_inputs(conn: sqlite3.Connection, event: dict) -> dict | None:
    """What the harness built one harness event from (the fields of an attachment), read the same way."""
    return _from_entry(conn, event, "inputs")


def _from_entry(conn: sqlite3.Connection, event: dict, view: str):
    stored = repository.get_raw_entry(conn, repository.entry_ref(event["raw_ref"]))
    from .. import clients  # the clients use this engine: imported on call
    client = clients.get(event.get("client"))
    parser = client.parser if client else None
    if stored is None or parser is None:
        return None
    values = getattr(parser, view)(json.loads(stored.entry))
    index = int(event["raw_ref"].rsplit("#", 1)[1])
    return values[index] if index < len(values) else None


#### [Builder] ####
class _Builder:
    """Walks the events in chain order. Anchors: the open exchange, its prompt, the last call, the tool calls seen,
    and the opening of the session when no message has followed it yet.
    opening: the harness's opening event ({"trigger": "SessionStart", "sources": {...}}), None if it has none."""

    def __init__(self, calls: dict[str, dict], opening: dict | None = None):
        self.calls = calls
        self.used: set[str] = set()     # request_id of the calls joined to client events
        self.items: list[dict] = []       # openings and exchanges, in chain order
        self.exchange: dict | None = None
        self.last_call = None
        self.tools: dict[str, dict] = {}  # tool_use_id -> tool_call node
        self.pending: list[dict] = []     # added since the last call: inputs of the next call, or end of turn
        self.opening_trigger = (opening or {}).get("trigger")
        self.opening: dict | None = None  # the opening no message has followed yet
        self.carry: list[dict] = []       # added to the context since that opening: sent with your next message
        self.last_at: str | None = None   # time of the event before, for the gap an opening shows
        # The client's records of its requests: each goes with its call, last of what prepares it; the record of a
        # shape (system prompt, tools) goes just before the first request of that shape. Joined to no call: kept
        # in place (an interrupted request); joined to a call with no reply logged: put with that call afterwards.
        self.requests: dict[str, dict] = {}  # request_id -> its record, until its call shows up
        self.shapes: dict[str, dict] = {}    # shape hash -> its record, until a request of that shape is placed

    def _open(self, prompt: dict | None) -> None:
        self.exchange = {"node": "exchange", "prompt": prompt, "at": prompt["at"] if prompt else None,
                         "in_context": True, "children": [prompt] if prompt else []}
        self.items.append(self.exchange)
        self.last_call = None

    def _close(self) -> None:
        if self.pending and self.exchange is not None:
            self.exchange["children"].append(_group_node("end", self.pending))
        self.pending = []

    def _source(self, e: dict) -> str | None:
        """Why the session opened ("startup", "resume"...), when e is a run of the harness's opening hooks; "" for an
        opening that says no reason; None for any other event. An async hook answers late: it opens nothing."""
        trigger = (e.get("detail") or {}).get("trigger") or ""
        if e["event"] != "hook" or not self.opening_trigger or (e.get("name") or "").startswith("async "):
            return None
        event, _, source = trigger.partition(":")
        return source if event == self.opening_trigger else None

    # Seconds around your message within which a run of the opening hooks chained after it is part of its answer: up to
    # 10 s after, and 2 s before (stamped a millisecond before the message, chained after it: seen 2026-11-13).
    STARTS_WITH_MESSAGE = (-2.0, 10.0)

    def _starts_with_message(self, node: dict) -> bool:
        """Whether a run of the opening hooks belongs to the message just sent: chained right after it, before any call
        answers it. An editor's extension starts the harness on the first message of a session opened earlier, or
        resumes it on a message (VS Code: SessionStart:startup or :resume with your message): that is no new session,
        and the reply is that message's."""
        prompt = self.exchange["prompt"] if self.exchange else None
        if prompt is None or self.last_call is not None or self.opening is not None:
            return False
        try:
            gap = (datetime.fromisoformat(node["at"]) - datetime.fromisoformat(prompt["at"])).total_seconds()
        except (TypeError, ValueError):
            return False
        before, after = self.STARTS_WITH_MESSAGE
        return before <= gap <= after

    def _mark_opening(self, node: dict, source: str, after: str | None) -> None:
        """A run of an opening hook: the opening no message has followed yet, if it says the same reason, else a new
        one (after: the time of the fact before it). What the open exchange still had pending ends its turn first."""
        if self.opening is None or self.opening["source"] != (source or None):
            self._close()
            self.opening = {"node": "opening", "source": source or None, "at": node["at"], "after": after,
                            "in_context": False, "children": []}
            self.items.append(self.opening)
        self.opening["children"].append(node)

    def add(self, e: dict) -> None:
        node = _event_node(e)
        kind = e["event"]
        source = self._source(e)
        after, self.last_at = self.last_at, node["at"]
        if source is not None:
            if self._starts_with_message(node):  # the harness started to answer the message just sent: no new opening
                self.exchange["prompt"]["children"].append(node)
                return
            self._mark_opening(node, source, after)
            return
        if kind == "request":
            detail = e.get("detail") or {}
            if e.get("name") == "api-request-shape" and detail.get("shape"):
                self.shapes[detail["shape"]] = node
                return
            if e.get("request_id"):
                node["request_id"], node["shape"] = e["request_id"], detail.get("shape")
                self.requests[e["request_id"]] = node
                return
            for record in [*self._shape_of(detail.get("shape")), node]:  # interrupted: where the harness logged it
                self._place(record, after)
            return
        if kind == "prompt":
            prompt = self.exchange["prompt"] if self.exchange else None
            if prompt and prompt["event_id"] == e.get("event_id"):  # one message, several blocks (text + image)
                prompt["chars"] = (prompt["chars"] or 0) + (node["chars"] or 0)
                return
            self._close()
            self._open(node)
            node["children"].extend(self.carry)  # added after the opening, before your message: sent with it
            self.carry, self.opening = [], None
            return
        if kind in ("model_turn", "tool_call") and e.get("request_id"):
            if self.exchange is None or self.opening is not None:  # a reply with no message of yours before it
                self._open(None)
                self.exchange["at"] = node["at"]
                self.exchange["children"].extend(self.carry)
                self.carry, self.opening = [], None
            call = self._call(e["request_id"], node["at"])
            call["children"].append(node)
            if kind == "tool_call" and e.get("tool_use_id"):
                self.tools[e["tool_use_id"]] = node
            return
        self._place(node, after, e.get("tool_use_id"))

    def _place(self, node: dict, after: str | None, tool_use_id: str | None = None) -> None:
        """Any other event: with its tool, with the opening, with your message, or with the next call."""
        tool = self.tools.get(tool_use_id)
        if tool is not None:  # its result, its hooks, what its hooks injected
            tool["children"].append(node)
        elif self.opening is not None or self.exchange is None:  # the session has opened, no message yet
            if node["in_context"]:
                self.carry.append(node)
            else:
                if self.opening is None:  # nothing logged the opening: the line still says where the session starts
                    self._mark_opening(node, "", after)
                    return
                self.opening["children"].append(node)
        elif self.last_call is None and self.exchange["prompt"] is not None:  # sent along with your message
            self.exchange["prompt"]["children"].append(node)
        else:
            self.pending.append(node)

    def _shape_of(self, shape: str | None) -> list[dict]:
        """The record of a shape, the first time a request of that shape is placed; [] after (shown once)."""
        node = self.shapes.pop(shape, None) if shape else None
        return [node] if node else []

    def take_request(self, request_id: str | None) -> list[dict]:
        """The record of the request of one call, and its shape when first used; [] when none."""
        node = self.requests.pop(request_id, None) if request_id else None
        return [*self._shape_of(node.get("shape")), node] if node else []

    def _call(self, request_id: str, at: str) -> dict:
        if self.last_call and self.last_call["request_id"] == request_id:
            return self.last_call
        call = _call_node(self.calls.get(request_id), request_id, at)
        self.pending.extend(self.take_request(request_id))
        if self.pending:
            call["children"].append(_group_node("inputs", self.pending))
            self.pending = []
        if request_id in self.calls:
            self.used.add(request_id)
        self.exchange["children"].append(call)
        self.last_call = call
        return call

    def finish(self) -> list[dict]:
        self._close()
        if self.carry:  # added after the last opening, no message followed: never sent
            self.opening["children"].extend(self.carry)
            self.carry = []
        return [x for x in self.items if x["children"]]


def _event_node(e: dict) -> dict:
    return {"node": e["event"], "seq": e["seq"], "order": e.get("order"), "client": e["client"], "raw_ref": e["raw_ref"],
            "event_id": e.get("event_id"), "name": e.get("name"), "paths": e.get("paths") or [],
            "trigger": (e.get("detail") or {}).get("trigger"), "layer": e.get("layer"), "chars": e.get("chars"),
            "ms": e.get("duration_ms"), "ok": e.get("ok"), "at": e["started_at"], "in_context": e["event"] in IN_CONTEXT,
            "children": []}


def _call_node(call: dict | None, request_id: str | None, at: str) -> dict:
    """call None: the harness recorded a reply whose LLM call the proxy did not capture."""
    node = {"node": "call", "request_id": request_id, "captured": call is not None, "at": call["started_at"] if call else at,
            "in_context": True, "children": []}
    if call:
        parts = [call.get("tokens_in"), call.get("cache_read_tokens"), call.get("cache_creation_tokens")]
        node.update(seq=call["seq"], model=call.get("model"), request_class=call.get("request_class"),
                    context=None if all(p is None for p in parts) else sum(p or 0 for p in parts),
                    cache_read=call.get("cache_read_tokens"), cache_write=call.get("cache_creation_tokens"),
                    uncached=call.get("tokens_in"), out=call.get("tokens_out"), thinking=call.get("thinking_tokens"),
                    ms=call.get("latency_ms"), status=call.get("status_code"), cost=call_cost(call),
                    cache_keeps=prompt_cache.rule_of(call).keeps)  # what its provider keeps of what it computed
        if call.get("gateway"):  # the call went through a gateway: what it says of it (contract/llm_contract.py)
            node.update(vendor=call.get("vendor"), **{k: call.get(k) for k in GATEWAY_FIELDS})
    return node


def _group_node(kind: str, children: list[dict]) -> dict:
    return {"node": kind, "at": children[0]["at"], "in_context": any(c["in_context"] for c in children), "children": children}


#### [join by time] ####
def _join_by_time(events: list[dict], calls: list[dict]) -> None:
    """A harness whose log names no request (knowledge "joins": "time"): each of its replies (the model_turn and
    tool_call events of one log entry) gets the request_id of the latest main call started before it was logged,
    each call taken once. A reply logged before any captured call (the proxy was not running) stays unjoined. Replies
    already joined (their log names their request) keep theirs, and their calls are not given again."""
    main = sorted((c for c in calls if c.get("request_id") and c.get("request_class") != "auxiliary"),
                  key=lambda c: c["started_at"])
    used, by_entry = {e["request_id"] for e in events if e.get("request_id")}, {}
    for e in events:
        if e.get("event") not in ("model_turn", "tool_call") or e.get("request_id"):
            continue
        entry = e["raw_ref"].rsplit("#", 1)[0]
        if entry not in by_entry:
            before = [c for c in main if c["started_at"] <= e["started_at"] and c["request_id"] not in used]
            by_entry[entry] = before[-1]["request_id"] if before else None
            used.add(by_entry[entry])
        e["request_id"] = by_entry[entry]


#### [side_calls] ####
def _place_side_calls(exchanges: list[dict], calls: list[dict], take_request) -> None:
    """Calls of the session not joined to harness events go to the exchange running when they started: auxiliary calls
    (title, summaries...) and calls whose reply the client log does not hold (an error, log not collected yet). The
    client's record of the request, when joined to one of them, goes with it (take_request: request_id -> records)."""
    if not exchanges:
        return
    starts = [(_time(x["at"]), x) for x in exchanges]
    placed: dict[int, list[dict]] = {}
    for call in calls:
        at = _time(call["started_at"])
        target = next((x for start, x in reversed(starts) if start <= at), exchanges[0])
        node = _call_node(call, call.get("request_id"), call["started_at"])
        records = take_request(call.get("request_id"))
        if records:
            node["children"].append(_group_node("inputs", records))
        placed.setdefault(id(target), []).append(node)
    for exchange in exchanges:
        side = placed.get(id(exchange))
        if side:
            node = _group_node("side_calls", side)
            node["in_context"] = False  # not part of the conversation the main calls carry
            exchange["children"].append(node)


#### [openings] ####
def _place_openings(items: list[dict]) -> None:
    """What an opening says about its place: the time since the fact before it (since_ms, None for the first one)
    and until the next message (until_ms, None when none followed)."""
    for k, item in enumerate(items):
        if item["node"] != "opening":
            continue
        at = _time(item["at"])
        item["since_ms"] = int((at - _time(item["after"])).total_seconds() * 1000) if item.get("after") else None
        following = next((x for x in items[k + 1:] if x["node"] == "exchange"), None)
        item["until_ms"] = int((_time(following["at"]) - at).total_seconds() * 1000) if following else None


#### [group] ####
def _group(node: dict) -> None:
    """Consecutive nodes beside the context (hook runs, session records) become one `aside` node: a turn end with
    seven Stop hooks reads as one line, opened on demand."""
    children, run = [], []
    for child in node["children"]:
        _group(child)
        if not child["in_context"] and child["node"] in ("hook", "session"):
            run.append(child)
            continue
        children.extend(_flush(run))
        run = []
        children.append(child)
    children.extend(_flush(run))
    node["children"] = children


def _flush(run: list[dict]) -> list[dict]:
    if len(run) < 2:
        return run
    aside = _group_node("aside", run)
    aside["ms"] = sum(c.get("ms") or 0 for c in run)
    triggers = {c.get("trigger") for c in run}
    aside["trigger"] = triggers.pop() if len(triggers) == 1 else None
    return [aside]


#### [summarize] ####
def _summarize(conn: sqlite3.Connection, exchange: dict) -> None:
    """Exchange line: your message (in full, and its start), the final answer, calls made, context size at the end,
    output, working time, what was added to the context, what ran beside it."""
    prompt = exchange["prompt"]
    if prompt:
        text = event_text(conn, prompt) or ""
        exchange["text"] = text
        exchange["excerpt"] = " ".join(text.split())[:EXCERPT]
    nodes = list(_walk(exchange))
    calls = [n for n in exchange["children"] if n["node"] == "call"]
    exchange["answer"] = _final_answer(conn, calls)
    measured = [c for c in calls if c.get("context") is not None]
    # Duration: from your message to the model's last output (what is logged later, at your next message, is not work).
    work = [_time(n["at"]) for n in nodes if n["node"] in ("prompt", "model_turn", "tool_call", "tool_result")]
    exchange.update(
        calls=len(calls),
        context=measured[-1]["context"] if measured else None,
        out=sum(c.get("out") or 0 for c in calls) if measured else None,
        ms=int((max(work) - min(work)).total_seconds() * 1000) if work else None,
        added=sum(n.get("chars") or 0 for n in nodes if n["in_context"] and "seq" in n and n["node"] != "call"),
        aside=sum(1 for n in nodes if n["node"] in ("hook", "session")),
        aside_ms=sum(n.get("ms") or 0 for n in nodes if n["node"] == "hook"),
    )


def _final_answer(conn: sqlite3.Connection, calls: list[dict]) -> str | None:
    """Text of the last call of the loop when it asked for no tool: the answer shown to the human. None while the
    loop is still running, or when it was interrupted."""
    outputs = calls[-1]["children"] if calls else []
    if any(n["node"] == "tool_call" for n in outputs):
        return None
    texts = [event_text(conn, n) for n in outputs if n["node"] == "model_turn" and n["name"] == "text"]
    return "\n\n".join(t for t in texts if t) or None


def _walk(node: dict):
    for child in node["children"]:
        yield child
        yield from _walk(child)


def _time(iso: str) -> datetime:
    return datetime.fromisoformat(iso)
