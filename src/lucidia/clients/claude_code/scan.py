# Claude Code as installed on this machine: the CLI and its IDE extension, its settings (user, local, managed, per
# project), and everything that extends it: MCP servers, hooks, skills, agents, commands, plugins, CLAUDE.md files.
# Read from its own files; ~/.claude.json is read for a few known keys only (it also holds account data).
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from ...contract.profile_contract import ProfileItem
from ...parsers.harness.claude_code import SCRIPT_SUFFIXES, hook_name
from ...capture.stack.base import HOME, env_names, env_value, existing, expand, frontmatter, home, masked, masked_args, read_json, \
    script_purpose, skill_paths, version_of, which

GROUP = "claude_code"
CLAUDE_DIR = HOME / ".claude"
STATE_FILE = HOME / ".claude.json"
MANAGED_SETTINGS = Path("/etc/claude-code/managed-settings.json")
IDE_EXTENSION_DIRS = (HOME / ".vscode" / "extensions", HOME / ".vscode-server" / "extensions",
                      HOME / ".cursor" / "extensions", HOME / ".windsurf" / "extensions")


#### [scan] ####
def scan() -> list[ProfileItem]:
    state = read_json(STATE_FILE) or {}
    # Projects Claude Code has opened. The home folder itself is one when a session ran there: its .claude/ is the
    # user configuration, read once as such.
    projects = [Path(p) for p in (state.get("projects") or {}) if Path(p).is_dir() and Path(p).resolve() != HOME.resolve()]
    plugins = _installed_plugins()
    settings = _settings_files(projects)
    own = [*_settings_items(settings), *_permissions(settings)]
    for i in own:  # its settings, variables and permissions: shown in its card on the stack page
        i.detail["client"] = "claude_code"
    items = [*_clients(state), *own, *_hooks(settings, plugins),
             *_mcp_servers(state, projects, plugins), *_skills(state, projects, plugins), *_agents(projects, plugins),
             *_commands(projects, plugins), *_plugins(plugins, settings, state), *_marketplaces(),
             *_instructions(projects)]
    status_line = (settings[0][2].get("statusLine") or {}) if settings and settings[0][0] == "user" else {}
    if status_line.get("command"):
        items.append(ProfileItem("extensions", GROUP, "status_line", "status line", ["scan"], scope="user",
                                 paths=[home(CLAUDE_DIR / "settings.json")] + [home(p) for p in _scripts(status_line["command"])],
                                 summary=home(status_line["command"]), detail=masked(status_line)))
    return items


#### [clients] ####
# One harness, reached from several interfaces: its command in a terminal, its extension in an IDE (which runs the
# same program, bundled). detail.interface is the value its log gives each (entrypoint), to join the sessions.
IDE_INTERFACES = {".vscode": ("VS Code", "claude-vscode"), ".vscode-server": ("VS Code (remote)", "claude-vscode"),
                  ".cursor": ("Cursor", None), ".windsurf": ("Windsurf", None)}


def _clients(state: dict) -> list[ProfileItem]:
    interfaces = []
    cli = which("claude")
    if cli:
        target = cli.resolve()
        interfaces.append(ProfileItem("clients", GROUP, "interface", "terminal", ["scan"], version=version_of(cli),
                                      status="installed", paths=[home(cli)] + ([home(target)] if target != cli else []),
                                      summary="the claude command",
                                      detail={"interface": "cli", "install_method": state.get("installMethod"),
                                              "auto_updates": state.get("autoUpdates"), "startups": state.get("numStartups")}))
    for folder in IDE_EXTENSION_DIRS:
        found = sorted(folder.glob("anthropic.claude-code-*"), key=lambda p: _version_key(p.name))
        if not found:
            continue
        ide, value = IDE_INTERFACES[folder.parent.name]
        versions = [_ext_version(p.name) for p in found]
        interfaces.append(ProfileItem("clients", GROUP, "interface", ide, ["scan"], version=versions[-1],
                                      status="installed", paths=[home(p) for p in reversed(found)],
                                      summary="IDE extension, runs its own bundled copy of the program",
                                      detail={"interface": value, "versions_on_disk": versions}))
    desktop = _desktop_interface()
    if desktop:
        interfaces.append(desktop)
    if not interfaces:
        return []
    version = next((i.version for i in interfaces if i.version and i.detail.get("interface") != "claude-desktop"), None)
    harness = ProfileItem("clients", GROUP, "client", "Claude Code", ["scan"], version=version, status="installed",
                          paths=[home(CLAUDE_DIR)], summary="harness: builds the context sent to the model and runs the loop")
    return [harness, *interfaces]


# The desktop app: its Code tab and Cowork run a copy of the program it downloads (one folder per version); the log
# says claude-desktop (Code tab) or local-agent (Cowork), as the program's own list of entrypoints names them.
DESKTOP_DIR = HOME / ".config" / "Claude"


def _desktop_interface() -> ProfileItem | None:
    bundled = sorted((p for p in (DESKTOP_DIR / "claude-code").glob("*/claude") if p.is_file()),
                     key=lambda p: _version_key(p.parent.name))
    if not bundled:
        return None
    app = read_json(DESKTOP_DIR / "config.json") or {}  # holds an OAuth token cache too: only the version is taken
    versions = [p.parent.name for p in bundled]
    # version: the copy of the program it runs (the app's own version is in detail)
    return ProfileItem("clients", GROUP, "interface", "Claude Desktop", ["scan"], version=versions[-1],
                       status="installed", paths=[home(p) for p in reversed(bundled)],
                       summary=f"desktop app {app.get('updaterLastSeenVersion') or ''}: its Code tab and Cowork run its own copy of the program".replace("  ", " "),
                       detail={"interface": "claude-desktop", "versions_on_disk": versions,
                               "app_version": app.get("updaterLastSeenVersion"),
                               "app_version_source": "updaterLastSeenVersion in config.json"})


def _ext_version(dirname: str) -> str:
    match = re.search(r"-(\d+\.\d+\.\d+)", dirname)
    return match.group(1) if match else dirname


def _version_key(text: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", _ext_version(text)))


#### [settings] ####
def _settings_files(projects: list[Path]) -> list[tuple[str, Path, dict]]:
    """(scope, file, content) of every settings file, user first. Precedence: managed > local > project > user."""
    candidates = [("user", CLAUDE_DIR / "settings.json"), ("user (local)", CLAUDE_DIR / "settings.local.json"),
                  ("managed", MANAGED_SETTINGS)]
    for project in projects:
        candidates += [(f"project {home(project)}", project / ".claude" / "settings.json"),
                       (f"project {home(project)} (local)", project / ".claude" / "settings.local.json")]
    return [(scope, path, data) for scope, path in candidates if isinstance(data := read_json(path), dict)]


SETTING_KEYS = ("model", "outputStyle", "theme", "autoMemoryEnabled", "includeGitInstructions", "cleanupPeriodDays",
                "skipDangerousModePermissionPrompt", "voiceEnabled", "remoteControlAtStartup", "teammateMode")


def _settings_what(scope: str) -> str:
    """What a settings file is, from where it sits (its scope): who it applies to, and whether it is shared."""
    if scope == "managed":
        return "Settings set by your organization for every user of this machine: they win over every other file."
    where = scope.removeprefix("project ").removesuffix(" (local)")
    if scope == "user":
        return "Your own settings (~/.claude/settings.json): they apply in every project, unless a project file says otherwise."
    if scope == "user (local)":
        return "Your personal overrides (~/.claude/settings.local.json): in every project, not meant to be shared."
    if scope.endswith("(local)"):
        return (f"Your private settings for the project {where} (.claude/settings.local.json): only when Claude Code runs there, "
                "not committed with the project; they win over the project's file and over yours.")
    return f"The settings of the project {where} (.claude/settings.json): shared with whoever has the project; they win over yours."


def _settings_summary(data: dict) -> str:
    """What a settings file sets, in a line: the model, the permission rules, the hooks, the variables, the plugins."""
    parts = [f"{k}: {data[k]}" for k in ("model", "outputStyle", "theme") if k in data]
    perms = data.get("permissions") or {}
    rules = [f"{len(perms[k])} {k}" for k in ("deny", "ask", "allow") if perms.get(k)]
    if rules:
        parts.append(f"{', '.join(rules)} permission rules")
    if isinstance(data.get("hooks"), dict) and data["hooks"]:
        parts.append(f"hooks on {len(data['hooks'])} events")
    if isinstance(data.get("env"), dict) and data["env"]:
        parts.append(f"{len(data['env'])} environment variables ({', '.join(sorted(data['env']))})" if len(data["env"]) <= 3
                     else f"{len(data['env'])} environment variables")
    if isinstance(data.get("enabledPlugins"), dict) and data["enabledPlugins"]:
        parts.append(f"{len(data['enabledPlugins'])} plugins")
    return " · ".join(parts) or f"{len(data)} keys"


def _settings_items(settings) -> list[ProfileItem]:
    items = []
    for scope, path, data in settings:
        notable = {k: data[k] for k in SETTING_KEYS if k in data}
        items.append(ProfileItem("environment", "settings", "settings_file", path.name, ["scan"],
                                 scope=scope, status="configured", paths=[home(path)], summary=_settings_summary(data),
                                 detail={"keys": sorted(data), "values": masked(notable), "what": _settings_what(scope)}))
        for name, value in (data.get("env") or {}).items():
            items.append(ProfileItem("environment", "variables", "variable", name, ["scan"], section="settings env",
                                     scope=scope, paths=[home(path)], summary=env_value(name, str(value))))
    return items


def _permissions(settings) -> list[ProfileItem]:
    items = []
    for scope, path, data in settings:
        perms = data.get("permissions") or {}
        if perms.get("defaultMode"):
            items.append(ProfileItem("environment", "permissions", "permission_mode", "default mode", ["scan"], scope=scope,
                                     paths=[home(path)], summary=perms["defaultMode"],
                                     detail={"skip_dangerous_mode_prompt": data.get("skipDangerousModePermissionPrompt")}))
        for kind in ("allow", "ask", "deny"):
            rules = perms.get(kind) or []
            if rules:
                items.append(ProfileItem("environment", "permissions", "permission_rules", f"{kind} rules", ["scan"],
                                         scope=scope, paths=[home(path)], summary=f"{len(rules)} rules",
                                         detail={"rules": masked(rules)}))
        dirs = perms.get("additionalDirectories") or []
        if dirs:
            items.append(ProfileItem("environment", "permissions", "permission_dirs", "additional directories", ["scan"],
                                     scope=scope, paths=[home(path)] + [home(d) for d in dirs],
                                     summary=f"{len(dirs)} folders outside the project the harness may read and write"))
    return items


#### [hooks] ####
def _hooks(settings, plugins) -> list[ProfileItem]:
    """One item per (event, script): a script declared twice for the same event runs twice."""
    sources = [(scope, path, data.get("hooks") or {}) for scope, path, data in settings]
    for plugin in plugins:
        hooks_file = plugin["path"] / "hooks" / "hooks.json"
        data = read_json(hooks_file) or {}
        sources.append((f"plugin {plugin['name']}", hooks_file, data.get("hooks") or {}))
    found: dict[tuple, ProfileItem] = {}
    for scope, path, hooks in sources:
        for event, groups in hooks.items():
            for group in groups if isinstance(groups, list) else []:
                for hook in group.get("hooks") or []:
                    command = hook.get("command") or hook.get("url") or hook.get("prompt") or hook.get("type")
                    name = hook_label(hook)
                    item = found.get((event, name, scope))
                    if item is None:
                        scripts = _scripts(hook.get("command"))
                        missing = [s for s in scripts if not s.exists()]
                        item = found[(event, name, scope)] = ProfileItem(
                            "extensions", GROUP, "hook", name, ["scan"], section=event, scope=scope,
                            status="missing" if missing else "configured",
                            paths=[home(path)] + [home(s) for s in scripts],
                            detail={"declarations": [], **({"missing_scripts": [home(s) for s in missing]} if missing else {})})
                        # what the hook does, in its script's own words (the comment at its top)
                        purpose = next((p for script in scripts if script.exists() and (p := script_purpose(script))), None)
                        if purpose:
                            item.detail["description"] = purpose
                    item.detail["declarations"].append({"matcher": group.get("matcher") or "*", "type": hook.get("type"),
                                                        "command": masked(home(command)), "timeout": hook.get("timeout"),
                                                        "async": hook.get("async")})
    for item in found.values():
        per_matcher = Counter(d["matcher"] for d in item.detail["declarations"])
        twice = [m for m, n in per_matcher.items() if n > 1]
        item.summary = "matcher " + ", ".join(sorted(per_matcher))
        if twice:  # same script, same event, same matcher: it runs once per declaration
            item.summary = f"declared {max(per_matcher.values())} times for matcher {', '.join(twice)}, runs that often · " + item.summary
            item.detail["declared_more_than_once"] = twice
    return list(found.values())


def hook_label(hook: dict) -> str:
    """The name of one hook declaration: its script, else its URL, else its type."""
    url = urlparse(masked(hook.get("url")) or "")
    return hook_name(hook.get("command")) or (f"http {url.netloc}{url.path}" if url.netloc else None) or hook.get("type") or "hook"


def _scripts(command: str | None) -> list[Path]:
    """The script files a hook command runs: `bun ~/a.ts; bun ~/b.ts --flag x` -> [a.ts, b.ts]."""
    found = []
    for token in re.split(r"[\s;&|]+", command or ""):
        token = token.strip("'\"")
        if "/" in token and token.endswith(SCRIPT_SUFFIXES):
            found.append(expand(token))
    return found


#### [mcp] ####
def _mcp_servers(state: dict, projects: list[Path], plugins) -> list[ProfileItem]:
    """MCP servers by scope: user (~/.claude.json), local (one project, in ~/.claude.json), project (.mcp.json of the
    project, enabled per project), plugin."""
    items = []
    for name, config in (state.get("mcpServers") or {}).items():
        items.append(_mcp_item(name, config, "user", STATE_FILE))
    for path, project in (state.get("projects") or {}).items():
        for name, config in (project.get("mcpServers") or {}).items():
            items.append(_mcp_item(name, config, f"local, project {home(path)}", STATE_FILE))
    for project in projects:
        data = read_json(project / ".mcp.json") or {}
        settings = (state.get("projects") or {}).get(str(project)) or {}
        for name, config in (data.get("mcpServers") or {}).items():
            item = _mcp_item(name, config, f"project {home(project)}", project / ".mcp.json")
            if name in (settings.get("disabledMcpjsonServers") or []):
                item.status = "disabled"
            items.append(item)
    for plugin in plugins:
        data = read_json(plugin["path"] / ".mcp.json") or {}
        for name, config in (data.get("mcpServers", data) or {}).items():
            if isinstance(config, dict):
                items.append(_mcp_item(name, config, f"plugin {plugin['name']}", plugin["path"] / ".mcp.json"))
    return items


def _mcp_item(name: str, config: dict, scope: str, path: Path) -> ProfileItem:
    kind = config.get("type") or ("http" if config.get("url") else "stdio")
    target = masked(config.get("url")) if config.get("url") else " ".join([home(config.get("command") or "")] + masked_args(config.get("args")))
    return ProfileItem("extensions", GROUP, "mcp_server", name, ["scan"], section=scope.split(",")[0], scope=scope,
                       status="configured", paths=[home(path)], summary=f"{kind} · {target}".strip(),
                       detail={"type": kind, "command": home(config.get("command")), "args": masked_args(config.get("args")),
                               "url": masked(config.get("url")), "env (names only)": env_names(config.get("env")),
                               "headers (names only)": env_names(config.get("headers"))})


#### [skills, agents, commands] ####
# ~/.agents/skills: the folder of the Agent Skills standard, shared between harnesses (Vibe reads it too). Claude Code
# loads it beside ~/.claude/skills (seen on 2.1.337: a skill linked there joined a running session's listing). Its own
# section, so a skill of the same name in ~/.claude/skills stays a separate item: which of the two wins is not known.
# A project's .agents/skills is not read: not seen loaded.
SHARED_SKILLS = HOME / ".agents" / "skills"


def _skills(state: dict, projects: list[Path], plugins) -> list[ProfileItem]:
    usage = state.get("skillUsage") or {}
    roots = [("user", CLAUDE_DIR / "skills"), (".agents ~/.agents/skills", SHARED_SKILLS)] \
        + [(f"project {home(p)}", p / ".claude" / "skills") for p in projects] \
        + [(f"plugin {p['name']}", p["path"] / "skills") for p in plugins]
    items = []
    for scope, root in roots:
        for skill_file in sorted(root.glob("*/SKILL.md")):
            meta = frontmatter(skill_file)
            name = meta.get("name") or skill_file.parent.name
            counter = usage.get(name) or {}
            items.append(ProfileItem("extensions", GROUP, "skill", name, ["scan"], section=scope.split(" ")[0], scope=scope,
                                     status="installed", paths=skill_paths(skill_file.parent), summary=_short(meta.get("description")),
                                     detail={"description": meta.get("description"), "files": _count_files(skill_file.parent),
                                             # the client calls a skill by its folder name when it differs from its name
                                             **({"aliases": [skill_file.parent.name]} if skill_file.parent.name != name else {}),
                                             "client_usage_count": counter.get("usageCount"),
                                             "client_last_used": _ms_date(counter.get("lastUsedAt"))}))
    return items


def _agents(projects: list[Path], plugins) -> list[ProfileItem]:
    roots = [("user", CLAUDE_DIR / "agents")] + [(f"project {home(p)}", p / ".claude" / "agents") for p in projects] \
        + [(f"plugin {p['name']}", p["path"] / "agents") for p in plugins]
    items = []
    for scope, root in roots:
        for agent_file in sorted(root.glob("*.md")):
            meta = frontmatter(agent_file)
            items.append(ProfileItem("extensions", GROUP, "agent", meta.get("name") or agent_file.stem, ["scan"],
                                     section=scope.split(" ")[0], scope=scope, status="installed", paths=[home(agent_file)],
                                     summary=_short(meta.get("description")),
                                     detail={k: meta[k] for k in ("description", "model", "tools", "color") if k in meta}))
    return items


def _commands(projects: list[Path], plugins) -> list[ProfileItem]:
    roots = [("user", CLAUDE_DIR / "commands", "")] + [(f"project {home(p)}", p / ".claude" / "commands", "") for p in projects] \
        + [(f"plugin {p['name']}", p["path"] / "commands", p["name"].split("@")[0] + ":") for p in plugins]
    items = []
    for scope, root, prefix in roots:
        for command in sorted(root.rglob("*.md")):
            meta = frontmatter(command)
            name = "/" + prefix + ":".join(command.relative_to(root).with_suffix("").parts)
            items.append(ProfileItem("extensions", GROUP, "command", name, ["scan"], section=scope.split(" ")[0], scope=scope,
                                     status="installed", paths=[home(command)], summary=_short(meta.get("description")),
                                     detail={k: meta[k] for k in ("description", "argument-hint", "model", "allowed-tools") if k in meta}))
    return items


#### [plugins] ####
def _installed_plugins() -> list[dict]:
    data = read_json(CLAUDE_DIR / "plugins" / "installed_plugins.json") or {}
    plugins = []
    for name, installs in (data.get("plugins") or {}).items():
        for install in installs if isinstance(installs, list) else [installs]:
            path = Path(install.get("installPath") or "")
            if path.is_dir():
                plugins.append({"name": name, "path": path, "install": install})
    return plugins


def _plugins(plugins, settings, state: dict) -> list[ProfileItem]:
    enabled = {}
    for _scope, _path, data in settings:
        enabled |= data.get("enabledPlugins") or {}
    usage = state.get("pluginUsage") or {}
    items = []
    for plugin in plugins:
        install, path = plugin["install"], plugin["path"]
        manifest = read_json(path / ".claude-plugin" / "plugin.json") or {}
        parts = [kind for kind, sub in (("skills", "skills"), ("agents", "agents"), ("commands", "commands"), ("hooks", "hooks"))
                 if (path / sub).is_dir()] + (["mcp"] if (path / ".mcp.json").exists() else [])
        items.append(ProfileItem("extensions", GROUP, "plugin", plugin["name"], ["scan"], scope=install.get("scope"),
                                 version=install.get("version"), status="enabled" if enabled.get(plugin["name"]) else "disabled",
                                 paths=[home(path)], summary=_short(manifest.get("description")),
                                 detail={"description": manifest.get("description"), "provides": parts,
                                         "installed_at": install.get("installedAt"),
                                         "last_updated": install.get("lastUpdated"), "git_commit": install.get("gitCommitSha"),
                                         "client_usage_count": (usage.get(plugin["name"]) or {}).get("usageCount")}))
    return items


def _marketplaces() -> list[ProfileItem]:
    data = read_json(CLAUDE_DIR / "plugins" / "known_marketplaces.json") or {}
    items = []
    for name, market in data.items():
        source = market.get("source") or {}
        where = source.get("repo") or source.get("url") or source.get("path")
        items.append(ProfileItem("extensions", GROUP, "marketplace", name, ["scan"], status="known",
                                 paths=existing(Path(market.get("installLocation") or "/nonexistent")),
                                 summary=f"{source.get('source', '')} {where or ''}".strip(),
                                 detail={"source": masked(source), "last_updated": market.get("lastUpdated")}))
    return items


#### [instructions] ####
def _instructions(projects: list[Path]) -> list[ProfileItem]:
    """CLAUDE.md files and the files they import (@path), as Claude Code loads them at the start of a session."""
    roots = [("user", CLAUDE_DIR / "CLAUDE.md")]
    for project in projects:
        roots += [(f"project {home(project)}", project / "CLAUDE.md"), (f"project {home(project)}", project / ".claude" / "CLAUDE.md")]
    items, seen = [], set()
    for scope, root in roots:
        for path, via in _with_imports(root):
            if path in seen:
                continue
            seen.add(path)
            chars = len(path.read_text(encoding="utf-8", errors="replace"))
            items.append(ProfileItem("extensions", GROUP, "instructions", path.name, ["scan"], section=scope.split(" ")[0],
                                     scope=scope, status="loaded at start", paths=[home(path)],
                                     summary=f"{chars:,} chars" + (f" · imported by {via.name}" if via else ""),
                                     detail={"chars": chars, "imported_by": home(via) if via else None}))
    return items


def _with_imports(root: Path, via: Path | None = None, depth: int = 0) -> list[tuple[Path, Path | None]]:
    if not root.is_file() or depth > 5:
        return []
    found = [(root, via)]
    text = root.read_text(encoding="utf-8", errors="replace")
    for match in re.finditer(r"(?m)^@(\S+)", text):
        target = match.group(1)
        path = expand(target) if target.startswith(("~", "/", "$")) else root.parent / target
        found += _with_imports(path, root, depth + 1)
    return found


#### [helpers] ####
def _short(text: str | None, limit: int = 160) -> str | None:
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _count_files(folder: Path) -> int:
    return sum(1 for p in folder.rglob("*") if p.is_file())


def _ms_date(ms: int | None) -> str | None:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat() if ms else None
