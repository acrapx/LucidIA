# What a line of the session page names, in its own words, for its drawer:
#   tool    the definition the model received for the tool a call asks for (the request that brought the call)
#   skill   the skill or the agent that tool runs (its declaration, read by the stack scan)
#   agent
#   hook    the hook a line ran (the comment at the top of its script, read by the stack scan); a line that names no
#           script is matched to the scan on "<event>:<value>" (analysis/hooks.py), and says it was deduced
# Read when a drawer opens. Nothing is guessed: what is not known says where it would come from.
import json
import sqlite3

from .. import bodies
from ..capture.stack import META_KEY
from ..parsers.llm import CONTEXT_READERS
from ..storage import repository
from .flow import event_target
from .hooks import scriptless_candidates

SOURCES = {
    "skill": "its declaration file, read by the stack scan",
    "agent": "its declaration file, read by the stack scan",
    "hook": "the comment at the top of its script, read by the stack scan",
}


#### [describe] ####
def describe(conn: sqlite3.Connection, event: dict, client) -> list[dict]:
    """[{of, text, source}] for one harness event: what it names, each with where the words come from. `text` is
    None when the description is not known (`source` then says how to get it). Empty when it names nothing."""
    found = []
    name, kind = event.get("name") or "", event.get("event")
    if kind == "tool_call" and name:
        found.append(_tool(conn, event, name))
        runs = ((client.knowledge if client else {}).get("tool_runs") or {}).get(name)
        target = event_target(conn, event) if runs else None
        if runs and target:
            found.append(_scanned(conn, runs, target))
    elif kind == "hook":
        trigger = (event.get("detail") or {}).get("trigger") or ""
        if name and not name.startswith("async ") and name != trigger:
            found.append(_scanned(conn, "hook", name, client.hook_trigger(trigger)[0] if client else trigger.split(":")[0]))
        elif trigger and name == trigger and client:  # no script in its log line: the scan says which hook fires there
            found.append(_unnamed_hook(conn, client, trigger))
        elif trigger:  # an async reply: it names only the event, not the hook it answers for
            found.append({"of": f"hook on {trigger}", "text": None,
                          "source": "its log line names no hook: the hooks declared on this event are on the stack page"})
    return [f for f in found if f]


#### [tool] ####
LOOK_BACK = 200  # earlier calls searched for a definition a request did not resend


def _tool(conn: sqlite3.Connection, event: dict, name: str) -> dict | None:
    """The tool's definition in the request whose reply asked for this call (same request id). A request that only
    carries what is new (it continues a thread the provider holds) resends no definition: then the latest earlier
    call of the session that sent one."""
    request_id = event.get("request_id")
    if not request_id:
        return None
    row = conn.execute("SELECT rowid, started_at FROM events WHERE kind = 'llm' AND session_id IS ? "
                       "AND json_extract(payload, '$.request_id') = ? LIMIT 1", (event.get("session_id"), request_id)).fetchone()
    if row is None:
        return {"of": f"tool {name}", "text": None, "source": "the request that asked for this call was not captured"}
    asking = row[0]
    rows = conn.execute("SELECT rowid, payload FROM events WHERE kind = 'llm' AND session_id IS ? AND started_at <= ? "
                        "ORDER BY started_at DESC, rowid DESC LIMIT ?", (event.get("session_id"), row[1], LOOK_BACK))
    for seq, payload in rows:
        block = _definition(conn, json.loads(payload), name)
        if block is None:
            continue
        where = f"call #{seq}" + ("" if seq == asking else f", the last one before call #{asking} to send the tools")
        return {"of": f"tool {name}", "text": block.description or None,
                "source": f"its definition, as the model received it in {where}"
                          + ("" if block.in_context else " (deferred: loaded on demand)")
                          + ("" if block.description else ": it has no description")}
    return {"of": f"tool {name}", "text": None, "source": f"no definition of it in the captured requests up to call #{asking}"}


def _definition(conn: sqlite3.Connection, call: dict, name: str):
    """The tool block named `name` in the request of one call, None when the request does not define it."""
    reader = CONTEXT_READERS.get(call.get("api_format"))
    raw = repository.get_raw_contract(conn, call.get("raw_ref") or "") if reader else None
    body = bodies.decode_body(raw.request_body) if raw else None
    snapshot = reader(body) if isinstance(body, dict) else None
    return next((b for b in (snapshot.tools if snapshot else []) if b.label == name), None)


#### [unnamed hook] ####
def _unnamed_hook(conn: sqlite3.Connection, client, trigger: str) -> dict:
    """A hook run logged under its trigger only (PreToolUse:Skill): the scanned hooks without a script declared on that
    event whose matcher accepts that value. One: that hook, its description, else its declaration (type and target)."""
    stored = repository.get_meta(conn, META_KEY)
    if not stored:
        return {"of": f"hook on {trigger}", "text": None,
                "source": "its log line names no script and there is no stack scan yet: run “scan this machine” on the stack page"}
    scan = json.loads(stored)
    hooks = [i for i in scan.get("items", []) if i.get("kind") == "hook" and i.get("group") == client.id]
    found = scriptless_candidates(hooks, client, trigger)
    event, value = client.hook_trigger(trigger)
    if not found:
        return {"of": f"hook on {trigger}", "text": None,
                "source": f"its log line names no script, and the stack scan of {scan.get('at', '')[:10]} declares no hook "
                          f"without a script on {event} for {value}: absent from the scan"}
    if len(found) > 1:
        return {"of": f"hook on {trigger}", "text": "One of: " + ", ".join(i["name"] for i in found) + ".",
                "source": f"its log line names no script, and {len(found)} hooks without a script fire there"}
    hook = found[0]
    detail = hook.get("detail") or {}
    declared = [f"{d.get('type')} {d.get('command')}" for d in detail.get("declarations") or []]
    text = detail.get("description") or "\n".join(declared) or None
    where = SOURCES["hook"] if detail.get("description") else "its declaration (type and target), read by the stack scan"
    return {"of": f"hook {hook['name']}", "text": text,
            "source": f"{where} ({scan.get('at', '')[:10]}). Deduced: its log line names only {trigger}, and it is the "
                      f"one hook without a script declared on {event} whose matcher accepts {value}"}


#### [scanned] ####
def _scanned(conn: sqlite3.Connection, kind: str, name: str, section: str | None = None) -> dict:
    """The description of a skill, agent or hook in the last stack scan, the item of the same section first."""
    stored = repository.get_meta(conn, META_KEY)
    if not stored:
        return {"of": f"{kind} {name}", "text": None, "source": "no stack scan yet: run “scan this machine” on the stack page"}
    scan = json.loads(stored)
    items = [i for i in scan.get("items", []) if i.get("kind") == kind
             and (i.get("name") == name or name in ((i.get("detail") or {}).get("aliases") or []))]
    items.sort(key=lambda i: (i.get("section") or "") != (section or ""))
    text = next(((i.get("detail") or {}).get("description") for i in items if (i.get("detail") or {}).get("description")), None)
    if not items:
        source = f"not in the stack scan of {scan.get('at', '')[:10]}"
    elif not text:
        source = "the stack scan found no description for it"
    else:
        source = f"{SOURCES[kind]} ({scan.get('at', '')[:10]})"
    return {"of": f"{kind} {name}", "text": text, "source": source}
