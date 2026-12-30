# What the stack page shows of Mistral Vibe on this machine: its home folder ($VIBE_HOME, ~/.vibe), its config.toml
# (model, providers, models, MCP servers, tool and skill switches), its hooks.toml, its AGENTS.md, its skills (its own
# folder and ~/.agents/skills, the Agent Skills standard it shares with other harnesses), agents, prompts and plugins,
# the folders it trusts, and the names of the variables of its .env. Read in its reference (SKILL.md) of Vibe 3.1.3 on
# 2026-11-18. Registered on its Client (scan=), run by the stack scan (capture/stack). Its .env holds credentials: only
# the names of its variables are read, never their values. Project folders (.vibe/ of a project) are not scanned.
import fnmatch
import os
import re
import tomllib
from pathlib import Path

from ...capture.stack.base import HOME, existing, frontmatter, home, masked, mcp_item, skill_paths, which
from ...contract.profile_contract import ProfileItem
from . import log

GROUP = "vibe"


def scan() -> list[ProfileItem]:
    root = log.home()
    binary = which("vibe")
    if not root.is_dir() and binary is None:
        return []
    config_path = root / "config.toml"
    config = _toml(config_path)
    model = config.get("active_model") or "the default (Mistral Large 4)"
    providers = [p for p in config.get("providers") or [] if isinstance(p, dict)]
    items = [ProfileItem("clients", GROUP, "client", "Mistral Vibe", ["scan"], version=log.version(), status="installed",
                         paths=[home(root)] + existing(config_path, root / "hooks.toml") + ([home(binary)] if binary else []),
                         summary=f"harness · model {model}" + (f" · {len(providers)} provider(s) of your own" if providers else ""),
                         detail={"active_model": config.get("active_model"), "default_agent": config.get("default_agent"),
                                 "providers": [{"name": p.get("name"), "api_base": masked(p.get("api_base")),
                                                "backend": p.get("backend")} for p in providers],
                                 "models": [{k: m.get(k) for k in ("name", "alias", "provider")}
                                            for m in config.get("models") or [] if isinstance(m, dict)],
                                 "sessions": home(log.sessions_root() / log.STORE),
                                 "credentials_file": "~/.vibe/.env (names only)"})]
    # Its interfaces (detail.interface: agent_entrypoint of its requests).
    if binary:
        items.append(ProfileItem("clients", GROUP, "interface", "terminal", ["scan"], status="installed",
                                 paths=[home(binary)], summary="the vibe command", detail={"interface": "cli"}))
        items.append(ProfileItem("clients", GROUP, "interface", "one-shot command (vibe -p)", ["scan"], status="installed",
                                 paths=[home(binary)], summary="vibe -p", detail={"interface": "programmatic"}))
    acp = which("vibe-acp")
    if acp:
        items.append(ProfileItem("clients", GROUP, "interface", "editor (ACP: VS Code, Zed...)", ["scan"], status="installed",
                                 paths=[home(acp)], summary="vibe-acp, the Agent Client Protocol server editors start",
                                 detail={"interface": "acp"}))
    if (root / "AGENTS.md").is_file():
        items.append(ProfileItem("extensions", GROUP, "instructions", "AGENTS.md", ["scan"], section="user", scope="user",
                                 status="loaded by Vibe", paths=[home(root / "AGENTS.md")],
                                 summary="your instructions for every project, sent in its system prompt"))
    items += _skills(root, config) + _agents(root) + _prompts(root) + _plugins(root, config) + _hooks(root)
    items += [mcp_item(GROUP, str(s.get("name")), {**s, "type": s.get("transport")}, config_path)
              for s in config.get("mcp_servers") or [] if isinstance(s, dict) and s.get("name")]
    items += _environment(root, config_path, config)
    return items


def _toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _switched(name: str, on: list, off: list) -> str:
    """Its status from the enable/disable lists of config.toml (globs; "re:" for a regular expression)."""
    def hit(patterns):
        for p in patterns or []:
            p = str(p)
            try:
                if p.startswith("re:") and re.fullmatch(p[3:], name):
                    return True
            except re.error:
                continue
            if not p.startswith("re:") and fnmatch.fnmatch(name.lower(), p.lower()):
                return True
        return False
    if hit(off):
        return "disabled"
    if on and not hit(on):
        return "disabled"
    return "available"


#### [skills] ####
def _skills(root: Path, config: dict) -> list[ProfileItem]:
    """Its skills in its search order (first match wins): skill_paths, ~/.vibe/skills, ~/.agents/skills."""
    folders = [(Path(os.path.expanduser(str(p))), "skill_paths") for p in config.get("skill_paths") or []]
    folders += [(root / "skills", "~/.vibe/skills"), (HOME / ".agents" / "skills", "~/.agents/skills")]
    seen, items = set(), []
    for folder, where in folders:
        for file in sorted(folder.glob("*/SKILL.md")) if folder.is_dir() else []:
            meta = frontmatter(file)
            name = meta.get("name") or file.parent.name
            shadowed = name in seen
            seen.add(name)
            status = "shadowed" if shadowed else _switched(name, config.get("enabled_skills"), config.get("disabled_skills"))
            items.append(ProfileItem("extensions", GROUP, "skill", name, ["scan"], section="user", scope=f"user {where}",
                                     status=status, paths=skill_paths(file.parent),
                                     summary=" ".join(str(meta.get("description") or "").split())[:160] or None,
                                     detail={"aliases": [file.parent.name] if file.parent.name != name else []}))
    return items


#### [agents, prompts, plugins] ####
def _agents(root: Path) -> list[ProfileItem]:
    items = []
    for file in sorted((root / "agents").glob("*.toml")) if (root / "agents").is_dir() else []:
        data = _toml(file)
        items.append(ProfileItem("extensions", GROUP, "agent", file.stem, ["scan"], section="user", scope="user",
                                 status="available", paths=[home(file)],
                                 summary=" ".join(str(data.get("description") or data.get("display_name") or "").split())[:160] or None,
                                 detail={k: data.get(k) for k in ("agent_type", "safety", "active_model") if data.get(k)}))
    return items


def _prompts(root: Path) -> list[ProfileItem]:
    return [ProfileItem("extensions", GROUP, "prompt", file.stem, ["scan"], section="user", scope="user", status="available",
                        paths=[home(file)], summary="a system prompt an agent can use (system_prompt_id)")
            for file in (sorted((root / "prompts").glob("*.md")) if (root / "prompts").is_dir() else [])]


def _plugins(root: Path, config: dict) -> list[ProfileItem]:
    import json
    items = []
    off, on = set(config.get("disabled_plugins") or []), set(config.get("enabled_plugins") or [])
    for manifest in sorted((root / "plugins").glob("*/plugin.json")) if (root / "plugins").is_dir() else []:
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        name = str(data.get("name") or manifest.parent.name)
        default = ((data.get("extensions") or {}).get("ai.mistral.vibe") or {}).get("defaultEnabled", True)
        status = "disabled" if name in off or (default is False and name not in on) else "enabled"
        items.append(ProfileItem("extensions", GROUP, "plugin", name, ["scan"], scope="user", status=status,
                                 version=data.get("version"), paths=[home(manifest.parent)],
                                 summary=" ".join(str(data.get("description") or "").split())[:160] or None))
    return items


#### [hooks] ####
def _hooks(root: Path) -> list[ProfileItem]:
    """The hooks of ~/.vibe/hooks.toml, one item per hook (its name: what its log names when it runs)."""
    path = root / "hooks.toml"
    items = []
    for hook in _toml(path).get("hooks") or []:
        if not isinstance(hook, dict) or not hook.get("name"):
            continue
        command = str(hook.get("command") or "")
        first = command.split()[0] if command.split() else ""
        script = Path(os.path.expanduser(first)) if "/" in first else None
        missing = script is not None and not script.exists()
        items.append(ProfileItem("extensions", GROUP, "hook", str(hook["name"]), ["scan"], section=str(hook.get("type") or "?"),
                                 scope="user", status="missing" if missing else "configured",
                                 paths=[home(path)] + ([home(script)] if script and script.exists() else []),
                                 summary=" ".join(str(hook.get("description") or "").split())[:160] or masked(home(command)),
                                 detail={"declarations": [{"matcher": hook.get("match") or "*", "type": "command",
                                                           "command": masked(home(command)), "timeout": hook.get("timeout"),
                                                           "strict": hook.get("strict")}]}))
    return items


#### [environment] ####
def _environment(root: Path, config_path: Path, config: dict) -> list[ProfileItem]:
    """Its settings file, the names of the variables its .env sets (never their values), the folders it trusts."""
    items = []
    if config_path.is_file():
        items.append(ProfileItem("environment", "settings", "settings_file", "Vibe config.toml", ["scan"], scope="user",
                                 status="configured", paths=[home(config_path)],
                                 summary=f"model {config.get('active_model') or 'default'} · agent {config.get('default_agent') or 'accept-edits'}"))
    env = root / ".env"
    if env.is_file():
        names = []
        for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
            found = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
            if found and not line.lstrip().startswith("#"):
                names.append(found.group(1))  # the name only: the value is never kept
        for name in dict.fromkeys(names):
            items.append(ProfileItem("environment", "variables", "variable", name, ["scan"], section="Vibe .env",
                                     scope="user", paths=[home(env)], summary="set (value not read)"))
    trusted = _toml(root / "trusted_folders.toml")
    for folder in trusted.get("trusted") or []:
        items.append(ProfileItem("environment", "permissions", "trusted_folder", home(str(folder)) or str(folder), ["scan"],
                                 section="Vibe", scope="user", paths=[home(root / "trusted_folders.toml")],
                                 summary="Vibe reads its .vibe/ (config, hooks, skills, agents)"))
    return items
