# The stats page (/stats): everything the proxy and the harnesses' own logs hold, counted once and handed to the page as
# one JSON document (compute). Usage over time, tokens and API price, speed, tools, context and quota, waste, what-ifs,
# records. Vendor-, model- and harness-agnostic: what a harness calls its tools lives in its knowledge (`tool_kinds`,
# `tool_runs`, `mcp`), the prices in pricing.py. Read from the stored calls and events on every request: the database is
# small enough (a few thousand rows) for that.
#
# Two kinds of calls are stored. Inference calls (they carry messages: `message_count`) are what the figures are about;
# every other call the proxy let through (telemetry, bootstrap, heartbeats) is counted apart, never in an average.
#
# `redact`: every name that says something about the machine or its owner (folders, files, commands, servers, skills,
# hooks, session ids) comes out as a label ("project-1", "file-3.py"), numbered by how often it appears, and the links
# into the other pages are left out. The labels are made here, so a page saved from this data can be shared as it is.
import json
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from functools import cached_property
from posixpath import basename, splitext

from .. import clients, pricing
from ..config import call_cost, context_window
from ..storage import repository

IDLE = 300  # seconds: a longer gap between two events of a session is a pause, not work
TOP = 8  # rows of a ranking
SESSIONS_MAX = 300  # rows of the sessions table
SCATTER_MAX = 400
QUOTA_MAX = 300  # points of the quota curve
CACHE_TTL = {"short": 300, "long": 3600}  # seconds a prompt cache entry lives (5 minutes, or 1 hour when written so)
LATENCY_BUCKETS = ((1, "<1"), (2, "1-2"), (5, "2-5"), (10, "5-10"), (30, "10-30"), (60, "30-60"), (float("inf"), ">60"))  # seconds
# The events the figures read: what the harness logged around the calls. (The `session` events of a layer, by far the
# most numerous, are bookkeeping.)
EVENTS = ("prompt", "tool_call", "tool_result", "hook", "model_turn")
# Commands whose name says nothing about the owner: kept as they are when redacting, the other ones are labelled.
COMMON_COMMANDS = frozenset("""awk bash bat bun cargo cat chmod cp curl cut date df diff docker du echo fd file find git go grep
    head jq kill ln ls make mkdir mv node npm npx pip pnpm ps pytest python python3 rg rm sed sh sort sqlite3 ssh tail tar tee
    touch tree uv uvx wc which xargs yarn""".split())
PROGRAM = re.compile(r"^[A-Za-z][A-Za-z0-9_.+-]*$")  # what the name of a program looks like: not a brace, a flag, a number
SKIPPED_COMMANDS = frozenset({"cd", "export", "set", "unset", "source", ".", "true", "false", "then", "do", "done", "fi", "else", "(", ")"})
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
UUID_LIKE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]{20,}|\b(?:cse|sdk|req)_?[\w-]{6,}")

_attributed: dict[str, dict | None] = {}  # raw_ref of a call -> what its request holds by author (a call never changes)


#### [helpers] ####
def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone()


def _pct(values, p: float):
    """The p-th percentile (0-100) of the numbers given, None when there are none."""
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    k = (len(v) - 1) * p / 100
    low = int(k)
    high = min(low + 1, len(v) - 1)
    return v[low] + (v[high] - v[low]) * (k - low)


def _share(part, whole):
    return part / whole if whole else None


def _context(call: dict) -> int | None:
    """The whole input of a call: uncached, read from the cache, written to it. None when the call gives none."""
    parts = (call.get("tokens_in"), call.get("cache_read_tokens"), call.get("cache_creation_tokens"))
    return None if all(p is None for p in parts) else sum(p or 0 for p in parts)


def _end(call: dict) -> datetime:
    return call["_t"] + timedelta(milliseconds=call.get("latency_ms") or 0)


def _klass(call: dict) -> str:
    return call.get("request_class") or "main"


def _window(call: dict) -> int | None:
    return call.get("context_window") or context_window(call.get("model"))


def _segments(command: str) -> list[str]:
    """The parts of a shell line between && || ; | and line breaks, outside quotes. A heredoc ends the line: its body is a
    text, not commands."""
    parts, current, quote, i = [], [], None, 0
    while i < len(command):
        ch = command[i]
        if quote:
            current.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < len(command):
                current.append(command[i + 1])
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            current.append(ch)
        elif command.startswith("<<", i) and not command.startswith("<<<", i):
            break
        elif command.startswith(("&&", "||"), i):
            parts.append("".join(current))
            current = []
            i += 1
        elif ch in ";|\n":
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
        i += 1
    parts.append("".join(current))
    return parts


def _command_names(command: str) -> list[str]:
    """The program each part of a shell line runs (a && b | c: a, b, c), without the folder it is called from and without
    the words that only prepare or glue (cd, export, VAR=value)."""
    names = []
    for part in _segments(command or ""):
        words = part.split()
        while words and ASSIGNMENT.match(words[0]):
            words.pop(0)
        if not words:
            continue
        name = basename(words[0].strip("\"'$()`"))
        if PROGRAM.match(name) and name not in SKIPPED_COMMANDS:
            names.append(name)
    return names


def _endpoint_kind(endpoint: str | None) -> str:
    """A path without its query and with its ids blanked, to group the calls that are not inference."""
    return UUID_LIKE.sub("…", (endpoint or "?").split("?")[0])


#### [Names] ####
class _Names:
    """Labels for the names that say something about the machine (see the top of this file). Not redacting: the name itself."""

    def __init__(self, redact: bool):
        self.redact = redact
        self._labels: dict[str, dict[str, str]] = {}

    def rank(self, kind: str, values) -> None:
        """Number the values of one kind by how often they appear (1 = the most frequent)."""
        if self.redact:
            self._labels[kind] = {v: f"{kind}-{i}" for i, (v, _) in enumerate(Counter(v for v in values if v).most_common(), 1)}

    def set(self, kind: str, labels: dict[str, str]) -> None:
        if self.redact:
            self._labels[kind] = labels

    def __call__(self, kind: str, value):
        if not self.redact or not value:
            return value
        label = self._labels.get(kind, {}).get(value, f"{kind}-?")
        if kind == "file":  # the extension says what kind of file, not whose
            return label + splitext(value)[1]
        return label


#### [load] ####
def _bounds(since: str | None, until: str | None):
    """The period as two instants (local time, the end excluded): `since` and `until` are days (YYYY-MM-DD), `until` included."""
    low = datetime.fromisoformat(since).astimezone() if since else None
    high = datetime.fromisoformat(until).astimezone() + timedelta(days=1) if until else None
    return low, high


def _load_calls(conn: sqlite3.Connection, inside) -> list[dict]:
    calls = []
    for call in repository.list_llm_calls(conn):
        call["_t"] = _ts(call["started_at"])
        if inside(call["_t"]):
            call["_cost"] = call_cost(call) if call.get("message_count") is not None else None
            calls.append(call)
    return calls


def _load_events(conn: sqlite3.Connection, inside) -> list[dict]:
    marks = ",".join("?" * len(EVENTS))
    rows = conn.execute(
        "SELECT rowid, json_extract(payload, '$.client'), json_extract(payload, '$.event'), started_at,"
        " json_extract(payload, '$.name'), session_id, json_extract(payload, '$.subagent'),"
        " json_extract(payload, '$.tool_use_id'), json_extract(payload, '$.chars'), json_extract(payload, '$.duration_ms'),"
        " json_extract(payload, '$.ok'), raw_ref FROM events WHERE kind = 'harness' AND json_extract(payload, '$.layer') IS NULL"
        f" AND json_extract(payload, '$.event') IN ({marks})", EVENTS)
    events = []
    for seq, client, event, started, name, sid, sub, use_id, chars, ms, ok, ref in rows:
        t = _ts(started)
        if inside(t):
            events.append({"seq": seq, "client": client, "event": event, "_t": t, "name": name, "session_id": sid,
                           "subagent": bool(sub), "tool_use_id": use_id, "chars": chars or 0, "duration_ms": ms,
                           "ok": None if ok is None else bool(ok), "raw_ref": ref})
    return sorted(events, key=lambda e: e["_t"])


def _read_targets(conn: sqlite3.Connection, events: list[dict]) -> None:
    """Fill `target` on every tool call: the file it reads or writes, the command it runs, the skill it loads. The parser
    of its harness reads it from the stored log entry (what the session page does)."""
    entries: dict[str, dict | None] = {}
    for e in events:
        e["target"] = None
        client = clients.get(e["client"])
        if e["event"] != "tool_call" or client is None or not hasattr(client.parser, "targets"):
            continue
        ref, _, index = e["raw_ref"].rpartition("#")
        if ref not in entries:
            stored = repository.get_raw_entry(conn, ref)
            try:
                entries[ref] = json.loads(stored.entry) if stored else None
            except ValueError:
                entries[ref] = None
        entry = entries[ref]
        if not isinstance(entry, dict):
            continue
        try:
            found = client.parser.targets(entry)
            e["target"] = found[int(index)]
        except (AttributeError, IndexError, TypeError, ValueError, KeyError):
            pass


class _Data:
    """What every section reads: the calls and events of the period, and what comes from reading them once."""

    def __init__(self, conn, matcher, since, until, redact):
        self.conn, self.matcher = conn, matcher
        self.now = datetime.now().astimezone()
        self.since, self.until = since, until
        low, high = _bounds(since, until)
        inside = lambda t: (low is None or t >= low) and (high is None or t < high)  # noqa: E731
        self.calls = _load_calls(conn, inside)
        self.infer = [c for c in self.calls if c.get("message_count") is not None]
        self.other = [c for c in self.calls if c.get("message_count") is None]
        self.events = _load_events(conn, inside)
        _read_targets(conn, self.events)
        self.tool_calls = [e for e in self.events if e["event"] == "tool_call"]
        self.results = {e["tool_use_id"]: e for e in self.events if e["event"] == "tool_result" and e["tool_use_id"]}
        self.prompts = [e for e in self.events if e["event"] == "prompt" and not e["subagent"]]
        ids = sorted({c["session_id"] for c in self.infer if c.get("session_id")} | {e["session_id"] for e in self.events if e["session_id"]})
        self.facts = clients.session_facts(conn, ids if len(ids) <= 500 else None)
        self.knowledge = {cid: (clients.get(cid).knowledge if clients.get(cid) else {}) for cid in {e["client"] for e in self.events}}
        self.names = _Names(redact)
        self._rank_names()
        by_session = defaultdict(list)
        for c in self.infer:
            if c.get("session_id"):
                by_session[c["session_id"]].append(c)
        self.by_session = {sid: sorted(cs, key=lambda c: c["_t"]) for sid, cs in by_session.items()}
        self.windows = {"llm": _window_of(self.calls), "tools": _window_of(self.tool_calls)}
        # The harness of each session: the source of its log lines (one query for the sessions with calls only).
        self.harness_of = {e["session_id"]: e["client"] for e in self.events if e["session_id"]}
        rest = [sid for sid in self.by_session if sid not in self.harness_of]
        for i in range(0, len(rest), 500):
            part = rest[i:i + 500]
            self.harness_of.update(conn.execute(
                f"SELECT session_id, MIN(source) FROM events WHERE kind = 'harness' AND session_id IN ({','.join('?' * len(part))})"
                " GROUP BY session_id", part).fetchall())

    def harness_name(self, session_id: str | None) -> str | None:
        cid = self.harness_of.get(session_id) if session_id else None
        client = clients.get(cid) if cid else None
        return client.name if client else cid

    def kind_of(self, event: dict) -> str | None:
        """What a tool call does (read, edit, command, search, web), by the way its harness names its tools."""
        return (self.knowledge.get(event["client"]) or {}).get("tool_kinds", {}).get(event["name"])

    @cached_property
    def sessions(self) -> list[dict]:
        return _sessions(self)

    @cached_property
    def turns(self) -> list[dict]:
        return _turns(self)

    @cached_property
    def stamps(self) -> dict[str, list[datetime]]:
        """Every instant something happened in a session (a call sent and answered, a message, a tool call and its result),
        in order: the time of a session is read from them."""
        found: dict[str, list[datetime]] = defaultdict(list)
        for c in self.infer:
            if c.get("session_id"):
                found[c["session_id"]] += [c["_t"], _end(c)]
        for e in self.events:
            if e["session_id"] and e["event"] != "hook":
                found[e["session_id"]].append(e["_t"])
        for times in found.values():
            times.sort()
        return found

    def mcp(self, event: dict) -> tuple[str, str] | None:
        """(server, tool) of a tool of an MCP server, by the way its harness names them; None for any other tool."""
        rule = (self.knowledge.get(event["client"]) or {}).get("mcp") or {"prefix": "mcp__", "separator": "__", "aliases": {}}
        name = event["name"] or ""
        if not name.startswith(rule["prefix"]):
            return None
        server, _, tool = name[len(rule["prefix"]):].partition(rule["separator"])
        for prefix, shown in (rule.get("aliases") or {}).items():
            if server.startswith(prefix):
                server = shown + server[len(prefix):]
        return server or "?", tool or "?"

    def runs(self, event: dict) -> str | None:
        """What a tool call runs of your stack: "skill" or "agent" (the one its target names), None for any other tool."""
        return (self.knowledge.get(event["client"]) or {}).get("tool_runs", {}).get(event["name"])

    def _rank_names(self) -> None:
        n = self.names
        n.rank("project", [f.get("workdir") for f in self.facts.values()])
        n.rank("file", [e["target"] for e in self.tool_calls if self.kind_of(e) in ("read", "edit")])
        n.rank("command", [c for e in self.tool_calls if self.kind_of(e) == "command" for c in _command_names(e["target"])
                           if c not in COMMON_COMMANDS])
        n.rank("server", [self.mcp(e)[0] for e in self.tool_calls if self.mcp(e)])
        n.rank("tool", [self.mcp(e)[1] for e in self.tool_calls if self.mcp(e)])
        n.rank("skill", [e["target"] for e in self.tool_calls if self.runs(e) == "skill"])
        n.rank("agent", [e["target"] for e in self.tool_calls if self.runs(e) == "agent"])
        n.rank("hook", [e["name"] for e in self.events if e["event"] == "hook" and not (e["name"] or "").startswith("async ")])
        if n.redact:  # sessions are numbered by when they began, not by size
            n.set("session", {sid: f"session-{i}" for i, (sid, _) in enumerate(sorted(self.stamps.items(), key=lambda s: s[1][0]), 1)})

    def tool_label(self, event: dict) -> str:
        found = self.mcp(event)
        if found and self.names.redact:
            return f"{self.names('server', found[0])} · {self.names('tool', found[1])}"
        return event["name"] or "?"

    def link(self, seq, session_id=None) -> dict:
        """Where the row of a call is in the other pages. Left out when redacting (it would give the ids away)."""
        return {} if self.names.redact else {"seq": seq, "session": session_id}


def _window_of(rows: list[dict]) -> list | None:
    return [min(r["_t"] for r in rows).isoformat(), max(r["_t"] for r in rows).isoformat()] if rows else None


#### [overview] ####
def _overview(d: _Data) -> dict:
    infer = d.infer
    cost = sum(c["_cost"]["total"] for c in infer if c["_cost"])
    cache = _cache_totals(infer)
    other = Counter(_endpoint_kind(c.get("endpoint")) for c in d.other)
    days = len({c["_t"].date() for c in infer} | {e["_t"].date() for e in d.events})
    priced_turns = [t["cost"] for t in d.turns if t["cost"] is not None]
    no_cache = sum(c["_cost"]["no_cache"] for c in infer if c["_cost"])
    paid_input = sum(c["_cost"][k] for c in infer if c["_cost"] for k in ("read", "write", "uncached"))
    return {"calls_stored": len(d.calls), "inference": len(infer), "other": len(d.other),
            "other_top": [{"what": w, "calls": n} for w, n in other.most_common(5)],
            # sessions: every one of the period; typed: the ones with a message you typed (the others were started by
            # a hook, a script or a scheduled job)
            "sessions": len(d.sessions), "sessions_typed": sum(1 for s in d.sessions if s["prompts"]), "days": days,
            "first": (_window_of(d.calls) or [None])[0], "last": (_window_of(d.calls) or [None, None])[1],
            "cost": cost, "unpriced": sum(1 for c in infer if c["_cost"] is None and c.get("tokens_in") is not None),
            "cost_per_day": _share(cost, days), "cost_per_prompt": _share(sum(priced_turns), len(priced_turns)),
            "saving": no_cache - paid_input if any(c["_cost"] for c in infer) else None,
            "tokens_out": sum(c.get("tokens_out") or 0 for c in infer), "hit": cache["hit"],
            "active_s": sum(s["active_s"] for s in d.sessions), "tool_calls": len(d.tool_calls), "prompts": len(d.prompts),
            "windows": d.windows}


# The figures of the overview compared with the period before (the same length, just before it).
COMPARED = ("cost", "prompts", "active_s", "sessions_typed", "hit", "cost_per_prompt", "tool_calls")


def _previous(conn, since: str | None, until: str | None) -> dict | None:
    """The overview's figures for the period of the same length just before this one: None for "everything" (no start).
    Its `since` and `until` (days, both included) say which it is."""
    if not since:
        return None
    first = datetime.fromisoformat(since).date()
    last = datetime.fromisoformat(until).date() if until else datetime.now().astimezone().date()
    length = (last - first).days + 1
    p_until = first - timedelta(days=1)
    p_since = p_until - timedelta(days=length - 1)
    d = _Data(conn, None, p_since.isoformat(), p_until.isoformat(), False)
    o = _overview(d)
    return {"since": p_since.isoformat(), "until": p_until.isoformat(), **{k: o[k] for k in COMPARED}}


def _cache_totals(calls: list[dict]) -> dict:
    read = sum(c.get("cache_read_tokens") or 0 for c in calls)
    write = sum(c.get("cache_creation_tokens") or 0 for c in calls)
    fresh = sum(c.get("tokens_in") or 0 for c in calls)
    return {"read": read, "write": write, "uncached": fresh, "hit": _share(read, read + write + fresh)}


#### [usage] ####
def _sessions(d: _Data) -> list[dict]:
    """One row per session of the period: when, how long (span, and the time something happened: every gap under IDLE),
    how much, what it ran on. Most recent first."""
    rows = []
    for sid, times in d.stamps.items():
        active = sum(g for g in ((b - a).total_seconds() for a, b in zip(times, times[1:])) if g <= IDLE)
        calls = d.by_session.get(sid, [])
        facts = d.facts.get(sid, {})
        priced = [c["_cost"]["total"] for c in calls if c["_cost"]]
        read = sum(c.get("cache_read_tokens") or 0 for c in calls)
        total = sum(_context(c) or 0 for c in calls)
        rows.append({**({} if d.names.redact else {"link": sid}), "label": d.names("session", sid) if d.names.redact else sid[:8],
                     "first": times[0].isoformat(), "last": times[-1].isoformat(), "span_s": (times[-1] - times[0]).total_seconds(),
                     "active_s": active, "calls": len(calls), "prompts": sum(1 for p in d.prompts if p["session_id"] == sid),
                     "tool_calls": sum(1 for e in d.tool_calls if e["session_id"] == sid), "cost": sum(priced) if priced else None,
                     "models": [m for m, _ in Counter(c["model"] for c in calls if c.get("model")).most_common()],  # most used first
                     "max_context": max((_context(c) or 0 for c in calls), default=0),
                     "hit": _share(read, total), "turns": sum(1 for t in d.turns if t["session_id"] == sid),
                     "interface": (facts.get("interface") or {}).get("name"), "harness": d.harness_name(sid),
                     "project": d.names("project", facts.get("workdir")),
                     "seq": None if d.names.redact or not calls else calls[0]["seq"]})
    return sorted(rows, key=lambda r: r["first"], reverse=True)


def _turns(d: _Data) -> list[dict]:
    """A turn: what the agent did from one message you typed to the next one: its rounds (calls of the main loop), how long it
    took until the last answer, what it cost."""
    turns = []
    prompts: dict[str, list[dict]] = defaultdict(list)
    for p in d.prompts:
        if p["session_id"]:
            prompts[p["session_id"]].append(p)
    for sid, ps in prompts.items():
        calls = d.by_session.get(sid, [])
        for i, p in enumerate(ps):
            stop = ps[i + 1]["_t"] if i + 1 < len(ps) else None
            mine = [c for c in calls if c["_t"] >= p["_t"] and (stop is None or c["_t"] < stop)]
            main = [c for c in mine if _klass(c) == "main"]
            if not main:
                continue
            priced = [c["_cost"]["total"] for c in mine if c["_cost"]]
            turns.append({"session_id": sid, "at": p["_t"], "rounds": len(main), "duration_s": (max(_end(c) for c in mine) - p["_t"]).total_seconds(),
                          "cost": sum(priced) if priced else None, "tokens_out": sum(c.get("tokens_out") or 0 for c in mine),
                          "tool_calls": sum(len(c.get("tool_calls") or []) for c in mine), "seq": main[0]["seq"]})
    return turns


def _usage(d: _Data) -> dict:
    sessions = d.sessions
    day: dict[str, dict] = defaultdict(lambda: {"calls": 0, "prompts": 0, "tool_calls": 0, "cost": 0.0, "tokens_out": 0, "active_s": 0.0})
    for c in d.infer:
        row = day[c["_t"].date().isoformat()]
        row["calls"] += 1
        row["tokens_out"] += c.get("tokens_out") or 0
        row["cost"] += c["_cost"]["total"] if c["_cost"] else 0
    for e in d.prompts:
        day[e["_t"].date().isoformat()]["prompts"] += 1
    for e in d.tool_calls:
        day[e["_t"].date().isoformat()]["tool_calls"] += 1
    # Time something happened, credited to the day it ended on.
    for times in d.stamps.values():
        for a, b in zip(times, times[1:]):
            if (b - a).total_seconds() <= IDLE:
                day[b.date().isoformat()]["active_s"] += (b - a).total_seconds()
    days = []
    if day:
        first, last = min(day), max(day)
        cursor = datetime.fromisoformat(first).date()
        while cursor.isoformat() <= last:
            days.append({"day": cursor.isoformat(), **day.get(cursor.isoformat(), {"calls": 0, "prompts": 0, "tool_calls": 0, "cost": 0.0, "tokens_out": 0, "active_s": 0.0})})
            cursor += timedelta(days=1)
    heat = [[0] * 24 for _ in range(7)]
    for c in d.infer:
        heat[c["_t"].weekday()][c["_t"].hour] += 1
    # Where the time of a session goes: waiting for the model, running tools, hooks, and the rest (you, mostly).
    model_s = sum((c.get("latency_ms") or 0) for c in d.infer if _klass(c) != "subagent") / 1000
    tool_s = sum(ms for c in d.infer for _, ms in (c.get("prev_tool_durations_ms") or [])) / 1000
    hook_s = sum((e["duration_ms"] or 0) for e in d.events if e["event"] == "hook") / 1000
    active = sum(s["active_s"] for s in sessions)
    turns = d.turns
    rounds = [t["rounds"] for t in turns]
    # The sessions with a message you typed, all of them; the others (started by a hook or a script) the dearest ones.
    typed = [s for s in sessions if s["prompts"]]
    auto = sorted((s for s in sessions if not s["prompts"]), key=lambda s: s["cost"] or 0, reverse=True)
    return {"days": days, "heatmap": heat, "sessions": typed[:SESSIONS_MAX] + auto[:TOP], "sessions_typed": len(typed),
            "sessions_auto": len(auto), "sessions_auto_cost": sum(s["cost"] or 0 for s in auto),
            "split": {"model_s": model_s, "tools_s": tool_s, "hooks_s": hook_s, "other_s": max(0.0, active - model_s - tool_s - hook_s), "active_s": active},
            "turns": {"count": len(turns), "rounds_avg": _share(sum(rounds), len(rounds)), "rounds_max": max(rounds, default=None),
                      "duration_p50_s": _pct([t["duration_s"] for t in turns], 50), "duration_p95_s": _pct([t["duration_s"] for t in turns], 95)}}


#### [cost] ####
def _cost(d: _Data) -> dict:
    priced = [c for c in d.infer if c["_cost"]]
    tokens = {"uncached": 0, "read": 0, "write": 0, "output": 0, "thinking": 0}
    for c in d.infer:
        tokens["uncached"] += c.get("tokens_in") or 0
        tokens["read"] += c.get("cache_read_tokens") or 0
        tokens["write"] += c.get("cache_creation_tokens") or 0
        tokens["output"] += c.get("tokens_out") or 0
        tokens["thinking"] += c.get("thinking_tokens") or 0
    parts = {k: sum(c["_cost"][k] for c in priced) for k in ("read", "write", "uncached", "output")}
    total = sum(parts.values())
    no_cache = sum(c["_cost"]["no_cache"] for c in priced)
    paid_input = parts["read"] + parts["write"] + parts["uncached"]
    models: dict[tuple, dict] = {}
    for c in d.infer:
        m = models.setdefault((c.get("vendor"), c.get("model")), {"vendor": c.get("vendor"), "model": c.get("model"), "calls": 0, "tokens_in": 0, "read": 0, "write": 0,
                                                                  "output": 0, "cost": 0.0, "unpriced": 0})
        m["calls"] += 1
        m["tokens_in"] += c.get("tokens_in") or 0
        m["read"] += c.get("cache_read_tokens") or 0
        m["write"] += c.get("cache_creation_tokens") or 0
        m["output"] += c.get("tokens_out") or 0
        if c["_cost"]:
            m["cost"] += c["_cost"]["total"]
        elif c.get("tokens_in") is not None:
            m["unpriced"] += 1
    classes: dict[str, dict] = {}
    for c in d.infer:
        k = classes.setdefault(_klass(c), {"class": _klass(c), "calls": 0, "cost": 0.0, "output": 0})
        k["calls"] += 1
        k["output"] += c.get("tokens_out") or 0
        k["cost"] += c["_cost"]["total"] if c["_cost"] else 0
    daily: dict[str, dict] = defaultdict(lambda: {"cost": 0.0, "by_model": defaultdict(float)})
    for c in d.infer:
        row = daily[c["_t"].date().isoformat()]
        if c["_cost"]:
            row["cost"] += c["_cost"]["total"]
            row["by_model"][c.get("model") or "?"] += c["_cost"]["total"]
    from ..parsers.llm import GATEWAY_NAMES, VENDOR_NAMES

    def group(key, label) -> list[dict]:
        """The calls by one key: calls, output tokens, price, unpriced calls, cache hit; the dearest first."""
        rows: dict = {}
        for c in d.infer:
            k = key(c)
            r = rows.setdefault(k, {**label(k), "calls": 0, "output": 0, "cost": 0.0, "unpriced": 0, "_read": 0, "_in": 0})
            r["calls"] += 1
            r["output"] += c.get("tokens_out") or 0
            r["_read"] += c.get("cache_read_tokens") or 0
            r["_in"] += (c.get("cache_read_tokens") or 0) + (c.get("cache_creation_tokens") or 0) + (c.get("tokens_in") or 0)
            if c["_cost"]:
                r["cost"] += c["_cost"]["total"]
            elif c.get("tokens_in") is not None:
                r["unpriced"] += 1
        out = [{**{k: v for k, v in r.items() if not k.startswith("_")}, "hit": _share(r["_read"], r["_in"])} for r in rows.values()]
        return sorted(out, key=lambda r: (r["cost"], r["calls"]), reverse=True)

    # Who ran the model, and the gateway the call went through (none: straight to the provider)
    providers = group(lambda c: (c.get("vendor"), c.get("gateway")),
                      lambda k: {"vendor": k[0], "provider": VENDOR_NAMES.get(k[0], k[0] or "?"),
                                 "via": GATEWAY_NAMES.get(k[1], k[1]) if k[1] else None})
    # The harness whose session it is (its log names it; none: a call no harness log tells of)
    harnesses = group(lambda c: d.harness_name(c.get("session_id")), lambda k: {"harness": k})
    return {"tokens": tokens, "cost": {**parts, "total": total}, "no_cache": no_cache,
            "saving": no_cache - paid_input if priced else None, "hit": _cache_totals(d.infer)["hit"],
            "calls_priced": len(priced),
            "calls_unpriced": sum(1 for c in d.infer if not c["_cost"] and c.get("tokens_in") is not None),
            "providers": providers, "harnesses": harnesses,
            "models": [{**m, "provider": VENDOR_NAMES.get(m["vendor"], m["vendor"])}
                       for m in sorted(models.values(), key=lambda m: m["cost"], reverse=True)],
            "classes": sorted(classes.values(), key=lambda k: k["cost"], reverse=True),
            "daily": [{"day": day, **{k: (dict(v) if isinstance(v, dict) else v) for k, v in row.items()}} for day, row in sorted(daily.items())]}


#### [speed] ####
def _speed(d: _Data) -> dict:
    ok = [c for c in d.infer if (c.get("status_code") or 0) < 400 and c.get("latency_ms")]
    models: dict[str, list[dict]] = defaultdict(list)
    for c in ok:
        models[c.get("model") or "?"].append(c)
    rows = []
    for model, cs in models.items():
        lat = [c["latency_ms"] / 1000 for c in cs]
        # Output speed over the whole call (waiting for the first token included, so under what the model streams at):
        # calls with a few words are left out, their time is all waiting.
        tps = [c["tokens_out"] / (c["latency_ms"] / 1000) for c in cs if (c.get("tokens_out") or 0) >= 20]
        gen = [c["tokens_out"] / (c["generation_ms"] / 1000) for c in cs if c.get("generation_ms") and c.get("tokens_out")]
        pre = [c["tokens_in"] / (c["prefill_ms"] / 1000) for c in cs if c.get("prefill_ms") and c.get("tokens_in")]
        rows.append({"model": model, "vendor": cs[0].get("vendor"), "calls": len(cs), "p50": _pct(lat, 50), "p95": _pct(lat, 95), "max": max(lat),
                     "tps_p50": _pct(tps, 50), "tps_p10": _pct(tps, 10), "gen_tps": _pct(gen, 50), "prefill_tps": _pct(pre, 50)})
    classes = []
    for k in sorted({_klass(c) for c in ok}):
        lat = [c["latency_ms"] / 1000 for c in ok if _klass(c) == k]
        classes.append({"class": k, "calls": len(lat), "p50": _pct(lat, 50), "p95": _pct(lat, 95), "max": max(lat)})
    lat_all = [c["latency_ms"] / 1000 for c in ok]
    buckets = []
    low = 0.0
    for limit, label in LATENCY_BUCKETS:
        buckets.append({"label": label, "calls": sum(1 for x in lat_all if low <= x < limit)})
        low = limit
    names = sorted(models)
    points = [[c["tokens_out"], c["latency_ms"] / 1000, names.index(c.get("model") or "?")] for c in ok if c.get("tokens_out")]
    step = max(1, len(points) // SCATTER_MAX)
    # Errors: the model calls the provider (or the gateway) refused or failed, by status
    errors = Counter(c.get("status_code") for c in d.infer if (c.get("status_code") or 0) >= 400)
    tps_all = [c["tokens_out"] / (c["latency_ms"] / 1000) for c in ok if (c.get("tokens_out") or 0) >= 20]
    return {"models": sorted(rows, key=lambda r: r["calls"], reverse=True), "classes": classes, "buckets": buckets,
            "latency": {"p50": _pct(lat_all, 50), "p95": _pct(lat_all, 95), "max": max(lat_all, default=None)},
            "tps_p50": _pct(tps_all, 50), "scatter": {"models": names, "points": points[::step]},
            "errors": [{"status": s, "calls": n} for s, n in errors.most_common()],
            "error_share": _share(sum(errors.values()), len(d.infer)),
            "local": any(c.get("generation_ms") for c in ok)}


#### [tools] ####
def _tools(d: _Data) -> dict:
    durations: dict[str, list[float]] = defaultdict(list)
    for c in d.infer:
        for name, ms in c.get("prev_tool_durations_ms") or []:
            durations[name].append(ms / 1000)
    by_tool: dict[str, dict] = {}
    servers: dict[str, dict] = {}
    for e in d.tool_calls:
        row = by_tool.setdefault(e["name"] or "?", {"raw": e["name"] or "?", "name": d.tool_label(e), "kind": d.kind_of(e), "calls": 0, "errors": 0, "chars": 0,
                                                    "sub": 0, "server": None})
        result = d.results.get(e["tool_use_id"])
        row["calls"] += 1
        row["sub"] += e["subagent"]
        if result:
            row["errors"] += result["ok"] is False
            row["chars"] += result["chars"]
        found = d.mcp(e)
        if found:
            row["server"] = d.names("server", found[0])
            s = servers.setdefault(found[0], {"server": d.names("server", found[0]), "calls": 0, "errors": 0, "tools": set()})
            s["calls"] += 1
            s["errors"] += bool(result and result["ok"] is False)
            s["tools"].add(found[1])
    rows = []
    for row in by_tool.values():
        times = durations.get(row["raw"], [])
        rows.append({**{k: v for k, v in row.items() if k != "raw"}, "error_rate": _share(row["errors"], row["calls"]),
                     "chars_avg": _share(row["chars"], row["calls"]), "timed": len(times), "p50": _pct(times, 50), "p95": _pct(times, 95),
                     "max": max(times, default=None), "total_s": sum(times)})
    hooks: dict[str, dict] = {}
    for e in d.events:
        if e["event"] != "hook":
            continue
        raw = e["name"] or "?"
        name = raw if raw.startswith("async ") else d.names("hook", raw)
        h = hooks.setdefault(name, {"name": name, "runs": 0, "failed": 0, "times": []})
        h["runs"] += 1
        h["failed"] += e["ok"] is False
        if e["duration_ms"] is not None:
            h["times"].append(e["duration_ms"])
    hook_rows = [{"name": h["name"], "runs": h["runs"], "failed": h["failed"], "timed": len(h["times"]), "avg_ms": _share(sum(h["times"]), len(h["times"])),
                  "p95_ms": _pct(h["times"], 95), "total_s": sum(h["times"]) / 1000} for h in hooks.values()]
    runs: dict[str, Counter] = {"skill": Counter(), "agent": Counter()}
    files: dict[str, Counter] = {"read": Counter(), "edit": Counter()}
    commands: Counter = Counter()
    extensions: Counter = Counter()
    for e in d.tool_calls:
        kind, runs_what = d.kind_of(e), d.runs(e)
        if runs_what in runs and e["target"]:
            runs[runs_what][d.names(runs_what, e["target"])] += 1
        elif kind in files and e["target"]:
            files[kind][d.names("file", e["target"])] += 1
            extensions[splitext(e["target"])[1].lower() or "(none)"] += 1
        elif kind == "command" and e["target"]:
            for name in _command_names(e["target"]):
                commands[name if name in COMMON_COMMANDS else d.names("command", name)] += 1
    big = sorted((r for r in d.results.values() if r["chars"]), key=lambda r: r["chars"], reverse=True)[:5]
    names_of = {e["tool_use_id"]: e for e in d.tool_calls}
    main_calls = sum(1 for c in d.infer if _klass(c) == "main")
    return {"tools": sorted(rows, key=lambda r: r["calls"], reverse=True), "servers": sorted(({**s, "tools": len(s["tools"])} for s in servers.values()), key=lambda s: s["calls"], reverse=True),
            "hooks": sorted(hook_rows, key=lambda h: h["total_s"], reverse=True), "skills": runs["skill"].most_common(TOP), "agents": runs["agent"].most_common(TOP),
            "files_read": files["read"].most_common(TOP), "files_edited": files["edit"].most_common(TOP), "extensions": extensions.most_common(TOP),
            "commands": commands.most_common(12), "per_round": _share(len(d.tool_calls), main_calls),
            "subagent_share": _share(sum(1 for e in d.tool_calls if e["subagent"]), len(d.tool_calls)),
            "big_results": [{"tool": d.tool_label(names_of[r["tool_use_id"]]) if r["tool_use_id"] in names_of else "?", "chars": r["chars"],
                             **d.link(r["seq"], r["session_id"])} for r in big],
            "hook_time_s": sum(h["total_s"] for h in hook_rows), "result_chars": sum(r["chars"] for r in d.results.values())}


#### [context] ####
def _context_page(d: _Data) -> dict:
    chain = {sid: [c for c in cs if _klass(c) in ("main", "compaction") and _context(c) is not None] for sid, cs in d.by_session.items()}
    chain = {sid: cs for sid, cs in chain.items() if cs}
    fills = [_context(c) / _window(c) for cs in chain.values() for c in cs if _klass(c) == "main" and _window(c)]
    top = sorted(chain, key=lambda sid: max(_context(c) for c in chain[sid]), reverse=True)[:6]
    series = [{"label": d.names("session", sid) if d.names.redact else sid[:8], "points": [[i + 1, _context(c), _klass(c)] for i, c in enumerate(chain[sid])],
               "window": _window(chain[sid][-1])} for sid in top]
    compactions = []
    for sid, cs in chain.items():
        for i, c in enumerate(cs):
            if _klass(c) == "compaction":
                before = next((_context(p) for p in reversed(cs[:i]) if _klass(p) == "main"), None)
                after = next((_context(n) for n in cs[i + 1:] if _klass(n) == "main"), None)
                compactions.append({"at": c["_t"].isoformat(), "latency_s": (c.get("latency_ms") or 0) / 1000, "cost": c["_cost"]["total"] if c["_cost"] else None,
                                    "before": before, "after": after, **d.link(c["seq"], sid)})
    quota = sorted(((c["_t"], c["ratelimit_5h_utilization"], c.get("ratelimit_7d_utilization")) for c in d.infer if c.get("ratelimit_5h_utilization") is not None), key=lambda q: q[0])
    step = max(1, len(quota) // QUOTA_MAX)
    peaks: dict[str, float] = {}
    for t, u5, _ in quota:
        peaks[t.date().isoformat()] = max(peaks.get(t.date().isoformat(), 0), u5)
    latest = next((c for c in reversed(d.infer) if c.get("ratelimit_5h_utilization") is not None), None)
    return {"fill": {"p50": _pct(fills, 50), "p95": _pct(fills, 95), "max": max(fills, default=None), "over_half": sum(1 for f in fills if f > 0.5),
                     "over_80": sum(1 for f in fills if f > 0.8), "calls": len(fills)},
            "series": series, "compactions": compactions,
            "quota": {"points": [[t.isoformat(), u5, u7] for t, u5, u7 in quota[::step]], "peaks": [{"day": k, "u5": v} for k, v in sorted(peaks.items())],
                      "latest": {"at": latest["_t"].isoformat(), "u5": latest["ratelimit_5h_utilization"], "u7": latest.get("ratelimit_7d_utilization"),
                                 "reset": latest.get("ratelimit_reset_at")} if latest else None},
            "composition": _composition(d)}


def _composition(d: _Data) -> dict | None:
    """What the first request of each session holds, by author: what the harness puts in front of the model before your first
    word. The only request of a session that carries its whole context: the next ones continue a thread the provider keeps."""
    if d.matcher is None:
        return None
    from . import attribution  # imported on call: it reads the harness modules
    rows = []
    for sid, cs in sorted(d.by_session.items(), key=lambda kv: kv[1][0]["_t"], reverse=True):
        first = next((c for c in cs if _klass(c) == "main"), None)
        if first is None:
            continue
        found = _attributed.get(first["raw_ref"], False)
        if found is False:
            out = attribution.call_attribution(d.conn, d.matcher, first["seq"])
            found = _attributed[first["raw_ref"]] = ({"delta": out["delta"], "tokens": out["summary"]["tokens_by_author"]} if out and "summary" in out else None)
        if found and not found["delta"] and sum(found["tokens"].values()):
            rows.append({"label": d.names("session", sid) if d.names.redact else sid[:8], "tokens": found["tokens"], "context": _context(first)})
        if len(rows) >= 12:
            break
    authors = Counter()
    for r in rows:
        authors.update(r["tokens"])
    return {"rows": rows, "authors": [a for a, _ in authors.most_common()]} if rows else None


#### [efficiency] ####
def _rates(row: dict, prompt: int) -> dict:
    tier = row.get("above") if row.get("above") and prompt > row["above"]["tokens"] else None
    return tier or row


def _efficiency(d: _Data) -> dict:
    """Where tokens were paid for and not used. Two cases the stored calls show: a cache write nothing read again before it
    expired, and a pause that let the cache expire so the next call wrote the whole context again."""
    written = reused = pending = wasted = 0
    surcharge = 0.0
    expired = expired_tokens = 0
    expired_cost = 0.0
    for cs in d.by_session.values():
        for i, c in enumerate(cs):
            write = c.get("cache_creation_tokens") or 0
            row = pricing.price_of(c.get("vendor"), c.get("model"))
            if not write or row is None:
                continue
            rate = _rates(row, _context(c) or 0)
            long = (c.get("cache_write_1h_tokens") or 0) * 2 >= write
            ttl = CACHE_TTL["long" if long else "short"]
            cache_size = (c.get("cache_read_tokens") or 0) + write
            written += write
            follows = any(n["_t"] > c["_t"] and (n["_t"] - c["_t"]).total_seconds() <= ttl and _klass(n) == _klass(c)
                          and (n.get("cache_read_tokens") or 0) >= cache_size * 0.98 for n in cs[i + 1:])
            if follows:
                reused += write
            elif (d.now - c["_t"]).total_seconds() < ttl:
                pending += write
            else:
                wasted += write
                surcharge += write * ((rate["cache_write_1h"] if long else rate["cache_write"]) - rate["input"]) / 1e6
        previous = None
        ttl = CACHE_TTL["short"]  # of the entries the session wrote last: what its pauses are measured against
        for c in cs:
            if _klass(c) != "main":
                continue
            row = pricing.price_of(c.get("vendor"), c.get("model"))
            if previous and row and (c["_t"] - _end(previous)).total_seconds() > ttl:
                held = _context(previous) or 0
                if (c.get("cache_read_tokens") or 0) < held * 0.5 and (c.get("cache_creation_tokens") or 0) >= held * 0.5:
                    rate = _rates(row, _context(c) or 0)
                    expired += 1
                    expired_tokens += c["cache_creation_tokens"]
                    expired_cost += c["cache_creation_tokens"] * (rate["cache_write"] - rate["cache_read"]) / 1e6
            if c.get("cache_creation_tokens"):
                ttl = CACHE_TTL["long" if (c.get("cache_write_1h_tokens") or 0) * 2 >= c["cache_creation_tokens"] else "short"]
            previous = c
    sessions = []
    for s in d.sessions:
        if s["calls"] >= 3 and s["hit"] is not None:
            sessions.append({k: s[k] for k in ("label", "calls", "hit", "cost", "link", "seq") if k in s})
    return {"cache_written": written, "cache_reused": reused, "cache_pending": pending, "cache_wasted": wasted, "wasted_surcharge": surcharge,
            "expired": {"count": expired, "tokens": expired_tokens, "extra_cost": expired_cost},
            "lowest_hit": sorted(sessions, key=lambda s: s["hit"])[:5]}


#### [whatif] ####
def _whatif(d: _Data) -> dict:
    """The same tokens, priced as another model of the same provider: what the traffic would have cost. Capabilities are not
    compared (a cheaper model is not the same answer), only the bill."""
    vendors = []
    for book in pricing.providers():
        calls = [c for c in d.infer if c.get("vendor") == book["provider"] and c["_cost"]]
        if not calls:
            continue
        actual = sum(c["_cost"]["total"] for c in calls)
        # The price row each call was priced with (the longest model id prefix that matches, as pricing.price_of picks it).
        used = {pricing.price_of(c.get("vendor"), c.get("model"))["model"] for c in calls}
        options = []
        for row in book["rows"]:
            repriced = [call_cost({**c, "model": row["model"]}) for c in calls]
            if any(r is None for r in repriced):
                continue
            total = sum(r["total"] for r in repriced)
            options.append({"model": row["model"], "name": row["name"], "cost": total, "delta": total - actual, "used": row["model"] in used})
        # One model has two rows when its alias and its id are priced apart (mistral-large-latest, mistral-large-4): once
        # each, the row the calls used first.
        named: dict[str, dict] = {}
        for o in sorted(options, key=lambda o: not o["used"]):
            named.setdefault(o["name"], o)
        options = list(named.values())
        keep = [o for o in options if o["used"]] + [o for o in options if not o["used"]][:6]
        vendors.append({"vendor": book["provider"], "title": book["title"], "calls": len(calls), "actual": actual, "options": sorted(keep, key=lambda o: o["cost"])})
    # Calls that are not the main loop (titles, summaries, subagents) on a model dearer than the cheapest one already used.
    cheapest = {}
    for v in vendors:
        seen = [o for o in v["options"] if o["used"]]
        if seen:
            cheapest[v["vendor"]] = min(seen, key=lambda o: o["cost"])
    saving, count, by_class = 0.0, 0, Counter()
    for c in d.infer:
        target = cheapest.get(c.get("vendor"))
        if not target or not c["_cost"] or _klass(c) == "main" or pricing.price_of(c.get("vendor"), c.get("model"))["model"] == target["model"]:
            continue
        cheaper = call_cost({**c, "model": target["model"]})
        if cheaper and cheaper["total"] < c["_cost"]["total"]:
            saving += c["_cost"]["total"] - cheaper["total"]
            count += 1
            by_class[_klass(c)] += 1
    return {"vendors": vendors, "downgrade": {"calls": count, "saving": saving, "by_class": dict(by_class), "targets": {k: v["name"] for k, v in cheapest.items()}} if cheapest else None}


#### [records] ####
def _records(d: _Data, usage: dict, tools: dict) -> list[dict]:
    out = []

    def add(label, value, unit, detail=None, **link):
        out.append({"label": label, "value": value, "unit": unit, "detail": detail, **link})

    infer = d.infer
    if infer:
        big = max((c for c in infer if _context(c)), key=_context, default=None)
        if big:
            add("Largest request", _context(big), "tokens", f"{big.get('model') or '?'}, {_klass(big)}", **d.link(big["seq"], big.get("session_id")))
        dear = max((c for c in infer if c["_cost"]), key=lambda c: c["_cost"]["total"], default=None)
        if dear:
            add("Dearest call", dear["_cost"]["total"], "$", f"{dear.get('model') or '?'}, {_klass(dear)}", **d.link(dear["seq"], dear.get("session_id")))
        slow = max((c for c in infer if c.get("latency_ms")), key=lambda c: c["latency_ms"], default=None)
        if slow:
            add("Slowest call", slow["latency_ms"] / 1000, "s", f"{slow.get('model') or '?'}, {_klass(slow)}, {slow.get('tokens_out') or 0} tokens out", **d.link(slow["seq"], slow.get("session_id")))
        think = max((c for c in infer if c.get("thinking_tokens")), key=lambda c: c["thinking_tokens"], default=None)
        if think:
            add("Most reasoning in one call", think["thinking_tokens"], "tokens", think.get("model"), **d.link(think["seq"], think.get("session_id")))
        timed = [(ms, name, c) for c in infer for name, ms in (c.get("prev_tool_durations_ms") or [])]
        if timed:
            ms, name, c = max(timed, key=lambda t: t[0])
            add("Slowest tool run", ms / 1000, "s", name if not name.startswith("mcp__") or not d.names.redact else "an MCP tool", **d.link(c["seq"], c.get("session_id")))
    sessions = d.sessions
    priced = [s for s in sessions if s["cost"]]
    if priced:
        s = max(priced, key=lambda s: s["cost"])
        add("Dearest session", s["cost"], "$", f"{s['label']}, {s['calls']} calls", **({"session": s["link"], "seq": s["seq"]} if "link" in s else {}))
    if sessions:
        s = max(sessions, key=lambda s: s["span_s"])
        add("Longest session", s["span_s"], "s", f"{s['label']}, {s['active_s'] / 60:.0f} min of work", **({"session": s["link"], "seq": s["seq"]} if "link" in s else {}))
    turns = d.turns
    if turns:
        t = max(turns, key=lambda t: t["duration_s"])
        add("Longest turn", t["duration_s"], "s", f"{t['rounds']} rounds, {t['tool_calls']} tool calls", **d.link(t["seq"], t["session_id"]))
        t = max(turns, key=lambda t: t["rounds"])
        add("Most rounds in one turn", t["rounds"], "rounds", f"{t['duration_s'] / 60:.1f} min", **d.link(t["seq"], t["session_id"]))
    if usage["days"]:
        day = max(usage["days"], key=lambda r: r["calls"])
        add("Busiest day", day["calls"], "calls", day["day"])
    heat = usage["heatmap"]
    cell = max(((n, w, h) for w, row in enumerate(heat) for h, n in enumerate(row)), default=None)
    if cell and cell[0]:
        add("Busiest hour of the week", cell[0], "calls", f"{('Mon','Tue','Wed','Thu','Fri','Sat','Sun')[cell[1]]} {cell[2]:02d}:00")
    if tools["tools"]:
        add("Most used tool", tools["tools"][0]["calls"], "calls", tools["tools"][0]["name"])
    for label, key in (("Most frequent command", "commands"), ("Most read file", "files_read"), ("Most edited file", "files_edited")):
        if tools[key]:
            add(label, tools[key][0][1], "times", tools[key][0][0])
    if tools["big_results"]:
        b = tools["big_results"][0]
        add("Largest tool result", b["chars"], "characters", b["tool"], **{k: b[k] for k in ("seq", "session") if k in b})
    return out


#### [compute] ####
def compute(conn: sqlite3.Connection, matcher=None, since: str | None = None, until: str | None = None, redact: bool = False) -> dict:
    """The whole stats document. `since` and `until`: days (YYYY-MM-DD, local), both included, either optional.
    `matcher`: the layer rules (storage/layers.py), only for the composition of the context. Raises ValueError for a bad day."""
    d = _Data(conn, matcher, since, until, redact)
    usage, tools = _usage(d), _tools(d)
    return {"generated_at": d.now.isoformat(), "timezone": d.now.tzname(), "period": {"since": since, "until": until}, "redact": redact,
            "overview": _overview(d), "previous": _previous(conn, since, until), "usage": usage, "cost": _cost(d), "speed": _speed(d), "tools": tools, "context": _context_page(d),
            "efficiency": _efficiency(d), "whatif": _whatif(d), "records": _records(d, usage, tools)}
