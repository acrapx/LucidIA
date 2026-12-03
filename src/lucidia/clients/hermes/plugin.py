# LucidIA's observer plugin in Hermes (contract/plugin_contract.py): its files (hermes_plugin/) copied into
# $HERMES_HOME/plugins/lucidia/, then enabled with Hermes's own command (`hermes plugins enable lucidia`, which writes
# plugins.enabled in its config.yaml). Hermes loads plugins when a process starts: a command started after the install
# has it, a running gateway or desktop app once restarted. What it writes: log.hooks_dir() (one file per session).
import hashlib
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from ...contract.plugin_contract import HarnessPlugin
from . import log

NAME = "lucidia"
SOURCE = Path(__file__).resolve().parent / "hermes_plugin"
FILES = ("plugin.yaml", "__init__.py")


def target() -> Path:
    return log.home() / "plugins" / NAME


def _hermes() -> str | None:
    found = shutil.which("hermes")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "hermes"
    return str(local) if local.exists() else None


def _run(*args: str) -> tuple[bool, str]:
    binary = _hermes()
    if not binary:
        return False, "the hermes command was not found"
    try:
        done = subprocess.run([binary, "plugins", *args], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    text = " ".join((done.stdout + " " + done.stderr).split())
    return done.returncode == 0, text


def _digest(folder: Path) -> str | None:
    h = hashlib.sha256()
    for name in FILES:
        path = folder / name
        if not path.is_file():
            return None
        h.update(path.read_bytes())
    return h.hexdigest()


def _ours(folder: Path) -> bool:
    manifest = folder / "plugin.yaml"
    return manifest.is_file() and "author: LucidIA" in manifest.read_text(errors="replace")


def _enabled() -> bool:
    from .scan import yaml_block  # the YAML subset reader of its scan
    config = log.home() / "config.yaml"
    text = config.read_text(errors="replace") if config.is_file() else ""
    plugins = yaml_block(text, "plugins")
    return NAME in (plugins.get("enabled") or []) and NAME not in (plugins.get("disabled") or [])


#### [install] ####
def install() -> list[str]:
    folder = target()
    if folder.exists() and not _ours(folder):
        raise RuntimeError(f"{log.short(folder)} exists and is not LucidIA's plugin: left alone")
    folder.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        shutil.copyfile(SOURCE / name, folder / name)
    out = [f"copied into {log.short(folder)}"]
    if _enabled():
        out.append("already enabled in Hermes's config.yaml")
    else:
        ok, said = _run("enable", NAME)
        out.append("enabled (hermes plugins enable lucidia)" if ok else f"not enabled: {said}")
    out.append("Hermes loads it when a process starts: a new hermes command has it; restart the gateway and the "
               "desktop app if they run")
    return out


#### [remove] ####
def remove() -> list[str]:
    folder, out = target(), []
    if _enabled():
        ok, said = _run("disable", NAME)
        out.append("disabled (hermes plugins disable lucidia)" if ok else f"not disabled: {said}")
    if folder.exists():
        if not _ours(folder):
            raise RuntimeError(f"{log.short(folder)} is not LucidIA's plugin: left alone")
        shutil.rmtree(folder)
        out.append(f"{log.short(folder)} deleted")
    if not out:
        out.append("not installed")
    out.append(f"what it wrote is kept: {log.short(log.hooks_dir())}")
    return out


#### [status] ####
def status() -> list[str]:
    folder = target()
    if not folder.exists():
        return ["not installed (`lucidia harness plugin install hermes`)"]
    out = [f"installed in {log.short(folder)}" + ("" if _digest(folder) == _digest(SOURCE) else
                                                    ": older than LucidIA's copy, run install again"),
           "enabled in Hermes's config.yaml" if _enabled() else "not enabled in Hermes's config.yaml"]
    files = log.hook_files()
    if files:
        last = max(files, key=lambda p: p.stat().st_mtime)
        at = datetime.fromtimestamp(last.stat().st_mtime).isoformat(timespec="seconds")
        out.append(f"{len(files)} session files in {log.short(log.hooks_dir())}, last written {at}")
    else:
        out.append("nothing written yet: no Hermes session since it was enabled")
    return out


PLUGIN = HarnessPlugin(id="hermes", name=NAME, installed=lambda: log.home().is_dir(),
                       install=install, remove=remove, status=status, folder=target)
