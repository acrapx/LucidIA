# What LucidIA keeps, reads and changes on this machine, for System › Data (IA/PLAN_REFONTE.md, page 2): every file of
# its data folder (the database table by table, the rules, the settings, the secrets by name only, the logs, the
# backups), the logs of the harnesses and layers it reads, and the files outside its folder it writes into. One row per
# element: where, how big, what it holds, how sensitive, how long it is kept. Names of harnesses and layers come from
# their own folders (clients/, parsers/harness/), never from here.
import json
import os
import re
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..config import DATA_DIR, DB_FILE, KEEP_DAYS, LABELS_DB_FILE

# How sensitive an element is, worst first: what the pages show as its badge.
#   credentials  keys or unredacted traffic          content   your prompts, the answers, your files
#   settings     how LucidIA and the harnesses run   runtime   pids, logs of LucidIA's own programs
#   public       nothing private
SENSITIVITY = ("credentials", "content", "settings", "runtime", "public")

# The files of the data folder, by name: (kind, what it holds, sensitivity, how long it is kept).
# "raw" in the keeping: the collector's retention (keep_days) applies to it.
KNOWN = {
    DB_FILE.name: ("database", "calls, events, raw content", "content", "raw"),
    LABELS_DB_FILE.name: ("database", "request types, layer rules", "settings", "kept"),
    "services.json": ("file", "settings of the services", "settings", "kept"),
    "secrets.json": ("file", "admin keys", "credentials", "kept"),
    "connections.json": ("file", "routes of the harnesses", "settings", "kept"),
    "machine.json": ("file", "id of this machine", "settings", "kept"),
    "ca-bundle.pem": ("file", "certificate authorities", "public", "rebuilt"),
    "backups": ("folder", "harness files before a change", "credentials", "10 per harness"),
    "snapshots": ("folder", "copies of the database", "content", "kept"),
    "flows": ("folder", "raw flows, unredacted", "credentials", "kept"),
    "mitmdump.log": ("log", "log of the proxy", "runtime", "10 MB"),
    "collector.log": ("log", "log of the collector", "runtime", "10 MB"),
    "dashboard.log": ("log", "log of the dashboard", "runtime", "10 MB"),
    "lucidia.pid": ("runtime", "pid of the proxy", "runtime", "while it runs"),
    "collector.pid": ("runtime", "pid of the collector", "runtime", "while it runs"),
    "dashboard.pid": ("runtime", "pid of the dashboard", "runtime", "while it runs"),
    "proxy.addon": ("runtime", "proxy with its addon", "runtime", "while it runs"),
    "collector.beat": ("runtime", "collector alive", "runtime", "while it runs"),
}
# What each table of the database holds, and whether the retention empties it.
TABLES = {
    "events": ("calls, events, server requests: counts, tokens, costs", False),
    "raw_flows": ("bodies of the calls", True),
    "raw_entries": ("entries of the harness logs", True),
    "harness_sources": ("log files read, and how far", False),
    "session_links": ("sessions joined across harnesses", False),
    "meta": ("results kept: scan, prices, counts, preferences", False),
    "label_rules": ("request types", False),
    "layer_rules": ("layer rules", False),
}
SIDE_FILES = ("-wal", "-shm")  # a database's write-ahead log and shared memory: counted with it


@dataclass
class Entry:
    id: str                       # stable key: the pages select and act on it
    place: str                    # "kept" (the data folder), "reads", "writes" (outside the data folder)
    kind: str                     # database, file, folder, log, runtime, logs (a harness's or a layer's)
    name: str
    path: str
    holds: str
    sensitivity: str
    keep: str                     # how long it is kept, in a few words ("30 d", "kept", "10 MB")
    bytes: int | None = None
    files: int | None = None      # a folder: how many files
    modified: str | None = None   # ISO, UTC
    owner: str | None = None      # who it belongs to: a harness, a layer (its name)
    state: str | None = None      # writes: "written" (LucidIA's values are in it now) or "clean"
    keys: list[str] = field(default_factory=list)       # secrets.json: the names only
    tables: list[dict] = field(default_factory=list)    # a database: {name, rows, bytes, holds, raw}
    actions: list[str] = field(default_factory=list)    # open, backup, purge


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _stat(path: Path) -> tuple[int | None, int | None, str | None]:
    """(bytes, files, modified): a folder adds up its files (not following links)."""
    try:
        if path.is_dir():
            total, count, last = 0, 0, path.stat().st_mtime
            for root, _dirs, names in os.walk(path):
                for n in names:
                    try:
                        st = (Path(root) / n).lstat()
                    except OSError:
                        continue
                    total, count, last = total + st.st_size, count + 1, max(last, st.st_mtime)
            return total, count, _iso(last)
        st = path.stat()
        size = st.st_size + sum((path.with_name(path.name + s).stat().st_size
                                 for s in SIDE_FILES if path.with_name(path.name + s).exists()), 0)
        return size, None, _iso(st.st_mtime)
    except OSError:
        return None, None, None


def _tables(path: Path) -> list[dict]:
    """Each table of a database: its rows and its bytes on disk, its indexes counted with it (dbstat; None without it)."""
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return []
    try:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        owner = dict(conn.execute("SELECT name, tbl_name FROM sqlite_master WHERE type IN ('table', 'index')"))
        sizes: dict[str, int] = {}
        try:
            for name, size in conn.execute("SELECT name, pgsize FROM dbstat WHERE aggregate = 1"):
                table = owner.get(name, name)
                sizes[table] = sizes.get(table, 0) + size
        except sqlite3.Error:  # SQLite built without dbstat
            sizes = {}
        out = []
        for n in names:
            holds, raw = TABLES.get(n, ("", False))
            out.append({"name": n, "rows": conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0],
                        "bytes": sizes.get(n), "holds": holds, "raw": raw})
        return sorted(out, key=lambda t: -(t["bytes"] or 0))
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def _secret_names(path: Path) -> list[str]:
    try:
        return sorted(json.loads(path.read_text()))
    except (OSError, ValueError, TypeError):
        return []


def _keep(rule: str, keep_days: int) -> str:
    if rule == "raw":
        return f"raw content {keep_days} d" if keep_days else "kept"
    return rule


def kept(data_dir: Path = DATA_DIR, keep_days: int = KEEP_DAYS, tables: bool = True) -> list[Entry]:
    """Every file and folder of the data folder. One not known here is listed too, as it is."""
    out = []
    try:
        children = sorted(data_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    for p in children:
        if any(p.name.endswith(s) for s in SIDE_FILES) and p.with_name(p.name[:-4]).exists():
            continue
        base = p.name[:-2] if p.name.endswith(".1") else p.name  # a log turned over: mitmdump.log.1
        kind, holds, sens, rule = KNOWN.get(base, ("folder" if p.is_dir() else "file", "", "content", "kept"))
        if p.name != base:
            holds, rule = f"{holds}, previous", "until the next turn"
        size, files, modified = _stat(p)
        e = Entry(id=f"kept:{p.name}", place="kept", kind=kind, name=p.name, path=str(p), holds=holds,
                  sensitivity=sens, keep=_keep(rule, keep_days), bytes=size, files=files, modified=modified)
        if kind == "database":
            e.tables = _tables(p) if tables else []
            e.actions = ["backup", "purge"] if p == DB_FILE or p.name == DB_FILE.name else ["purge"]
        elif p.name == "secrets.json":
            e.keys = _secret_names(p)
        if p.is_dir() or kind in ("log", "file") and p.name not in ("secrets.json",):
            e.actions.append("open")
        out.append(e)
    return out


def reads() -> list[Entry]:
    """What LucidIA reads outside its folder: the log of each harness, each layer's own logs, the proxy's certificate
    authority (made by the proxy at its first start)."""
    from ..clients import CLIENTS
    from ..parsers.harness import LAYER_SOURCES
    from . import connect
    out = []
    # the files LucidIA reads, not the whole folder they sit in (a harness's home can hold gigabytes of other things)
    def files_of(found: list[Path]) -> tuple[int, int, str | None]:
        stats = [f.stat() for f in found if f.is_file()]
        return sum(s.st_size for s in stats), len(stats), _iso(max(s.st_mtime for s in stats)) if stats else None
    for c in CLIENTS.values():
        try:
            found = c.logs(None, None) if c.logs_dir and Path(c.logs_dir).exists() else []
        except OSError:
            found = []
        if not found:
            continue
        size, files, modified = files_of(found)
        out.append(Entry(id=f"reads:{c.id}", place="reads", kind="logs", name=f"{c.name} log", path=str(c.logs_dir),
                         holds="sessions: prompts, answers, tool results", sensitivity="content", keep="the harness's",
                         bytes=size, files=files, modified=modified, owner=c.name, actions=["open"]))
    for s in LAYER_SOURCES:
        found = s.logs()
        if not found:
            continue
        size, files, modified = files_of(found)
        name = next(iter(s.group_titles.values()), s.id)
        out.append(Entry(id=f"reads:{s.id}", place="reads", kind="logs", name=f"{name} logs", path=str(found[0].parent),
                         holds="the layer's own records", sensitivity="content", keep="the layer's", bytes=size,
                         files=files, modified=modified, owner=name, actions=["open"]))
    ca = connect.proxy_ca()
    if ca.exists():
        size, _files, modified = _stat(ca.parent)
        out.append(Entry(id="reads:ca", place="reads", kind="folder", name="certificate authority of the proxy",
                         path=str(ca.parent), holds="its key and certificate", sensitivity="credentials", keep="kept",
                         bytes=size, modified=modified, actions=["open"]))
    return out


def writes() -> list[Entry]:
    """What LucidIA changes outside its folder: the file each harness is routed by (only the variables it writes; what
    was there before is in backups/), and the plugin it installs into a harness."""
    from ..clients import CLIENTS, CONNECTORS
    from . import connect
    written = connect.written()
    out = []
    for c in CONNECTORS.values():
        p = c.file()
        if not p.parent.exists():
            continue
        size, _files, modified = _stat(p) if p.exists() else (None, None, None)
        out.append(Entry(id=f"writes:{c.id}", place="writes", kind="file", name=f"{c.name} settings", path=str(p),
                         holds=connect.FORMATS.get(c.format, c.format), sensitivity="credentials" if c.format == "dotenv" else "settings",
                         keep="until disconnect", bytes=size, modified=modified, owner=c.name,
                         state="written" if c.id in written else "clean", actions=["open"] if p.exists() else []))
    for c in CLIENTS.values():
        plugin = c.plugin
        if not plugin or not plugin.folder:
            continue
        p = plugin.folder()
        if not p.exists():
            continue
        size, files, modified = _stat(p)
        out.append(Entry(id=f"writes:{c.id}:plugin", place="writes", kind="folder", name=f"{c.name} plugin", path=str(p),
                         holds="LucidIA's observer plugin", sensitivity="public", keep="until removed", bytes=size,
                         files=files, modified=modified, owner=c.name, state="written", actions=["open"]))
    return out


def inventory(data_dir: Path = DATA_DIR, keep_days: int = KEEP_DAYS) -> dict:
    """System › Data: {dir, keep_days, entries: [Entry as dict]}: kept, then reads, then writes."""
    entries = [*kept(data_dir, keep_days), *reads(), *writes()]
    for e in entries:
        if readable(e) and Path(e.path).exists():
            e.actions.append("read")  # its content in the reader of the pages
    return {"dir": str(data_dir), "keep_days": keep_days, "entries": [asdict(e) for e in entries]}


def _entry(entry_id: str, data_dir: Path) -> Entry | None:
    place = entry_id.split(":", 1)[0]
    found = kept(data_dir, tables=False) if place == "kept" else reads() if place == "reads" else writes() if place == "writes" else []
    return next((e for e in found if e.id == entry_id), None)


def openable(entry_id: str, data_dir: Path = DATA_DIR) -> Path | None:
    """The path of an element the inventory lists with the "open" action; None for anything else."""
    e = _entry(entry_id, data_dir)
    return Path(e.path) if e and "open" in e.actions else None


#### [reader] ####
# The content of an element, for the reader of the pages: its files as a tree, one file read on demand, its secrets
# masked. Never the content of what holds keys or unredacted traffic as such (secrets.json, the proxy's certificate
# authority, the raw flows), nor a database (its tables are listed instead).
MAX_BYTES = 512_000
MAX_FILES = 400
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".cache"}
UNREADABLE = ("kept:secrets.json", "kept:flows", "reads:ca")
DOTENV_LINE = re.compile(r"^(\s*#?\s*(?:export\s+)?)([A-Za-z_][A-Za-z0-9_]*)(\s*=\s*)(.*)$")


def readable(e: Entry) -> bool:
    return e.id not in UNREADABLE and e.kind not in ("database", "runtime")


def _files(e: Entry) -> tuple[Path, list[Path], bool]:
    """(root, files, cut): the files of an element. A harness's or a layer's logs: the ones LucidIA reads, not the
    whole folder they sit in."""
    root = Path(e.path)
    if e.place == "reads" and e.kind == "logs":
        from ..clients import CLIENTS
        from ..parsers.harness import LAYER_SOURCES
        key = e.id.split(":", 1)[1]
        client = CLIENTS.get(key)
        found = client.logs(None, None) if client else next((s.logs() for s in LAYER_SOURCES if s.id == key), [])
        found = sorted((f for f in found if f.is_file()), key=lambda f: -f.stat().st_mtime)  # the latest first
        return root, found[:MAX_FILES], len(found) > MAX_FILES
    if root.is_file():
        return root.parent, [root], False
    out = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for n in sorted(names):
            if len(out) >= MAX_FILES:
                return root, out, True
            out.append(Path(folder) / n)
    return root, out, False


def tree(entry_id: str, data_dir: Path = DATA_DIR) -> dict | None:
    """{root, files: [{path, rel, bytes}], cut, main}; None when the element is not in the inventory or not readable."""
    e = _entry(entry_id, data_dir)
    if not e or not readable(e) or not Path(e.path).exists():
        return None
    root, found, cut = _files(e)
    files = []
    for f in found:
        try:
            rel = str(f.relative_to(root)) if f.is_relative_to(root) else f.name
            files.append({"path": str(f), "rel": rel, "bytes": f.lstat().st_size})
        except OSError:
            continue
    return {"root": str(root), "files": files, "cut": cut, "main": files[0]["path"] if files else None}


def _mask_dotenv(text: str) -> str:
    from ..capture.stack.base import REDACTED, SECRET_NAME, masked
    out = []
    for line in text.split("\n"):
        m = DOTENV_LINE.match(line)
        out.append(f"{m[1]}{m[2]}{m[3]}{REDACTED}" if m and m[4] and SECRET_NAME.search(m[2]) else masked(line))
    return "\n".join(out)


def read(entry_id: str, path: str, data_dir: Path = DATA_DIR) -> dict | None:
    """One file of an element, read now: secrets masked (a KEY=value file by the name of each key, any other by the
    known formats), a log from its end. The lines holding what LucidIA wrote into a harness's file are given to
    highlight. None when the file is not one of the element's."""
    from ..capture.stack.base import masked
    e = _entry(entry_id, data_dir)
    if not e or not readable(e):
        return None
    _root, found, _cut = _files(e)
    file = Path(path)
    if file not in found or not file.is_file():
        return None
    size = file.stat().st_size
    tail = e.kind == "log" or file.suffix == ".log" or file.name.endswith(".log.1")
    with file.open("rb") as f:
        if tail and size > MAX_BYTES:
            f.seek(size - MAX_BYTES)
        data = f.read(MAX_BYTES + (0 if tail else 1))
    if b"\0" in data[:8192]:
        return {"path": str(file), "bytes": size, "binary": True, "text": None}
    text = data[:MAX_BYTES].decode("utf-8", errors="replace")
    first = 1
    if tail and size > MAX_BYTES:
        text = text.split("\n", 1)[-1]  # from a whole line
        first = None  # its line numbers are not known without reading the start
    dotenv = file.name.startswith(".env") or file.suffix == ".env"
    text = _mask_dotenv(text) if dotenv else masked(text)
    ranges = []
    if e.place == "writes" and e.kind == "file":
        from . import connect
        names = list((connect.written().get(e.id.split(":", 1)[1]) or {}).get("set", {}))
        for n, line in enumerate(text.split("\n"), start=1):
            if any(f'"{k}"' in line or re.match(rf"\s*(?:export\s+)?{re.escape(k)}\s*=", line) for k in names):
                ranges.append([n, n])
    return {"path": str(file), "bytes": size, "binary": False, "text": text, "truncated": size > MAX_BYTES,
            "tail": tail and size > MAX_BYTES, "first_line": first, "ranges": ranges,
            "focus": ranges[0][0] if ranges else None}
