# Content of the files behind an item of the stack page, read when the reader asks for it: a hook's scripts, a skill
# or a plugin folder (as a tree), an agent, a command or an instruction file, the local script of an MCP server.
# Only inside the roots of an item of the last scan, never a credential file. The settings file that declares an
# item is shown by declared.py (its lines highlighted, secrets blanked), not as one of its files.
import json
import os
import re
from dataclasses import fields
from pathlib import Path

from ...contract.profile_contract import ProfileItem
from ...parsers.harness.claude_code import SCRIPT_SUFFIXES
from .base import expand, home, masked

MAX_BYTES = 512_000  # a longer file is cut, and says so
MAX_FILES = 400      # a bigger tree is cut, and says so
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".cache", "dist", "build"}
# Never listed nor served, even inside a root: files that usually hold credentials or data, not code.
SECRET_FILE = re.compile(r"^\.env|\.(pem|key|p12|pfx|sqlite3?|db)$|^id_(rsa|ed25519|ecdsa)|credential|secret|token|auth\.json$",
                         re.IGNORECASE)
TEXT_SUFFIXES = (".js", ".mjs", ".cjs", ".ts", ".py", ".sh", ".json", ".md")
MAIN_FILES = ("SKILL.md", "README.md", "plugin.json")


#### [roots] ####
def roots(item: ProfileItem, check: bool = True) -> list[Path]:
    """Files or folders whose content the page may show for this item (scanned items only). check=False: from the
    stored scan alone, without touching the disk (to say a content exists while drawing the page)."""
    if "scan" not in item.sources:
        return []
    if item.kind in ("hook", "status_line"):
        found = [expand(p) for p in item.paths if p.endswith(SCRIPT_SUFFIXES)]
    elif item.kind in ("skill", "plugin"):
        found = [expand(item.paths[0])] if item.paths else []
    elif item.kind in ("agent", "command", "instructions"):
        found = [expand(p) for p in item.paths if p.endswith(".md")]
    elif item.kind == "mcp_server":  # a local script it runs: node server.js, python x.py...
        words = [item.detail.get("command") or ""] + list(item.detail.get("args") or [])
        found = [expand(w) for w in words if isinstance(w, str) and "/" in w and w.endswith(TEXT_SUFFIXES)]
    elif item.kind in CONFIG_KINDS:  # its configuration: its config files, and the folders they live in
        found = [expand(p.split("  ")[0]) for p in item.paths]
        found = [p for p in found if p.suffix in CONFIG_SUFFIXES or (not p.suffix and (not check or _readable_dir(p)))]
    else:
        found = []
    return [p for p in found if not check or _exists(p)]


def _exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:  # a folder another user owns (a service's): not one we can show
        return False


def _readable_dir(path: Path) -> bool:
    try:
        return path.is_dir() and os.access(path, os.R_OK | os.X_OK)
    except OSError:
        return False


# An element that is configured rather than written: its tree holds only configuration files, two levels deep, without
# what a harness keeps beside its configuration (its transcripts, caches, logs): never a binary, never a credential.
CONFIG_KINDS = ("client", "layer", "interface", "runtime", "gateway", "settings_file", "permission_rules")
CONFIG_SUFFIXES = (".json", ".jsonc", ".yaml", ".yml", ".toml", ".ini", ".conf", ".cfg", ".md", ".service")
CONFIG_DEPTH = 2
CONFIG_SKIP = {"projects", "sessions", "logs", "log", "cache", "file-history", "shell-snapshots", "todos", "statsig",
               "backups", "debug", "paste-cache", "telemetry", "history", "MEMORY", "OBSERVABILITY", "state", "blobs"}


def _config_file(item: ProfileItem, path: Path, root: Path) -> bool:
    """For a configured element: a configuration file within its depth, outside the folders a harness keeps beside
    its configuration."""
    if item.kind not in CONFIG_KINDS:
        return True
    rel = path.relative_to(root) if path != root else Path(path.name)
    return (path.suffix in CONFIG_SUFFIXES and len(rel.parts) <= CONFIG_DEPTH + 1
            and not any(part in CONFIG_SKIP for part in rel.parts[:-1]))


def find(stored_scan: str | None, group: str, kind: str, name: str, section: str | None) -> ProfileItem | None:
    """The item of the last scan with this group, kind, name and section."""
    known = {f.name for f in fields(ProfileItem)}
    for data in (json.loads(stored_scan) if stored_scan else {}).get("items", []):
        if (data.get("group"), data.get("kind"), data.get("name"), data.get("section") or "") == (group, kind, name, section or ""):
            return ProfileItem(**{k: v for k, v in data.items() if k in known})
    return None


#### [tree] ####
def tree(item: ProfileItem) -> dict:
    """The files of the item, for a tree view: [{path, rel, bytes}], folders walked in order, and the file to show
    first (SKILL.md, README.md, plugin.json, else the first one)."""
    files, cut = [], False
    for root in roots(item):
        if root.is_file():
            files.append({"path": home(root), "rel": root.name, "bytes": root.stat().st_size})
            continue
        configured = item.kind in CONFIG_KINDS
        for folder, dirs, names in os.walk(root):
            depth = len(Path(folder).relative_to(root).parts)
            dirs[:] = [] if configured and depth >= CONFIG_DEPTH else sorted(
                d for d in dirs if not _skipped(d) and not (configured and d in CONFIG_SKIP))
            for name in sorted(names):
                if SECRET_FILE.search(name) or not _config_file(item, Path(folder) / name, root):
                    continue
                if len(files) >= MAX_FILES:
                    cut = True
                    break
                path = Path(folder) / name
                files.append({"path": home(path), "rel": str(path.relative_to(root)), "bytes": path.lstat().st_size})
    main = next((f["path"] for name in MAIN_FILES for f in files if f["rel"] in (name, f".claude-plugin/{name}")),
                files[0]["path"] if files else None)
    return {"roots": [home(r) for r in roots(item)], "files": files, "cut": cut, "main": main}


def allowed(item: ProfileItem, path: str) -> bool:
    """True when `path` is a file the tree of this item lists: inside one of its roots once links are resolved, not
    in a skipped folder, not a credential file."""
    file = expand(path).resolve()
    if not file.is_file() or SECRET_FILE.search(file.name):
        return False
    for root in roots(item):
        root = root.resolve()
        if file == root or (root.is_dir() and file.is_relative_to(root)
                            and not any(_skipped(part) for part in file.relative_to(root).parts[:-1])):
            return _config_file(item, file, root)  # a configured element serves only its configuration files
    return False


def openable(item: ProfileItem, path: str) -> Path | None:
    """`path` resolved, when the stack page shows it for this item: one of its paths, the file that declares it, or a
    file of its tree. None for anything else: the dashboard opens nothing it does not show."""
    from .declared import places  # declared.py imports this module
    wanted = expand(path).resolve()
    if not wanted.exists():
        return None
    # A path of an item may carry a note after two spaces: "~/x  → /target", "/y  (not readable by you...)".
    shown = [expand(p.split("  ")[0]) for p in item.paths] + [p for p, _ in places(item) if p]
    if any(wanted == p.resolve() for p in shown):
        return wanted
    return wanted if allowed(item, path) else None


def _skipped(folder: str) -> bool:
    """A folder the tree does not enter: dependencies, caches, VCS, hidden folders (but a plugin's manifest folder)."""
    return folder in SKIP_DIRS or (folder.startswith(".") and folder != ".claude-plugin")


#### [read] ####
def read(path: str) -> dict:
    """Text of one file, secrets of known formats masked. A binary file is reported, not shown."""
    file = expand(path)
    with file.open("rb") as f:
        data = f.read(MAX_BYTES + 1)
    if b"\0" in data[:8192]:
        return {"path": path, "bytes": file.stat().st_size, "binary": True, "text": None}
    text = data[:MAX_BYTES].decode("utf-8", errors="replace")
    return {"path": path, "bytes": file.stat().st_size, "truncated": len(data) > MAX_BYTES, "text": masked(text)}
