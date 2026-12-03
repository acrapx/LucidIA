# Route clients through the proxy (forward mode) by writing their environment, and undo it. Each client declares where
# it reads its environment (clients/<client>/connect.py, listed in clients.CONNECTORS); this module writes the same
# variables for all of them:
#   HTTPS_PROXY        its HTTPS goes through the proxy's forward port
#   NO_PROXY           except this machine (local servers, a client's own background service)
#   NODE_EXTRA_CA_CERTS  Node programs add the proxy's certificate authority to the ones they trust
#   SSL_CERT_FILE, REQUESTS_CA_BUNDLE, CURL_CA_BUNDLE, GIT_SSL_CAINFO
#                      everything else (Python, curl, git) trusts a bundle: this machine's authorities + the proxy's.
#                      The programs a client runs (its tools, its hooks) inherit its environment: with the proxy alone
#                      they would fail on every HTTPS site; with the bundle, a connection through the proxy and a
#                      direct one both work.
# What was there before is remembered (connections.json in the data folder) and put back on disconnect; a value
# changed by hand since is left alone. The file is saved first (backups/ in the data folder).
# The proxy connects the clients that want it when it starts, and drops the watching of them all when it stops
# (core/services.py), so a client is never left pointing at a stopped proxy. A machine that went down with the proxy
# running leaves them connected: `lucidia status` says so, `lucidia start proxy` or `lucidia disconnect` fixes it.
#
# The ways to reach the model (PATHS), from two choices that do not depend on each other: the route (straight to the
# provider, or through a program behind a listener: a gateway such as LiteLLM, or a local model server such as Ollama)
# and whether LucidIA watches (through its proxy).
#   direct           client -> provider                     nothing written
#   lucidia          client -> proxy -> provider            the variables above
#   litellm          client -> gateway -> provider          the client's address variable, to the gateway
#   litellm+lucidia  client -> proxy -> gateway -> provider the variables above, and the address variable to the gateway's
#                                                           listener in the proxy (plain HTTP: the proxy forwards to the gateway)
#   ollama           client -> local server                 the same, to a local model server: the model runs here
#   ollama+lucidia   client -> proxy -> local server
# Through a program, a model can be picked (the client's model variables): a local server only knows its own models, so
# one is needed there; a gateway knows its aliases, and without one the client asks for its usual models.
# The route is the client's own (it stays when the proxy stops); watching is what the proxy gives and takes back.
# LucidIA writes an address and a model name, never a credential: the gateway's key stays where the client keeps it.
import json
import os
import re
import shutil
import ssl
from pathlib import Path

from ..capture.mitm import manager
from ..config import DATA_DIR
from ..contract.connect_contract import FORMATS, Connector
from ..parsers import local_server
from .process import now_iso

STATE_FILE = DATA_DIR / "connections.json"
BACKUP_DIR = DATA_DIR / "backups"
BUNDLE_FILE = DATA_DIR / "ca-bundle.pem"
LOCAL = "localhost,127.0.0.1,::1"
KEEP_BACKUPS = 10  # per client


class NotConnectable(Exception):
    """The harness is not on this machine, or the proxy's certificate authority does not exist yet."""


def proxy_ca() -> Path:
    """The proxy's certificate authority (public part), made by mitmproxy at its first start."""
    return Path.home() / ".mitmproxy" / "mitmproxy-ca-cert.pem"


def _system_ca() -> Path | None:
    """This machine's bundle of trusted authorities."""
    found = ssl.get_default_verify_paths().cafile
    for p in [found, "/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/cert.pem"]:
        if p and Path(p).is_file():
            return Path(p)
    return None


#### [bundle] ####
def bundle() -> Path:
    """Write the bundle (this machine's authorities + the proxy's), again at each connect: it follows their updates."""
    ca = proxy_ca()
    if not ca.is_file():
        raise NotConnectable(f"{ca} does not exist yet: start the proxy once (`lucidia start proxy`), it creates it")
    system = _system_ca()
    parts = ([system.read_text()] if system else []) + [ca.read_text()]
    BUNDLE_FILE.parent.mkdir(parents=True, exist_ok=True)
    BUNDLE_FILE.write_text("\n".join(p.rstrip("\n") for p in parts) + "\n")
    return BUNDLE_FILE


def options() -> dict:
    """The options of the proxy a client is routed through: the running one's (its ports, its listeners), over the
    settings for what a proxy started by an older LucidIA does not say."""
    from . import services
    st = services.status("proxy")
    running = services.read_run(services.PID_FILE) if st["state"] in ("running", "unhealthy") else None
    return {**services.effective("proxy"), **((running.options if running else None) or {})}


def variables(port: int) -> dict[str, str]:
    """What a connected client has in its environment."""
    ca, ca_bundle = str(proxy_ca()), str(BUNDLE_FILE)
    return {"HTTPS_PROXY": f"http://127.0.0.1:{port}", "NO_PROXY": LOCAL, "NODE_EXTRA_CA_CERTS": ca,
            "SSL_CERT_FILE": ca_bundle, "REQUESTS_CA_BUNDLE": ca_bundle, "CURL_CA_BUNDLE": ca_bundle,
            "GIT_SSL_CAINFO": ca_bundle}


#### [paths] ####
DIRECT, WATCHED = "direct", "lucidia"
JOIN = "+"


def path_of(route: str, watched: bool) -> str:
    """The way to reach the model: direct, lucidia, <gateway>, <gateway>+lucidia."""
    if route == DIRECT:
        return WATCHED if watched else DIRECT
    return f"{route}{JOIN}{WATCHED}" if watched else route


def parse_path(path: str) -> tuple[str, bool]:
    """(route, watched) of a way to reach the model: "litellm+lucidia" -> ("litellm", True). ValueError when it is none."""
    if path == DIRECT:
        return DIRECT, False
    if path == WATCHED:
        return DIRECT, True
    route, joined, rest = path.partition(JOIN)
    if route in local_server.BY_ID and (not joined and not rest or joined and rest == WATCHED):
        return route, bool(joined)
    known = ", ".join(paths())
    raise ValueError(f"unknown way to reach the model: {path!r} (one of {known})")


ROUTED = (*local_server.GATEWAYS, *local_server.SERVERS)  # the programs a route goes through, in the pages' order


def paths() -> list[str]:
    """Every way, in the order the pages show them: direct, lucidia, then each gateway and each local server, alone and
    watched."""
    return [DIRECT, WATCHED] + [p for s in ROUTED for p in (s.id, f"{s.id}{JOIN}{WATCHED}")]


def gateway_url(gateway: str, watched: bool, opts: dict) -> str:
    """The address a client is given for a gateway: the gateway itself, or (watched) its listener in the proxy."""
    s = local_server.BY_ID[gateway]
    host = str(opts.get("reverse_host") or "127.0.0.1")
    host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    return f"http://{host}:{opts[s.port_key]}" if watched else local_server.target_url(s, opts)


def target(c: Connector, route: str, watched: bool, opts: dict, model: str | None = None) -> dict[str, str]:
    """Every variable LucidIA writes into a client's file for a way to reach its model ({} when direct). Through a
    program with the forward listener off: its address only, the rest of its traffic goes its own way. `model`: the
    model it asks for through that program, in each of its model variables."""
    out = variables(int(opts["forward_port"])) if watched and manager.forward_on(opts) else {}
    if route != DIRECT:
        out[c.gateways[route]] = gateway_url(route, watched, opts)
        if model:
            out |= {v: model for v in c.model_vars}
    return out


#### [files] ####
# Read and write the variables of a client's file, whatever its format. A write keeps the file's mode (a .env holds
# secrets) and goes through a temporary file, so the client never reads it half written.
DOTENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")
DOTENV_MARK = "# Routed through LucidIA's proxy: `lucidia disconnect` removes these lines."


def _key(line: str) -> str | None:
    m = DOTENV_LINE.match(line)
    return m[1] if m and not line.lstrip().startswith("#") else None


def _quote(v: str) -> str:
    return f'"{v}"' if re.search(r"[\s#'\"$]", v) else v


def _unquote(v: str) -> str:
    return v[1:-1] if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'" else v


def read(path: Path, fmt: str) -> dict[str, str]:
    if not path.is_file():
        return {}
    text = path.read_text()
    if fmt == "json-env":
        env = (json.loads(text) if text.strip() else {}).get("env") or {}
        return {k: str(v) for k, v in env.items()}
    found = {}
    for line in text.splitlines():
        if key := _key(line):
            found[key] = _unquote(DOTENV_LINE.match(line)[2])  # the last one wins, as when it is loaded
    return found


def _write_text(path: Path, text: str) -> None:
    path = path.resolve()
    mode = path.stat().st_mode & 0o7777 if path.exists() else 0o600
    tmp = path.with_name(f".{path.name}.lucidia-tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def write(path: Path, fmt: str, values: dict[str, str | None]) -> None:
    """Set each variable of `values`, or remove it when its value is None; nothing else of the file changes."""
    text = path.read_text() if path.is_file() else ""
    if fmt == "json-env":
        data = json.loads(text) if text.strip() else {}
        env = data.setdefault("env", {})
        for k, v in values.items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = v
        _write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        return
    out, done = [], set()
    for line in text.splitlines():
        key = _key(line)
        if key in values:
            if values[key] is not None and key not in done:
                export = "export " if line.lstrip().startswith("export") else ""
                out.append(f"{export}{key}={_quote(values[key])}")  # in place of its first line, `export` kept
            done.add(key)  # later lines of the same key go: one value only
            continue
        out.append(line)
    new = [f"{k}={_quote(v)}" for k, v in values.items() if v is not None and k not in done]
    if new:
        if DOTENV_MARK not in out:
            out += ([""] if out and out[-1].strip() else []) + [DOTENV_MARK]
        out += new
    if DOTENV_MARK in out and not any(_key(line) for line in out[out.index(DOTENV_MARK) + 1:]):
        i = out.index(DOTENV_MARK)  # nothing left below it: the mark goes, with the blank line before it
        del out[i]
        if i > 0 and not out[i - 1].strip():
            del out[i - 1]
    _write_text(path, "\n".join(out) + ("\n" if out else ""))


def _backup(c: Connector) -> str | None:
    path = c.file()
    if not path.is_file():
        return None
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    dest = BACKUP_DIR / f"{c.id}-{now_iso().replace(':', '').replace('-', '')[:15]}-{path.name}"
    shutil.copy2(path.resolve(), dest)
    dest.chmod(0o600)  # copy2 copies the original's mode: a settings file readable by others may hold keys
    for old in sorted(BACKUP_DIR.glob(f"{c.id}-*"))[:-KEEP_BACKUPS]:
        old.unlink()  # the most recent ones are enough
    return str(dest)


#### [state] ####
def _load() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def written() -> dict[str, dict]:
    """The clients whose file holds LucidIA's values now: {client id: what was written, when, its backup}."""
    return dict(_load().get("clients") or {})


def _save(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n")


def _connectors() -> dict[str, Connector]:
    from ..clients import CONNECTORS
    return CONNECTORS


def connector(client_id: str) -> Connector:
    found = _connectors().get(client_id.replace("-", "_"))
    if not found:
        raise KeyError(f"unknown client: {client_id} (known: {', '.join(_connectors())})")
    return found


def wanted() -> list[str]:
    """The clients the proxy connects when it starts: those connected by hand since, else every installed one."""
    saved = _load().get("wanted")
    return saved if isinstance(saved, list) else [c.id for c in _connectors().values() if c.installed()]


def _set_wanted(client_id: str, on: bool) -> None:
    state = _load()
    current = set(wanted())
    (current.add if on else current.discard)(client_id)
    state["wanted"] = sorted(current)
    _save(state)


#### [route] ####
def routes() -> dict[str, str]:
    """The route of each client that has one (the others go straight to their provider): {client id: gateway id}."""
    saved = _load().get("routes")
    return {k: v for k, v in saved.items() if isinstance(v, str)} if isinstance(saved, dict) else {}


def route_of(client_id: str) -> str:
    return routes().get(client_id, DIRECT)


def models() -> dict[str, str]:
    """The model picked for each client routed through a program: {client id: model}."""
    saved = _load().get("models")
    return {k: v for k, v in saved.items() if isinstance(v, str)} if isinstance(saved, dict) else {}


def _set_route(client_id: str, route: str, model: str | None = None) -> None:
    state = _load()
    found, picked = routes(), models()
    if route == DIRECT:
        found.pop(client_id, None)
    else:
        found[client_id] = route
    if route != DIRECT and model:
        picked[client_id] = model
    else:
        picked.pop(client_id, None)
    state["routes"], state["models"] = found, picked
    _save(state)


def gateways_of(c: Connector, opts: dict) -> list[dict]:
    """The programs a route goes through (gateways, local servers), as a client can use them: whether it can be routed
    through each (and why not), whether the proxy opens its listener, the variable that carries its address, the
    addresses, and whether a model must be picked (a local server: it only knows its own)."""
    out = []
    for s in ROUTED:
        supported = s.id in c.gateways
        out.append({"id": s.id, "name": s.name, "kind": s.kind, "supported": supported, "listener": local_server.enabled(s, opts),
                    "needs_model": s.kind == local_server.SERVER, "picks_model": bool(c.model_vars),
                    "why": None if supported else (c.gateway_note or f"{c.name} cannot be routed through {s.name} yet"),
                    "variable": c.gateways.get(s.id), "watched_url": gateway_url(s.id, True, opts),
                    "direct_url": gateway_url(s.id, False, opts)})
    return out


#### [status] ####
def status(client_id: str, opts: dict | None = None) -> dict:
    """One client: installed, connected (watched: its calls reach this proxy), elsewhere (another proxy or port, or an
    address LucidIA did not write), changed (by hand since), or off (not watched). `path`: the way its file makes it
    reach its model (PATHS: direct, lucidia, litellm, litellm+lucidia), `want`: the one it is set to, `route`: its gateway."""
    c = connector(client_id)
    opts = opts or options()
    port = int(opts["forward_port"])
    file = c.file()
    route, is_wanted = route_of(c.id), c.id in wanted()
    out = {"id": c.id, "name": c.name, "file": str(file), "format": FORMATS[c.format], "applies": c.applies,
           "wanted": is_wanted, "route": route, "want": path_of(route, is_wanted), "path": None,
           "gateways": gateways_of(c, opts), "credentials": [], "model": None, "picked": models().get(c.id)}
    if not c.installed():
        return {**out, "state": "not installed", "detail": f"{file.parent} not found"}
    try:
        current = read(file, c.format)
    except (OSError, ValueError) as e:
        return {**out, "state": "unreadable", "detail": str(e)}
    mine = _load().get("clients", {}).get(c.id)
    watched = all(current.get(k) == v for k, v in variables(port).items())
    # Where its address variables point: a program (not watched), its listener in the proxy (watched), or elsewhere.
    # Several programs may share one variable (one API address): its value says which.
    via, through_listener, odd = DIRECT, False, None
    for variable in dict.fromkeys(c.gateways.values()):
        value = current.get(variable)
        if value is None:
            continue
        found = next(((g, w) for g, v in c.gateways.items() if v == variable for w in (True, False)
                      if value == gateway_url(g, w, opts)), None)
        if found:
            via, through_listener = found
        elif mine and mine["set"].get(variable) == value:
            odd = f"set by LucidIA for {value}, the proxy listens elsewhere now: connect again"
        else:
            odd = f"{variable}={value}, not set by LucidIA"
    observed = watched if via == DIRECT else through_listener
    out |= {"path": path_of(via, observed),
            "credentials": [n for n in c.gateway_auth if current.get(n)] if via != DIRECT else [],
            "model": current.get(c.model_vars[0]) if via != DIRECT and c.model_vars else None}
    if odd:
        return {**out, "state": "elsewhere", "detail": odd}
    if observed:
        detail = f"through 127.0.0.1:{port}" if via == DIRECT else \
            f"through {local_server.BY_ID[via].name}, watched on :{opts[local_server.BY_ID[via].port_key]}"
        if via != DIRECT and not watched:
            detail += "; the rest of its traffic is not watched"
        return {**out, "state": "connected", "detail": detail}
    if mine and any(current.get(k) == v for k, v in mine["set"].items() if k in variables(port)):
        stale = current.get("HTTPS_PROXY")
        return {**out, "state": "elsewhere", "detail": f"set by LucidIA for {stale}, the proxy is now on {port}: connect again"}
    if current.get("HTTPS_PROXY") and via == DIRECT:
        return {**out, "state": "elsewhere", "detail": f"HTTPS_PROXY={current['HTTPS_PROXY']}, not set by LucidIA"}
    if via != DIRECT:
        name = local_server.BY_ID[via].name
        return {**out, "state": "off", "detail": f"goes to {name} on its own port: LucidIA does not see its calls"}
    return {**out, "state": "off", "detail": ""}


def status_all() -> list[dict]:
    opts = options()
    return [status(i, opts) for i in _connectors()]


#### [apply] ####
def apply(client_id: str, route: str, watched: bool, remember: bool = True, model: str | None = None) -> dict:
    """Bring a client's file to one way of reaching its model: the variables of `target` written (what was there before
    is kept to be put back), those LucidIA wrote for the way it was in before and this one does not need put back (a
    variable changed by hand since is left alone), then made to apply when the client says how.
    `remember`: also the client's own choice, kept across the proxy's stops and starts (the route, its model, and
    whether it wants to be watched). `model`: the model it asks for through a program; None keeps the one picked before
    for that same route. Raise NotConnectable."""
    c = connector(client_id)
    opts = options()
    if not c.installed():
        raise NotConnectable(f"{c.name} is not on this machine ({c.file().parent} not found)")
    if model is None and route != DIRECT and route == route_of(c.id):
        model = models().get(c.id)
    if route != DIRECT:
        gateway = local_server.BY_ID.get(route)
        if gateway is None or route not in c.gateways:
            raise NotConnectable(c.gateway_note or f"{c.name} cannot be routed through {route}")
        if gateway.kind == local_server.SERVER and not model:
            raise NotConnectable(f"pick a model {gateway.name} has: {c.name} would ask it for its usual models, "
                                 f"which {gateway.name} does not know")
        if watched and not local_server.enabled(gateway, opts):
            raise NotConnectable(f"the {gateway.name} listener is off in the settings (Services, proxy): turn it on, "
                                 f"or reach {gateway.name} without LucidIA")
    elif watched and not manager.forward_on(opts):
        raise NotConnectable("the forward listener is off in the settings (Services, proxy): turn it on, "
                             "or reach the provider without LucidIA")
    if remember:
        _set_wanted(c.id, watched)
        _set_route(c.id, route, model)
    if watched and manager.forward_on(opts):
        bundle()
    file, expected = c.file(), target(c, route, watched, opts, model)
    current = read(file, c.format)
    state = _load()
    record = state.setdefault("clients", {}).get(c.id) or {"previous": {}, "set": {}}
    changes, kept = {k: v for k, v in expected.items() if current.get(k) != v}, []
    for k in changes:
        if k not in record["previous"]:
            record["previous"][k] = current.get(k)  # None: it was not there
    for k, v in record["set"].items():
        if k in expected:
            continue
        if current.get(k) == v:
            changes[k] = record["previous"].get(k)  # no longer needed: put back what was there
        elif k in current:
            kept.append(k)  # changed by hand since: not ours any more
        record["previous"].pop(k, None)
    was = bool(record["set"])
    if not changes:
        if not expected:
            state["clients"].pop(c.id, None)
        _save(state)
        done = "already so" if expected else ("already direct" if was else "nothing to undo: LucidIA did not connect it")
        return {**status(c.id), "done": done, "kept": kept, "reloaded": None}
    record["set"] = expected
    record["file"], record["at"] = str(file), now_iso()
    record["backup"] = _backup(c)
    if expected:
        state["clients"][c.id] = record
    else:
        state["clients"].pop(c.id, None)  # everything put back: nothing of LucidIA left in the file
    write(file, c.format, changes)
    _save(state)
    reloaded = c.reload() if c.reload else None
    way = path_of(route, watched) + (f" ({model})" if model and route != DIRECT and c.model_vars else "")
    done = (f"{way}: {len(changes)} variables changed in {file}" if expected else
            f"direct: {len(changes)} variables put back in {file}") + (f"; kept (changed by hand): {', '.join(kept)}" if kept else "")
    return {**status(c.id), "done": done, "kept": kept, "reloaded": reloaded}


#### [connect] ####
def connect(client_id: str, remember: bool = True, route: str | None = None) -> dict:
    """Watch a client: write the variables into its file (what was there before is kept to be put back), then make it
    apply when the client says how. It keeps its route, or takes `route` (a gateway). Raise NotConnectable."""
    return apply(client_id, route if route is not None else route_of(connector(client_id).id), True, remember)


def disconnect(client_id: str, forget: bool = True) -> dict:
    """Stop watching a client. `forget`: also take it all the way back to its provider (what was there before LucidIA
    wrote its variables is put back, a variable changed by hand since is left alone); the proxy no longer connects it.
    Without: it keeps its route and its wish to be watched (the proxy stopping)."""
    c = connector(client_id)
    if forget:
        return apply(c.id, DIRECT, False, True)
    return apply(c.id, route_of(c.id), False, False)


def reach(client_id: str, path: str, model: str | None = None) -> dict:
    """Set the way a client reaches its model: direct, lucidia, <program>, <program>+lucidia (PATHS), and the model it
    asks for through that program. Raise ValueError for a way that is none, NotConnectable."""
    route, watched = parse_path(path)
    return apply(connector(client_id).id, route, watched, True, model)


#### [with the proxy] ####
def connect_wanted() -> list[dict]:
    """When the proxy starts: watch the clients that want it, through the route each has. One that fails says why, the
    others go on."""
    out = []
    for i in wanted():
        try:
            out.append(connect(i, remember=False))
        except (NotConnectable, KeyError, OSError, ValueError) as e:
            out.append({"id": i, "name": i, "state": "error", "done": str(e)})
    return out


def disconnect_all() -> list[dict]:
    """When the proxy stops: stop watching every client (one whose route is a gateway goes to it without us, the others
    straight to their provider), and keep which clients want to be watched for its next start."""
    out = []
    for i in list(_load().get("clients", {})):
        try:
            out.append(disconnect(i, forget=False))
        except (KeyError, OSError, ValueError) as e:
            out.append({"id": i, "name": i, "state": "error", "done": str(e)})
    return out
