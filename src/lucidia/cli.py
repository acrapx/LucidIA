# Single entry point: `lucidia status|start|stop|restart` (the background programs), `lucidia proxy`,
# `lucidia dashboard`, `lucidia relink`, `lucidia harness`, `lucidia stack`.
import os
import socket
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import click

from .config import DB_FILE, DEFAULT_ADDON_PATH, FLOWS_DIR, LABELS_DB_FILE, PURGE_EVERY, secure_data_dir
from .capture.mitm import manager
from .core import services
from .parsers.local_server import BY_ID as SERVERS, LOCAL_SERVERS


def _setting(service: str, key: str):
    """A command line default read from the settings when the command runs (core/settings.py)."""
    return lambda: services.effective(service)[key]


FROM_SETTINGS = "from the settings"  # what --help shows as the default of an option read from the settings


def _server_options(command):
    """The two ports of each local server (parsers/local_server.py) as options of `proxy start`: --reverse-port,
    --local-target-port, --ollama-port... named after their proxy option key."""
    for server in reversed(LOCAL_SERVERS):  # decorators apply bottom-up: the list reads in the order of the servers
        for key, text in ((server.target_key, f"Port {server.program} listens on."),
                          (server.port_key, f"Listening port of the reverse listener for {server.program} "
                                            f"(same interface as --reverse-host).")):
            command = click.option("--" + key.replace("_", "-"), key, type=int, default=_setting("proxy", key),
                                   show_default=FROM_SETTINGS, help=text)(command)
        if server.enabled_key:  # its listener has a switch: --litellm / --no-litellm, --ollama / --no-ollama...
            command = click.option(f"--{server.id}/--no-{server.id}", server.enabled_key, default=_setting("proxy", server.enabled_key),
                                   show_default=FROM_SETTINGS,
                                   help=f"Open the reverse listener that watches {server.program}.")(command)
    return command


@click.group()
@click.version_option(package_name="lucidia", prog_name="lucidia")
def cli():
    """LucidIA: LLM memory/context/cache observability."""
    # Every file LucidIA and the programs it starts create is its owner's only (prompts, logs, backups of settings
    # files): umask first, then what an older LucidIA left readable by others is tightened.
    os.umask(0o077)
    secure_data_dir()


#### [status / start / stop / restart] ####
SERVICE_NAMES = click.Choice([*services.SERVICES, "all"])
STATE_COLORS = {"running": "green", "unhealthy": "yellow", "dead": "red", "stopped": None}


def _since(iso: str | None) -> str:
    """'11:45 (2 h 03 min)' from an ISO date, local time."""
    if not iso:
        return ""
    started = datetime.fromisoformat(iso).astimezone()
    minutes = int((datetime.now().astimezone() - started).total_seconds() // 60)
    took = f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"
    return f"since {started:%H:%M}" + (f" on {started:%d/%m}" if started.date() != datetime.now().date() else "") + f" ({took})"


def _echo_status(s: dict) -> None:
    """One service: its state line, its checks, and on trouble the end of its log."""
    head = f"{s['name']:<10} " + click.style(f"{s['state']:<9}", fg=STATE_COLORS[s["state"]], bold=True)
    if s["pid"]:
        head += f" pid {s['pid']:<7} {_since(s['since'])}"
    click.echo(head)
    for c in s["checks"]:
        mark = {True: click.style("✓", fg="green"), False: click.style("✗", fg="red"), None: "?"}[c["ok"]]
        click.echo(f"{'':<11}{mark} {c['name']}{'  ' + c['detail'] if c['detail'] else ''}")
    if s["save_file"]:
        click.echo(f"{'':<11}saving every flow to {s['save_file']}")
    if s["note"]:
        click.echo(f"{'':<11}{s['note']}")
    if s["differs"]:
        click.echo(f"{'':<11}runs with other options than its settings ({', '.join(s['differs'])}): "
                   f"`lucidia restart {s['name']}` applies them")
    if s["state"] == "dead":
        click.echo(f"{'':<11}its process is gone; `lucidia start {s['name']}` starts it again with its settings")
    if s["tail"]:
        click.echo(f"{'':<11}end of {s['log']}:")
        for line in s["tail"]:
            click.echo(f"{'':<13}{line}")


#### [clients routed through the proxy] ####
CLIENT_COLORS = {"connected": "green", "elsewhere": "yellow", "error": "red", "unreadable": "red", "off": None,
                 "not installed": None}


def _echo_client(c: dict, done: bool = False) -> None:
    """One client: its state, the way it reaches its model (direct, lucidia, litellm, litellm+lucidia) or what was just
    done to it, and where."""
    state = click.style(f"{c['state']:<13}", fg=CLIENT_COLORS.get(c["state"]), bold=c["state"] == "connected")
    way = f"{c['path'] or '':<16}" if "path" in c else ""
    click.echo(f"{'':<11}{c['name']:<12} {state} {way}" + (c.get("done", "") if done else c.get("detail", "")))
    if done and c.get("reloaded"):
        click.echo(f"{'':<24}{c['reloaded']}")
    if done and c.get("applies") and c["state"] == "connected":
        click.echo(f"{'':<24}applies {c['applies']}")


def _echo_clients(found: list[dict], done: bool = False) -> None:
    if found:
        click.echo("harnesses" if not done else f"{'':<11}harnesses:")
        for c in found:
            _echo_client(c, done)


def _names(name: str, reverse: bool = False) -> list[str]:
    """`all`: every service, in start order (stop order with reverse)."""
    names = list(services.SERVICES) if name == "all" else [name]
    return names[::-1] if reverse else names


@cli.command("status")
@click.option("--json", "as_json", is_flag=True, default=False, help="Print the status as JSON.")
def status_cmd(as_json):
    """The state of LucidIA's background programs: proxy, collector, dashboard (also in the dashboard's top bar)."""
    import json

    found = services.status_all()
    if as_json:
        click.echo(json.dumps(found, indent=2))
        return
    for s in found:
        _echo_status(s)
    from .core import connect
    clients = connect.status_all()
    click.echo(f"harnesses  the way each reaches its model: {', '.join(connect.paths())} "
               "(`lucidia route <harness> <way>`; the proxy connects the watched ones on start)")
    for c in clients:
        _echo_client(c)
    proxy_down = found[0]["state"] not in ("running", "unhealthy")
    stuck = [c["name"] for c in clients if c["state"] in ("connected", "elsewhere") and proxy_down]
    if stuck:
        click.secho(f"{'':<11}the proxy is not running: {', '.join(stuck)} cannot reach their model. "
                    f"`lucidia start proxy`, or `lucidia disconnect all`", fg="red")


@cli.command("start")
@click.argument("name", type=SERVICE_NAMES, default="all")
def start_cmd(name):
    """Start a background program (default: all) with its settings (System › Settings, services.json).
    `lucidia proxy start` and `lucidia dashboard` take options for one run."""
    failed = False
    for n in _names(name):
        try:
            started = services.start(n)
            _echo_status(started)
            _echo_clients(started.get("clients", []), done=True)
        except services.AlreadyRunning as e:
            click.echo(f"{n:<10} {e}")
        except (services.PortBusy, manager.MitmdumpNotFound) as e:
            click.secho(f"{n:<10} not started: {e}", fg="red", err=True)
            failed = True
        except services.StartFailed as e:
            click.secho(f"{n:<10} {e}", fg="red", err=True)
            _echo_status(e.status)
            failed = True
    sys.exit(1 if failed else 0)


@cli.command("stop")
@click.argument("name", type=SERVICE_NAMES, default="all")
def stop_cmd(name):
    """Stop a background program (default: all)."""
    for n in _names(name, reverse=True):
        done = services.stop(n)
        click.echo(f"{n:<10} " + ("nothing to stop" if done is None else "was not running" if done["was"] == "stopped" else
                                   f"stopped (pid {done['pid']})" if done["was"] == "running" else
                                   f"was already gone (pid {done['pid']}): its run file is removed"))
        _echo_clients((done or {}).get("clients", []), done=True)


@cli.command("restart")
@click.argument("name", type=SERVICE_NAMES, default="all")
@click.option("--delay", default=0.0, hidden=True, help="Seconds to wait first (the dashboard restarting itself).")
def restart_cmd(name, delay):
    """Restart a background program (default: all) with its settings: options given on a command line for the run
    that stops are not kept. The harnesses routed through the proxy lose their connection for a moment."""
    time.sleep(delay)
    failed = False
    for n in _names(name):
        try:
            _echo_status(services.restart(n))
        except (services.PortBusy, manager.MitmdumpNotFound) as e:
            click.secho(f"{n:<10} not started again: {e}", fg="red", err=True)
            failed = True
        except services.StartFailed as e:
            click.secho(f"{n:<10} {e}", fg="red", err=True)
            _echo_status(e.status)
            failed = True
    sys.exit(1 if failed else 0)


#### [connect / disconnect] ####
def _client_ids(name: str) -> list[str]:
    from .core import connect
    from .clients import CONNECTORS
    if name == "all":
        return list(CONNECTORS)
    try:
        return [connect.connector(name).id]
    except KeyError as e:
        raise click.BadParameter(str(e.args[0])) from e


@cli.command("connect")
@click.argument("name", default="all")
@click.option("--via", default=None, metavar="GATEWAY",
              help="Also route it through a gateway (its id, see `lucidia route --help`): its calls go to the gateway's "
                   "listener in the proxy. Without: it keeps the route it has.")
def connect_cmd(name, via):
    """Route a harness (default: all) through the proxy: write HTTPS_PROXY and the certificate variables into the file
    it reads its environment from (what was there is put back by `disconnect`). Remembered: the proxy connects it
    again at each start, and drops the watching when it stops. `lucidia route` picks any of the four ways."""
    from .core import connect
    failed = False
    for i in _client_ids(name):
        try:
            _echo_client(connect.connect(i, route=via), done=True)
        except connect.NotConnectable as e:
            click.secho(f"{'':<11}{i:<12} not connected: {e}", fg="red", err=True)
            failed = True
    if services.status("proxy")["state"] not in ("running", "unhealthy"):
        click.secho("The proxy is not running: connected harnesses cannot reach their model until `lucidia start proxy`.",
                    fg="yellow", err=True)
    sys.exit(1 if failed else 0)


@cli.command("disconnect")
@click.argument("name", default="all")
def disconnect_cmd(name):
    """Take a harness (default: all) all the way back to its provider: put back what its file had before `connect` or
    `route`. The proxy no longer connects it when it starts."""
    from .core import connect
    for i in _client_ids(name):
        _echo_client(connect.disconnect(i), done=True)


def _ways() -> click.Choice:
    from .core import connect
    return click.Choice(connect.paths())


@cli.command("route")
@click.argument("name")
@click.argument("way", metavar="WAY", type=_ways())
@click.option("--model", default=None, help="The model it asks for through a gateway (one of its aliases) or a local "
              "server (one it has: needed there). Default: the one picked before for that way.")
def route_cmd(name, way, model):
    """Set the way a harness reaches its model: `direct` (its provider), `lucidia` (through the proxy), `<program>` (through
    that gateway or local model server, LucidIA does not see it) or `<program>+lucidia` (through the proxy, which forwards to
    it): the programs are the ones listed in WAY. What was there before is put back when it goes direct again. LucidIA
    writes an address and a model name, never a credential: the gateway's key stays in the harness's own settings."""
    from .core import connect
    from .parsers.local_server import BY_ID, GATEWAY
    ids = _client_ids(name)
    try:
        result = connect.reach(ids[0], way, model)
    except connect.NotConnectable as e:
        click.secho(f"{'':<11}{ids[0]:<12} not set: {e}", fg="red", err=True)
        sys.exit(1)
    _echo_client(result, done=True)
    route = connect.parse_path(way)[0]
    if result.get("credentials") == [] and route != connect.DIRECT and BY_ID[route].kind == GATEWAY:
        click.secho(f"{'':<24}no gateway credential in its file (names only are looked at): the gateway refuses calls it cannot "
                    f"authenticate", fg="yellow", err=True)
    if way.endswith("lucidia") and services.status("proxy")["state"] not in ("running", "unhealthy"):
        click.secho("The proxy is not running: the harness cannot reach its model until `lucidia start proxy`.", fg="yellow", err=True)


@cli.group()
def proxy():
    """Drive the mitmdump process (SaaS + local capture)."""


#### [proxy start] ####
@proxy.command("start")
@click.option("--forward/--no-forward", "forward_enabled", default=_setting("proxy", manager.FORWARD_KEY), show_default=FROM_SETTINGS,
              help="Open the forward listener (the harnesses of a provider API, through HTTPS_PROXY).")
@click.option("--forward-port", type=int, default=_setting("proxy", "forward_port"), show_default=FROM_SETTINGS,
              help="Listening port for regular mode (forward, for SaaS LLMs).")
@click.option("--reverse-host", default=_setting("proxy", "reverse_host"), show_default=FROM_SETTINGS,
              help="Interface of the reverse listeners. 0.0.0.0 opens the local servers to the network, without "
                   "authentication: their tools too (llama-server --agent).")
@_server_options
@click.option("--addon", "addon_path", default=str(DEFAULT_ADDON_PATH), show_default=True, type=click.Path(exists=True),
              help="mitmproxy addon to load (-s). Loaded by default, can be overridden with a custom addon.")
@click.option("--no-addon", is_flag=True, default=False,
              help="Disable addon loading (raw capture, no processing).")
@click.option("--web/--no-web", default=_setting("proxy", "web"), show_default=FROM_SETTINGS,
              help="Run mitmweb (web UI) instead of mitmdump (headless).")
@click.option("--web-port", type=int, default=_setting("proxy", "web_port"), show_default=FROM_SETTINGS,
              help="mitmweb web UI port (ignored without --web).")
@click.option("--save/--no-save", default=_setting("proxy", "save"), show_default=FROM_SETTINGS,
              help="Save every flow to flows/<timestamp>.mitm in the data folder (replayable offline).")
@click.option("--collect/--no-collect", default=True, show_default=True,
              help="Also read the harnesses' session logs while capturing (`harness collect --follow`).")
def proxy_start(forward_enabled, forward_port, reverse_host, addon_path, no_addon, web, web_port, save, collect, **server_ports):
    """Start mitmdump (or mitmweb with --web) with its listeners (forward, and one reverse per local server) in the
    background, and wait until it works.
    Every option defaults to the settings (System › Settings); one given here is for this run only."""
    options = {manager.FORWARD_KEY: forward_enabled, "forward_port": forward_port, "reverse_host": reverse_host, **server_ports,
               "addon": None if no_addon else addon_path, "web": web, "web_port": web_port, "save": save}
    try:
        started = services.start("proxy", options)
        _echo_status(started)
        _echo_clients(started.get("clients", []), done=True)
    except services.AlreadyRunning as e:
        click.echo(f"{e}. Run `lucidia proxy stop` first, or `lucidia restart proxy`.")
        sys.exit(1)
    except (services.PortBusy, manager.MitmdumpNotFound) as e:
        click.secho(f"Not started: {e}", fg="red", err=True)
        sys.exit(1)
    except services.StartFailed as e:
        click.secho(str(e), fg="red", err=True)
        _echo_status(e.status)
        sys.exit(1)
    if web:
        click.echo(f"Web UI: http://127.0.0.1:{web_port}")
    click.echo(f"Logs: {services.SERVICES['proxy'].log_file}")
    if collect:
        try:
            _echo_status(services.start("collector"))
        except services.AlreadyRunning:
            click.echo("Harness log collector already running.")
        except services.StartFailed as e:
            click.secho(str(e), fg="red", err=True)
            _echo_status(e.status)
    if save:
        click.secho("Warning: --save writes raw flows UNREDACTED, credentials included (Authorization, cookies, API keys).\n"
                    f"         Keep {FLOWS_DIR} out of any shared or synced location.", fg="yellow", err=True)


#### [proxy stop] ####
@proxy.command("stop")
def proxy_stop():
    """Stop the mitmdump process started by `proxy start`, and the harness log collector."""
    done = services.stop("proxy")
    click.echo("Nothing to stop." if done is None or done["was"] == "stopped" else f"Process {done['pid']} stopped."
               if done["was"] == "running" else f"Process {done['pid']} was already gone: its run file is removed.")
    _echo_clients((done or {}).get("clients", []), done=True)
    collector = services.stop("collector")
    if collector is not None:
        click.echo(f"Harness log collector {collector['pid']} stopped.")


#### [proxy status] ####
@proxy.command("status")
def proxy_status():
    """Show whether the proxy and the harness log collector are running (`lucidia status`: the dashboard too)."""
    for name in ("proxy", "collector"):
        _echo_status(services.status(name))


#### [parsers] ####
@cli.command("parsers")
@click.option("--ack", "ack", default=None, metavar="TOOL",
              help="Mark what is seen now for this tool (its id, first column) as looked at: no alert until something else shows up.")
@click.option("--db", "db_path", default=str(DB_FILE), show_default=True, type=click.Path(dir_okay=False))
def parsers_cmd(ack, db_path):
    """Are the parsers up to date: per parsed tool, the version it was checked against, the one seen now, and what it
    does not understand (an unknown entry type, field or beta). Also on every page of the dashboard (badge) and the
    stack page."""
    from .analysis import versions
    from .storage import db

    conn = db.connect(Path(db_path))
    try:
        if ack:
            if versions.acknowledge(conn, ack) is None:
                raise click.BadParameter(f"unknown tool {ack}", param_hint="--ack")
            click.echo(f"{ack}: acknowledged.")
        for item in versions.parser_status(conn)["items"]:
            seen = item["seen"]
            click.echo(f"{item['id']:<12} {item['name']:<16} checked {item['checked']['version']} ({item['checked']['on']})"
                       f" · seen {seen['version'] + ' in ' + seen['where'] if seen else 'nothing yet'}"
                       f"{'  ⚠ check ' + item['where'] if item['alert'] else ''}")
            for u in item["unknown"]:
                click.echo(f"{'':<14}{'NEW ' if u['new'] else 'known gap '}{u['kind']}: {u['name']} ×{u['count']}")
    finally:
        conn.close()


def _parser_alerts(conn) -> list[str]:
    """One line per parsed tool that calls for a look (analysis/versions.py)."""
    from .analysis import versions

    lines = []
    for item in versions.parser_status(conn)["items"]:
        if not item["alert"]:
            continue
        new = [u["name"] for u in item["unknown"] if u["new"]]
        what = [f"{item['seen']['version']} seen, parser checked against {item['checked']['version']}" if item["newer"] else "",
                f"not understood: {', '.join(new)}" if new else ""]
        lines.append(f"{item['name']}: {'; '.join(filter(None, what))}. Check {item['where']} (lucidia parsers).")
    return lines


#### [proxy env] ####
@proxy.command("env")
@click.option("--forward-port", type=int, default=_setting("proxy", "forward_port"), show_default=FROM_SETTINGS)
def proxy_env(forward_port):
    """Print the env vars to export on the harness side (the program that calls the model)."""
    for line in manager.env_lines(forward_port):
        click.echo(line)


#### [dashboard] ####
@cli.command("dashboard")
@click.option("--host", default=_setting("dashboard", "host"), show_default=FROM_SETTINGS,
              help="Bind address: 127.0.0.1, ::1 or localhost (the pages have no authentication yet).")
@click.option("--port", type=int, default=_setting("dashboard", "port"), show_default=FROM_SETTINGS)
@click.option("--db", "db_path", default=str(DB_FILE), show_default=True, type=click.Path(dir_okay=False),
              help="SQLite database to display.")
@click.option("--labels-db", "labels_path", default=str(LABELS_DB_FILE), show_default=True, type=click.Path(dir_okay=False),
              help="SQLite database of the request type labels (kept apart: clearing the data keeps them).")
def dashboard_cmd(host, port, db_path, labels_path):
    """Serve the web dashboard (foreground, Ctrl+C to stop; `lucidia start dashboard` runs it in the background)."""
    import uvicorn  # heavy imports, only needed by this command

    from .core.process import Run, now_iso, read_run, remove_run, write_run
    from .core.settings import is_loopback
    from .dashboard.app import create_app

    if not is_loopback(host):  # the pages have no authentication yet
        click.echo(f"--host {host}: 127.0.0.1, ::1 or localhost only, until the pages have authentication.", err=True)
        sys.exit(2)

    # uvicorn's own "address already in use" error is easy to miss; an old dashboard would keep serving old code.
    with socket.socket() as probe:
        if probe.connect_ex((host, port)) == 0:
            click.echo(f"Port {port} is already in use (probably an older dashboard still running). Stop it first, "
                       f"or pass --port.", err=True)
            sys.exit(1)

    # Its run file, so `lucidia status` and the top bar see it, and a restart can stop it (it then starts in the
    # background, with the settings). Not when another dashboard holds the file: this one is then a second one, left unmanaged.
    svc = services.SERVICES["dashboard"]
    held = read_run(svc.pid_file)
    managed = held is None or held.pid == os.getpid() or services.status("dashboard")["state"] in ("dead", "stopped")
    if managed:
        options = {"host": host, "port": port, "db": db_path, "labels_db": labels_path}
        same = held is not None and held.pid == os.getpid()  # started by `lucidia start dashboard`
        write_run(svc.pid_file, Run(os.getpid(), options, held.started_at if same else now_iso(),
                                    services.dashboard_command(options)))
    else:
        click.echo(f"Another dashboard is managed (pid {held.pid}): this one is not, `lucidia status` will not show it.")

    click.echo(f"Dashboard: http://{host}:{port}  (db: {db_path}, labels: {labels_path})")
    app = create_app(Path(db_path), Path(labels_path))
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning"))
    try:
        server.run()
    finally:
        if managed:
            remove_run(svc.pid_file, os.getpid())



#### [layouts] ####
@cli.command("layouts")
@click.argument("seqs", nargs=-1, type=int)
@click.option("--port", type=int, default=_setting("proxy", SERVERS["llamacpp"].target_key), show_default=FROM_SETTINGS,
              help="Port of the local model server to ask.")
@click.option("--db", "db_path", default=str(DB_FILE), show_default=True, type=click.Path(dir_okay=False, exists=True),
              help="SQLite database to update.")
def layouts_cmd(seqs, port, db_path):
    """Read the prompt of chat calls of a local server in tokens (its parts, where the cache stopped, the
    checkpoints), for calls captured before LucidIA read it after each call. SEQS: the calls (default: every chat
    call of a local server without one). The server must run the same model as when the call was made."""
    from . import bodies
    from .capture.mitm.servers.llama import read_layout
    from .parsers.llm.llama import server_props
    from .storage import db, repository

    base = f"http://127.0.0.1:{port}"
    alias = server_props(base).get("model_alias")
    if not alias:
        raise click.ClickException(f"No model server answers on {base} (/props).")
    conn = db.connect(Path(db_path))
    calls = [repository.get_llm_call(conn, s) for s in seqs] if seqs else [
        c for c in repository.list_llm_calls(conn) if c.get("vendor") == "llamacpp" and c.get("api_format") == "openai_chat"
        and repository.prompt_layout(conn, c["raw_ref"]) is None]
    done = 0
    for call in filter(None, calls):
        if call.get("model") != alias:
            click.echo(f"#{call['seq']}: made with {call.get('model')}, the server runs {alias}: skipped")
            continue
        raw = repository.get_raw_contract(conn, call["raw_ref"])
        body = bodies.decode_body(raw.request_body) if raw else None
        layout = read_layout(conn, base, call, body) if isinstance(body, dict) else None
        if layout is None:
            click.echo(f"#{call['seq']}: not read (no chat, or the server did not answer)")
            continue
        done += 1
        marks = [m["at"] for m in layout["marks"] if m["kind"] == "cache"]
        expected = (call.get("cache_read_tokens") or 0) + (call.get("tokens_in") or 0)
        click.echo(f"#{call['seq']}: {layout['tokens']} tokens (the call counted {expected}), {len(layout['parts'])} parts"
                   + (f", cache stopped at token {marks[0]}" if marks else ""))
    conn.close()
    click.echo(f"{done} prompt(s) read.")


#### [relink] ####
@cli.command("relink")
@click.option("--db", "db_path", default=str(DB_FILE), show_default=True, type=click.Path(dir_okay=False, exists=True),
              help="SQLite database to update.")
def relink_cmd(db_path):
    """Recompute the session of every stored call from its raw content, then link Remote Control sessions.
    Also fills context_window from the model table (parsers/llm: CONTEXT_WINDOWS).
    For calls captured before a parser update. Only certain links are made: calls without a session key stay unlinked."""
    import json

    from .config import context_window
    from .clients import wire_fields
    from .parsers.llm import USAGE_READERS
    from .storage import db, repository

    def as_json(body: bytes | None) -> dict:
        try:
            data = json.loads(body) if body else {}
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    conn = db.connect(Path(db_path))
    repository.forget_session_links(conn)  # recomputed from scratch below
    for seq, call, raw in repository.iter_calls_with_raw(conn):
        fields = {"context_window": call.get("context_window") or context_window(call.get("model"))}
        if raw is not None:  # what the client that sent it says about it
            fields |= wire_fields(call["endpoint"], {k.lower(): v for k, v in raw.request_headers},
                                  as_json(raw.request_body), as_json(raw.response_body))
        usage = USAGE_READERS.get(call.get("api_format"))
        if usage is not None and raw is not None and call.get("message_count") is not None:
            fields |= {k: v for k, v in usage(raw.response_body).items() if v is not None}
        if any(call.get(name) != value for name, value in fields.items()):
            repository.set_call_fields(conn, seq, fields)
    links = repository.link_remote_sessions(conn)
    by_source = conn.execute(
        "SELECT json_extract(payload, '$.session_source'), count(*) FROM events WHERE kind = 'llm' GROUP BY 1"
    ).fetchall()
    conn.close()
    counts = {source or "unlinked": n for source, n in by_source}
    click.echo("Calls by session source: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    click.echo(f"Remote sessions linked: {sum(1 for s in links.values() if s)}, ambiguous (left unlinked): "
               f"{sum(1 for s in links.values() if not s)}")


@cli.group("harness")
def client_group():
    """The harnesses (the programs that build the context sent to the model and run the loop) and their events
    (prompts, injections, tools, hooks), read from their own logs."""


#### [harness collect] ####
@client_group.command("collect")
@click.option("--all-sessions", is_flag=True, default=False,
              help="Read every session of the harnesses' logs, not only those the proxy has seen.")
@click.option("--follow", is_flag=True, default=False, help="Keep reading new lines until Ctrl+C.")
@click.option("--rebuild", is_flag=True, default=False,
              help="Delete the harness events first and read every log again (after a parser update). LLM calls are kept.")
@click.option("--interval", default=2.0, show_default=True, help="Seconds between two reads with --follow.")
@click.option("--keep-days", type=click.IntRange(0, 3650), default=None,
              help="With --follow: delete the raw content older than this many days, once an hour (records kept; 0: never).")
@click.option("--harness", "client_ids", multiple=True,
              help="Only this harness (repeatable): its id, as listed by `lucidia harness list`. Default: every harness.")
@click.option("--logs-dir", default=None, type=click.Path(file_okay=False, exists=True),
              help="Read the logs from this folder instead of the harness's own (with one --harness only).")
@click.option("--db", "db_path", default=str(DB_FILE), show_default=True, type=click.Path(dir_okay=False),
              help="SQLite database to write into.")
def harness_collect(all_sessions, follow, rebuild, interval, keep_days, client_ids, logs_dir, db_path):
    """Read the harnesses' logs into the database (secrets redacted). Only new lines are read: safe to run again.
    By default only the sessions the proxy has captured, so each event can be joined to its LLM calls."""
    import time

    from .capture.harness.collector import CollectStats, collect, collect_client
    from .parsers.harness import LAYER_SOURCES
    from .clients import CLIENTS
    from .storage import db, repository

    unknown = [c for c in client_ids if c not in CLIENTS]
    if unknown:
        raise click.BadParameter(f"unknown harness {', '.join(unknown)} (known: {', '.join(CLIENTS)})", param_hint="--harness")
    chosen = [CLIENTS[c] for c in client_ids] if client_ids else list(CLIENTS.values())
    if logs_dir and len(chosen) != 1:
        raise click.BadParameter("--logs-dir needs exactly one --harness", param_hint="--logs-dir")
    conn = db.connect(Path(db_path))
    if rebuild:
        from .capture.harness.wire import reparse

        click.echo(f"Deleted {repository.clear_harness(conn)} harness event(s), reading the logs again.")
        click.echo(f"{reparse(conn)} event(s) parsed again from the entries rebuilt from the wire.")
    warned, checked_at, beat_at, purged_at = set(), 0.0, 0.0, 0.0
    try:
        while True:
            # Alive and looping, for `lucidia status` (only when it is the collector LucidIA started).
            if follow and time.time() - beat_at >= services.BEAT_SECONDS and services.beat():
                beat_at = time.time()
            if follow and keep_days and time.time() - purged_at >= PURGE_EVERY:  # the raw content past its days
                purged_at = time.time()
                before = (datetime.now(timezone.utc) - timedelta(days=keep_days)).isoformat()
                gone = repository.purge_raw(conn, before)
                if any(gone.values()):
                    click.echo(f"Raw content older than {keep_days} days deleted: {gone['raw_flows']} call(s), "
                               f"{gone['raw_entries']} log entry(ies).")
            sessions = None if all_sessions else repository.llm_session_ids(conn)
            stats = CollectStats()
            for client in chosen:
                stats.add(collect_client(conn, client, Path(logs_dir) if logs_dir else None, sessions))
            for layer in LAYER_SOURCES:  # layers with logs of their own, on a client being read
                if layer.client in {c.id for c in chosen} and not logs_dir:
                    stats.add(collect(conn, layer.logs(None, sessions), layer.parser))
            if stats.entries or not follow:
                click.echo(f"{stats.files} file(s), {stats.entries} line(s): {stats.events} new event(s), "
                           f"{stats.ignored} ignored, {stats.unreadable} unreadable")
            # A parser that may be out of date: said once per new version or unknown name (at most every minute).
            if stats.entries and time.time() - checked_at >= 60:
                checked_at = time.time()
                for line in _parser_alerts(conn):
                    if line not in warned:
                        warned.add(line)
                        click.echo(f"WARNING: {line}", err=True)
            if not follow:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        pass
    finally:
        conn.close()


#### [harness list] ####
@client_group.command("list")
def harness_clients():
    """The harnesses whose logs LucidIA can read: id, name, the interfaces their log names, where their logs are."""
    from .clients import CLIENTS

    for client in CLIENTS.values():
        where = "no log on disk: rebuilt from its traffic by the proxy" if client.wire_log else client.logs_dir or "?"
        interfaces = ", ".join((client.knowledge.get("interfaces") or {}).values()) or "-"
        click.echo(f"{client.id}\t{client.name}\t{interfaces}\t{where}")


#### [harness plugin] ####
@client_group.group("plugin")
def harness_plugin():
    """LucidIA's plugin inside a harness: the harness then writes its own log for LucidIA from its hooks, at the
    moment things happen (each request with its system prompt and tools, each reply, each tool result). It observes
    only: what the harness sends and does is unchanged."""


def _plugins(name: str):
    from .clients import CLIENTS
    found = [c for c in CLIENTS.values() if c.plugin and name in ("all", c.id)]
    if not found:
        raise click.BadParameter(f"no plugin for {name!r}: one of " + ", ".join(c.id for c in CLIENTS.values() if c.plugin))
    return found


def _plugin_do(name: str, action: str) -> None:
    failed = False
    for client in _plugins(name):
        if not client.plugin.installed():
            click.secho(f"{client.id:<12} not on this machine", fg="yellow")
            continue
        try:
            lines = getattr(client.plugin, action)()
        except RuntimeError as e:
            click.secho(f"{client.id:<12} {e}", fg="red", err=True)
            failed = True
            continue
        for i, line in enumerate(lines):
            click.echo(f"{client.id if i == 0 else '':<12} {line}")
    if failed:
        sys.exit(1)


@harness_plugin.command("install")
@click.argument("name", default="all")
def harness_plugin_install(name):
    """Copy the plugin into the harness (default: every harness that has one) and enable it there. Run again after a
    LucidIA update: it replaces the copy."""
    _plugin_do(name, "install")


@harness_plugin.command("remove")
@click.argument("name", default="all")
def harness_plugin_remove(name):
    """Disable the plugin and delete its files. What it wrote is kept."""
    _plugin_do(name, "remove")


@harness_plugin.command("status")
@click.argument("name", default="all")
def harness_plugin_status(name):
    """Installed, enabled, up to date, what it wrote."""
    _plugin_do(name, "status")


#### [integrations] ####
@cli.group("integrations", invoke_without_command=True)
@click.pass_context
def integrations_group(ctx):
    """What LucidIA knows how to read: clients, providers, local servers, layers (also System › Integrations and
    docs/integrations/). Alone: the list, with what the database has seen of each."""
    if ctx.invoked_subcommand is not None:
        return
    from . import integrations
    from .contract.integration_contract import CATEGORIES
    from .storage import db, layers, rules as rule_db

    conn = db.connect(DB_FILE)
    rules = rule_db.connect(LABELS_DB_FILE)
    matcher = layers.LayerMatcher(layers.store.list(rules))
    rules.close()
    try:
        live = integrations.live(conn, matcher.layer)
    finally:
        conn.close()
    for category, (title, _) in CATEGORIES.items():
        cards = [i for i in integrations.all_integrations() if i.category == category]
        if not cards:
            continue
        click.secho(title, bold=True)
        for i in cards:
            seen = live[i.id]
            checked = f"checked {i.checked.get('label') or i.checked['version']}" if (i.checked or {}).get("version") else "not checked"
            times = "once" if seen["count"] == 1 else f"{seen['count']} times"
            state = f"seen {times}, last {_since(seen['last_at']).removeprefix('since ')}" if seen["count"] \
                else "detected by the stack scan" if seen["detected"] else "not seen yet"
            newer = click.style(f"  {seen['version_seen']} seen, newer", fg="yellow") if seen["newer"] else ""
            click.echo(f"  {i.name:<20} {i.status:<8} {checked:<20} {state}{newer}")


@integrations_group.command("check")
def integrations_check():
    """Is every integration described: a card for each harness, provider and server parser, complete. Exit 1 if not."""
    from . import integrations

    problems = integrations.check()
    for line in problems:
        click.secho(line, fg="red")
    click.echo(f"{len(integrations.all_integrations())} integrations, " + (f"{len(problems)} problem(s)" if problems else "all described"))
    sys.exit(1 if problems else 0)


@integrations_group.command("docs")
@click.option("--check", "only_check", is_flag=True, default=False,
              help="Only say whether docs/integrations/ matches the cards (exit 1 if not); write nothing.")
def integrations_docs(only_check):
    """Write docs/integrations/ from the integration cards: an index and one page per integration."""
    from . import integrations

    if only_check:
        stale = integrations.stale_docs()
        click.echo("docs/integrations/ is up to date" if not stale else f"out of date: {', '.join(stale)} "
                   "(lucidia integrations docs)")
        sys.exit(1 if stale else 0)
    problems = integrations.check()
    if problems:
        for line in problems:
            click.secho(line, fg="red")
        click.echo("Not written: fix the cards first (lucidia integrations check).")
        sys.exit(1)
    names = integrations.write_docs()
    click.echo(f"{len(names)} files written in {integrations.DOCS}")


@cli.group()
def stack():
    """The AI stack of this machine: runtimes, harnesses and their interfaces, MCP servers, hooks, skills... (shown on the /stack page)."""


#### [stack scan] ####
@stack.command("scan")
@click.option("--db", "db_path", default=str(DB_FILE), show_default=True, type=click.Path(dir_okay=False),
              help="SQLite database to keep the scan in (meta table: a clear of the captured data keeps it).")
def stack_scan(db_path):
    """Read the AI stack of this machine now and keep it for the stack page. Read only: config files (secrets
    masked), `--version` of known binaries, nvidia-smi, local services on 127.0.0.1 (Ollama, llama-server)."""
    import json
    from collections import Counter

    from .capture import stack as scanner
    from .storage import db, repository

    found = scanner.scan()
    conn = db.connect(Path(db_path))
    repository.set_meta(conn, scanner.META_KEY, json.dumps(found))
    conn.close()
    counts = Counter((i["family"], i["kind"]) for i in found["items"])
    click.echo(f"{len(found['items'])} items in {found['seconds']} s, kept in {db_path}")
    for (family, kind), n in sorted(counts.items()):
        click.echo(f"    {family:<12} {kind:<18} {n:>4}")
    for name, error in found["errors"].items():
        click.secho(f"Scanner {name} failed: {error}", fg="yellow", err=True)


if __name__ == "__main__":
    cli()
