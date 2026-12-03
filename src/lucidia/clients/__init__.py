# Every client LucidIA can read, by id (HarnessContract.client). New client = a folder under clients/ that builds a
# Client (see base.py), plus one entry here. Nothing else in LucidIA names a client.
import sqlite3

from .base import UNKNOWN, Client
from .claude_code import CLIENT as CLAUDE_CODE
from .llama_webui import CLIENT as LLAMA_WEBUI
from .hermes import CLIENT as HERMES
from .vibe import CLIENT as VIBE
from ..contract.connect_contract import Connector
from .claude_code.connect import CONNECTOR as CLAUDE_CODE_CONNECT
from .hermes.connect import CONNECTOR as HERMES_CONNECT
from .vibe.connect import CONNECTOR as VIBE_CONNECT

CLIENTS: dict[str, Client] = {c.id: c for c in (CLAUDE_CODE, LLAMA_WEBUI, HERMES, VIBE)}
# The clients LucidIA can route through its proxy (core/connect.py), by id.
CONNECTORS: dict[str, Connector] = {c.id: c for c in (CLAUDE_CODE_CONNECT, HERMES_CONNECT, VIBE_CONNECT)}


def get(client_id: str | None) -> Client | None:
    return CLIENTS.get(client_id) if client_id else None


#### [of_session] ####
def of_session(conn: sqlite3.Connection, session_id: str | None) -> Client | None:
    """The client of a session: the one whose log holds its events."""
    if not session_id:
        return None
    row = conn.execute("SELECT source FROM events WHERE kind = 'harness' AND session_id = ? LIMIT 1", (session_id,)).fetchone()
    return get(row[0]) if row else None


#### [session_facts] ####
INTERFACE_TRIES = 20  # first log entries of a session read for its facts (most say them on the first)


def session_facts(conn: sqlite3.Connection, session_ids: list[str] | None = None) -> dict[str, dict]:
    """What each session's harness log says of it, read in its first stored entries by the harness's parser:
    {session id: {"interface": {"id": the harness's value, "name": what the pages show, "client": the harness's id},
    "workdir", "version"}} (each when said; the first value wins). A session whose harness says nothing is left out."""
    import json

    from ..storage import repository

    where, args = "kind = 'harness' AND session_id IS NOT NULL AND json_extract(payload, '$.layer') IS NULL", []
    if session_ids is not None:
        where += f" AND session_id IN ({','.join('?' * len(session_ids))})"
        args = list(session_ids)
    rows = conn.execute(f"SELECT session_id, source, raw_ref FROM (SELECT session_id, source, raw_ref, ROW_NUMBER() OVER"
                        f" (PARTITION BY session_id ORDER BY started_at, rowid) AS n FROM events WHERE {where})"
                        f" WHERE n <= {INTERFACE_TRIES} ORDER BY session_id, n", args)
    found: dict[str, dict] = {}
    done: set[str] = set()
    read: set[str] = set()
    for sid, client_id, ref in rows:
        client = get(client_id)
        if sid in done or client is None:
            continue
        on_interface = getattr(client.parser, "interface", None)
        on_facts = getattr(client.parser, "facts", None)
        ref = repository.entry_ref(ref)
        if ref in read:
            continue
        read.add(ref)
        stored = repository.get_raw_entry(conn, ref)
        try:
            entry = json.loads(stored.entry) if stored else None
        except ValueError:
            entry = None
        if not isinstance(entry, dict):
            continue
        facts = found.setdefault(sid, {})
        try:
            value = on_interface(entry) if on_interface and "interface" not in facts else None
            more = on_facts(entry) if on_facts else {}
        except (AttributeError, TypeError, ValueError):
            value, more = None, {}
        if value:
            facts["interface"] = {"id": value, "name": (client.knowledge.get("interfaces") or {}).get(value, value),
                                  "client": client.id}
        for k, v in (more or {}).items():
            facts.setdefault(k, v)
        if (on_interface is None or "interface" in facts) and (on_facts is None or {"workdir", "version"} <= facts.keys()):
            done.add(sid)
    return {sid: f for sid, f in found.items() if f}


def session_interfaces(conn: sqlite3.Connection, session_ids: list[str] | None = None) -> dict[str, dict]:
    """The interface each session was reached from (a terminal, an editor, a desktop app, another program...):
    {session id: {"id", "name", "client"}} (session_facts). A session whose harness does not say is left out."""
    return {sid: f["interface"] for sid, f in session_facts(conn, session_ids).items() if "interface" in f}


#### [session_starters] ####
def session_starters(conn: sqlite3.Connection, session_ids: list[str] | None = None) -> dict[str, str]:
    """Who started each session, from the origin its harness writes on each message (the parser's `started_by`):
    {session id: "program" | "person"}. "person" as soon as one message was typed; "program" when at least one was sent
    by a program (a hook, a script) and none was typed: the helper sessions a layer launches by running the harness
    without a person, whatever interface they inherit. A session whose harness does not say, or whose messages say nothing of their
    origin, is left out: nothing is claimed about it. Messages of side conversations (subagents) are not read."""
    import json

    from ..storage import repository

    where, args = ("kind = 'harness' AND session_id IS NOT NULL AND json_extract(payload, '$.layer') IS NULL"
                   " AND json_extract(payload, '$.event') = 'prompt' AND NOT json_extract(payload, '$.subagent')"), []
    if session_ids is not None:
        where += f" AND session_id IN ({','.join('?' * len(session_ids))})"
        args = list(session_ids)
    found: dict[str, str] = {}
    read: set[str] = set()
    for sid, client_id, ref in conn.execute(f"SELECT session_id, source, raw_ref FROM events WHERE {where}"
                                            " ORDER BY session_id, started_at, rowid", args):
        client = get(client_id)
        on_started = getattr(client.parser, "started_by", None) if client else None
        ref = repository.entry_ref(ref)
        if found.get(sid) == "person" or on_started is None or ref in read:  # one typed message settles it
            continue
        read.add(ref)
        stored = repository.get_raw_entry(conn, ref)
        try:
            entry = json.loads(stored.entry) if stored else None
        except ValueError:
            entry = None
        if not isinstance(entry, dict):
            continue
        try:
            who = on_started(entry)
        except (AttributeError, TypeError, ValueError):
            who = None
        if who == "person" or (who == "program" and sid not in found):
            found[sid] = who
    return found


def page(client: Client | None) -> dict:
    """A client as the pages get it, with the words of the layers whose own logs are read on it (their records'
    labels and origins); neutral words when it is not registered."""
    if not client:
        return dict(UNKNOWN)
    from ..parsers.harness import LAYER_SOURCES
    out = client.page()
    for layer in LAYER_SOURCES:
        if layer.client == client.id:
            out["labels"] = {**(out.get("labels") or {}), **layer.knowledge.get("labels", {})}
            out["origins"] = {**(out.get("origins") or {}), **layer.knowledge.get("origins", {})}
    return out


#### [wire_fields] ####
# The contract fields a client fills from its requests, empty by default.
WIRE_DEFAULTS = {"session_id": None, "session_source": None, "remote_session_id": None, "linked_request_ids": [],
                 "request_class": None, "prev_tool_durations_ms": []}


def wire_fields(path: str, headers: dict[str, str], request: dict, response: dict) -> dict:
    """What the client that sent a request says about it (headers: lowercase names), whatever the provider: the first
    client that recognises it. Every key of WIRE_DEFAULTS is in the result."""
    for client in CLIENTS.values():
        found = client.wire_fields(path, headers, request, response) if client.wire_fields else {}
        if any(found.values()):
            return {**WIRE_DEFAULTS, **found}
    return dict(WIRE_DEFAULTS)
