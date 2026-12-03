# Client-side events read back with their layer resolved (storage/layers.py).
import sqlite3
from datetime import datetime, timedelta

from .. import bodies
from ..storage import repository
from ..storage.layers import LayerMatcher


#### [events_with_layers] ####
def events_with_layers(conn: sqlite3.Connection, matcher: LayerMatcher, session_id: str | None = None) -> list[dict]:
    """HarnessContract fields + seq, `layer` resolved (the parser's value first, then the rules), and the harness's
    records of its requests joined to their LLM call (link_requests)."""
    events = repository.list_harness_events(conn, session_id)
    for event in events:
        event["layer"] = matcher.layer(event)
    if session_id is not None:
        link_requests(conn, events, repository.list_session_calls(conn, session_id))
    return events


#### [link_requests] ####
# A client's record of a request it sent (event "request" with an id) names no LLM call. Joined, only when certain:
#   1. the reply: the client logs its parts with the id of that record (detail.request_ref) and the call's request_id;
#   2. no reply logged (an error), or a reply that names the record but not the call (Hermes, from its hooks): the
#      call that left within LINK_WINDOW after the record and whose last message is the last one the record lists
#      (detail.tail: sha256 of each message, keys sorted, cache_control left out).
# Then the parts of a reply that name a joined record (detail.request_ref) but no call take the record's call.
LINK_WINDOW = timedelta(seconds=2)


def link_requests(conn: sqlite3.Connection, events: list[dict], calls: list[dict]) -> None:
    """Set request_id on the request records of `events` (in place), then on the reply parts that name them. A record
    left unjoined keeps None."""
    records = [e for e in events if e["event"] == "request" and e.get("name") == "api-request" and not e.get("request_id")]
    if not records:
        return
    _link_records(conn, events, records, calls)
    joined = {r.get("event_id"): r["request_id"] for r in records if r.get("request_id")}
    for e in events:
        ref = (e.get("detail") or {}).get("request_ref")
        if not e.get("request_id") and ref in joined and e["event"] in ("model_turn", "tool_call"):
            e["request_id"] = joined[ref]


def _link_records(conn: sqlite3.Connection, events: list[dict], records: list[dict], calls: list[dict]) -> None:
    by_ref = {(e.get("detail") or {}).get("request_ref"): e.get("request_id") for e in events
              if e["event"] in ("model_turn", "tool_call") and e.get("request_id")}
    taken = set(by_ref.values())
    for record in records:
        record["request_id"] = by_ref.get(record.get("event_id"))
    for record in (r for r in records if not r["request_id"]):
        tail = (record.get("detail") or {}).get("tail") or []
        at = datetime.fromisoformat(record["started_at"])
        for call in calls:
            start = datetime.fromisoformat(call["started_at"])
            if not tail or call.get("request_id") in taken or not call.get("request_id") or not at <= start <= at + LINK_WINDOW:
                continue
            if _last_message_hash(conn, call) == tail[-1]:
                record["request_id"] = call["request_id"]
                taken.add(call["request_id"])
                break


def _last_message_hash(conn: sqlite3.Connection, call: dict) -> str | None:
    raw = repository.get_raw_contract(conn, call["raw_ref"])
    body = bodies.decode_body(raw.request_body) if raw else None
    messages = body.get("messages") if isinstance(body, dict) else None
    if not isinstance(messages, list) or not messages:
        return None
    return bodies.message_hash(messages[-1])

