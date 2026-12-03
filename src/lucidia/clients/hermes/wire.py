# What a request says about Hermes. Hermes sends no session id, and with a Claude Code subscription it presents itself
# as Claude Code (a second User-Agent `claude-code/...`, a system prompt that opens "You are Claude Code", its own
# name rewritten: agent/anthropic_adapter.py, _apply_claude_code_identity). What gives it away: the Python SDK
# (X-Stainless-Lang: python) without Claude Code's session header. Its session is then found:
#   1. in its hook files (LucidIA's plugin, log.hooks_dir()): the request record (pre_api_request, or
#      pre_auxiliary_call for a side request) whose hash of the last message is the request's. Certain.
#   2. without them, in its state database: the human turns of the request are the first human messages of one of its
#      sessions, in order (the most recent session when several start the same way).
# A request matching neither is not claimed: the Python SDK is used by others too.
import json
import threading
from contextlib import closing
from pathlib import Path

from ...bodies import message_hash
from . import log

CLIENT = log.CLIENT
RECORDS = ("pre_api_request", "pre_auxiliary_call")


def _human_turns(request: dict) -> list[str]:
    """The texts the human typed, in order: user turns that are not only tool results."""
    turns = []
    for m in request.get("messages") or []:
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        content = m.get("content")
        if isinstance(content, str):
            turns.append(content.strip())
            continue
        texts = [b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text"]
        if texts and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            turns.append("".join(texts).strip())
    return turns


#### [hook index] ####
# hash of a request's last message -> (session, "main" | "auxiliary"), from the request records of the hook files.
# Kept for the life of the process (the proxy's), each file read on from where it stopped.
_index: dict[str, tuple[str, str]] = {}
_read: dict[Path, int] = {}
_lock = threading.Lock()


def _refresh() -> None:
    for path in log.hook_files():
        try:
            size = path.stat().st_size
            start = _read.get(path, 0)
            if size <= start:
                continue
            with path.open("rb") as f:
                f.seek(start)
                data = f.read(size - start)
        except OSError:
            continue
        end = data.rfind(b"\n")
        if end < 0:
            continue
        for line in data[:end + 1].splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("hook") in RECORDS and entry.get("tail"):
                kind = "auxiliary" if entry["hook"] == "pre_auxiliary_call" else "main"
                _index[entry["tail"][-1]] = (entry.get("session"), kind)
        _read[path] = start + end + 1


def _from_hooks(request: dict) -> dict:
    messages = request.get("messages")
    digest = message_hash(messages[-1]) if isinstance(messages, list) and messages else None
    if not digest:
        return {}
    with _lock:
        _refresh()
        found = _index.get(digest)
    if not found or not found[0]:
        return {}
    return {"session_id": found[0], "session_source": "hooks", "request_class": found[1]}


def _from_state_db(request: dict) -> dict:
    turns = _human_turns(request)
    db = log.state_db()
    if not turns or not db.is_file():
        return {}
    try:
        with closing(log.open_ro(db)) as conn:
            sessions, started = log.user_turns(conn), log.started(conn)
    except Exception:
        return {}
    matching = [sid for sid, said in sessions.items() if said[:len(turns)] == turns]
    if not matching:
        return {}
    sid = max(matching, key=lambda s: started.get(s) or 0)
    return {"session_id": sid, "session_source": "log", "request_class": "main" if request.get("tools") else "auxiliary"}


#### [wire_fields] ####
def wire_fields(path: str, headers: dict[str, str], request: dict, response: dict) -> dict:
    if not path.split("?")[0].endswith("/v1/messages") or headers.get("x-stainless-lang") != "python" \
            or headers.get("x-claude-code-session-id") or not isinstance(request.get("messages"), list):
        return {}
    return _from_hooks(request) or _from_state_db(request)
