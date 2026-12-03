import os
from pathlib import Path

# Every file below (database, run files, logs) lives outside the project: a synced folder (Synology Drive, Dropbox...)
# rewrites a live SQLite file without its WAL and corrupts it (2026-10-21, 2026-11-04). Default: ~/.local/share/lucidia
# ($XDG_DATA_HOME/lucidia when set). LUCIDIA_DATA_DIR moves it elsewhere: a second instance that never touches the first
# one (tests). Inherited by the programs LucidIA starts, so they all use the same folder.
DATA_DIR = (Path(os.environ["LUCIDIA_DATA_DIR"]).expanduser().resolve() if os.environ.get("LUCIDIA_DATA_DIR")
            else Path(os.environ.get("XDG_DATA_HOME") or "~/.local/share").expanduser().resolve() / "lucidia")
# Run file of each background program (core/services.py): its pid, the options it runs with, its command.
PID_FILE = DATA_DIR / "lucidia.pid"  # the proxy (mitmdump)
LOG_FILE = DATA_DIR / "mitmdump.log"
ADDON_MARK_FILE = DATA_DIR / "proxy.addon"  # pid of the mitmdump the capture addon is loaded in (written when it is up)
COLLECTOR_PID_FILE = DATA_DIR / "collector.pid"  # `harness collect --follow`, started and stopped with the proxy
COLLECTOR_LOG_FILE = DATA_DIR / "collector.log"
COLLECTOR_BEAT_FILE = DATA_DIR / "collector.beat"  # its pid, rewritten every few seconds: it is alive and looping
DASHBOARD_PID_FILE = DATA_DIR / "dashboard.pid"
DASHBOARD_LOG_FILE = DATA_DIR / "dashboard.log"  # when started in the background (`lucidia start dashboard`)
DOCS_DIR = Path(__file__).resolve().parent.parent.parent / "docs"  # the project's docs (docs/integrations/: generated)
SERVICES_FILE = DATA_DIR / "services.json"  # the services' settings (core/settings.py): what differs from the defaults below
FLOWS_DIR = DATA_DIR / "flows"  # raw captures (.mitm) written by `proxy start --save`
DB_FILE = DATA_DIR / "lucidia.sqlite"
LABELS_DB_FILE = DATA_DIR / "labels.sqlite"  # hand-written rules (request labels, layers): a file of its own, a clear never touches it

DEFAULT_FORWARD_PORT = 9080  # SaaS providers (Anthropic, Mistral...): "regular" mode, requires HTTPS_PROXY on the client
# Interface of the forward listener: this machine only. Open to the network, it would relay anyone's traffic, and reach
# every service of this machine that listens on 127.0.0.1 only (the dashboard first). A setting comes with authentication.
DEFAULT_FORWARD_HOST = "127.0.0.1"
# Interface of the reverse listeners (one per local server, whose ports are in parsers/local_server.py): this machine
# only. A listener forwards everything to its server, with no authentication: a server that runs tools would run them
# for anyone who reaches the port. Open it to the network on purpose only (`proxy start --reverse-host 0.0.0.0`).
DEFAULT_REVERSE_HOST = "127.0.0.1"
DEFAULT_DASHBOARD_PORT = 9084  # LucidIA web dashboard (`lucidia dashboard`)
# Days the raw content (bodies of the calls, entries of the logs) is kept; the records themselves stay. The collector
# purges once an hour (settings › collector › keep raw content; 0: forever).
KEEP_DAYS = 30
PURGE_EVERY = 3600.0  # seconds between two purges of the collector
DEFAULT_WEB_PORT = 9083  # mitmweb web UI, only when --web is passed to `proxy start`
DEFAULT_ADDON_PATH = Path(__file__).resolve().parent / "capture" / "mitm" / "addon.py"  # loaded by default, --no-addon to disable
#### [machine] ####
MACHINE_FILE = DATA_DIR / "machine.json"


def machine(path: Path = MACHINE_FILE) -> dict:
    """This LucidIA's machine: {id, name}. The id is made once and kept in the data folder (a deleted database keeps
    it): one LucidIA per machine, and the captures of several machines can be told apart if they are ever gathered.
    The name is the host's name now."""
    import json
    import socket
    import uuid

    try:
        made = json.loads(path.read_text())
    except (OSError, ValueError):
        made = None
    if not isinstance(made, dict) or not made.get("id"):
        made = {"id": str(uuid.uuid4())}
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(made) + "\n")
        tmp.replace(path)
    return {"id": made["id"], "name": socket.gethostname()}


#### [secure_data_dir] ####
def secure_data_dir(path: Path = DATA_DIR) -> None:
    """The data folder readable by its owner only: it holds every captured prompt, backups of the harnesses' settings
    files (keys included) and the logs. Group and other permissions removed from the folder, its files, and those of
    backups/ and flows/. Run by every `lucidia` command, which also sets umask 077: what it creates afterwards (and what
    the programs it starts create) is born private."""
    path.mkdir(parents=True, exist_ok=True)
    for folder in (path, path / "backups", path / "flows"):
        if not folder.is_dir():
            continue
        _private(folder)
        for entry in folder.iterdir():
            if entry.is_file() and not entry.is_symlink():
                _private(entry)


def _private(path: Path) -> None:
    """Remove the group and other permissions of one file or folder, the owner's kept (one the user cannot change: left
    alone)."""
    try:
        mode = path.stat().st_mode & 0o7777
        if mode & 0o077:
            path.chmod(mode & ~0o077)
    except OSError:
        pass


#### [call_cost] ####
def call_cost(call: dict) -> dict | None:
    """API price of one call in $ (pricing.py: the providers' price lists, edited in System › Prices)."""
    from .pricing import call_cost as cost  # pricing reads the provider modules: imported on call
    return cost(call)


#### [context_window] ####
def context_window(model: str | None) -> int | None:
    """Context window of a model from the providers' tables (parsers/llm: CONTEXT_WINDOWS), None when the model is
    unknown (never a guess)."""
    from .parsers.llm import CONTEXT_WINDOWS  # the parsers read this module: imported on call

    if not model:
        return None
    bare = model.split("/", 1)[-1]  # a gateway's name for it ("mistral/mistral-medium-3-5"): the provider's id after the /
    matches = [prefix for prefix in CONTEXT_WINDOWS if model.startswith(prefix) or bare.startswith(prefix)]
    return CONTEXT_WINDOWS[max(matches, key=len)] if matches else None
