# Writes and reads on the events, raw_flows and raw_entries tables. Only knows contracts, never raw vendor formats.
import json
import sqlite3
import zlib
from dataclasses import asdict
from datetime import datetime, timedelta

from ..contract.harness_contract import HarnessContract
from ..contract.llm_contract import LLMContract
from ..contract.raw_contract import RawContract, RawEntryContract
from ..contract.server_contract import ServerContract
from .db import utc

# raw_entries.source of an entry a client's log does not hold, rebuilt from its traffic ("wire:<flow id>"): no file.
WIRE_SOURCE = "wire:"


#### [insert_llm_contract] ####
def insert_llm_contract(conn: sqlite3.Connection, contract: LLMContract) -> bool:
    """Store one LLM call. Return False if its raw flow was already stored (replaying a capture twice is safe).
    A record of a remote session already linked gets its local session; a record that can settle a link
    (it quotes API calls, or it is a quoted API call) triggers link_remote_sessions."""
    if contract.session_id is None and contract.remote_session_id:
        row = conn.execute("SELECT session_id FROM session_links WHERE remote_session_id = ?",
                           (contract.remote_session_id,)).fetchone()
        if row and row[0]:
            contract.session_id, contract.session_source = row[0], "remote_control"
    cur = conn.execute(
        "INSERT OR IGNORE INTO events (id, kind, source, started_at, session_id, raw_ref, payload)"
        " VALUES (?, 'llm', ?, ?, ?, ?, ?)",
        (contract.id, contract.vendor, utc(contract.started_at).isoformat(), contract.session_id,
         contract.raw_ref, json.dumps(asdict(contract), default=_json_default)),
    )
    conn.commit()
    if contract.linked_request_ids or (contract.request_id and contract.session_source == "header"):
        link_remote_sessions(conn)
    return cur.rowcount == 1


#### [insert_server_contract] ####
def insert_server_contract(conn: sqlite3.Connection, contract: ServerContract) -> bool:
    """Store one request to a model server's other routes (slots, embeddings...). False if already stored."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO events (id, kind, source, started_at, session_id, raw_ref, payload)"
        " VALUES (?, 'server', ?, ?, NULL, ?, ?)",
        (contract.id, contract.vendor, utc(contract.started_at).isoformat(), contract.raw_ref,
         json.dumps(asdict(contract), default=_json_default)),
    )
    conn.commit()
    return cur.rowcount == 1


#### [prompt_layout] ####
def prompt_layout(conn: sqlite3.Connection, call_raw_ref: str) -> dict | None:
    """The prompt of a call in tokens, as LucidIA read it from the server after the call (route "prompt"), the
    latest reading. None when it was not read."""
    row = conn.execute(
        "SELECT json_extract(payload, '$.layout') FROM events WHERE kind = 'server'"
        " AND json_extract(payload, '$.route') = 'prompt' AND json_extract(payload, '$.after_call') = ?"
        " ORDER BY rowid DESC LIMIT 1", (call_raw_ref,)).fetchone()
    return json.loads(row[0]) if row and row[0] else None


#### [insert_harness_contract] ####
def insert_harness_contract(conn: sqlite3.Connection, contract: HarnessContract, commit: bool = True) -> bool:
    """Store one client-side event. Return False if already stored (re-reading a log is safe).
    commit=False lets a collector insert a whole batch of entries in one transaction."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO events (id, kind, source, started_at, session_id, raw_ref, payload)"
        " VALUES (?, 'harness', ?, ?, ?, ?, ?)",
        (contract.id, contract.client, utc(contract.started_at).isoformat(), contract.session_id,
         contract.raw_ref, json.dumps(asdict(contract), default=_json_default)),
    )
    if commit:
        conn.commit()
    return cur.rowcount == 1


#### [insert_raw_entry] ####
def insert_raw_entry(conn: sqlite3.Connection, raw: RawEntryContract, commit: bool = True) -> bool:
    """Store one source entry of a client log, compressed (secrets already redacted). Return False if already stored."""
    cur = conn.execute("INSERT OR IGNORE INTO raw_entries (raw_ref, source, entry) VALUES (?, ?, ?)",
                       (raw.raw_ref, raw.source, zlib.compress(raw.entry)))
    if commit:
        conn.commit()
    return cur.rowcount == 1


def get_raw_entry(conn: sqlite3.Connection, raw_ref: str) -> RawEntryContract | None:
    row = conn.execute("SELECT source, entry FROM raw_entries WHERE raw_ref = ?", (raw_ref,)).fetchone()
    return RawEntryContract(raw_ref, row[0], zlib.decompress(row[1])) if row else None


def decompress_entry(blob: bytes) -> dict | None:
    """A stored entry (compressed JSON line) as JSON, None when it does not read."""
    try:
        return json.loads(zlib.decompress(blob))
    except (ValueError, zlib.error):
        return None


#### [clear_harness] ####
def clear_harness(conn: sqlite3.Connection) -> int:
    """Delete every client-side event, raw entry and read offset (LLM calls kept), so logs are read again with the
    current parser. The entries rebuilt from the wire (source "wire:...") are kept: no log holds them, they are parsed
    again from here (capture/harness/wire.reparse). Return the number of events deleted."""
    with conn:
        deleted = conn.execute("DELETE FROM events WHERE kind = 'harness'").rowcount
        conn.execute("DELETE FROM raw_entries WHERE substr(source, 1, ?) != ?", (len(WIRE_SOURCE), WIRE_SOURCE))
        conn.execute("DELETE FROM harness_sources")
    return deleted


#### [source_offset] ####
def get_source_offset(conn: sqlite3.Connection, path: str) -> int:
    """Bytes of a client log already read (0: never read, or read before a clear)."""
    row = conn.execute("SELECT offset FROM harness_sources WHERE path = ?", (path,)).fetchone()
    return row[0] if row else 0


def set_source_offset(conn: sqlite3.Connection, path: str, offset: int, commit: bool = True) -> None:
    conn.execute("INSERT INTO harness_sources (path, offset) VALUES (?, ?)"
                 " ON CONFLICT (path) DO UPDATE SET offset = excluded.offset", (path, offset))
    if commit:
        conn.commit()


def llm_session_ids(conn: sqlite3.Connection) -> set[str]:
    """Client sessions seen by the proxy."""
    return {r[0] for r in conn.execute("SELECT DISTINCT session_id FROM events WHERE kind = 'llm' AND session_id IS NOT NULL")}


#### [list_harness_events] ####
def list_harness_events(conn: sqlite3.Connection, session_id: str | None = None, after_seq: int = 0) -> list[dict]:
    """Client-side events after `after_seq` (all sessions, or one), in time order: HarnessContract fields + `seq`."""
    where, args = "kind = 'harness' AND rowid > ?", [after_seq]
    if session_id is not None:
        where += " AND session_id = ?"
        args.append(session_id)
    rows = conn.execute(f"SELECT rowid, payload FROM events WHERE {where} ORDER BY started_at, rowid", args)
    return [{**json.loads(payload), "seq": seq} for seq, payload in rows]


def get_harness_event(conn: sqlite3.Connection, seq: int) -> dict | None:
    """One client-side event by `seq`: HarnessContract fields + `seq`. None if unknown."""
    row = conn.execute("SELECT payload FROM events WHERE kind = 'harness' AND rowid = ?", (seq,)).fetchone()
    return {**json.loads(row[0]), "seq": seq} if row else None


def harness_sessions(conn: sqlite3.Connection) -> list[dict]:
    """Sessions with client-side events, most recently active first: [{session_id, events, first_at, last_at, clients}]
    (clients: the ids of the clients whose logs gave them). A session that only a layer's own logs name (no event of
    the client's own log) is not one: left out."""
    # first_at, last_at: from the harness's own log only (a layer's log can stamp every open session at once, a
    # config change say), compared as instants in UTC: the logs write them with different offsets (+00:00, +01:00...)
    own = "CASE WHEN json_extract(payload, '$.layer') IS NULL THEN julianday(started_at) END"
    rows = conn.execute(f"SELECT session_id, COUNT(*), strftime('%Y-%m-%dT%H:%M:%fZ', MIN({own})),"
                        f" strftime('%Y-%m-%dT%H:%M:%fZ', MAX({own})), GROUP_CONCAT(DISTINCT source)"
                        " FROM events WHERE kind = 'harness' AND session_id IS NOT NULL GROUP BY session_id"
                        f" HAVING SUM(json_extract(payload, '$.layer') IS NULL) > 0 ORDER BY MAX({own}) DESC")
    return [{"session_id": sid, "events": n, "first_at": first, "last_at": last, "clients": sorted((found or "").split(","))}
            for sid, n, first, last, found in rows]


def session_activity(conn: sqlite3.Connection) -> dict[str, dict]:
    """Per session, what its harness log shows it did: {session id: {prompts (messages typed, side conversations
    left out), tool_calls, tool_errors, layers (the ids of the layers whose events it holds)}}."""
    rows = conn.execute(
        "SELECT session_id,"
        " SUM(json_extract(payload, '$.event') = 'prompt' AND NOT json_extract(payload, '$.subagent')),"
        " SUM(json_extract(payload, '$.event') = 'tool_call'),"
        " SUM(json_extract(payload, '$.event') = 'tool_result' AND json_extract(payload, '$.ok') = 0),"
        " GROUP_CONCAT(DISTINCT json_extract(payload, '$.layer'))"
        " FROM events WHERE kind = 'harness' AND session_id IS NOT NULL GROUP BY session_id")
    return {sid: {"prompts": prompts or 0, "tool_calls": tools or 0, "tool_errors": errors or 0,
                  "layers": sorted((layers or "").split(",")) if layers else []}
            for sid, prompts, tools, errors, layers in rows}


def last_call_by_client(conn: sqlite3.Connection) -> dict[str, dict]:
    """Per client, the calls the proxy saw in its sessions (a call names a session, the client's log gives it):
    {client id: {"last_at", "calls"}}. What tells a client routed through the proxy from one whose calls go there."""
    rows = conn.execute("SELECT h.source, MAX(c.started_at), COUNT(*) FROM events c JOIN (SELECT DISTINCT session_id, source"
                        " FROM events WHERE kind = 'harness' AND session_id IS NOT NULL) h ON c.session_id = h.session_id"
                        " WHERE c.kind = 'llm' GROUP BY h.source")
    return {client: {"last_at": last, "calls": n} for client, last, n in rows}


def models_behind(conn: sqlite3.Connection, target: str) -> list[dict]:
    """The models answering at a URL (the target of the reverse listener: "http://127.0.0.1:8090"), from the calls
    sent there, the last seen first: [{model, vendor, last_at, calls}]."""
    rows = conn.execute("SELECT json_extract(e.payload, '$.model'), e.source, MAX(e.started_at), COUNT(*) FROM events e"
                        " JOIN raw_flows r ON r.raw_ref = e.raw_ref WHERE e.kind = 'llm' AND r.request_line LIKE ?"
                        " AND json_extract(e.payload, '$.model') IS NOT NULL GROUP BY 1, 2 ORDER BY 3 DESC",
                        (f"% {target.rstrip('/')}/%",))
    return [{"model": model, "vendor": vendor, "last_at": last, "calls": n} for model, vendor, last, n in rows]


LONGEST_CALL = timedelta(minutes=30)  # a call is written when it ends: one that started this long before is still looked at


def recent_calls(conn: sqlite3.Connection, since: str) -> list[dict]:
    """The model calls that ended since `since` (ISO 8601, UTC), as the network map draws their way: the vendor that
    answered, the gateway it went through and the alias asked for, the address it was sent to (scheme://host:port of
    its request line), and the harness whose session it is (its log gives it; None until the collector has read it).
    By their end, not their start: a call is recorded when its answer is over, so a long one (a local model writing
    for a minute) would otherwise be out of a short window by the time it is seen. With each: its row (`seq`), its end,
    and its model and token counts (`usage`, the LLMContract fields its price is computed from)."""
    start = datetime.fromisoformat(since)
    rows = [r for r in conn.execute(
        "SELECT e.source, e.session_id, json_extract(e.payload, '$.gateway'), json_extract(e.payload, '$.gateway_model'),"
        " r.request_line, e.started_at, json_extract(e.payload, '$.latency_ms'), e.rowid, json_extract(e.payload, '$.model'),"
        " json_extract(e.payload, '$.tokens_in'), json_extract(e.payload, '$.tokens_out'),"
        " json_extract(e.payload, '$.cache_read_tokens'), json_extract(e.payload, '$.cache_creation_tokens'),"
        " json_extract(e.payload, '$.cache_write_1h_tokens') FROM events e"
        " LEFT JOIN raw_flows r ON r.raw_ref = e.raw_ref"
        " WHERE e.kind = 'llm' AND e.started_at >= ? ORDER BY e.started_at", ((start - LONGEST_CALL).isoformat(),))
        if datetime.fromisoformat(r[5]) + timedelta(milliseconds=r[6] or 0) >= start]
    harness: dict[str, str | None] = {}
    for session in {r[1] for r in rows if r[1]}:
        found = conn.execute("SELECT source FROM events WHERE kind = 'harness' AND session_id = ? LIMIT 1", (session,)).fetchone()
        harness[session] = found[0] if found else None
    out = []
    for vendor, session, gateway, alias, line, at, latency, seq, model, t_in, t_out, read, write, write_1h in rows:
        parts = (line or "").split(" ")
        url = parts[1] if len(parts) > 1 else ""
        scheme, _, rest = url.partition("://")
        end = (datetime.fromisoformat(at) + timedelta(milliseconds=latency or 0)).isoformat()
        out.append({"vendor": vendor, "gateway": gateway, "alias": alias, "at": at, "end": end, "seq": seq, "session": session,
                    "to": f"{scheme}://{rest.split('/')[0]}" if rest else None, "harness": harness.get(session),
                    "usage": {"vendor": vendor, "model": model, "tokens_in": t_in, "tokens_out": t_out, "cache_read_tokens": read,
                              "cache_creation_tokens": write, "cache_write_1h_tokens": write_1h}})
    return out


def gateway_call_ids(conn: sqlite3.Connection, since: str) -> set[str]:
    """The gateways' own ids of the calls captured on their listeners since `since` (LLMContract.gateway_call_id): what
    tells, in a gateway's logs, the calls that went through LucidIA."""
    return {r[0] for r in conn.execute(
        "SELECT json_extract(payload, '$.gateway_call_id') FROM events WHERE kind = 'llm' AND started_at >= ?"
        " AND json_extract(payload, '$.gateway_call_id') IS NOT NULL", (since,))}


def direct_calls(conn: sqlite3.Connection, since: str) -> list[dict]:
    """The model calls sent straight to a provider over HTTPS since `since` (no gateway: what the forward listener
    sees), grouped by vendor, model, address (scheme://host of the request line) and harness: {vendor, model, url,
    harness (None until the collector has read a line of its session), calls, last_at}."""
    rows = conn.execute(
        "SELECT e.source, json_extract(e.payload, '$.model'), r.request_line, e.session_id, COUNT(*), MAX(e.started_at)"
        " FROM events e JOIN raw_flows r ON r.raw_ref = e.raw_ref"
        " WHERE e.kind = 'llm' AND e.started_at >= ? AND json_extract(e.payload, '$.gateway') IS NULL"
        " GROUP BY 1, 2, 3, 4", (since,)).fetchall()
    sessions = sorted({r[3] for r in rows if r[3]})
    harness: dict[str, str] = {}
    for i in range(0, len(sessions), 500):  # under SQLite's limit of variables, whatever the number of sessions
        part = sessions[i:i + 500]
        harness.update(conn.execute(f"SELECT session_id, MIN(source) FROM events WHERE kind = 'harness' AND session_id IN"
                                    f" ({','.join('?' * len(part))}) GROUP BY 1", part).fetchall())
    out: dict[tuple, dict] = {}
    for vendor, model, line, session, calls, last in rows:
        parts = (line or "").split(" ")
        scheme, _, rest = (parts[1] if len(parts) > 1 else "").partition("://")
        if scheme != "https" or not rest:
            continue
        key = (vendor, model, f"https://{rest.split('/')[0]}", harness.get(session))
        row = out.setdefault(key, dict(zip(("vendor", "model", "url", "harness"), key), calls=0, last_at=last))
        row["calls"] += calls
        row["last_at"] = max(row["last_at"], last)
    return list(out.values())


def collected(conn: sqlite3.Connection, since: str) -> dict[str, int]:
    """How many harness events the collector wrote from each harness's log since `since` (their time in the log): the
    entries rebuilt from a harness's traffic by the proxy (raw_entries.source "wire:...") are not the collector's.
    An event's raw_ref is its entry's, then "#n"."""
    return dict(conn.execute(
        f"SELECT e.source, COUNT(*) FROM events e WHERE e.kind = 'harness' AND {_SINCE.format(t='e.started_at')} AND NOT EXISTS ("
        " SELECT 1 FROM raw_entries r WHERE r.raw_ref = rtrim(rtrim(e.raw_ref, '0123456789'), '#') AND r.source LIKE ?)"
        " GROUP BY e.source", (*_since(since), f"{WIRE_SOURCE}%")).fetchall())


# Since a time, by the time itself, not its text: the logs do not all write UTC (a layer's own log may write local
# time, "...T20:32:38+01:00"), and as text such a time reads an hour later than the same moment in UTC. The text
# comparison, a day wider, keeps the index on started_at; julianday() then reads each offset.
_SINCE = "{t} >= ? AND julianday({t}) >= julianday(?)"


def _since(since: str) -> tuple[str, str]:
    return ((datetime.fromisoformat(since) - timedelta(days=1)).isoformat(), since)


def sessions_since(conn: sqlite3.Connection, since: str) -> list[tuple[str, str, str]]:
    """The sessions a harness's log wrote in since `since`: [(session id, harness, its last event)]. The layers'
    events are left out (a layer is not the harness)."""
    return conn.execute(
        f"SELECT session_id, source, MAX(started_at) FROM events WHERE kind = 'harness' AND session_id IS NOT NULL"
        f" AND json_extract(payload, '$.layer') IS NULL AND {_SINCE.format(t='started_at')} GROUP BY session_id, source",
        _since(since)).fetchall()


def layers_by_harness(conn: sqlite3.Connection, since: str | None = None) -> list[dict]:
    """The layers seen on top of each harness (events marked with a layer: its hooks, its own logs), since `since` or
    ever: [{harness, layer, events, last_at}]."""
    when, args = (_SINCE.format(t="started_at"), _since(since)) if since else ("1", ())
    rows = conn.execute(
        "SELECT source, json_extract(payload, '$.layer') AS layer, COUNT(*), MAX(started_at) FROM events"
        f" WHERE kind = 'harness' AND {when} AND layer IS NOT NULL GROUP BY source, layer", args)
    return [{"harness": h, "layer": layer, "events": n, "last_at": at} for h, layer, n, at in rows]


def session_clients(conn: sqlite3.Connection, session_id: str) -> list[str]:
    """The ids of the clients whose logs gave this session's client-side events."""
    rows = conn.execute("SELECT DISTINCT source FROM events WHERE kind = 'harness' AND session_id = ? ORDER BY 1", (session_id,))
    return [r[0] for r in rows]


#### [link_remote_sessions] ####
def link_remote_sessions(conn: sqlite3.Connection) -> dict[str, str | None]:
    """Resolve remote sessions to local ones, only when certain: every API call quoted by the remote session's
    records (linked_request_ids -> request_id) carries the same local session id, taken from a header.
    A new link fills session_id on all the records of that remote session; a link that turns out ambiguous
    (two local sessions) is removed from them. Return what changed: {remote_session_id: session_id or None}."""
    candidates: dict[str, set[str]] = {}
    for remote, session in conn.execute(
        "SELECT DISTINCT json_extract(w.payload, '$.remote_session_id'), m.session_id"
        " FROM events w, json_each(json_extract(w.payload, '$.linked_request_ids')) quoted"
        " JOIN events m ON json_extract(m.payload, '$.request_id') = quoted.value"
        " WHERE json_extract(w.payload, '$.remote_session_id') IS NOT NULL"
        "   AND m.session_id IS NOT NULL AND json_extract(m.payload, '$.session_source') = 'header'"
    ):
        candidates.setdefault(remote, set()).add(session)
    linked = dict(conn.execute("SELECT remote_session_id, session_id FROM session_links"))
    changes = {}
    with conn:
        for remote, sessions in candidates.items():
            session = next(iter(sessions)) if len(sessions) == 1 else None
            if remote in linked and linked[remote] == session:
                continue
            conn.execute("INSERT INTO session_links (remote_session_id, session_id) VALUES (?, ?)"
                         " ON CONFLICT (remote_session_id) DO UPDATE SET session_id = excluded.session_id",
                         (remote, session))
            # Only records without a session of their own (or linked this way before) are touched.
            conn.execute(
                "UPDATE events SET session_id = ?,"
                " payload = json_set(payload, '$.session_id', ?, '$.session_source', ?)"
                " WHERE json_extract(payload, '$.remote_session_id') = ?"
                "   AND (session_id IS NULL OR json_extract(payload, '$.session_source') = 'remote_control')",
                (session, session, "remote_control" if session else None, remote),
            )
            changes[remote] = session
    return changes


def session_links(conn: sqlite3.Connection) -> dict[str, str | None]:
    return dict(conn.execute("SELECT remote_session_id, session_id FROM session_links"))


#### [relink] ####
def iter_calls_with_raw(conn: sqlite3.Connection):
    """(seq, stored LLMContract fields, RawContract or None) of every stored LLM call, oldest first."""
    for seq, payload, raw_ref in conn.execute(
        "SELECT rowid, payload, raw_ref FROM events WHERE kind = 'llm' ORDER BY rowid"
    ).fetchall():
        yield seq, json.loads(payload), get_raw_contract(conn, raw_ref)


def set_call_fields(conn: sqlite3.Connection, seq: int, fields: dict) -> None:
    """Overwrite some fields of a stored call (payload JSON, and the session_id column it is indexed by)."""
    setters = ", ".join("?, json(?)" for _ in fields)
    values = [v for name, value in fields.items() for v in (f"$.{name}", json.dumps(value))]
    with conn:
        conn.execute(f"UPDATE events SET payload = json_set(payload, {setters}) WHERE rowid = ?", (*values, seq))
        if "session_id" in fields:
            conn.execute("UPDATE events SET session_id = ? WHERE rowid = ?", (fields["session_id"], seq))


def forget_session_links(conn: sqlite3.Connection) -> None:
    """Before recomputing every link from scratch (relink)."""
    with conn:
        conn.execute("DELETE FROM session_links")


#### [list_llm_calls] ####
def list_llm_calls(conn: sqlite3.Connection, after_seq: int = 0) -> list[dict]:
    """LLM calls stored after `after_seq`, oldest first: LLMContract fields + `seq` (insertion order)."""
    rows = conn.execute(
        "SELECT rowid, payload FROM events WHERE kind = 'llm' AND rowid > ? ORDER BY rowid", (after_seq,)
    )
    return [{**json.loads(payload), "seq": seq} for seq, payload in rows]


#### [list_call_routes] ####
def list_call_routes(conn: sqlite3.Connection) -> list[tuple[int, str, str, str]]:
    """(seq, vendor, http_method, endpoint) of every stored LLM call: all a request type label is matched on."""
    return conn.execute(
        "SELECT rowid, json_extract(payload, '$.vendor'), json_extract(payload, '$.http_method'),"
        " json_extract(payload, '$.endpoint') FROM events WHERE kind = 'llm' ORDER BY rowid"
    ).fetchall()


#### [get_llm_call] ####
def get_llm_call(conn: sqlite3.Connection, seq: int) -> dict | None:
    """One LLM call by `seq`: LLMContract fields + `seq`. None if unknown."""
    row = conn.execute("SELECT payload FROM events WHERE kind = 'llm' AND rowid = ?", (seq,)).fetchone()
    return {**json.loads(row[0]), "seq": seq} if row else None


#### [list_session_calls] ####
def list_session_calls(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    """LLM calls of one client session, oldest first: LLMContract fields + `seq`."""
    rows = conn.execute(
        "SELECT rowid, payload FROM events WHERE kind = 'llm' AND session_id = ? ORDER BY started_at, rowid", (session_id,)
    )
    return [{**json.loads(payload), "seq": seq} for seq, payload in rows]


#### [insert_raw_contract] ####
def insert_raw_contract(conn: sqlite3.Connection, raw: RawContract) -> bool:
    """Store the raw content of one call, bodies compressed. Return False if already stored."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO raw_flows (raw_ref, request_headers, response_headers, request_body, response_body,"
        " request_line, response_line) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (raw.raw_ref, json.dumps(raw.request_headers), json.dumps(raw.response_headers),
         _compress(raw.request_body), _compress(raw.response_body), raw.request_line, raw.response_line),
    )
    conn.commit()
    return cur.rowcount == 1


#### [get_raw_contract] ####
def get_raw_contract(conn: sqlite3.Connection, raw_ref: str) -> RawContract | None:
    """Raw content of one call, bodies decompressed. None if it was never stored."""
    row = conn.execute(
        "SELECT request_headers, response_headers, request_body, response_body, request_line, response_line"
        " FROM raw_flows WHERE raw_ref = ?",
        (raw_ref,),
    ).fetchone()
    if row is None:
        return None
    req_headers, resp_headers, req_body, resp_body, req_line, resp_line = row
    return RawContract(raw_ref, json.loads(req_headers), json.loads(resp_headers),
                       _decompress(req_body), _decompress(resp_body), req_line, resp_line)


#### [search_raw] ####
def search_raw(conn: sqlite3.Connection, text: str, after: int = 0) -> list[dict]:
    """Calls whose start lines, headers or bodies contain `text` (case-insensitive): [{seq, hits}], oldest first.
    `after`: only the rows stored after that seq (a search already run, brought up to date).
    Linear scan over decompressed bodies: fine for thousands of calls, an FTS index will be needed beyond."""
    # JSON bodies escape quotes, newlines and backslashes (and non-ASCII for some clients): look for those forms too.
    needles = {text.lower(), json.dumps(text)[1:-1].lower(), json.dumps(text, ensure_ascii=False)[1:-1].lower()}
    found = []
    rows = conn.execute(
        "SELECT e.rowid, r.request_line, r.response_line, r.request_headers, r.response_headers, r.request_body,"
        " r.response_body FROM events e JOIN raw_flows r USING (raw_ref) WHERE e.rowid > ? ORDER BY e.rowid", (after,)
    )
    for seq, req_line, resp_line, req_headers, resp_headers, req_body, resp_body in rows:
        haystack = "\n".join((req_line or "", resp_line or "", _headers_text(req_headers), _headers_text(resp_headers),
                              _body_text(req_body), _body_text(resp_body))).lower()
        hits = sum(haystack.count(n) for n in needles)
        if hits:
            found.append({"seq": seq, "hits": hits})
    # Client log entries: every event read from an entry matches with it (they share its raw_ref prefix).
    events_of: dict[str, list[int]] = {}
    for seq, ref in conn.execute("SELECT rowid, raw_ref FROM events WHERE kind = 'harness' AND rowid > ?", (after,)):
        events_of.setdefault(entry_ref(ref), []).append(seq)
    if after:  # a few new events: read their entries only
        refs = list(events_of)
        entries = (row for i in range(0, len(refs), 500) for row in conn.execute(
            f"SELECT raw_ref, entry FROM raw_entries WHERE raw_ref IN ({','.join('?' * len(refs[i:i + 500]))})", refs[i:i + 500]))
    else:
        entries = conn.execute("SELECT raw_ref, entry FROM raw_entries")
    for ref, entry in entries:
        hits = sum(_body_text(entry).lower().count(n) for n in needles)
        if hits:
            found.extend({"seq": seq, "hits": hits} for seq in events_of.get(ref, []))
    return sorted(found, key=lambda f: f["seq"])


def session_log_files(conn: sqlite3.Connection, session_id: str) -> list[str]:
    """The log files the client-side events of a session were read from (its own log, its subagents' logs). Entries
    rebuilt from the traffic come from no file: not listed."""
    rows = conn.execute(
        "SELECT r.source, COUNT(*) FROM events e JOIN raw_entries r ON r.raw_ref = CASE WHEN instr(e.raw_ref, '#') > 0"
        " THEN substr(e.raw_ref, 1, instr(e.raw_ref, '#') - 1) ELSE e.raw_ref END"
        " WHERE e.kind = 'harness' AND e.session_id = ? AND substr(r.source, 1, ?) != ?"
        " GROUP BY r.source ORDER BY COUNT(*) DESC", (session_id, len(WIRE_SOURCE), WIRE_SOURCE))
    return [source for source, _ in rows]


def entry_ref(event_raw_ref: str) -> str:
    """raw_ref of the log entry a client-side event was read from (the event's raw_ref minus its #<n>)."""
    return event_raw_ref.rsplit("#", 1)[0]


def _headers_text(headers_json: str) -> str:
    return "\n".join(f"{k}: {v}" for k, v in json.loads(headers_json))


def _body_text(body: bytes | None) -> str:
    return _decompress(body).decode("utf-8", errors="replace") if body is not None else ""


#### [meta] ####
def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def list_meta(conn: sqlite3.Connection, prefix: str) -> dict[str, str]:
    """Meta values whose key starts with `prefix` (no LIKE: names may contain % or _)."""
    rows = conn.execute("SELECT key, value FROM meta WHERE substr(key, 1, ?) = ? ORDER BY key", (len(prefix), prefix))
    return dict(rows.fetchall())


def set_meta(conn: sqlite3.Connection, key: str, value: str | None) -> None:
    """Store one meta value; None deletes it."""
    with conn:
        if value is None:
            conn.execute("DELETE FROM meta WHERE key = ?", (key,))
        else:
            conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                         (key, value))


#### [generation] ####
def generation(conn: sqlite3.Connection) -> int:
    """Number of clears so far. seq restarts at 1 after a clear: readers compare this to know their cursor is stale."""
    row = conn.execute("SELECT value FROM meta WHERE key = 'generation'").fetchone()
    return int(row[0]) if row else 0



#### [clear_all] ####
def clear_all(conn: sqlite3.Connection) -> dict:
    """Delete every event, raw flow and raw log entry and bump the generation, in one transaction.
    Return the deleted counts. Client-side events can be read again from their logs while those still exist."""
    with conn:  # all or nothing: the proxy and live readers never see a half-cleared database
        events = conn.execute("DELETE FROM events").rowcount
        raw_flows = conn.execute("DELETE FROM raw_flows").rowcount
        conn.execute("DELETE FROM raw_entries")
        conn.execute("DELETE FROM harness_sources")
        conn.execute("DELETE FROM session_links")
        conn.execute("INSERT INTO meta (key, value) VALUES ('generation', '1')"
                     " ON CONFLICT (key) DO UPDATE SET value = CAST(value AS INTEGER) + 1")
    return {"events": events, "raw_flows": raw_flows}


#### [purge_raw] ####
def purge_raw(conn: sqlite3.Connection, before: str) -> dict[str, int]:
    """Delete the raw content of the records older than `before` (ISO, UTC): the start lines, headers and bodies of
    the calls and server requests (raw_flows), the log entries behind the harness events (raw_entries; an event's
    raw_ref is its entry's, then "#<n>"). The records stay: counts, tokens, times, costs. Return what was deleted."""
    with conn:
        flows = conn.execute("DELETE FROM raw_flows WHERE raw_ref IN (SELECT raw_ref FROM events WHERE kind != 'harness'"
                             " AND raw_ref IS NOT NULL AND started_at < ?)", (before,)).rowcount
        entries = conn.execute("DELETE FROM raw_entries WHERE raw_ref IN (SELECT substr(raw_ref, 1, instr(raw_ref, '#') - 1)"
                               " FROM events WHERE kind = 'harness' AND instr(raw_ref, '#') > 0 AND started_at < ?)",
                               (before,)).rowcount
    return {"raw_flows": flows, "raw_entries": entries}


def kept_results(conn: sqlite3.Connection) -> dict[str, int]:
    """What the database keeps beside the captured data (meta), by kind: stack scan, prices read, exact counts,
    preferences (column layouts), acknowledged parser alerts, the gateways' aliases. The generation counter is not one
    of them."""
    kinds = {"stack.scan": "stack scan", "prices.": "prices read", "tokencount.": "exact counts", "pref.": "preferences",
             "versions.ack.": "acknowledged alerts", "gateway_aliases": "gateway aliases"}
    out = dict.fromkeys(kinds.values(), 0)
    for (key,) in conn.execute(f"SELECT key FROM meta WHERE {_KEPT}"):
        name = next((v for k, v in kinds.items() if key.startswith(k)), "other")
        out[name] = out.get(name, 0) + 1
    return out


# The meta keys that are results kept, not the database's own bookkeeping (the generation counter, the schema's).
_KEPT = "key != 'generation' AND key NOT LIKE 'schema.%'"


def clear_kept(conn: sqlite3.Connection) -> int:
    """Delete what the database keeps beside the captured data (meta), its own bookkeeping kept."""
    with conn:
        return conn.execute(f"DELETE FROM meta WHERE {_KEPT}").rowcount


def _compress(body: bytes | None) -> bytes | None:
    return zlib.compress(body) if body is not None else None


def _decompress(body: bytes | None) -> bytes | None:
    return zlib.decompress(body) if body is not None else None


def _json_default(value):
    if isinstance(value, datetime):
        return utc(value).isoformat()
    raise TypeError(f"not JSON serializable: {type(value).__name__}")
