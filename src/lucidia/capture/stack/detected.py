# The harnesses LucidIA detects on this machine without reading their logs (no folder under clients/ for them): Claude
# Desktop, opencode, Continue, Codex, Gemini CLI, Cursor, Aider, and AI extensions of the IDEs. A harness it does read
# scans itself (its Client's `scan`). Only known keys of their config files are read: some of these files also hold
# credentials (Claude Desktop's token cache, opencode's auth.json are never opened).
import json
import re
import tomllib
from datetime import datetime, timezone
from pathlib import Path

from ...contract.profile_contract import ProfileItem
from .base import HOME, existing, home, masked, mcp_item, read_json, version_of, which

# Titles of the groups this scanner fills, for the stack page.
TITLES = {"claude_desktop": "Claude Desktop chat", "opencode": "opencode", "continue": "Continue",
          "codex": "Codex CLI", "gemini_cli": "Gemini CLI", "cursor": "Cursor", "aider": "Aider",
          "ide_extensions": "Other AI extensions of the IDEs"}

DESKTOP_DIR = HOME / ".config" / "Claude"

# Publisher.name prefixes of IDE extensions that talk to a model. Claude Code's own extension is read with Claude Code.
IDE_AI_EXTENSIONS = {
    "github.copilot": "GitHub Copilot", "github.copilot-chat": "GitHub Copilot Chat", "continue.continue": "Continue",
    "saoudrizwan.claude-dev": "Cline", "rooveterinaryinc.roo-cline": "Roo Code", "kilocode.kilo-code": "Kilo Code",
    "google.geminicodeassist": "Gemini Code Assist", "openai.chatgpt": "Codex (OpenAI)", "codeium.codeium": "Windsurf plugin",
    "tabnine.tabnine-vscode": "Tabnine", "sourcegraph.cody-ai": "Cody", "amazonwebservices.amazon-q-vscode": "Amazon Q",
    "ms-windows-ai-studio.windows-ai-studio": "AI Toolkit", "mistralai.mistral-code": "Mistral Code",
}
IDE_EXTENSION_DIRS = (HOME / ".vscode" / "extensions", HOME / ".cursor" / "extensions", HOME / ".windsurf" / "extensions")


#### [last used] ####
LAST_USED_FILES = 2000  # files looked at, at most, per folder


def last_used(*places: Path) -> str | None:
    """When a harness LucidIA does not read last wrote its sessions or logs: the newest modification time among these
    files and the files under these folders (their contents are never opened). ISO date, None when none exists."""
    newest = 0.0
    for place in places:
        if place.is_file():
            newest = max(newest, place.stat().st_mtime)
        elif place.is_dir():
            for n, path in enumerate(place.rglob("*")):
                if n >= LAST_USED_FILES:
                    break
                if path.is_file():
                    newest = max(newest, path.stat().st_mtime)
    return datetime.fromtimestamp(newest, timezone.utc).isoformat() if newest else None


#### [scan] ####
def scan() -> list[ProfileItem]:
    return [*_claude_desktop(), *_opencode(), *_continue(), *_codex(), *_gemini(), *_cursor(), *_aider(),
            *_ide_extensions()]


#### [claude desktop] ####
def _claude_desktop() -> list[ProfileItem]:
    config = DESKTOP_DIR / "claude_desktop_config.json"
    if not DESKTOP_DIR.is_dir():
        return []
    app = read_json(DESKTOP_DIR / "config.json") or {}  # holds an OAuth token cache too: only the version is taken
    data = read_json(config) or {}
    # The app is an interface: its Code tab and Cowork reach Claude Code (read with Claude Code), its chat reaches a
    # harness that runs at the provider, with the MCP servers the app declares. That chat is the harness here.
    version = app.get("updaterLastSeenVersion")
    items = [ProfileItem("clients", "claude_desktop", "client", "Claude Desktop chat", ["scan"], status="installed",
                         paths=existing(config),
                         summary="the chat of the desktop app: its loop runs at the provider, the app adds its MCP servers",
                         detail={"last_used": last_used(DESKTOP_DIR / "logs")}),
             ProfileItem("clients", "claude_desktop", "interface", "Claude Desktop", ["scan"], version=version,
                         status="installed", paths=[home(DESKTOP_DIR)], summary="desktop app: its chat",
                         detail={"interface": "chat", "version_source": "updaterLastSeenVersion in config.json"})]
    items += [mcp_item("claude_desktop", name, server, config) for name, server in (data.get("mcpServers") or {}).items()]
    return items


#### [opencode] ####
def _opencode() -> list[ProfileItem]:
    binary = which("opencode") or ((HOME / ".opencode" / "bin" / "opencode") if (HOME / ".opencode" / "bin" / "opencode").exists() else None)
    config_dir = HOME / ".config" / "opencode"
    if binary is None and not config_dir.is_dir():
        return []
    config = next((p for p in (config_dir / "opencode.jsonc", config_dir / "opencode.json") if p.exists()), None)
    data = (read_json(config) or {}) if config else {}
    providers = sorted((data.get("provider") or {}).keys())
    items = [ProfileItem("clients", "opencode", "client", "opencode", ["scan"], version=version_of(binary),
                         status="installed", paths=([home(binary)] if binary else []) + ([home(config)] if config else [])
                         + existing(HOME / ".local" / "share" / "opencode"),
                         summary="terminal coding agent, any provider" + (f" · model {data['model']}" if data.get("model") else "")
                         + (f" · providers {', '.join(providers)}" if providers else ""),
                         detail={"model": data.get("model"), "providers": providers,
                                 "credentials_file": "~/.local/share/opencode/auth.json (not read)",
                                 "last_used": last_used(HOME / ".local" / "share" / "opencode" / "log")})]
    items += [mcp_item("opencode", name, server, config) for name, server in (data.get("mcp") or {}).items()
              if isinstance(server, dict)]
    return items


#### [continue] ####
def _continue() -> list[ProfileItem]:
    folder = HOME / ".continue"
    config = folder / "config.yaml"
    if not folder.is_dir():
        return []
    models = _continue_models(config) if config.exists() else []
    items = [ProfileItem("clients", "continue", "client", "Continue", ["scan"], status="configured",
                         paths=[home(folder)] + existing(config, folder / "config.json", folder / "config.ts"),
                         summary=f"IDE assistant · {len(models)} models configured",
                         detail={"last_used": last_used(folder / "sessions")})]
    for model in models:
        items.append(ProfileItem("clients", "continue", "model", model.get("name", "?"), ["scan"], section="models",
                                 status="configured", paths=[home(config)],
                                 summary=" · ".join(filter(None, [model.get("provider"), model.get("model"), model.get("roles")])),
                                 detail=masked(model)))
    return items


def _continue_models(config: Path) -> list[dict]:
    """Entries of the top-level `models:` list of Continue's config.yaml (flat keys only: no YAML library needed)."""
    models, current, inside = [], None, False
    for line in config.read_text(encoding="utf-8", errors="replace").splitlines():
        if re.match(r"^\S", line):
            inside = line.startswith("models:")
            continue
        if not inside:
            continue
        item = re.match(r"^\s*-\s+(\w+):\s*(.*)$", line)
        field = re.match(r"^\s{2,}(\w+):\s*(.*)$", line)
        if item and re.match(r"^\s{0,2}-", line):
            current = {item.group(1): item.group(2).strip("'\"")}
            models.append(current)
        elif field and current is not None and field.group(2):
            current[field.group(1)] = field.group(2).strip("'\"")
    return [{k: v for k, v in m.items() if k not in ("apiKey", "api_key")} for m in models]


#### [codex, gemini, cursor, aider] ####
def _codex() -> list[ProfileItem]:
    binary, config = which("codex"), HOME / ".codex" / "config.toml"
    if binary is None and not config.exists():
        return []
    try:
        data = tomllib.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    except (OSError, tomllib.TOMLDecodeError):
        data = {}
    items = [ProfileItem("clients", "codex", "client", "Codex CLI", ["scan"], version=version_of(binary), status="installed",
                         paths=([home(binary)] if binary else []) + existing(config),
                         summary="OpenAI terminal agent" + (f" · model {data['model']}" if data.get("model") else ""),
                         detail={"model": data.get("model"), "model_provider": data.get("model_provider"),
                                 "last_used": last_used(HOME / ".codex" / "sessions")})]
    items += [mcp_item("codex", name, server, config) for name, server in (data.get("mcp_servers") or {}).items()]
    return items


def _gemini() -> list[ProfileItem]:
    binary, config = which("gemini"), HOME / ".gemini" / "settings.json"
    if binary is None and not config.exists():
        return []
    data = read_json(config) or {}
    items = [ProfileItem("clients", "gemini_cli", "client", "Gemini CLI", ["scan"], version=version_of(binary),
                         status="installed", paths=([home(binary)] if binary else []) + existing(config),
                         summary="Google terminal agent", detail={"last_used": last_used(HOME / ".gemini" / "tmp")})]
    items += [mcp_item("gemini_cli", name, server, config) for name, server in (data.get("mcpServers") or {}).items()]
    return items


def _cursor() -> list[ProfileItem]:
    config, app = HOME / ".cursor" / "mcp.json", HOME / ".config" / "Cursor"
    if not config.exists() and not app.is_dir():
        return []
    data = read_json(config) or {}
    items = [ProfileItem("clients", "cursor", "client", "Cursor", ["scan"], status="installed",
                         paths=existing(app, config), summary="AI code editor")]
    items += [mcp_item("cursor", name, server, config) for name, server in (data.get("mcpServers") or {}).items()]
    return items


def _aider() -> list[ProfileItem]:
    binary, config = which("aider"), HOME / ".aider.conf.yml"
    if binary is None and not config.exists():
        return []
    return [ProfileItem("clients", "aider", "client", "Aider", ["scan"], version=version_of(binary), status="installed",
                        paths=([home(binary)] if binary else []) + existing(config), summary="terminal pair programmer")]


#### [ide extensions] ####
def _ide_extensions() -> list[ProfileItem]:
    items = []
    for folder in IDE_EXTENSION_DIRS:
        for path in sorted(folder.glob("*")) if folder.is_dir() else []:
            match = re.match(r"^(.+?)-(\d+\.\d+\.\d+.*)$", path.name)
            if not match or match.group(1).lower() not in IDE_AI_EXTENSIONS:
                continue
            items.append(ProfileItem("clients", "ide_extensions", "client", IDE_AI_EXTENSIONS[match.group(1).lower()], ["scan"],
                                     version=match.group(2), status="installed", paths=[home(path)],
                                     summary=f"extension of {folder.parent.name.strip('.')}"))
    return items


