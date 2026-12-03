# The glossary: what each figure the pages show counts, defined once. A page never counts on its own terms: it shows
# what these give, so one name gives one number everywhere (settings › database, stack, integrations, stats, calls).
#
#   request         anything the proxy stored from a provider: calls, telemetry, heartbeats, OAuth (events kind 'llm')
#   call            a request that carried messages to a model: an inference (the request has a message count)
#   event           a line of a harness's log (kind 'harness')
#   server request  a local server's other routes: slots, tokenize, embeddings, ps (kind 'server')
#   session         a harness session where something happened: at least one call, or one event of the conversation
#                   (your message, the model's turn, a tool call or its result). Opened and closed with nothing done
#                   (hook runs, injections, session records only) is not one.
#
# The pages count nothing: Explorer (analysis/explorer.py) and Stats (analysis/stats.py) count with these definitions.
import sqlite3

REQUEST = "kind = 'llm'"
CALL = "kind = 'llm' AND json_extract(payload, '$.message_count') IS NOT NULL"
EVENT = "kind = 'harness'"
SERVER_REQUEST = "kind = 'server'"
ACTIVITY = ("prompt", "model_turn", "tool_call", "tool_result")  # the events of the conversation itself
SESSION_MEMBER = (f"(({CALL}) OR (kind = 'harness' AND json_extract(payload, '$.event') IN "
                  f"({', '.join(repr(a) for a in ACTIVITY)})))")


def is_call(record: dict) -> bool:
    """A call (an inference), for a record already read: an LLM record with a message count."""
    return record.get("message_count") is not None


def in_a_session(record: dict, kind: str) -> bool:
    """Whether a record makes its session one: a call, or an event of the conversation."""
    return is_call(record) if kind == "llm" else kind == "harness" and record.get("event") in ACTIVITY


#### [totals] ####
def totals(conn: sqlite3.Connection) -> dict:
    """Everything stored, counted with the glossary's words: requests, calls, events, server requests, sessions, and
    the first and last call."""
    def one(sql: str, *args):
        return conn.execute(sql, args).fetchone()

    calls, first, last = one(f"SELECT COUNT(*), MIN(started_at), MAX(started_at) FROM events WHERE {CALL}")
    return {
        "requests": one(f"SELECT COUNT(*) FROM events WHERE {REQUEST}")[0],
        "calls": calls,
        "events": one(f"SELECT COUNT(*) FROM events WHERE {EVENT}")[0],
        "server_requests": one(f"SELECT COUNT(*) FROM events WHERE {SERVER_REQUEST}")[0],
        "sessions": one(f"SELECT COUNT(DISTINCT session_id) FROM events WHERE session_id IS NOT NULL AND {SESSION_MEMBER}")[0],
        "first_call_at": first,
        "last_call_at": last,
    }


def session_count(records: list[tuple[str, dict]]) -> int:
    """Sessions among records already read, [(kind, record)]: the same definition as totals()."""
    return len({r["session_id"] for kind, r in records if r.get("session_id") and in_a_session(r, kind)})
