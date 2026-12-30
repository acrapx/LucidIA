# Helpers shared by the stack scanners. A scan only reads: known config files, `--version` of known binaries,
# nvidia-smi, and local services on 127.0.0.1. Secret values never leave this module (masked or dropped).
import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

from ...contract.profile_contract import ProfileItem
from ..redact import REDACTED, redact_body

HOME = Path.home()
COMMAND_TIMEOUT = 10  # seconds, for `x --version` and nvidia-smi
HTTP_TIMEOUT = 2      # seconds, for local services (Ollama, llama-server)

# A name that says its value is a credential: ANTHROPIC_API_KEY, GITHUB_TOKEN, CLIENT_SECRET, Authorization...
SECRET_NAME = re.compile(r"key|token|secret|passw|auth|credential|cookie|jwt|bearer", re.IGNORECASE)


#### [paths] ####
def home(path: str | os.PathLike | None) -> str | None:
    """$HOME -> ~ for a reader (the same convention as the harness events)."""
    if path is None:
        return None
    text = str(path).replace("$HOME", "~")
    return "~" + text[len(str(HOME)):] if text == str(HOME) or text.startswith(str(HOME) + "/") else text


def skill_paths(folder: Path) -> list[str]:
    """A skill's folder for a reader, then the folder it links to: a skill shared between harnesses is often a link
    to one folder kept elsewhere (~/.agents/skills/x -> a repository of skills). The second path joins its copies."""
    real = folder.resolve()
    return [home(folder)] + ([home(real)] if real != folder.absolute() else [])


def expand(path: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(path)))


def existing(*paths: Path) -> list[str]:
    """The paths that exist, for a reader."""
    return [home(p) for p in paths if p.exists()]


#### [files] ####
def read_json(path: Path) -> dict | list | None:
    """JSON (or JSON with comments) of a config file, None when absent or unreadable."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    try:
        return json.loads(_strip_json_comments(text))
    except ValueError:
        return None


def _strip_json_comments(text: str) -> str:
    """// and /* */ comments and trailing commas removed, strings kept (a URL's // is not a comment)."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("//", i):
            i = text.find("\n", i) if "\n" in text[i:] else n
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
        else:
            out.append(c)
            i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def frontmatter(path: Path) -> dict[str, str]:
    """Flat `key: value` pairs of a Markdown file's YAML frontmatter (skills, agents, commands). Multi-line values
    (`description: |` or `>`) are joined; nested structures are skipped."""
    try:
        text = path.read_text(encoding="utf-8")[:20_000]
    except (OSError, UnicodeDecodeError):
        return {}
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    fields, key = {}, None
    for line in text[3:end].splitlines():
        match = re.match(r"^([A-Za-z][\w-]*):\s*(.*)$", line)
        if match:
            key, value = match.group(1), match.group(2).strip()
            fields[key] = "" if value in ("|", ">", "|-", ">-") else value.strip("'\"")
        elif key and line.startswith((" ", "\t")) and line.strip():
            fields[key] = (fields[key] + " " + line.strip()).strip()
    return fields


SCRIPT_NAME = re.compile(r"^[\w.-]+\.(?:ts|js|mjs|cjs|py|sh|bash|rb|pl)\s*[-—–:]+\s*")


def script_purpose(path: Path) -> str | None:
    """What a script says it does, from the comments near its top: the first paragraph of its first doc block (/** */
    or a docstring), else of its first comment. Shebang, tags (@version...) and rules skipped, a leading `name.ext -`
    removed. None when no comment says anything."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[:80]
    except OSError:
        return None
    blocks = _comment_blocks(lines)
    for doc_only in (True, False):
        for is_doc, early, body in blocks:
            # a plain comment counts only above the first line of code: further down it is about that code
            purpose = _first_paragraph(body) if (is_doc if doc_only else early) else None
            if purpose:
                return purpose
    return None


def _comment_blocks(lines: list[str]) -> list[tuple[bool, list[str]]]:
    """The comments of a script, in order: (is a doc block, above any code, its lines without the comment marks). A
    run of line comments (#, //, --) is one block; a /* */ block or a docstring is one block."""
    blocks, current, close, code = [], None, None, False
    for raw in lines:
        line = raw.strip()
        if close:  # inside a /* */ block or a docstring
            ended = close in line
            current[2].append(re.sub(r"^\*(?!/)", "", line.split(close)[0]) if ended else re.sub(r"^\*", "", line))
            if ended:
                current, close = None, None
            continue
        quote = next((q for q in ('"""', "'''") if line.startswith(q)), None)
        if line.startswith("/*") or quote:
            opener = quote or "/*"
            close = quote or "*/"
            current = (line.startswith("/**") or bool(quote), not code, [])
            blocks.append(current)
            rest = line[len(opener):].lstrip("*")
            if close in rest:
                current[2].append(rest.split(close)[0])
                current, close = None, None
            else:
                current[2].append(rest)
            continue
        match = re.match(r"^(?:#(?!!)|//|--)+(.*)$", line)
        if match:
            if current is None:
                current = (False, not code, [])
                blocks.append(current)
            current[2].append(match.group(1))
        else:
            current = None  # code or a blank line ends a run of line comments
            code = code or bool(line) and not line.startswith("#!")
    return blocks


def _first_paragraph(body: list[str]) -> str | None:
    text = []
    for line in (raw.strip() for raw in body):
        if line.startswith("@") or (line and re.fullmatch(r"[-=*#_~]+", line)):
            continue
        if not line:
            if text:
                break
            continue
        text.append(line)
    purpose = SCRIPT_NAME.sub("", " ".join(text)).strip()
    return purpose[:400] or None


#### [processes] ####
def which(binary: str) -> Path | None:
    found = shutil.which(binary)
    return Path(found) if found else None


def run(*command: str) -> str | None:
    """Output of a known, read-only command (`x --version`, nvidia-smi), None when it fails or takes too long."""
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=COMMAND_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (done.stdout or done.stderr).strip() if done.returncode == 0 else None


def version_of(binary: Path | None, *args: str) -> str | None:
    """First version number printed by `binary --version`."""
    if binary is None:
        return None
    out = run(str(binary), *(args or ("--version",)))
    match = re.search(r"\d+\.\d+(?:\.\d+)?(?:[-+.\w]*)?", out or "")
    return match.group(0) if match else None


def local_json(url: str) -> dict | list | None:
    """JSON of a local service (127.0.0.1 only), None when it does not answer."""
    if not url.startswith(("http://127.0.0.1:", "http://localhost:")):
        raise ValueError(f"not a local URL: {url}")
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=HTTP_TIMEOUT) as response:
            return json.loads(response.read())
    except (OSError, ValueError):
        return None


def program_json(url: str, headers: dict | None = None) -> tuple[int | None, dict | list | None]:
    """(status, JSON) of a program LucidIA sits in front of, at the address of the settings (this machine or another
    one: never an address a page sent), never through a proxy; (None, None) when it does not answer."""
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"not an http address: {url}")
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=HTTP_TIMEOUT) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as e:
        return e.code, None
    except (OSError, ValueError):
        return None, None


#### [secrets] ####
def env_value(name: str, value: str | None) -> str | None:
    """What a reader may see of an environment variable: never the value of a credential."""
    if value is None:
        return None
    if SECRET_NAME.search(name):
        return f"set, hidden ({len(value)} chars)"
    return masked(home(value))


def masked(value):
    """A config value with every secret replaced: JSON keys naming a credential, known token formats, env maps,
    credentials in a URL. Works on any JSON-like value."""
    if value is None:
        return None
    if isinstance(value, str):
        value = re.sub(r"(://[^/\s:@]+:)[^@\s/]+@", r"\1" + REDACTED + "@", value)  # user:password@host
        value = re.sub(r"([?&][^=&#\s]*(?:key|token|secret|sig|auth)[^=&#\s]*=)[^&#\s]+", r"\1" + REDACTED, value,
                       flags=re.IGNORECASE)
        return redact_body(value.encode()).decode()
    if isinstance(value, dict):
        return {k: (env_value(k, v) if isinstance(v, str) and SECRET_NAME.search(k) else masked(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [masked(v) for v in value]
    return value


def env_names(env: dict | None) -> list[str]:
    """Names only of an `env` or `headers` map of a server config: its values are often credentials under a harmless
    name (NOTION_INTEGRATION=ntn_...)."""
    return sorted(env or {}) if isinstance(env, dict) else []


def masked_args(args: list | None) -> list[str]:
    """Command line arguments with the value of a credential flag hidden: `--api-key X`, `--token=X`."""
    out, hide_next = [], False
    for arg in [str(a) for a in args or []]:
        if hide_next:
            out.append(REDACTED)
            hide_next = False
            continue
        flag, sep, _value = arg.partition("=")
        if flag.startswith("-") and SECRET_NAME.search(flag):
            if sep:
                out.append(f"{flag}={REDACTED}")
            else:
                out.append(arg)
                hide_next = True
            continue
        out.append(masked(home(arg)))
    return out


#### [mcp] ####
def mcp_item(group: str, name: str, config: dict, path: Path | None) -> ProfileItem:
    command = config.get("command")
    if isinstance(command, list):  # opencode: ["npx", "-y", "server"]
        command, args = command[0] if command else None, command[1:]
    else:
        args = config.get("args")
    url = masked(config.get("url") or config.get("httpUrl") or config.get("serverUrl"))
    kind = config.get("type") or ("http" if url else "stdio")
    return ProfileItem("extensions", group, "mcp_server", name, ["scan"], section="user", scope="user", status="configured",
                       paths=[home(path)] if path else [],
                       summary=f"{kind} · {url or ' '.join([home(command) or ''] + masked_args(args))}".strip(),
                       detail={"type": kind, "command": home(command), "args": masked_args(args), "url": url,
                               "env (names only)": env_names(config.get("env") or config.get("environment")),
                               "headers (names only)": env_names(config.get("headers"))})
