# Where an item of the stack page is declared: the configuration file that names it (settings.json for a hook, a
# permission or a variable, ~/.claude.json or .mcp.json for an MCP server, the frontmatter of a skill...) and the
# lines of that declaration, for the page to show the file with them highlighted. Read when the reader asks, like
# files.py, and only for an item of the last scan: the file comes from the item, never from the request.
# Secrets are blanked in place, so line numbers stay true. ~/.claude.json also holds account and usage data: only the
# lines of the declaration are shown from it.
import json
import re
from pathlib import Path

from ...contract.profile_contract import ProfileItem
from ..redact import REDACTED
from .base import SECRET_NAME, expand, home, masked, read_json
from ...clients.claude_code.scan import CLAUDE_DIR, SETTING_KEYS, STATE_FILE, hook_label
from .files import MAX_BYTES

EXCERPT_ONLY = (STATE_FILE,)  # files shown as the lines of the declaration only


#### [declaration] ####
def declaration(item: ProfileItem, key: str | None = None) -> dict:
    """The files declaring this item, each with its text and the line ranges to highlight. key: one setting of a
    settings file to highlight instead of the notable ones (a link from the session page: `model`)."""
    if "scan" not in item.sources:
        return {"files": [], "note": "Not found by the scan: no configuration file known for it."}
    if item.kind == "instructions" and not item.detail.get("imported_by"):
        return {"files": [], "note": "No file declares it: Claude Code reads a CLAUDE.md because of where it is "
                                     "(~/.claude/, the project folder) at the start of every session."}
    out = []
    for path, find in places(item, key):
        if path.is_file():
            out.append(_show(path, find, whole=item.kind == "settings_file"))
    return {"files": out, "note": None if out else "The declaring file is gone since the scan."}


def places(item: ProfileItem, key: str | None = None) -> list[tuple[Path, object]]:
    """(file, finder) for each file declaring the item. A finder takes the parsed JSON and returns the paths of the
    declaration inside it; a ("lines", fn) finder takes the text and returns line ranges (Markdown files)."""
    if "scan" not in item.sources:
        return []
    first = expand(item.paths[0]) if item.paths else None
    kind = item.kind
    if kind == "hook":
        return [(first, lambda d: _hooks(d, item.section, item.name))]
    if kind == "mcp_server":
        return [(first, lambda d: _mcp(d, item))]
    if kind == "permission_mode":
        return [(first, _at(("permissions", "defaultMode")))]
    if kind == "permission_rules":
        return [(first, _at(("permissions", item.name.split()[0])))]
    if kind == "permission_dirs":
        return [(first, _at(("permissions", "additionalDirectories")))]
    if kind == "variable" and item.section == "settings env":
        return [(first, _at(("env", item.name)))]
    if kind == "settings_file":
        keys = [key] if key else list(SETTING_KEYS)
        return [(first, lambda d: [(k,) for k in keys if isinstance(d, dict) and k in d])]
    if kind == "status_line":
        return [(first, _at(("statusLine",)))]
    if kind == "plugin":
        return [(CLAUDE_DIR / "settings.json", _at(("enabledPlugins", item.name))),
                (CLAUDE_DIR / "plugins" / "installed_plugins.json", _at(("plugins", item.name)))]
    if kind == "marketplace":
        return [(CLAUDE_DIR / "plugins" / "known_marketplaces.json", _at((item.name,)))]
    if kind in ("skill", "agent", "command"):
        file = first / "SKILL.md" if kind == "skill" and first else first
        return [(file, ("lines", _frontmatter))] if file else []
    if kind == "instructions" and item.detail.get("imported_by"):
        target = expand(item.paths[0])
        return [(expand(item.detail["imported_by"]), ("lines", lambda text, importer: _imports(text, importer, target)))]
    return []


#### [finders] ####
def _at(pointer: tuple):
    return lambda data: [pointer] if _get(data, pointer) is not None else []


def _get(data, pointer: tuple):
    for part in pointer:
        if isinstance(data, dict) and part in data:
            data = data[part]
        elif isinstance(data, list) and isinstance(part, int) and part < len(data):
            data = data[part]
        else:
            return None
    return data


def _hooks(data, event: str, name: str) -> list[tuple]:
    """Each declaration of this script on this event, with the matcher of its group."""
    found = []
    for gi, group in enumerate(_get(data, ("hooks", event)) or []):
        for hi, hook in enumerate(group.get("hooks") or [] if isinstance(group, dict) else []):
            if isinstance(hook, dict) and hook_label(hook) == name:
                if "matcher" in group:
                    found.append(("hooks", event, gi, "matcher"))
                found.append(("hooks", event, gi, "hooks", hi))
    return found


def _mcp(data, item: ProfileItem) -> list[tuple]:
    """user: mcpServers of ~/.claude.json; local: the mcpServers of that project in it; .mcp.json: its mcpServers
    (a plugin's may list the servers at the top)."""
    if item.scope and item.scope.startswith("local, project "):
        project = item.scope[len("local, project "):]
        return [("projects", p, "mcpServers", item.name) for p in (_get(data, ("projects",)) or {})
                if home(p) == project and _get(data, ("projects", p, "mcpServers", item.name)) is not None]
    for pointer in (("mcpServers", item.name), (item.name,)):
        if _get(data, pointer) is not None:
            return [pointer]
    return []


def _frontmatter(text: str, _file: Path) -> list[tuple[int, int]]:
    """The YAML frontmatter of a skill, agent or command: its name and description are its declaration."""
    if not text.startswith("---"):
        return []
    end = text.find("\n---", 3)
    return [(1, text.count("\n", 0, end) + 2)] if end > 0 else []


def _imports(text: str, importer: Path, target: Path) -> list[tuple[int, int]]:
    """The @path lines of a CLAUDE.md that import this file."""
    found = []
    for n, line in enumerate(text.splitlines(), 1):
        match = re.match(r"^@(\S+)", line)
        if match:
            ref = match.group(1)
            path = expand(ref) if ref.startswith(("~", "/", "$")) else importer.parent / ref
            if path.resolve() == target.resolve():
                found.append((n, n))
    return found


#### [show] ####
def _show(path: Path, find, whole: bool = False) -> dict:
    """The file as the page shows it: its text (secrets blanked), the lines to highlight, the path of keys they hold.
    whole: the file itself is the declaration (a settings file), nothing to highlight is not a loss."""
    raw = path.read_bytes()[:MAX_BYTES].decode("utf-8", errors="replace")
    shown = {"path": home(path), "bytes": path.stat().st_size, "truncated": path.stat().st_size > MAX_BYTES,
             "first_line": 1, "ranges": [], "what": [], "focus": None, "note": None}
    if isinstance(find, tuple):  # ("lines", fn): a Markdown file
        shown["ranges"] = find[1](raw, path)
        text = masked(raw)
    else:
        spans = json_spans(raw)
        if spans is None:  # not strict JSON (comments, cut): shown whole, nothing highlighted
            shown["note"] = "Not plain JSON (comments, or cut): the declaration could not be located."
            text = masked(raw)
        else:
            pointers = sorted((p for p in find(read_json(path)) if p in spans), key=lambda p: spans[p][0])
            shown["ranges"] = [_lines(raw, spans[p][0], spans[p][2]) for p in pointers]
            shown["what"] = [_readable(p) for p in pointers]
            # Scrolled to: the declaration itself, not the matcher of its group that may sit far above it.
            shown["focus"] = next((r[0] for p, r in zip(pointers, shown["ranges"]) if p[-1] != "matcher"), None)
            text = _blank_secrets(raw, spans)
    shown["focus"] = shown["focus"] or (shown["ranges"][0][0] if shown["ranges"] else None)
    if not shown["ranges"] and shown["note"] is None and not whole:
        shown["note"] = "The declaration is no longer in this file (changed since the scan?)."
    lines = text.split("\n")
    if path in EXCERPT_ONLY:
        if not shown["ranges"]:
            lines = []
        else:
            first, last = min(a for a, _ in shown["ranges"]), max(b for _, b in shown["ranges"])
            lines, shown["first_line"] = lines[first - 1:last], first
        shown["note"] = f"{home(path)} also holds your account and usage data: only the lines of this declaration are shown."
    shown["text"] = "\n".join(lines)
    return shown


def _lines(text: str, start: int, end: int) -> tuple[int, int]:
    return text.count("\n", 0, start) + 1, text.count("\n", 0, max(start, end - 1)) + 1


def _readable(pointer: tuple) -> str:
    """("hooks", "Stop", 2, "hooks", 0) -> hooks.Stop[2].hooks[0]"""
    out = ""
    for part in pointer:
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if re.fullmatch(r"[\w$-]+", str(part)) else f'["{part}"]')
    return out.lstrip(".")


def _blank_secrets(text: str, spans: dict) -> str:
    """Blanked in place, on the same line: a string under a key naming a credential, any value of `headers`, and
    the `env` values of an MCP server (often a credential under a harmless name). Then the known formats."""
    cuts = []
    for path, (_member, start, end) in spans.items():
        if not path or not isinstance(path[-1], str) or text[start] != '"':
            continue
        parent = path[-2] if len(path) > 1 else None
        if SECRET_NAME.search(path[-1]) or parent == "headers" or (parent == "env" and "mcpServers" in path):
            cuts.append((start, end))
    for start, end in sorted(cuts, reverse=True):
        text = text[:start] + f'"{REDACTED}"' + text[end:]
    return masked(text)


#### [json_spans] ####
_TOKEN = re.compile(r'"(?:[^"\\\n]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null|[{}\[\],:]|\S')


def json_spans(text: str) -> dict[tuple, tuple[int, int, int]] | None:
    """Where each value of a JSON text sits: {path: (start of its member, start of its value, end)}, in characters.
    A member starts at its key, so a highlight shows the key with its value. None when the text is not strict JSON."""
    tokens = [(m.group(), m.start(), m.end()) for m in _TOKEN.finditer(text)]
    spans: dict[tuple, tuple[int, int, int]] = {}
    pos = 0

    def take(expected: str | None = None) -> tuple[str, int, int]:
        nonlocal pos
        token = tokens[pos]
        if expected is not None and token[0] != expected:
            raise ValueError(f"expected {expected} at {token[1]}")
        pos += 1
        return token

    def value(path: tuple, member: int | None) -> None:
        token, start, _ = take()
        if token in ("{", "["):
            close, index = ("}", "]")[token == "["], 0
            if tokens[pos][0] == close:
                take()
            else:
                while True:
                    if token == "{":
                        key, key_start, _ = take()
                        if not key.startswith('"'):
                            raise ValueError(f"key expected at {key_start}")
                        take(":")
                        value(path + (json.loads(key),), key_start)
                    else:
                        value(path + (index,), None)
                        index += 1
                    separator = take()[0]
                    if separator == close:
                        break
                    if separator != ",":
                        raise ValueError(f"{close} or , expected")
        elif not (token.startswith('"') or token in ("true", "false", "null") or re.fullmatch(r"-?\d.*", token)):
            raise ValueError(f"unexpected {token!r} at {start}")
        spans[path] = (start if member is None else member, start, tokens[pos - 1][2])

    try:
        value((), None)
        if pos != len(tokens):
            return None
    except (ValueError, IndexError, RecursionError):
        return None
    return spans
