# Hermes's logs, two of them:
#   - the file LucidIA's plugin writes from Hermes's hooks (hermes_plugin/, installed by plugin.py), one per session:
#     $HERMES_HOME/lucidia/sessions/<session id>.jsonl, a line per hook, written when it fires. Read like any file of
#     lines (by byte offset), by the parser (parsers/harness/hermes.py, its hook entries).
#   - its state database ($HERMES_HOME/state.db, SQLite), what Hermes keeps of a session: a session row (where it was
#     started from, the model, the folder, its title) and its messages, in order. Read only, through a read-only
#     connection: Hermes keeps writing it meanwhile. Read in Hermes's sources (hermes_state_messages.py,
#     hermes_state_common.py) on 2026-11-04, Hermes v0.22.7.
# A session with a hook file is read from it: its state database gives only what came before the file's first line (a
# session started before the plugin was enabled), and its title (no hook gives it). A session without one (plugin not
# installed) is read from the state database alone.
#
# The state database, for the collector (capture/harness/collector.py), is read session by session: the cursor of a
# session is the id of its last message read (harness_sources, key "<state.db>#<session id>"). Each pass gives, per
# session with new messages: its start (first pass only), its title once it has one, then the new messages, as entries
# the parser reads.
import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from collections.abc import Callable
from pathlib import Path

CLIENT = "hermes"
SESSION_FIELDS = ("id", "source", "created_source", "model", "cwd", "git_branch", "git_repo_root", "parent_session_id",
                  "started_at", "title", "title_source", "profile_name")
MESSAGE_FIELDS = ("id", "role", "content", "tool_call_id", "tool_calls", "tool_name", "timestamp", "token_count",
                  "finish_reason", "reasoning", "display_kind", "message_uid", "active", "compacted")


def home() -> Path:
    return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()


def state_db(base: Path | None = None) -> Path:
    return (base or home()) / "state.db"


def hooks_dir(base: Path | None = None) -> Path:
    """Where LucidIA's plugin writes, one file per session."""
    return (base or home()) / "lucidia" / "sessions"


def hook_files(base: Path | None = None, sessions: set[str] | None = None) -> list[Path]:
    folder = hooks_dir(base)
    files = sorted(folder.glob("*.jsonl")) if folder.is_dir() else []
    return [f for f in files if sessions is None or f.stem in sessions]


def short(path: Path) -> str:
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)


HOOK_HEAD = 20  # first lines of a hook file read for where it starts


def hook_start(base: Path | None, session: str) -> tuple[float, str | None] | None:
    """Where the hook file of a session starts: the time of its first line, and the first message the human typed in
    it (its first pre_llm_call). None when the session has no hook file."""
    path = hooks_dir(base) / f"{session}.jsonl"
    try:
        with path.open("rb") as f:
            lines = [f.readline() for _ in range(HOOK_HEAD)]
        entries = [json.loads(l) for l in lines if l.strip()]
        prompt = next((e.get("user_message") for e in entries if e.get("hook") == "pre_llm_call"), None)
        return float(entries[0]["at"]), prompt if isinstance(prompt, str) else None
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None


def _cut(conn: sqlite3.Connection, session: str, hooked: tuple[float, str | None] | None) -> int | None:
    """The id of the first message of the state database that its hook file covers (None: no hook file). Hermes saves
    the human's message a moment before its first hook fires: the cut is that message, else the first message saved
    after the file's first line."""
    if hooked is None:
        return None
    at, prompt = hooked
    if prompt is not None:
        row = conn.execute("SELECT id FROM messages WHERE session_id = ? AND role = 'user' AND content = ? AND timestamp >= ?"
                           " ORDER BY id LIMIT 1", (session, prompt, at - CUT_WINDOW)).fetchone()
        if row:
            return row["id"]
    row = conn.execute("SELECT id FROM messages WHERE session_id = ? AND timestamp >= ? ORDER BY id LIMIT 1",
                       (session, at)).fetchone()
    return row["id"] if row else 1 << 62


CUT_WINDOW = 60  # seconds before a hook file's first line its turn's message may have been saved


def open_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


_VERSION: dict[Path, str | None] = {}


def version() -> str | None:
    """Hermes's release, as its own code states it (hermes_cli/__init__.py, __release_date__): read once."""
    src = home() / "hermes-agent" / "hermes_cli" / "__init__.py"
    if src not in _VERSION:
        try:
            m = re.search(r'__release_date__\s*=\s*"([^"]+)"', src.read_text())
            _VERSION[src] = m[1] if m else None
        except OSError:
            _VERSION[src] = None
    return _VERSION[src]


#### [logs] ####
def logs(base: Path | None, sessions: set[str] | None) -> list[Path]:
    """Its hook files (files of lines), then its state database."""
    path = state_db(base)
    return hook_files(base, sessions) + ([path] if path.is_file() else [])


#### [read_log] ####
def read_log(path: Path, sessions: set[str] | None, offset: Callable[[str], int]) -> list[tuple[str, int, list[dict]]]:
    """(cursor key, new cursor, entries) per session with something new; `sessions`: only these (None: all)."""
    out = []
    with closing(open_ro(path)) as conn:
        rows = conn.execute(f"SELECT {', '.join(SESSION_FIELDS)} FROM sessions ORDER BY started_at").fetchall()
        for s in rows:
            sid = s["id"]
            if sessions is not None and sid not in sessions:
                continue
            key = f"{path}#{sid}"
            last = offset(key)
            cut = _cut(conn, sid, hook_start(path.parent, sid))  # its hook file takes over from there
            messages = conn.execute(f"SELECT {', '.join(MESSAGE_FIELDS)} FROM messages WHERE session_id = ? AND id > ?"
                                    " AND id < ? ORDER BY id", (sid, last, cut or 1 << 62)).fetchall()
            title_key = f"{key}#title"
            title = _title_mark(s["title"]) if s["title"] else 0
            new_title = title and offset(title_key) != title
            if not messages and not new_title:
                continue
            session = {k: s[k] for k in SESSION_FIELDS}
            entries = []
            if messages and last == 0:
                entries.append({"kind": "session", "session": sid, "at": s["started_at"], "version": version(), **session})
            if new_title:
                at = messages[-1]["timestamp"] if messages else s["started_at"]
                entries.append({"kind": "title", "session": sid, "at": at, "title": s["title"],
                                "title_source": s["title_source"]})
            for m in messages:
                entry = {"kind": "message", "session": sid, **{k: m[k] for k in MESSAGE_FIELDS}}
                entry["tool_calls"] = _json(m["tool_calls"])
                entries.append(entry)
            if new_title:
                out.append((title_key, title, [e for e in entries if e["kind"] == "title"]))
                entries = [e for e in entries if e["kind"] != "title"]
            if messages:
                out.append((key, messages[-1]["id"], entries))
    return out


def _title_mark(title: str) -> int:
    """A title as a cursor: a positive number that changes when the title does."""
    return int.from_bytes(hashlib.sha1(title.encode()).digest()[:6], "big") or 1


def _json(value):
    try:
        return json.loads(value) if value else None
    except ValueError:
        return value


#### [sessions] ####
def user_turns(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Each session's human messages, in order: what a request's own human turns are matched against (wire.py)."""
    found: dict[str, list[str]] = {}
    for sid, content in conn.execute("SELECT session_id, content FROM messages WHERE role = 'user' ORDER BY id"):
        found.setdefault(sid, []).append((content or "").strip())
    return found


def started(conn: sqlite3.Connection) -> dict[str, float]:
    return {sid: at for sid, at in conn.execute("SELECT id, started_at FROM sessions")}
