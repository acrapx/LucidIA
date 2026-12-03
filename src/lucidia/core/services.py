# LucidIA's background programs: what each needs to start, how to tell it works, and status / start / stop /
# restart for the CLI (`lucidia status|start|stop|restart`) and the dashboard (/api/services), so both see the same.
#
# The options each program starts with: its settings (core/settings.py, services.json, System › Settings), over
# its defaults below. `start` and `restart` apply them; options given on the command line are for that run only.
# A run file per program (config: *_PID_FILE) holds its pid, the options it runs with and its command: the checks
# read it, and the status says when it runs with other options than the settings (a restart applies them).
import json
import os
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..capture.mitm import manager
from ..config import ADDON_MARK_FILE, COLLECTOR_BEAT_FILE, COLLECTOR_LOG_FILE, COLLECTOR_PID_FILE, DB_FILE, \
    DEFAULT_ADDON_PATH, DEFAULT_DASHBOARD_PORT, DASHBOARD_LOG_FILE, DASHBOARD_PID_FILE, KEEP_DAYS, LABELS_DB_FILE, LOG_FILE, \
    PID_FILE
from ..parsers import local_server
from ..parsers.local_server import LOCAL_SERVERS
from . import settings
from .process import Run, alive, command_args, listening, log_tail, now_iso, read_run, remove_run, spawn, terminate, \
    write_run

BEAT_SECONDS = 10.0  # the collector rewrites its beat this often
BEAT_LATE = 30.0  # older than this: the collector is stuck (or gone)
START_WAIT = 10.0  # seconds a start waits for the program to work before saying it does not


class AlreadyRunning(Exception):
    pass


class PortBusy(Exception):
    pass


class StartFailed(Exception):
    def __init__(self, message: str, status: dict):
        super().__init__(message)
        self.status = status


def _bin(name: str) -> str:
    """A program of the project venv (the one running now), not of PATH."""
    return str(Path(sys.executable).parent / name)


def _names(args: list[str]) -> list[str]:
    """File names of a command's arguments: /venv/bin/lucidia -> lucidia."""
    return [Path(a).name for a in args]


def _check(name: str, ok: bool | None, detail: str = "") -> dict:
    """One health check: ok True (works), False (does not), None (cannot be told)."""
    return {"name": name, "ok": ok, "detail": detail}


#### [proxy] ####
def _proxy_health(run: Run, options: dict) -> list[dict]:
    host, fwd = options["reverse_host"], options["forward_port"]
    checks = [_check(f"forward :{fwd}", listening("127.0.0.1", fwd))] if manager.forward_on(options) else []
    for n, server in enumerate(LOCAL_SERVERS):
        if not local_server.enabled(server, options):  # a listener turned off is not there to check
            continue
        if n == 0 or server.port_key in (run.options or {}):  # a proxy started before a server had its listener has none
            port = options[server.port_key]
            checks.append(_check(f"{'reverse' if n == 0 else server.id} {host}:{port}", listening(host, port)))
        elif server.kind == "gateway":  # same, said: the listener of a gateway is new, a restart opens it
            checks.append(_check(f"{server.id} listener", None, "not in this run: restart the proxy to open it"))
    if not options["addon"]:
        checks.append(_check("addon", None, "started without the capture addon (--no-addon): nothing is stored"))
    elif Path(options["addon"]).resolve() != DEFAULT_ADDON_PATH.resolve():
        checks.append(_check("addon", None, f"custom addon {options['addon']}: not checked"))
    else:
        mark = read_run(ADDON_MARK_FILE)
        if mark is not None and mark.pid == run.pid:
            checks.append(_check("addon", True, "capture addon loaded"))
        elif run.options is None:  # started by an older LucidIA, whose addon left no mark
            checks.append(_check("addon", None, "not checked: started before this check existed (restart it once)"))
        else:
            checks.append(_check("addon", False, "capture addon not loaded (yet): see the log"))
    return checks


#### [collector] ####
def _collector_health(run: Run, options: dict) -> list[dict]:
    late = max(BEAT_LATE, 3 * float(options.get("interval") or 0))  # it beats once per read at most
    beat = read_run(COLLECTOR_BEAT_FILE)
    if beat is None or beat.pid != run.pid:
        if run.options is None:
            return [_check("beat", None, "not checked: started before this check existed (restart it once)")]
        return [_check("beat", False, "no beat yet")]
    age = time.time() - COLLECTOR_BEAT_FILE.stat().st_mtime
    return [_check("beat", age < late, f"{age:.0f} s ago" if age < late else f"none for {age:.0f} s: stuck?")]


def beat() -> bool:
    """Called by the collector's loop: it is alive and looping. Only the collector of the run file writes it (a second
    one run by hand never passes for the managed one). True when written."""
    run = read_run(COLLECTOR_PID_FILE)
    if run is None or run.pid != os.getpid():
        return False
    COLLECTOR_BEAT_FILE.write_text(str(os.getpid()))
    return True


#### [dashboard] ####
def _dashboard_health(run: Run, options: dict) -> list[dict]:
    if run.pid == os.getpid():  # asked by the dashboard itself
        return [_check("http", True, f"answers on :{options['port']}")]
    host = "127.0.0.1" if options["host"] in ("", "0.0.0.0") else options["host"]
    try:
        with urllib.request.urlopen(f"http://{host}:{options['port']}/api/health", timeout=1.5) as res:
            pid = json.loads(res.read()).get("pid")
    except (OSError, ValueError):
        return [_check("http", False, f"no answer on :{options['port']}")]
    if pid != run.pid:
        return [_check("http", False, f"another dashboard (pid {pid}) answers on :{options['port']}")]
    return [_check("http", True, f"answers on :{options['port']}")]


def dashboard_command(options: dict) -> list[str]:
    return [_bin("lucidia"), "dashboard", "--host", options["host"], "--port", str(options["port"]),
            "--db", options["db"], "--labels-db", options["labels_db"]]


#### [Service] ####
@dataclass
class Service:
    name: str
    title: str  # what it does, one line
    pid_file: Path
    log_file: Path
    defaults: dict
    command: Callable[[dict], list[str]]  # options -> command line
    program: Callable[[list[str]], bool]  # file names of a command's arguments -> is it this program (not a reused pid)
    health: Callable[[Run, dict], list[dict]]
    ports: Callable[[dict], list[tuple[str, int]]]  # where it listens: must be free before a start
    stop_timeout: float = 5.0


SERVICES: dict[str, Service] = {s.name: s for s in (
    Service("proxy", "captures every call to a model (mitmdump + capture addon)", PID_FILE, LOG_FILE,
            manager.DEFAULTS, manager.command,
            lambda t: "mitmdump" in t or "mitmweb" in t, _proxy_health,
            lambda o: [*([("127.0.0.1", o["forward_port"])] if manager.forward_on(o) else []),
                       *((o["reverse_host"], o[s.port_key]) for s in LOCAL_SERVERS if local_server.enabled(s, o))]),
    Service("collector", "reads the clients' own logs into the database", COLLECTOR_PID_FILE, COLLECTOR_LOG_FILE,
            {"interval": 2.0, "keep_days": KEEP_DAYS},
            lambda o: [_bin("lucidia"), "harness", "collect", "--follow", "--interval", str(o["interval"]),
                       "--keep-days", str(o.get("keep_days", KEEP_DAYS))],
            # "harness": the former name of the command, still running in a collector started before the rename
            lambda t: ("client" in t or "harness" in t) and "collect" in t, _collector_health, lambda o: []),
    Service("dashboard", "the web pages", DASHBOARD_PID_FILE, DASHBOARD_LOG_FILE,
            {"host": "127.0.0.1", "port": DEFAULT_DASHBOARD_PORT, "db": str(DB_FILE), "labels_db": str(LABELS_DB_FILE)},
            dashboard_command, lambda t: "dashboard" in t and any("lucidia" in x for x in t), _dashboard_health,
            lambda o: [(o["host"], o["port"])], stop_timeout=8.0),
)}


def _service(name: str) -> Service:
    if name not in SERVICES:
        raise KeyError(f"unknown service {name} (known: {', '.join(SERVICES)})")
    return SERVICES[name]


def _is_ours(svc: Service, pid: int) -> bool:
    """Alive and still this program: a pid the system gave to another program since counts as gone."""
    if not alive(pid):
        return False
    args = command_args(pid)
    return args is not None and svc.program(_names(args))


#### [status] ####
def status(name: str) -> dict:
    """state: running (works), unhealthy (there but a check fails), dead (run file left, process gone), stopped."""
    svc = _service(name)
    run = read_run(svc.pid_file)
    out = {"name": name, "title": svc.title, "state": "stopped", "pid": None, "since": None, "options": None,
           "checks": [], "log": str(svc.log_file), "tail": [], "note": None, "save_file": None, "differs": []}
    if run is None:
        busy = [f"{h}:{p}" for h, p in svc.ports(svc.defaults) if listening(h, p)]
        if busy:  # something there that LucidIA did not start: a start would fail on it
            out["note"] = (f"{', '.join(busy)} already answer{'s' if len(busy) == 1 else ''}: started by hand or by an "
                           f"older LucidIA")
        return out
    options = {**svc.defaults, **(run.options or {})}
    out |= {"pid": run.pid, "since": run.started_at, "options": options, "save_file": manager.save_file(run.argv)}
    if not _is_ours(svc, run.pid):
        out |= {"state": "dead", "tail": log_tail(svc.log_file)}
        return out
    out["checks"] = svc.health(run, options)
    wanted = effective(name)  # the settings: what a restart would apply
    # an option the run predates counts as its default; a secret is not an option the service runs with
    out["differs"] = [f["key"] for f in settings.FIELDS[name] if f["type"] != "secret"
                      and options.get(f["key"], svc.defaults.get(f["key"])) != wanted[f["key"]]]
    if any(c["ok"] is False for c in out["checks"]):
        out |= {"state": "unhealthy", "tail": log_tail(svc.log_file)}
    else:
        out["state"] = "running"
    return out


def status_all() -> list[dict]:
    return [status(name) for name in SERVICES]


#### [start] ####
def start(name: str, options: dict | None = None, wait: float = START_WAIT, clients: bool = True) -> dict:
    """Start a service in the background and wait until it works, with its settings (`options`: for this run only,
    over them). The proxy then connects the clients that want it (core/connect.py: "clients" in the result). Raise
    AlreadyRunning, PortBusy, manager.MitmdumpNotFound, StartFailed."""
    svc = _service(name)
    run = read_run(svc.pid_file)
    if run is not None and _is_ours(svc, run.pid):
        raise AlreadyRunning(f"{name} already running (pid {run.pid})")
    options = {**effective(name), **(options or {})}
    busy = [f"{h}:{p}" for h, p in svc.ports(options) if listening(h, p)]
    if busy:
        raise PortBusy(f"{', '.join(busy)} already in use: another program listens there (`lucidia status`)")
    argv = svc.command(options)
    pid = spawn(argv, svc.log_file)
    write_run(svc.pid_file, Run(pid, options, now_iso(), argv))
    deadline = time.monotonic() + wait
    while True:
        current = status(name)
        if current["state"] == "running" and all(c["ok"] is not False for c in current["checks"]):
            if name == "proxy" and clients:
                from . import connect
                current["clients"] = connect.connect_wanted()
            return current
        if current["state"] == "dead":
            raise StartFailed(f"{name} exited at start: see {svc.log_file}", current)
        if time.monotonic() >= deadline:
            raise StartFailed(f"{name} started (pid {pid}) but does not work after {wait:.0f} s: see {svc.log_file}",
                              current)
        time.sleep(0.25)


#### [stop] ####
def stop(name: str, clients: bool = True) -> dict | None:
    """Stop a service and delete its run file. None when there was nothing to stop. The proxy first disconnects the
    clients (core/connect.py: "clients" in the result), so none is left pointing at it."""
    svc = _service(name)
    undone = []
    if name == "proxy" and clients:
        from . import connect
        undone = connect.disconnect_all()
    run = read_run(svc.pid_file)
    if run is None:
        return {"name": name, "pid": None, "was": "stopped", "clients": undone} if undone else None
    was = "running" if _is_ours(svc, run.pid) else "dead"
    if was == "running":
        terminate(run.pid, svc.stop_timeout)
    remove_run(svc.pid_file)
    return {"name": name, "pid": run.pid, "was": was, "clients": undone}


#### [restart] ####
def restart(name: str, wait: float = START_WAIT) -> dict:
    """Stop, then start with the settings (options given on a command line for the previous run are not kept). A
    port of the settings taken by another program: PortBusy before anything is stopped."""
    check_ports(name)
    stop(name, clients=False)  # the clients stay connected: the proxy is back in a moment (on a new port: rewritten)
    return start(name, None, wait)


def check_ports(name: str) -> None:
    """Raise PortBusy when a port the settings give this service is taken by another program (the ports its running
    instance holds do not count: a restart frees them)."""
    svc = _service(name)
    run = read_run(svc.pid_file)
    held = {p for _, p in svc.ports({**svc.defaults, **(run.options or {})})} if run is not None and _is_ours(svc, run.pid) \
        else set()  # by port: the same port on another interface is still its own
    busy = [f"{h}:{p}" for h, p in svc.ports(effective(name)) if p not in held and listening(h, p)]
    if busy:
        raise PortBusy(f"{', '.join(busy)} already in use by another program: change the settings, or stop it")


#### [settings] ####
def effective(name: str) -> dict:
    """The options a start gives a service: its settings over its defaults."""
    return {**_service(name).defaults, **settings.saved(name)}


def save_settings(name: str, values: dict) -> dict:
    """Check, then write the settings of one service (only what differs from its defaults). Raise settings.Invalid.
    Return its settings."""
    svc = _service(name)
    others = {other: effective(other) for other in SERVICES if other != name}
    checked = settings.validate(name, values, svc.defaults, others)
    settings.save(name, checked, svc.defaults)
    return effective(name)


def settings_view(name: str) -> dict:
    """What System › Settings shows of one service: each field with its value and default."""
    svc, values = _service(name), effective(name)
    # a secret is never sent: the page sees whether one is set
    field = lambda f: ({**f, "value": "", "default": "", "set": bool(settings.secret(f["key"]))} if f["type"] == "secret"
                       else {**f, "value": values[f["key"]], "default": svc.defaults[f["key"]]})
    return {"name": name, "title": svc.title,
            "fields": [field(f) for f in settings.FIELDS[name]],
            "saved": settings.saved(name), "exposed": settings.exposed(name, values)}


def restart_later(name: str, delay: float = 0.5) -> int:
    """Restart from a separate process, after `delay` seconds: how the dashboard restarts itself (it answers the
    request first; the helper outlives it). Return the helper's pid."""
    svc = _service(name)
    return spawn([_bin("lucidia"), "restart", name, "--delay", str(delay)], svc.log_file)


def mark_addon() -> None:
    """Called by the capture addon once mitmdump is up: the addon is loaded in this process."""
    ADDON_MARK_FILE.parent.mkdir(parents=True, exist_ok=True)
    ADDON_MARK_FILE.write_text(str(os.getpid()))
