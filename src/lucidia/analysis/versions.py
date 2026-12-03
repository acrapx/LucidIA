# Are LucidIA's parsers still up to date? Each parsed tool says in the code what it was last checked against
# (`checked`: a version and a date); the logs and the traffic say what runs now. Two signals, per tool:
#   newer    a version seen above the one checked: its format may have changed, the parser may miss something
#   unknown  what the parser does not understand, first seen after the day it was checked: an entry type it classes
#            as "other", a text or record the client's knowledge does not describe, a field of a request body, a beta.
#            Those first seen before or on that day are known gaps: listed, never alerted on.
# A version also counts as seen when the last stack scan found it installed on this machine (a layer such as LifeOS
# writes no version in its logs: the scan is its only source). It is kept apart too (`installed`), for the pages.
# Acknowledged (meta "versions.ack.<id>": the version and the unknown names seen then, kept by a clear): no alert until
# something else shows up. Read by the health mark of every page, System › Integrations and `lucidia parsers`.
import json
import re
import sqlite3
import zlib
from datetime import date, datetime, timezone

from .. import bodies, clients
from ..capture.stack import META_KEY
from ..storage import repository
from .attribution import UA

ACK = "versions.ack."
RECENT_CALLS = 30    # most recent calls whose request body is read for fields the harness's knowledge does not describe
# Window read for the versions a client runs: several installs may run side by side (an editor extension that ships
# its own binary, the CLI on the PATH), each with its version. The highest one decides the alert, all are listed.
RECENT_ENTRIES = 2000  # most recent log entries read for the version they carry
RECENT_AGENTS = 500    # most recent requests read for the version in their User-Agent
BODY_KEYS = {"tools", "system", "messages"}  # the content of a request: read by the context readers, not fields


#### [parser_status] ####
def parser_status(conn: sqlite3.Connection) -> dict:
    """One item per parsed tool: what it was checked against, what is seen now, what is not understood, and whether
    that calls for a look (alert: something newer or unknown since the last acknowledgement)."""
    items = [*(_client(conn, c) for c in clients.CLIENTS.values() if c.knowledge.get("checked")),
             *(_integration(conn, cards) for cards in _tracked())]
    installed = _installed(conn)
    for item in items:
        _machine(item, installed.get(item["id"]))
        _alert(conn, item)
    return {"items": items, "alerts": sum(1 for i in items if i["alert"])}


#### [acknowledge] ####
def acknowledge(conn: sqlite3.Connection, tool: str) -> dict | None:
    """Mark what is seen now for one tool as looked at: its alert stays off until another version or another unknown
    name shows up. None for an unknown tool."""
    item = next((i for i in parser_status(conn)["items"] if i["id"] == tool), None)
    if item is None:
        return None
    ack = {"version": (item["seen"] or {}).get("version"), "unknown": [u["name"] for u in item["unknown"]],
           "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    repository.set_meta(conn, ACK + tool, json.dumps(ack))
    return ack


def _item(tool: str, name: str, where: str, checked: dict) -> dict:
    return {"id": tool, "name": name, "where": where, "what": checked.get("what"),
            "checked": {"version": checked.get("version"), "on": checked.get("on")}, "seen": None, "newer": False, "unknown": []}


def _alert(conn: sqlite3.Connection, item: dict) -> None:
    stored = repository.get_meta(conn, ACK + item["id"])
    ack = json.loads(stored) if stored else None
    item["ack"] = ack
    seen = (item["seen"] or {}).get("version")
    item["newer"] = bool(seen and _newer(seen, item["checked"]["version"]))
    acked = set((ack or {}).get("unknown") or [])
    fresh = [u for u in item["unknown"] if u["new"] and u["name"] not in acked]
    item["alert"] = (item["newer"] and seen != (ack or {}).get("version")) or bool(fresh)


#### [installed] ####
def _installed(conn: sqlite3.Connection) -> dict[str, dict]:
    """The version of each tool the last stack scan found installed here: {tool id: {"version", "at"}}. The tool id is
    the group of the scan item (a harness, a runtime, a layer). {} when no scan was made."""
    try:
        scan = json.loads(repository.get_meta(conn, META_KEY) or "{}")
    except ValueError:
        return {}
    found = {}
    for i in scan.get("items", []):
        if i.get("kind") in ("client", "runtime", "layer") and i.get("version") and i.get("group") not in found:
            found[i["group"]] = {"version": str(i["version"]), "at": scan.get("at") or scan.get("scanned_at")}
    return found


def _machine(item: dict, installed: dict | None) -> None:
    """Add what the scan found installed: kept as `installed`, and listed among the versions seen (the highest one
    decides the alert)."""
    item["installed"] = installed
    if not installed:
        return
    here = {"version": installed["version"], "at": installed["at"], "where": "the stack scan", "count": 0}
    all_seen = item.get("seen_all") or ([item["seen"]] if item["seen"] else [])
    if not any(v["version"] == here["version"] for v in all_seen):
        all_seen = sorted([*all_seen, here], key=lambda v: _key(v["version"]), reverse=True)
    item["seen_all"] = all_seen
    item["seen"] = all_seen[0]


#### [client] ####
def _client(conn: sqlite3.Connection, client) -> dict:
    """A harness: the version its log entries carry (and its requests, by their User-Agent); the entry types its parser
    classes as "other", the texts and records its knowledge does not describe, the request fields it does not know."""
    checked = client.knowledge["checked"]
    item = _item(client.id, client.name, f"parsers/harness/{client.id}.py, clients/{client.id}/", checked)
    item["seen_all"] = _versions(_log_versions(conn, client.id) + _wire_versions(conn, client))
    item["seen"] = item["seen_all"][0] if item["seen_all"] else None
    known = set(client.knowledge.get("labels") or {}) | set(client.knowledge.get("origins") or {})
    rows = conn.execute(
        "SELECT json_extract(payload, '$.event'), json_extract(payload, '$.name'), count(*), min(started_at) FROM events"
        " WHERE kind = 'harness' AND source = ? AND json_extract(payload, '$.event') IN ('other', 'injection', 'session')"
        " AND json_extract(payload, '$.layer') IS NULL"  # the records of a layer read on its own (LAYER_SOURCES)
        " GROUP BY 1, 2", (client.id,))
    for event, name, count, first in rows:
        if event == "other":
            item["unknown"].append(_unknown("log entry type", name, count, first, checked))
        elif name and name not in known:
            item["unknown"].append(_unknown("text added to the context" if event == "injection" else "harness record", name, count, first, checked))
    fields = client.knowledge.get("request_fields")
    if fields is not None:
        for name, (count, first) in _body_fields(conn, client).items():
            if name not in fields and name not in BODY_KEYS:
                item["unknown"].append(_unknown("request field", name, count, first, checked))
    return item


def _log_versions(conn: sqlite3.Connection, client_id: str) -> list[dict]:
    """The versions the harness's recent log entries carry (field "version"): one per entry that has it."""
    rows = conn.execute("SELECT entry FROM raw_entries WHERE substr(raw_ref, 1, ?) = ? ORDER BY rowid DESC LIMIT ?",
                        (len(client_id) + 1, f"{client_id}:", RECENT_ENTRIES))
    found = []
    for (blob,) in rows:
        try:
            entry = json.loads(zlib.decompress(blob))
        except (ValueError, zlib.error):
            continue
        if isinstance(entry, dict) and entry.get("version"):
            found.append({"version": str(entry["version"]), "at": entry.get("timestamp"), "where": "its log"})
    return found


def _wire_versions(conn: sqlite3.Connection, client) -> list[dict]:
    """The versions in the User-Agent of the recent requests the harness recognises as its own."""
    if client.user_agent is None:
        return []
    found = []
    for call, headers in _recent_calls(conn, headers_only=True, limit=RECENT_AGENTS):
        agent = next((v for k, v in headers if k.lower() == "user-agent"), "")
        match = UA.match(agent)
        comment = [p.strip() for p in (match.group("comment") or "").split(",")] if match else []
        if match and client.user_agent(match.group("product"), comment):
            found.append({"version": match.group("version"), "at": call["started_at"], "where": "its requests"})
    return found


def _versions(seen: list[dict]) -> list[dict]:
    """One line per version seen, highest first: where (its log, its requests), last seen, how many entries or
    requests carried it."""
    by: dict[str, dict] = {}
    for s in seen:
        v = by.setdefault(s["version"], {"version": s["version"], "at": s["at"], "where": [], "count": 0})
        v["count"] += 1
        if s["where"] not in v["where"]:
            v["where"].append(s["where"])
        if (s["at"] or "") > (v["at"] or ""):
            v["at"] = s["at"]
    out = sorted(by.values(), key=lambda v: _key(v["version"]), reverse=True)
    for v in out:
        v["where"] = " and ".join(v["where"])
    return out


def _body_fields(conn: sqlite3.Connection, client) -> dict[str, tuple[int, str]]:
    """Keys of the request bodies of the harness's recent requests: name -> (requests, first seen)."""
    found: dict[str, tuple[int, str]] = {}
    for call, raw in _recent_calls(conn):
        agent = next((v for k, v in raw.request_headers if k.lower() == "user-agent"), "")
        match = UA.match(agent)
        comment = [p.strip() for p in (match.group("comment") or "").split(",")] if match else []
        if not match or not client.user_agent or not client.user_agent(match.group("product"), comment):
            continue
        body = bodies.decode_body(raw.request_body)
        if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
            continue
        for key in body:
            count, first = found.get(key, (0, call["started_at"]))
            found[key] = (count + 1, min(first, call["started_at"]))
    return found


#### [integration] ####
def _tracked() -> list[list]:
    """The integrations whose version is compared, other than the harnesses (read from their knowledge, `_client`):
    the cards that say where their version is seen (`version_from`) and the layers, grouped by their version id (a
    provider and its local server share one)."""
    from .. import integrations

    groups: dict[str, list] = {}
    for card in integrations.all_integrations():
        if card.version and card.category != "client" and (card.version_from or card.category == "layer"):
            groups.setdefault(card.version, []).append(card)
        elif card.version and card.category == "server" and card.version in groups:
            groups[card.version].append(card)
    return [g for g in groups.values() if (g[0].checked or {}).get("version")]


def _integration(conn: sqlite3.Connection, cards: list) -> dict:
    """A provider, a local server or a layer, from its card: what it was checked against, and where its version is
    seen (`version_from`, see contract/integration_contract.py). A layer has none: only the stack scan names its version."""
    card = cards[0]
    item = _item(card.version, card.name, ", ".join(dict.fromkeys(c.code[0] for c in cards)), card.checked)
    spec = card.version_from or {}
    calls = spec.get("calls")
    if spec.get("request_header") or spec.get("unknown_values"):
        unknown, seen_values = spec.get("unknown_values") or {}, {}
        for call, headers in _recent_calls(conn, vendor=calls, headers_only=True):
            h = {k.lower(): v for k, v in headers}
            if item["seen"] is None and h.get(spec.get("request_header", "")):
                item["seen"] = {"version": h[spec["request_header"]], "at": call["started_at"], "where": "its requests"}
            for value in filter(None, (v.strip() for v in (h.get(unknown.get("header", ""), "")).split(","))):
                count, first = seen_values.get(value, (0, call["started_at"]))
                seen_values[value] = (count + 1, min(first, call["started_at"]))
        known = set(card.checked.get(unknown.get("known", "")) or [])
        item["unknown"] = [_unknown(unknown["kind"], v, n, first, card.checked) for v, (n, first) in seen_values.items() if v not in known]
    if spec.get("response_header"):  # a gateway says its own version in every answer
        for call, headers in _recent_calls(conn, vendor=calls, gateway=spec.get("gateway"), headers_only=True, response=True):
            value = next((v for k, v in headers if k.lower() == spec["response_header"] and v), None)
            if value:
                item["seen"] = {"version": value, "at": call["started_at"], "where": "its responses"}
                break
    if spec.get("response_pattern"):
        for call, raw in _recent_calls(conn, vendor=calls, limit=1):
            found = re.search(spec["response_pattern"], (raw.response_body or b"").decode("utf-8", errors="replace"))
            if found:
                item["seen"] = {"version": found.group(1), "at": call["started_at"], "where": "its responses"}
    if spec.get("server"):
        row = conn.execute(
            "SELECT json_extract(payload, ?), started_at FROM events WHERE kind = 'server' AND source = ?"
            " AND json_extract(payload, ?) IS NOT NULL ORDER BY rowid DESC LIMIT 1",
            (f"$.{spec['field']}", spec["server"], f"$.{spec['field']}")).fetchone()
        if row:
            item["seen"] = {"version": row[0], "at": row[1], "where": spec.get("where", "its server")}
    return item


#### [helpers] ####
def _recent_calls(conn: sqlite3.Connection, vendor: str | None = None, headers_only: bool = False, limit: int = RECENT_CALLS,
                  gateway: str | None = None, response: bool = False):
    """The most recent stored LLM calls with their raw content (or only the request headers, or with `response` the
    response headers), newest first. `gateway`: only the calls that went through it."""
    where, args = "kind = 'llm' AND json_extract(payload, '$.message_count') IS NOT NULL", []
    if vendor:
        where += " AND source = ?"
        args.append(vendor)
    if gateway:
        where += " AND json_extract(payload, '$.gateway') = ?"
        args.append(gateway)
    rows = conn.execute(f"SELECT raw_ref, started_at FROM events WHERE {where} ORDER BY rowid DESC LIMIT ?", (*args, limit))
    for raw_ref, started_at in rows.fetchall():
        call = {"raw_ref": raw_ref, "started_at": started_at}
        if headers_only:
            column = "response_headers" if response else "request_headers"
            row = conn.execute(f"SELECT {column} FROM raw_flows WHERE raw_ref = ?", (raw_ref,)).fetchone()
            if row:
                yield call, json.loads(row[0])
            continue
        raw = repository.get_raw_contract(conn, raw_ref)
        if raw is not None:
            yield call, raw


def _unknown(kind: str, name: str, count: int, first: str, checked: dict) -> dict:
    """new: first seen after the day the parser was checked (that day and before: a known gap)."""
    on = checked.get("on")
    new = bool(on and first and datetime.fromisoformat(first).astimezone().date() > date.fromisoformat(on))
    return {"kind": kind, "name": name, "count": count, "first_at": first, "new": new}


def _key(version: str) -> tuple[int, ...]:
    """2.1.312 -> (2, 1, 312); b11046 -> (11046,); 2023-06-01 -> (2023, 6, 1)."""
    return tuple(int(n) for n in re.findall(r"\d+", version))


def _newer(seen: str, checked: str | None) -> bool:
    return checked is None or _key(seen) > _key(checked)
