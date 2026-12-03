# What the provider counts, beside what it reported: on demand, for one round or for the rounds of a session.
# The usage of a call says how many input tokens the model read, split by cache zone (read from the cache, written to
# it, not stored). The provider's counting endpoint (counting/) counts the same context again, exactly:
#   total      the whole context of the call                       against read + written + not stored
#   before     the input of the call before it in the thread       against read: the cache holds what that call sent
#   added      total - before: that call's reply and what is new   against written + not stored
#   setup      the system prompt and the tool definitions alone    (no reported figure: told for itself)
# A gap says what the usage holds that the request does not show (tokens the provider adds), or what the rebuild
# could not put back (thinking whose text the API withholds). Results are kept (meta "tokencount.<seq>"): a round is
# counted once. The provider's own words on it: the count is an estimate, close to the billed figure.
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from ..counting import COUNTERS
from ..storage import repository

KEY = "tokencount."
WORKERS = 6            # counts asked at once for a session
SESSION_LIMIT = 400    # rounds counted per click on a session
DOT = [{"role": "user", "content": "."}]  # the smallest conversation: counted alone, then subtracted


def stored(conn: sqlite3.Connection, seq: int) -> dict | None:
    value = repository.get_meta(conn, f"{KEY}{seq}")
    return json.loads(value) if value else None


def _reported(call: dict) -> dict:
    read, write, fresh = call.get("cache_read_tokens"), call.get("cache_creation_tokens"), call.get("tokens_in")
    if read is None and write is None and fresh is None:
        return {}
    return {"read": read or 0, "added": (write or 0) + (fresh or 0), "total": (read or 0) + (write or 0) + (fresh or 0)}


def _counter(call: dict):
    counter = COUNTERS.get(call.get("api_format"))
    if counter is None:
        raise ValueError(f"No counting endpoint is known for the API of call #{call['seq']} ({call.get('api_format')}).")
    return counter


#### [round] ####
def count_round(conn: sqlite3.Connection, seq: int, force: bool = False) -> dict:
    """Count one round: its whole context, the input of the call before it in the thread, its setup. Kept."""
    if not force and (done := stored(conn, seq)) and done.get("setup") is not None:
        return done
    call = repository.get_llm_call(conn, seq)
    if call is None:
        raise ValueError(f"No call #{seq}.")
    counter = _counter(call)
    auth, source = counter.credentials()
    ctx = counter.rebuild(conn, call, counter.index(conn, repository.list_session_calls(conn, call["session_id"]) if call.get("session_id") else []))
    bodies = {"total": counter.payload(ctx), "dot": counter.payload(ctx, DOT, setup=False), "setup": counter.payload(ctx, DOT)}
    if ctx.prev_end:
        bodies["before"] = counter.payload(ctx, ctx.messages[:ctx.prev_end])
    with ThreadPoolExecutor(len(bodies)) as pool:
        counts = dict(zip(bodies, pool.map(lambda b: counter.count(b, ctx.betas, auth), bodies.values())))
    counted = {"total": counts["total"], "setup": counts["setup"] - counts["dot"]}
    if "before" in counts:
        counted |= {"before": counts["before"], "added": counts["total"] - counts["before"]}
    result = {"seq": seq, "at": datetime.now(timezone.utc).isoformat(), "model": ctx.call.get("model"), "credentials": source,
              "chain": ctx.chain, "messages": len(ctx.messages), "counted": counted, "reported": _reported(call),
              "setup": counted["setup"], "notes": ctx.notes + _notes(ctx)}
    repository.set_meta(conn, f"{KEY}{seq}", json.dumps(result))
    return result


def _notes(ctx) -> list[str]:
    notes = ["“.” stands for an empty conversation where only a part is counted (setup): a few tokens of difference"]
    if any(isinstance(b, dict) and b.get("type") == "thinking" and not b.get("thinking")
           for m in ctx.messages if m.get("role") == "assistant" for b in m.get("content") or []):
        notes.append("earlier replies carry thinking whose text the API withholds: sent back as returned (signature only)")
    return notes


#### [session] ####
def count_session(conn: sqlite3.Connection, session_id: str) -> dict:
    """Count the whole context of every main round of a session (one count each), the ones already counted kept.
    Rounds that cannot be counted say why."""
    todo = [c for c in _main_rounds(conn, session_id) if not stored(conn, c["seq"])][:SESSION_LIMIT]
    rows, errors = {}, {}
    if todo:
        counter = _counter(todo[0])
        auth, source = counter.credentials()
        by_id, cache, ready = counter.index(conn, repository.list_session_calls(conn, session_id)), {}, []
        for call in todo:  # the database is read here, in this thread; only the counts run in parallel
            try:
                ctx = counter.rebuild(conn, call, by_id, cache)
                ready.append((call, ctx, counter.payload(ctx)))
            except Exception as e:  # noqa: BLE001 - one round that cannot be rebuilt says why, the others go on
                errors[call["seq"]] = str(e)

        def one(item):
            call, ctx, body = item
            try:
                return call, ctx, counter.count(body, ctx.betas, auth), None
            except Exception as e:  # noqa: BLE001 - one refused count says why, the others are counted
                return call, ctx, None, str(e)

        with ThreadPoolExecutor(WORKERS) as pool:
            done = list(pool.map(one, ready))
        for call, ctx, total, error in done:
            if error:
                errors[call["seq"]] = error
                continue
            repository.set_meta(conn, f"{KEY}{call['seq']}", json.dumps({
                "seq": call["seq"], "at": datetime.now(timezone.utc).isoformat(), "model": ctx.call.get("model"),
                "credentials": source, "chain": ctx.chain, "messages": len(ctx.messages), "counted": {"total": total},
                "reported": _reported(call), "setup": None, "notes": ctx.notes}))
    return {**session_rows(conn, session_id, errors), "counted_now": len(todo) - len(errors)}


def _main_rounds(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    return [c for c in repository.list_session_calls(conn, session_id)
            if c.get("request_class") in ("main", None) and c.get("status_code") == 200 and c.get("message_count") is not None]


def session_rows(conn: sqlite3.Connection, session_id: str, errors: dict | None = None) -> dict:
    """The main rounds of a session with what was counted of them so far (nothing is asked here)."""
    rows, left = [], 0
    for c in _main_rounds(conn, session_id):
        done = stored(conn, c["seq"])
        left += done is None
        rows.append({"seq": c["seq"], "at": c["started_at"], "reported": _reported(c),
                     **({"counted": done["counted"]} if done else {"error": (errors or {}).get(c["seq"])})})
    return {"session_id": session_id, "rounds": rows, "left": left}
