# The sessions the proxy saw, from their LLM calls: the picker of the session page and the head of a session (who ran it,
# what answered it). Vendor-agnostic: works on the stored calls.
import sqlite3

from ..config import call_cost
from ..storage import repository


#### [seen] ####
def seen(conn: sqlite3.Connection) -> list[dict]:
    """Sessions seen on the wire, most recent first: calls per class, time span, largest context in tokens, tokens read
    (cache included) and written by the model calls, of which read from the cache, and their API price in $ (None when no
    call has a price)."""
    found: dict[str, dict] = {}
    for call in repository.list_llm_calls(conn):
        sid = call.get("session_id")
        if not sid:
            continue
        s = found.setdefault(sid, {"session_id": sid, "main": 0, "auxiliary": 0, "other": 0, "first_at": call["started_at"],
                                   "last_at": call["started_at"], "max_context": 0, "models": [], "vendors": [], "gateways": [],
                                   "tokens_in": 0, "tokens_out": 0, "cache_read": 0, "cost": None})
        kind = _kind(call)
        s[kind] += 1
        if kind != "other":  # what the model read (cache included) and wrote, and its API price
            s["tokens_in"] += _total_tokens(call) or 0
            s["tokens_out"] += call.get("tokens_out") or 0
            s["cache_read"] += call.get("cache_read_tokens") or 0
            priced = call_cost(call)
            if priced:
                s["cost"] = (s["cost"] or 0) + priced["total"]
        s["first_at"], s["last_at"] = min(s["first_at"], call["started_at"]), max(s["last_at"], call["started_at"])
        s["max_context"] = max(s["max_context"], _total_tokens(call) or 0)
        if call.get("model"):  # counted per kind: the models end up ordered by main calls, the session's own first
            counts = s.setdefault("_models", {}).setdefault(call["model"], {"main": 0, "all": 0})
            counts["all"] += 1
            counts["main"] += kind == "main"
        if kind != "other" and call.get("vendor") and call["vendor"] not in s["vendors"]:  # who ran the model
            s["vendors"].append(call["vendor"])
        if kind != "other" and call.get("gateway") and call["gateway"] not in s["gateways"]:  # what routed the call to it
            s["gateways"].append(call["gateway"])
    for s in found.values():
        counts = s.pop("_models", {})
        s["models"] = sorted(counts, key=lambda m: (counts[m]["main"], counts[m]["all"]), reverse=True)
    return sorted(found.values(), key=lambda s: s["last_at"], reverse=True)


#### [sources] ####
def sources(conn: sqlite3.Connection, session_id: str) -> dict:
    """Who ran a session and what answered it: the harnesses of its log, the gateways its calls went through, and the models
    of its calls with their provider (inference backend) and the gateways they came through, most main calls first:
    {clients: [id], gateways: [id], models: [{model, vendor, gateways, main, auxiliary}]}."""
    models: dict[str, dict] = {}
    gateways: list[str] = []
    for call in repository.list_session_calls(conn, session_id):
        kind = _kind(call)
        if kind == "other" or not call.get("model"):
            continue
        m = models.setdefault(call["model"], {"model": call["model"], "vendor": call.get("vendor"), "gateways": [], "main": 0,
                                              "auxiliary": 0})
        m[kind] += 1
        if call.get("gateway"):
            if call["gateway"] not in m["gateways"]:
                m["gateways"].append(call["gateway"])
            if call["gateway"] not in gateways:
                gateways.append(call["gateway"])
    return {"clients": repository.session_clients(conn, session_id), "gateways": gateways,
            "models": sorted(models.values(), key=lambda m: (m["main"], m["auxiliary"]), reverse=True)}


def _kind(call: dict) -> str:
    """main | auxiliary | other. Telemetry and Remote Control records carry the session too, but they are not model
    calls (no messages): other."""
    return "other" if call.get("message_count") is None else "auxiliary" if call.get("request_class") == "auxiliary" else "main"


def _total_tokens(call: dict) -> int | None:
    """The whole input of a call: uncached, read from the cache and written to it. None when the call gives none."""
    parts = (call.get("tokens_in"), call.get("cache_read_tokens"), call.get("cache_creation_tokens"))
    return None if all(p is None for p in parts) else sum(p or 0 for p in parts)


#### [names] ####
def names(conn: sqlite3.Connection, session_ids: set[str] | None = None) -> dict[str, dict]:
    """What tells a session apart, the same on every page: {session id: {"title": the title its harness gave it, or
    None, "prompt": your first message, on one line, cut at 160 characters, or None}}. Only `session_ids` when given."""
    from . import flow  # flow imports this module's neighbours: imported when used
    keep = (lambda sid: sid in session_ids) if session_ids is not None else (lambda sid: True)
    first: dict[str, tuple[str, str]] = {}
    for sid, client, ref in conn.execute(
            "SELECT session_id, source, raw_ref FROM events WHERE kind = 'harness' AND session_id IS NOT NULL"
            " AND json_extract(payload, '$.event') = 'prompt' AND NOT json_extract(payload, '$.subagent')"
            " ORDER BY started_at"):
        if keep(sid):
            first.setdefault(sid, (client, ref))
    titles = {sid: title for sid, title in conn.execute(
        "SELECT session_id, json_extract(payload, '$.detail.title') FROM events WHERE kind = 'harness'"
        " AND json_extract(payload, '$.event') = 'session' AND json_extract(payload, '$.name') = 'title'"
        " AND json_extract(payload, '$.detail.title') IS NOT NULL ORDER BY started_at") if keep(sid)}
    out = {}
    for sid in set(first) | set(titles):
        client, ref = first.get(sid, (None, None))
        text = flow.event_text(conn, {"client": client, "raw_ref": ref}) if ref else None
        out[sid] = {"title": titles.get(sid), "prompt": " ".join((text or "").split())[:160] or None}
    return out
