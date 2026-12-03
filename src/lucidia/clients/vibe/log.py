# Mistral Vibe's log: its session store, one folder per session, $VIBE_HOME/logs/session/unified/<session id>/
# (session_logging.save_dir in its config.toml moves the parent folder). Read in Vibe 3.1.3's sources
# (mistralai_vibe_local_harness/vibe/_storage.py, vibe/app_server/_unified_harness_backend_adapter.py) and in sessions
# it wrote on this machine on 2026-11-18:
#   meta.json             the session: its folder, its model, its git branch, its title, its parent session
#   CURRENT               the generation in force: {"generation", "snapshot_sequence"}
#   generations/<gen>/    a checkpoint: manifest.json names its files and the chunks/ that refill them;
#                         projection-state.json + its chunks: the public history (what the transcript shows: your
#                         messages, the reasoning, each tool run with its input and output, the replies), complete,
#                         each entry with its own id and time; runtime-state.json: its identity (root or child), its agent
#   chunks/<sha256>.json  pieces of a checkpoint's documents, by content (a JSON list each, concatenated in order)
#   journal/<seq>.jsonl   the records written since the checkpoint (sequence > snapshot_sequence): commands, the
#                         changes to the public history (append_entry, replace_entry, remove_entry, set_history_entries),
#                         each model call and its result (its usage), each tool run, each hook run and what it returned.
#                         A sliding window: Vibe keeps the last two segments, older ones are deleted.
# The history is read from the checkpoint, then the journal's newer changes are applied to it: it is complete whenever
# it is read. What only the journal holds (the usage of each call, the context a hook added to your turn, your hooks'
# runs, whether a turn was typed) is joined to it while the journal still has it: read while the session runs (the
# collector), every call has it.
#
# For the collector (capture/harness/collector.py, collect_read), a session is read pass by pass. The cursor of a
# session (harness_sources, key "<session folder>") is the number of history entries already given; its title has its
# own ("#title"). Each pass gives: the session's start (first pass), its title once it has one, then the history from
# the cursor on, as long as each entry is settled: a tool still running, or a reply whose tools still run, waits for the
# next pass. One reply of the model (its reasoning, its text, its tool runs) is given as one entry ("reply"), so that its
# parts join the same call.
import hashlib
import json
import os
import re
import shutil
import tomllib
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from ...parsers.harness.vibe import QUIET_NOTICES

CLIENT = "vibe"
STORE = "unified"
META = "meta.json"
SETTLED = {"completed", "failed", "cancelled", "canceled", "error", "interrupted", "denied", "skipped"}
# Ids of the history entries Vibe makes from a model call: reasoning-<call>-<n>, assistant-<call>. A tool run is
# effect-<tool action>: its call is found by its tool call id in the journal, else by the entries around it.
CALL_OF_ENTRY = re.compile(r"^(?:reasoning|assistant)-(?P<call>[0-9a-f-]{36})(?:-\d+)?$")
PARALLEL_MS = 50  # tool runs of one reply start together; a reply's next tool run starts after a model call


def home() -> Path:
    return Path(os.environ.get("VIBE_HOME") or Path.home() / ".vibe").expanduser()


def sessions_root(base: Path | None = None) -> Path:
    """Where Vibe writes its sessions: session_logging.save_dir of its config.toml, else <home>/logs/session."""
    root = base or home()
    try:
        config = tomllib.loads((root / "config.toml").read_text(encoding="utf-8"))
        save_dir = (config.get("session_logging") or {}).get("save_dir") or ""
    except (OSError, ValueError):
        save_dir = ""
    return Path(save_dir).expanduser() if save_dir else root / "logs" / "session"


#### [version] ####
_VERSION: dict[str, str | None] = {}


def version() -> str | None:
    """Vibe's release, as its installed package states it (the dist-info of the `vibe` command's environment): read
    once. None when it is not installed as a command."""
    if "v" not in _VERSION:
        _VERSION["v"] = _installed_version()
    return _VERSION["v"]


def _installed_version() -> str | None:
    binary = shutil.which("vibe")
    if not binary:
        return None
    try:
        first = Path(binary).read_text(errors="replace").splitlines()[0]
    except (OSError, IndexError, UnicodeDecodeError):
        return None
    python = Path(first[2:].strip()) if first.startswith("#!") else None
    if python is None:
        return None
    for info in sorted(python.parent.parent.glob("lib/python*/site-packages/mistral_vibe-*.dist-info")):
        found = re.match(r"mistral_vibe-(.+)\.dist-info$", info.name)
        if found:
            return found.group(1)
    return None


#### [logs] ####
def logs(base: Path | None, sessions: set[str] | None) -> list[Path]:
    """The meta.json of each session (its folder is read by read_log), oldest first."""
    folder = sessions_root(base) / STORE
    if not folder.is_dir():
        return []
    found = [d / META for d in folder.iterdir() if (d / META).is_file() and (sessions is None or d.name in sessions)]
    return sorted(found, key=lambda p: p.stat().st_mtime)


#### [reading a session] ####
def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _chunks(folder: Path, digests) -> list:
    out = []
    for digest in digests or []:
        part = _json(folder / "chunks" / f"{digest}.json")
        if isinstance(part, list):
            out += part
    return out


def _document(folder: Path, generation: Path, spec: dict | None):
    """A checkpoint's document, its chunks put back where the store took them out (the history for the projection)."""
    if not isinstance(spec, dict):
        return None
    return _json(generation / spec.get("path", ""))


def checkpoint(folder: Path) -> tuple[list[dict], int, dict, dict]:
    """The public history of the generation in force, its snapshot sequence, its runtime state (identity, agent) and
    the envelope of its public state (the latest turn and its status)."""
    current = _json(folder / "CURRENT")
    if not isinstance(current, dict) or not current.get("generation"):
        return [], 0, {}, {}
    generation = folder / "generations" / str(current["generation"])
    manifest = _json(generation / "manifest.json") or {}
    spec = manifest.get("projection_state") or {}
    history = [e for e in _chunks(folder, spec.get("chunks")) if isinstance(e, dict)]
    runtime = _document(folder, generation, manifest.get("runtime_state"))
    projection = _document(folder, generation, spec)
    envelope = (projection or {}).get("snapshot") if isinstance(projection, dict) else None
    return history, int(current.get("snapshot_sequence") or manifest.get("snapshot_sequence") or 0), \
        runtime if isinstance(runtime, dict) else {}, envelope if isinstance(envelope, dict) else {}


def envelope_of(envelope: dict, records: list[dict]) -> dict:
    """The latest envelope of the public state: the checkpoint's, then the last one the journal set."""
    for record in records:
        if record.get("type") != "projection_delta":
            continue
        for op in (record.get("payload") or {}).get("delta") or []:
            if op.get("op") == "set_envelope" and isinstance(op.get("state"), dict):
                envelope = op["state"]
    return envelope


def journal(folder: Path, after: int) -> list[dict]:
    """The journal's records after a sequence, in order (every segment still on disk)."""
    out = []
    segments = sorted((folder / "journal").glob("*.jsonl")) if (folder / "journal").is_dir() else []
    for segment in segments:
        try:
            lines = segment.read_bytes().splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                continue  # a line still being written
            if isinstance(record, dict) and int(record.get("sequence") or 0) > after:
                out.append(record)
    return sorted(out, key=lambda r: int(r.get("sequence") or 0))


def apply(history: list[dict], records: list[dict]) -> list[dict]:
    """The history with the journal's changes applied, as Vibe replays them (_storage.py, ProjectionOp)."""
    history = list(history)
    for record in records:
        if record.get("type") != "projection_delta":
            continue
        for op in (record.get("payload") or {}).get("delta") or []:
            kind = op.get("op")
            if kind == "append_entry" and isinstance(op.get("entry"), dict):
                history.append(op["entry"])
            elif kind == "replace_entry":
                at = next((i for i, e in enumerate(history) if e.get("id") == op.get("id")), None)
                if at is not None and isinstance(op.get("entry"), dict):
                    history[at] = op["entry"]
            elif kind == "remove_entry":
                history = [e for e in history if e.get("id") != op.get("id")]
            elif kind == "set_history_entries" and isinstance(op.get("entries"), list):
                history = [e for e in op["entries"] if isinstance(e, dict)]
    return history


#### [what only the journal holds] ####
def journal_facts(records: list[dict]) -> dict:
    """From the journal: each model call (its usage, finish reason, purpose, iteration) by its action id, the call
    that asked for each tool call id, the turns started by a program (injected), the texts hooks added (to a turn,
    to a tool result) and the user hooks that ran, each with the time of the record before it."""
    intents: dict[str, dict] = {}
    calls, tool_call_of, injected, added, hooks = {}, {}, {}, [], []
    at = None
    for record in records:
        payload = record.get("payload") or {}
        kind = record.get("type")
        if kind == "core_input":
            at = ((payload.get("input") or {}).get("determinism") or {}).get("time_unix_ms") or at
        elif kind == "projection_delta":
            for op in payload.get("delta") or []:
                entry = op.get("entry") if isinstance(op.get("entry"), dict) else {}
                at = entry.get("updatedAt") or entry.get("createdAt") or at
        elif kind == "command_reserved" and payload.get("method") == "turn/start":
            params = payload.get("params") or {}
            injected[payload.get("client_command_id")] = bool(params.get("injected"))
        elif kind == "action_intent":
            intents[payload.get("action_id")] = {**(payload.get("request") or {}), "kind": payload.get("kind"), "at": at}
        elif kind == "action_result":
            intent = intents.get(payload.get("action_id")) or {}
            outer = payload.get("result") or {}
            result = outer.get("result") or {}
            if intent.get("kind") == "completion" and outer.get("type", "").startswith("completion"):
                calls[payload["action_id"]] = {
                    "usage": result.get("usage"), "finish_reason": result.get("finish_reason"),
                    "purpose": intent.get("purpose"), "iteration": intent.get("iteration"), "turn": intent.get("turn_id"),
                    "ok": outer.get("type") == "completion_succeeded"}
                for part in result.get("parts") or []:
                    if isinstance(part, dict) and part.get("type") == "tool_call" and part.get("id"):
                        tool_call_of[part["id"]] = payload["action_id"]
            elif intent.get("kind") == "hook":
                bindings = intent.get("hook_binding_ids") or []
                # what a hook added to a tool's result is in the tool run of the history: only your turn's is taken
                added += [a for a in _hook_texts(payload["action_id"], intent, result, at) if a["where"] == "turn"]
                user = [b for b in bindings if not str(b).startswith("builtin:")]
                if user:
                    hooks.append({"id": payload["action_id"], "hook": intent.get("hook"), "bindings": user,
                                  "duration_ms": (intent.get("input") or {}).get("duration_ms"), "turn": intent.get("turn_id"),
                                  "ok": payload.get("state") == "succeeded", "at": at,
                                  "tool_call_id": ((intent.get("input") or {}).get("tool_call") or {}).get("call_id")})
    return {"calls": calls, "tool_call_of": tool_call_of, "injected": injected, "added": added, "hooks": hooks}


def _texts(blocks) -> list[dict]:
    return [b for b in blocks or [] if isinstance(b, dict) and isinstance(b.get("text"), str)]


def _hook_texts(action: str, intent: dict, result: dict, at) -> list[dict]:
    """Texts a hook added: blocks of its output that its input did not have (to the turn: a session_start hook's
    context; to a tool result: the AGENTS.md of the folder a file was read in)."""
    out_put = result.get("output") or {}
    given = intent.get("input") or {}
    if "user_content" in out_put:
        before, after, where = given.get("user_content"), out_put.get("user_content"), "turn"
    elif "tool_result" in out_put:
        before = (given.get("tool_result") or {}).get("content")
        after, where = (out_put.get("tool_result") or {}).get("content"), "tool_result"
    else:
        return []
    known = {b["text"] for b in _texts(before)}
    found = []
    for i, block in enumerate(_texts(after)):
        if block["text"] in known:
            continue
        found.append({"id": f"{action}-{i}", "hook": intent.get("hook"), "bindings": intent.get("hook_binding_ids") or [],
                      "where": where, "text": block["text"], "turn": intent.get("turn_id"), "at": at,
                      "tool_call_id": ((given.get("tool_call") or {}).get("call_id")),
                      "hook_context": bool((block.get("_meta") or {}).get("vibe.hookContext"))})
    return found


#### [replies] ####
def _quiet(entry: dict) -> bool:
    return entry.get("type") == "notice" and (entry.get("detail") or {}).get("kind") in QUIET_NOTICES


def _settled(entry: dict) -> bool:
    return entry.get("generationStatus") in SETTLED


def group(history: list[dict], tool_call_of: dict[str, str]) -> list[list[dict]]:
    """The history as units: one per entry, except the parts of one reply of the model (its reasoning, its tool runs,
    its text), which go together. A tool run belongs to the call that asked for it (journal), else to the reply just
    before it in the same turn when it started with the reply's other tool runs (PARALLEL_MS)."""
    units: list[list[dict]] = []
    open_call: str | None = None  # the call of the last unit, while its parts may follow
    for entry in history:
        kind, eid = entry.get("type"), str(entry.get("id") or "")
        found = CALL_OF_ENTRY.match(eid)
        call = found.group("call") if found else None
        if kind == "effect":
            call = tool_call_of.get(entry.get("toolCallId")) or _guess(units, entry, open_call)
        if call and units and _call_of(units[-1]) == call:
            units[-1].append(entry)
        else:
            units.append([entry])
        open_call = call if kind in ("reasoning", "effect", "message") and call else None
    return units


def _call_of(unit: list[dict]) -> str | None:
    for entry in unit:
        found = CALL_OF_ENTRY.match(str(entry.get("id") or ""))
        if found:
            return found.group("call")
        if entry.get("_call"):
            return entry["_call"]
    return None


def _guess(units: list[list[dict]], entry: dict, open_call: str | None) -> str | None:
    """No journal: the reply this tool run belongs to, from its place. Right after a reasoning or a tool run of the same
    turn: that reply, when the run started with the reply's first tool run (parallel calls). Otherwise its own."""
    if not units or not open_call:
        entry["_call"] = f"tools-{entry.get('id')}"
        return entry["_call"]
    last = units[-1]
    if last[-1].get("turnId") != entry.get("turnId"):
        entry["_call"] = f"tools-{entry.get('id')}"
        return entry["_call"]
    effects = [e for e in last if e.get("type") == "effect"]
    if effects and abs((entry.get("createdAt") or 0) - (effects[0].get("createdAt") or 0)) > PARALLEL_MS:
        entry["_call"] = f"tools-{entry.get('id')}"
        return entry["_call"]
    entry["_call"] = open_call
    return open_call


#### [read_log] ####
def read_log(path: Path, sessions: set[str] | None, offset: Callable[[str], int]) -> list[tuple[str, int, list[dict]]]:
    """(cursor key, new cursor, entries) of one session folder (`path`: its meta.json) with something new."""
    folder = path.parent if path.name == META else path
    sid = folder.name
    if sessions is not None and sid not in sessions:
        return []
    meta = _json(folder / META)
    meta = meta if isinstance(meta, dict) else {}
    history, snapshot, runtime, envelope = checkpoint(folder)
    kept = journal(folder, 0)  # every segment still on disk: what only the journal says (usage, hooks)
    newer = [r for r in kept if int(r.get("sequence") or 0) > snapshot]  # what the checkpoint does not hold yet
    # its notices of a hook run (started, done) say nothing the journal does not, and fall between the parts of a reply
    history = [e for e in apply(history, newer) if not _quiet(e)]
    envelope = envelope_of(envelope, newer)
    facts = journal_facts(kept)
    key, title_key = str(folder), f"{folder}#title"
    last = offset(key)
    if last > len(history):  # the history was rewritten: read again (stored events are not stored twice)
        last = 0
    units = group(history, facts["tool_call_of"])
    out = []
    entries, position, done_turns, ids = [], 0, _done_turns(history, envelope), Counter()
    for unit in units:
        start = position
        position += len(unit)
        entry = _unit_entry(sid, unit, facts)
        ids[entry.get("id")] += 1
        if ids[entry.get("id")] > 1:  # one reply cut in two by an entry between its parts: its own id each
            entry["id"] = f"{entry.get('id')}~{ids[entry.get('id')]}"
        if position <= last:
            continue
        if not all(_settled(e) for e in unit) or not _closed(unit, units, done_turns):
            position = start
            break
        entries.append(entry)
    if entries:
        head = [] if last else [_start(sid, meta, runtime, history)]
        first_at = history[0].get("createdAt") if history else None
        turns = {e.get("turnId") for e in entries if e.get("turnId")}  # what the journal says goes with its turn's entries
        extra = [{**e, "at": e.get("at") or first_at} for e in (*_added(sid, facts), *_hook_runs(sid, facts))
                 if e.get("turn") in turns]
        out.append((key, position, head + entries + extra))
    title = meta.get("title")
    if title:
        mark = _title_mark(title)
        if offset(title_key) != mark:
            out.append((title_key, mark, [{"kind": "title", "session": sid, "at": _ms_of(meta.get("bumped_at")) or 0,
                                           "title": title, "title_source": meta.get("title_source")}]))
    return out


TURN_OVER = {"completed", "failed", "interrupted", "cancelled", "canceled", "error", "stopped"}


def _done_turns(history: list[dict], envelope: dict) -> set[str]:
    """Turns that are over: those followed by a later turn's entry, and the latest one once Vibe says it is over (the
    status of latestTurn in the envelope of its public state)."""
    turns = [e.get("turnId") for e in history if e.get("turnId")]
    done = set(turns[:-1]) if turns else set()
    latest = envelope.get("latestTurn") if isinstance(envelope.get("latestTurn"), dict) else {}
    if latest.get("id") and latest.get("status") in TURN_OVER:
        done.add(latest["id"])
    return {t for t in done if t}


def _closed(unit: list[dict], units: list[list[dict]], done_turns: set[str]) -> bool:
    """A reply may still get tool runs while its turn goes on and nothing came after it."""
    if len(unit) == 1 and unit[0].get("type") == "message" and unit[0].get("role") == "user":
        return True
    if unit is not units[-1]:
        return True
    turn = unit[-1].get("turnId")
    return turn is None or turn in done_turns


def _unit_entry(sid: str, unit: list[dict], facts: dict) -> dict:
    """One unit of the history as the parser reads it: a reply (with its call's measures when the journal has them),
    or the entry alone (your message, a notice)."""
    first = unit[0]
    call = _call_of(unit)
    if first.get("type") == "message" and first.get("role") == "user":
        injected = facts["injected"].get(first.get("turnId"))
        return {"kind": "entry", "session": sid, **first, **({"injected": injected} if injected is not None else {})}
    if any(e.get("type") in ("reasoning", "effect") or (e.get("type") == "message" and e.get("role") == "assistant")
           for e in unit):
        return {"kind": "reply", "session": sid, "id": call or first.get("id"), "turnId": first.get("turnId"),
                "createdAt": first.get("createdAt"), "parts": unit, "call": facts["calls"].get(call)}
    return {"kind": "entry", "session": sid, **first}


def _start(sid: str, meta: dict, runtime: dict, history: list[dict]) -> dict:
    env = meta.get("environment") or {}
    config = meta.get("config") or {}
    session_meta = runtime.get("session_metadata") or {}
    identity = runtime.get("identity") or {}
    return {"kind": "session", "session": sid, "at": _ms_of(meta.get("start_time")) or (history[0].get("createdAt") if history else 0),
            "version": version(), "cwd": env.get("working_directory"), "origin": meta.get("origin_directory"),
            "model": config.get("active_model"), "model_name": config.get("model_name"),
            "agent": session_meta.get("agent_name"), "git_branch": meta.get("git_branch"), "git_commit": meta.get("git_commit"),
            "parent_session_id": meta.get("parent_session_id"), "identity": identity.get("kind"),
            "depth": identity.get("depth"), "root_session_id": identity.get("root_session_id"),
            "runtime_path": meta.get("runtime_path"), "imported": (meta.get("import_provenance") or {}) or None}


def _added(sid: str, facts: dict) -> list[dict]:
    return [{"kind": "added", "session": sid, **a} for a in facts["added"]]


def _hook_runs(sid: str, facts: dict) -> list[dict]:
    return [{"kind": "hook", "session": sid, **h} for h in facts["hooks"]]


def _ms_of(value) -> int | None:
    """An ISO time of meta.json -> epoch milliseconds."""
    from datetime import datetime
    if not isinstance(value, str) or not value:
        return None
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def _title_mark(title: str) -> int:
    """A title as a cursor: a positive number that changes when the title does."""
    return int.from_bytes(hashlib.sha1(title.encode()).digest()[:6], "big") or 1


#### [sessions] ####
def session_dirs(base: Path | None = None) -> list[Path]:
    folder = sessions_root(base) / STORE
    return sorted(d for d in folder.iterdir() if (d / META).is_file()) if folder.is_dir() else []
