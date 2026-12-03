# What the stack page shows of Hermes (Nous Research's agent) on this machine: its home folder, its config.yaml (a few
# known blocks), its skills, plugins, toolsets and MCP servers (as the `hermes` command lists them), its hooks, scheduled
# tasks, messaging platforms and context files. Registered on its Client (scan=), run by the stack scan (capture/stack).
# Its .env and auth.json hold credentials: never opened.
import json
import os
import re
import sqlite3
import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path

from ...capture.stack.base import HOME, existing, frontmatter, home, masked, mcp_item, read_json, run, which
from ...contract.profile_contract import ProfileItem


def scan() -> list[ProfileItem]:
    return _hermes()


#### [hermes] ####
# Hermes (Nous Research's agent): $HERMES_HOME (~/.hermes). Its .env and auth.json hold credentials: never opened.
# config.yaml is read for two blocks only (model, mcp_servers), with a reader of that subset of YAML (no YAML library).
def _hermes() -> list[ProfileItem]:
    root = Path(os.environ.get("HERMES_HOME") or HOME / ".hermes").expanduser()
    if not root.is_dir():
        return []
    config = root / "config.yaml"
    text = config.read_text(encoding="utf-8", errors="replace") if config.is_file() else ""
    model = yaml_block(text, "model")
    binary = which("hermes") or (HOME / ".local" / "bin" / "hermes" if (HOME / ".local" / "bin" / "hermes").exists() else None)
    found = re.search(r"v(\d+\.\d+\.\d+)", run(str(binary), "--version") or "") if binary else None
    items = [ProfileItem("clients", "hermes", "client", "Hermes", ["scan"], version=found.group(1) if found else None,
                         status="installed",
                         paths=[home(root)] + existing(config, root / "state.db", root / "SOUL.md")
                         + ([home(binary)] if binary else []),
                         summary=f"harness · model {model.get('default')} · provider {model.get('provider')}",
                         detail={"model": model.get("default"), "provider": model.get("provider"),
                                 "credentials_files": "~/.hermes/.env, ~/.hermes/auth.json (not read)"})]
    # Its interfaces (detail.interface: the created_source its state database gives a session reached from it). The
    # one-shot command and the messaging platforms of its gateway are seen in its sessions, not installed apart.
    if binary:
        items.append(ProfileItem("clients", "hermes", "interface", "terminal", ["scan"], status="installed",
                                 paths=[home(binary)], summary="the hermes command", detail={"interface": "cli"}))
    desktop = sorted((root / "hermes-agent" / "apps" / "desktop" / "release").glob("*/Hermes"))
    if desktop:
        items.append(ProfileItem("clients", "hermes", "interface", "Hermes desktop app", ["scan"], status="installed",
                                 paths=[home(p) for p in desktop], summary="its Electron app", detail={"interface": "desktop"}))
    for name in ("SOUL.md",):
        if (root / name).is_file():
            items.append(ProfileItem("extensions", "hermes", "instructions", f"Hermes {name}", ["scan"], section="user",
                                     scope="user", status="loaded by Hermes", paths=[home(root / name)],
                                     summary="its personality, sent in its system prompt"))
    for memory in sorted((root / "memories").glob("*.md")) if (root / "memories").is_dir() else []:
        items.append(ProfileItem("extensions", "hermes", "instructions", f"Hermes memory {memory.name}", ["scan"],
                                 section="user", scope="user", status="loaded by Hermes", paths=[home(memory)],
                                 summary="its long-term memory, sent in its system prompt"))
    items += _hermes_skills(root, binary)
    plugins = _hermes_plugins(root, binary)
    items += [p for p, _ in plugins]
    items += _hermes_hooks(root, config, text)
    servers = [mcp_item("hermes", name, server, config) for name, server in yaml_block(text, "mcp_servers").items()
               if isinstance(server, dict)]
    states = _hermes_mcp_states(binary)
    for server in servers:  # on or off as Hermes says it (a server whose script is missing stays missing)
        if server.name in states and server.status != "missing":
            server.status = states[server.name]
    items += servers + _hermes_toolsets(binary, config)
    items += _hermes_cron(root) + _hermes_platforms(root) + _hermes_context_files(root)
    items += _hermes_environment(root, config, text)
    return items


#### [asking hermes] ####
# What Hermes shows (its skills, plugins, toolsets, MCP servers) is what Hermes decides: a skill made for another
# system is hidden, a plugin is on by a list, a toolset by platform. LucidIA does not repeat those rules, it asks the
# `hermes` command and shows the answer, one item per line Hermes prints. Hermes missing or not answering: what is in
# its folder is listed with the status "unknown", never a guess.
ASK_TIMEOUT = 30  # seconds: the command starts a Python interpreter and reads its whole plugin folder (about a second)
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
UNKNOWN = "unknown"
UNKNOWN_WHY = "Hermes did not answer: listed from its folder, not filtered by Hermes"


def _ask(binary: Path | None, *args: str) -> str | None:
    """What `hermes <args>` prints, None when Hermes is not there, fails or takes too long. Wide (COLUMNS) so its tables
    cut nothing, plain (NO_COLOR)."""
    if binary is None:
        return None
    try:
        done = subprocess.run([str(binary), *args], capture_output=True, text=True, timeout=ASK_TIMEOUT, stdin=subprocess.DEVNULL,
                              env={**os.environ, "COLUMNS": "400", "NO_COLOR": "1"})
    except (OSError, subprocess.SubprocessError):
        return None
    return ANSI.sub("", done.stdout) if done.returncode == 0 else None


def _table(text: str, width: int) -> list[list[str]]:
    """The rows of a table Hermes prints with box lines: a line whose first cell is empty goes on with the row above."""
    rows: list[list[str]] = []
    for line in text.splitlines():
        if not line.startswith("│"):
            continue
        cells = [c.strip() for c in line.strip("│").split("│")]
        if len(cells) < width:
            continue
        if cells[0]:
            rows.append(cells[:width])
        elif rows:
            rows[-1] = [" ".join(filter(None, [a, b])) for a, b in zip(rows[-1], cells)]
    return rows


#### [hermes skills] ####
# `hermes skills list`: name, category, source, trust, status (a note after the status word: a slash command it cannot
# take). Its folder gives what the list does not: where the skill is and what it says it does.
def _hermes_skills(root: Path, binary: Path | None) -> list[ProfileItem]:
    folder = root / "skills"
    on_disk: dict[str, tuple[Path, dict, str]] = {}  # by every name a line may use: its path under skills/, its name, its folder
    for file in sorted(folder.rglob("SKILL.md")) if folder.is_dir() else []:
        under = file.parent.relative_to(folder)
        if "node_modules" in under.parts:
            continue  # the dependencies of an imported skill carry their own SKILL.md: not Hermes's skills
        meta = frontmatter(file)
        for key in (under.as_posix(), meta.get("name"), file.parent.name):
            if key:
                on_disk.setdefault(key, (file.parent, meta, under.as_posix()))
    listed = _ask(binary, "skills", "list")
    if listed is not None:
        rows = [{"name": n, "category": c, "source": s, "trust": t, "status": st.partition(" ")[0], "note": st.partition(" ")[2]}
                for n, c, s, t, st in _table(listed, 5)]
    else:
        rows = [{"name": meta.get("name") or path.name, "category": rel.split("/")[0] if "/" in rel else "", "source": None,
                 "trust": None, "status": UNKNOWN, "note": UNKNOWN_WHY} for path, meta, rel in
                {str(p): (p, m, r) for p, m, r in on_disk.values()}.values()]
    items = []
    for row in rows:
        path, meta, _ = on_disk.get(row["name"]) or (None, {}, None)
        aliases = [n for n in (meta.get("name"), path.name if path else None) if n and n != row["name"]]  # what its log may call it
        detail = {"source": row["source"], "trust": row["trust"], "note": row["note"], "aliases": aliases or None,
                  "imported_from": "~/.claude/skills (Hermes plugin agent-importers)" if row["category"] == IMPORTED_SKILLS else None}
        items.append(ProfileItem("extensions", "hermes", "skill", row["name"], ["scan"], section=row["category"] or None,
                                 scope=row["source"], status=row["status"], paths=[home(path)] if path else [],
                                 summary=(meta.get("description") or "")[:160], detail={k: v for k, v in detail.items() if v}))
    return items


#### [hermes plugins] ####
# `hermes plugins list --json`: each plugin with its status as Hermes decides it (enabled, not enabled, disabled), its
# version, its source (bundled, user, a catalog). Its folders give the manifest: where it is, what it hooks into.
# Model providers are not plugins for Hermes either. The events a plugin listens to stay on its card (detail.hooks).
def _hermes_plugins(root: Path, binary: Path | None) -> list[tuple[ProfileItem, dict]]:
    on_disk = []
    for base, source in ((root / "hermes-agent" / "plugins", "bundled"), (root / "plugins", "user")):
        for manifest_file in sorted(base.rglob("plugin.yaml")) if base.is_dir() else []:
            folder = manifest_file.parent
            key = folder.relative_to(base).as_posix()
            if source == "user" and "/" in key:
                continue  # a user plugin is one folder under plugins/
            manifest = yaml_map(manifest_file.read_text(encoding="utf-8", errors="replace"))
            if manifest.get("kind") == "model-provider" or key.startswith("model-providers/"):
                continue
            on_disk.append((key, manifest, folder, source))
    by_name: dict[str, list] = {}
    for key, manifest, folder, source in on_disk:  # the names Hermes may give it: its folder path (a / is a -), its manifest name
        for name in dict.fromkeys(filter(None, (key, key.replace("/", "-"), manifest.get("name"), folder.name))):
            by_name.setdefault(str(name), []).append((key, manifest, folder))
    used: set = set()

    def flat(text) -> str:
        return " ".join(str(text or "").split())

    def match(entry: dict):
        """Its folder: two plugins can bear one name (image_gen/fal, video_gen/fal): the one with the same description."""
        options = [o for o in by_name.get(str(entry["name"]), []) if o[2] not in used]
        pick = next((o for o in options if flat(o[1].get("description")) == flat(entry.get("description"))), None) or next(iter(options), None)
        if pick:
            used.add(pick[2])
        return pick or (None, {}, None)

    listed = None
    try:
        listed = json.loads(_ask(binary, "plugins", "list", "--json") or "null")
    except ValueError:
        pass
    if not isinstance(listed, list):
        listed = [{"name": str(m.get("name") or f.name), "status": UNKNOWN, "version": m.get("version"), "source": s,
                   "description": m.get("description")} for _, m, f, s in on_disk]
    found = []
    entries = [e for e in listed if isinstance(e, dict) and e.get("name")]
    twice = {n for n, k in Counter(str(e["name"]) for e in entries).items() if k > 1}  # told apart by the folder they are in
    for entry in entries:
        key, manifest, folder = match(entry)
        provides = [h for h in manifest.get("provides_hooks") or [] if isinstance(h, str)]
        description = entry.get("description") or manifest.get("description")
        section = entry.get("source")
        if str(entry["name"]) in twice and key and "/" in key:
            section = f"{section} · {key.rsplit('/', 1)[0]}"
        item = ProfileItem("extensions", "hermes", "plugin", str(entry["name"]), ["scan"], section=section,
                           scope=entry.get("source"), version=entry.get("version") or manifest.get("version") or None,
                           status=entry.get("status"), paths=[home(folder)] if folder else [],
                           summary=" ".join(str(description or "").split())[:160],
                           detail={"kind": manifest.get("kind"), "key": key, "loaded": entry.get("status") == "enabled",
                                   "author": manifest.get("author"),
                                   "provides": (["hooks"] if provides else []) + (["tools"] if manifest.get("provides_tools") else []),
                                   "hooks": provides, "description": description})
        found.append((item, manifest))
    return found


#### [hermes toolsets, mcp servers] ####
# `hermes tools list`: the toolsets (groups of tools it offers the model) of a platform, each turned on or off, built
# in or from a plugin. `hermes mcp list`: its MCP servers and whether each is on. LucidIA's own "tools" are another
# thing: the tool names the requests carried.
TOOLSET = re.compile(r"^\s*[✓✗]\s+(enabled|disabled)\s+(\S+)\s+(.*\S)\s*$")
TOOLSETS_HEAD = re.compile(r"^(Built-in|Plugin) toolsets \((\w+)\):")
MCP_LINE = re.compile(r"^\s*(\S+)\s+.*[✓✗]\s*(enabled|disabled)\s*$")


def _hermes_toolsets(binary: Path | None, config: Path) -> list[ProfileItem]:
    items, section, platform = [], None, None
    for line in (_ask(binary, "tools", "list") or "").splitlines():
        head = TOOLSETS_HEAD.match(line)
        if head:
            section, platform = head.group(1).lower(), head.group(2)
        elif line.strip() and not line.startswith(" "):
            section = None  # another list (MCP servers): not toolsets
        elif section and (found := TOOLSET.match(line)):
            status, name, label = found.groups()
            items.append(ProfileItem("extensions", "hermes", "toolset", name, ["scan"], section=section, scope=platform,
                                     status=status, paths=existing(config), summary=re.sub(r"^[^\w]+", "", label)))
    return items


def _hermes_mcp_states(binary: Path | None) -> dict[str, str]:
    return {m.group(1): m.group(2) for line in (_ask(binary, "mcp", "list") or "").splitlines() if (m := MCP_LINE.match(line))}


#### [hermes hooks] ####
# Its hooks, the ones you declare (its hooks reference, website/docs/user-guide/features/hooks.md, read on 2026-11-05):
#   shell hooks     the hooks: block of config.yaml, event -> commands (a matcher for the tool events); its
#                   outbound: list sends events to web addresses (what `hermes hooks list` shows)
#   gateway hooks   $HERMES_HOME/hooks/<name>/: HOOK.yaml (its events) and handler.py; the gateway only
# Not hooks: the events a plugin listens to (provides_hooks of its plugin.yaml). `hermes hooks list` does not show them
# either: they are on the card of the plugin (detail.hooks), where they belong. No hook declared: none shown.
def _hermes_hooks(root: Path, config: Path, text: str) -> list[ProfileItem]:
    items = []
    block = yaml_block(text, "hooks")
    for event, entries in (block.items() if isinstance(block, dict) else []):
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            if event == "outbound":
                where = str(entry.get("url") or "?")
                items.append(ProfileItem("extensions", "hermes", "hook", where, ["scan"], section="outbound webhook",
                                         scope="user", status="configured", paths=[home(config)],
                                         summary="events: " + ", ".join(map(str, entry.get("events") or [])) or None,
                                         detail={"declarations": [{"type": "webhook", "events": entry.get("events")}]}))
                continue
            command = str(entry.get("command") or "")
            script = Path(os.path.expanduser(command.split()[0])) if command.split() else None
            missing = script is not None and "/" in command.split()[0] and not script.exists()
            items.append(ProfileItem("extensions", "hermes", "hook", command or "?", ["scan"], section=str(event),
                                     scope="user", status="missing" if missing else "configured",
                                     paths=[home(config)] + ([home(script)] if script and script.exists() else []),
                                     detail={"declarations": [{"matcher": entry.get("matcher") or "*", "type": "command",
                                                               "command": masked(home(command)),
                                                               "timeout": entry.get("timeout")}]}))
    for folder in sorted((root / "hooks").iterdir()) if (root / "hooks").is_dir() else []:
        manifest = yaml_map((folder / "HOOK.yaml").read_text(errors="replace")) if (folder / "HOOK.yaml").is_file() else {}
        events = [e for e in manifest.get("events") or [] if isinstance(e, str)]
        ready = bool(events) and (folder / "handler.py").is_file()
        for event in events or ["(no events)"]:
            items.append(ProfileItem("extensions", "hermes", "hook", str(manifest.get("name") or folder.name), ["scan"],
                                     section=event, scope="gateway", status="configured" if ready else "skipped by Hermes",
                                     paths=[home(folder)], summary=" ".join(str(manifest.get("description") or "").split())[:160]
                                     or None, detail={"declarations": [{"type": "gateway handler.py"}]}))
    return items


#### [hermes cron, platforms] ####
def _hermes_cron(root: Path) -> list[ProfileItem]:
    """Its scheduled jobs ($HERMES_HOME/cron/jobs.json, cron/jobs.py): run by the gateway's ticker."""
    data = read_json(root / "cron" / "jobs.json")
    jobs = data.get("jobs") if isinstance(data, dict) else data
    items = []
    for job in jobs if isinstance(jobs, list) else []:
        if not isinstance(job, dict):
            continue
        schedule = job.get("schedule")
        when = schedule.get("display") or schedule.get("expr") if isinstance(schedule, dict) else schedule
        items.append(ProfileItem("extensions", "hermes", "scheduled_task", str(job.get("name") or job.get("id") or "?"),
                                 ["scan"], scope="user", paths=[home(root / "cron" / "jobs.json")],
                                 status="paused" if job.get("paused") or job.get("enabled") is False else "scheduled",
                                 summary=f"{when or '?'} · {' '.join(str(job.get('prompt') or '').split())[:120]}",
                                 detail={"id": job.get("id"), "schedule": masked(schedule), "skills": job.get("skills"),
                                         "deliver": job.get("deliver"), "last_run_at": job.get("last_run_at"),
                                         "next_run_at": job.get("next_run_at")}))
    return items


def _hermes_platforms(root: Path) -> list[ProfileItem]:
    """The messaging platforms its gateway serves, as it last said ($HERMES_HOME/gateway_state.json)."""
    data = read_json(root / "gateway_state.json") or {}
    platforms = data.get("platforms") if isinstance(data.get("platforms"), dict) else {}
    running = data.get("gateway_state")
    return [ProfileItem("extensions", "hermes", "platform", name, ["scan"], scope="gateway",
                        status=(state.get("state") or state.get("status") if isinstance(state, dict) else state) or running,
                        paths=[home(root / "gateway_state.json")], detail={"gateway": running})
            for name, state in platforms.items()]


#### [hermes context files] ####
# The files of a folder Hermes adds to its system prompt (agent/prompt_builder.py, read on 2026-11-05): AGENTS.md and
# .cursorrules of the folder it runs in, the nearest .hermes.md or HERMES.md up to the git root. The folders: those its
# sessions ran in (its state database, its hook files).
CONTEXT_FILES = ("AGENTS.md", ".cursorrules")
HERMES_MD = (".hermes.md", "HERMES.md")


def _hermes_context_files(root: Path) -> list[ProfileItem]:
    items, seen = [], set()
    for folder in _hermes_folders(root):
        found = [folder / n for n in CONTEXT_FILES if (folder / n).is_file()]
        here = folder
        while True:
            hit = next((here / n for n in HERMES_MD if (here / n).is_file()), None)
            if hit or (here / ".git").exists() or here.parent == here:
                found += [hit] if hit else []
                break
            here = here.parent
        for path in found:
            if path in seen:
                continue
            seen.add(path)
            items.append(ProfileItem("extensions", "hermes", "instructions", f"{path.name} ({home(path.parent)})", ["scan"],
                                     section="project", scope=f"project {home(folder)}", status="loaded by Hermes",
                                     paths=[home(path)], summary="sent in its system prompt when it runs in this folder"))
    return items


def _hermes_folders(root: Path) -> list[Path]:
    folders: set[str] = set()
    try:
        conn = sqlite3.connect(f"file:{root / 'state.db'}?mode=ro", uri=True, timeout=2)
        folders |= {r[0] for r in conn.execute("SELECT DISTINCT cwd FROM sessions WHERE cwd IS NOT NULL")}
        conn.close()
    except sqlite3.Error:
        pass
    sessions = root / "lucidia" / "sessions"
    for path in sorted(sessions.glob("*.jsonl")) if sessions.is_dir() else []:
        try:
            with path.open("rb") as f:
                first = json.loads(f.readline())
            if first.get("hook") == "on_session_start" and first.get("cwd"):
                folders.add(first["cwd"])
        except (OSError, ValueError):
            continue
    return [Path(f) for f in sorted(folders) if f and Path(f).is_dir()]


IMPORTED_SKILLS = "claude-code-imports"  # the folder Hermes's agent-importers plugin copies Claude Code's skills into


def _hermes_environment(root: Path, config: Path, text: str) -> list[ProfileItem]:
    """Its settings file, the names of the variables its .env sets (never their values), what it may run without
    asking (command_allowlist) and what it refuses (approvals). Shown in its card on the stack page."""
    items = []
    if config.is_file():
        model = yaml_block(text, "model")
        items.append(ProfileItem("environment", "settings", "settings_file", config.name, ["scan"], scope="user",
                                 status="configured", paths=[home(config)],
                                 summary=f"model {model.get('default')} · provider {model.get('provider')}"))
    env = root / ".env"
    if env.is_file():
        names = []
        for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
            found = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
            if found and not line.lstrip().startswith("#"):
                names.append(found.group(1))  # the name only: the value is never kept
        for name in dict.fromkeys(names):
            items.append(ProfileItem("environment", "variables", "variable", name, ["scan"], section=".env", scope="user",
                                     paths=[home(env)], summary="set (value not read)"))
    allow = yaml_block(text, "command_allowlist")
    if allow:
        items.append(ProfileItem("environment", "permissions", "permission_rules", "command allowlist", ["scan"],
                                 scope="user", paths=[home(config)], summary=f"{len(allow)} commands it runs without asking",
                                 detail={"rules": masked(list(allow))}))
    for kind, rules in (yaml_block(text, "approvals") or {}).items():
        if isinstance(rules, list) and rules:
            items.append(ProfileItem("environment", "permissions", "permission_rules", f"approvals {kind}", ["scan"],
                                     scope="user", paths=[home(config)], summary=f"{len(rules)} rules",
                                     detail={"rules": masked(rules)}))
    for i in items:
        i.detail["client"] = "hermes"
    return items


def yaml_block(text: str, key: str) -> dict | list:
    """One top-level block of a YAML file, for plain shapes only: `key: value` maps (nested by indentation), `- item`
    lists of scalars or of maps (`- key: value` then its other keys below), `[]` and `[a, b]`. Enough for Hermes's
    config.yaml (model, mcp_servers, plugins, hooks...) and its manifests; anything else is skipped."""
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines) if l.rstrip() == f"{key}:"), None)
    if start is None:
        return {}
    return _yaml_lines(lines[start + 1:], stop_at_top=True)


def yaml_map(text: str) -> dict:
    """A whole small YAML file (a plugin's or a hook's manifest), with the same reader as yaml_block."""
    found = _yaml_lines(text.splitlines(), stop_at_top=False)
    return found if isinstance(found, dict) else {}


class _Text:
    """A block of text under `key: >` or `key: |`: its lines, joined into the map once read."""
    def __init__(self, owner: dict, key: str, folded: bool):
        self.owner, self.key, self.folded, self.lines = owner, key, folded, []

    def add(self, line: str) -> None:
        self.lines.append(line.strip())
        self.owner[self.key] = (" " if self.folded else "\n").join(self.lines)


def _yaml_lines(lines: list[str], stop_at_top: bool) -> dict | list:
    root: dict | list = {}
    # each open block: (its indentation, its container, the map holding it, its key there)
    stack: list[tuple[int, object, dict | None, str | None]] = [(-1, root, None, None)]
    for line in lines:
        indent = len(line) - len(line.lstrip())
        if isinstance(stack[-1][1], _Text) and line.strip() and indent > stack[-1][0]:
            stack[-1][1].add(line)
            continue
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if indent == 0 and stop_at_top:
            break
        while len(stack) > 1 and (indent <= stack[-1][0] or isinstance(stack[-1][1], _Text)):
            stack.pop()
        depth, container, owner, name = stack[-1]
        body = line.strip()
        if body.startswith("- ") or body == "-":
            if container is root and not root and len(stack) == 1:
                root = []  # the block itself is a list
                stack[0] = (-1, root, None, None)
                container = root
            if isinstance(container, dict) and not container and owner is not None:
                container = owner[name] = []  # an empty map that turns out to be a list
                stack[-1] = (depth, container, owner, name)
            if not isinstance(container, list):
                continue
            item = body[2:].strip()
            k, sep, value = item.partition(":")
            if sep and k.strip() and not item.startswith(("'", '"', "[", "{")) and (not value or value.startswith(" ")):
                entry: dict = {}
                container.append(entry)
                stack.append((indent, entry, None, None))
                _yaml_key(entry, k, value, indent + 2, stack)
            else:
                container.append(_scalar(item))
            continue
        if not isinstance(container, dict):
            continue
        k, _, value = body.partition(":")
        _yaml_key(container, k, value, indent, stack)
    return root


def _yaml_key(container: dict, k: str, value: str, indent: int, stack: list) -> None:
    k = k.strip().strip("'\"")
    if value.strip() in (">", "|", ">-", "|-", ">+", "|+"):
        container[k] = ""
        stack.append((indent, _Text(container, k, value.strip().startswith(">")), container, k))
    elif value.strip():
        container[k] = _scalar(value.strip())
    else:
        container[k] = {}
        stack.append((indent, container[k], container, k))


def _scalar(value: str):
    value = value.split(" #", 1)[0].strip()
    if value in ("[]", "{}"):
        return [] if value == "[]" else {}
    if len(value) >= 2 and value[0] == "[" and value[-1] == "]":
        return [_scalar(v) for v in value[1:-1].split(",") if v.strip()]
    return value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'" else value

