# The gateways on this machine: programs between a harness and its provider that route the call (LiteLLM). Found from
# their running process, then asked on 127.0.0.1 what they answer without a key (alive, version, database). Their config
# file is read for what it declares (models, settings, callbacks): found from the process too, which gives it as the
# path inside its container, and the mounts of that container say where the file is on this machine. A credential is
# only ever shown as the name of the variable it comes from, or as hidden. A scan only reads.
import ipaddress
import os
import posixpath
import re
import urllib.error
import urllib.request
from pathlib import Path, PurePath
from urllib.parse import urlparse

from ...contract.profile_contract import ProfileItem
from ...core import settings
from ...parsers.local_server import BY_ID, SERVERS, enabled
from .base import HOME, HTTP_TIMEOUT, SECRET_NAME, home, local_json, masked

# Titles of the groups this scanner fills, for the stack page.
TITLES = {"litellm": "LiteLLM"}

LITELLM_PROGRAMS = {"litellm", "litellm-proxy"}
# Places its config is looked for when no process tells (a LiteLLM started by hand, or a machine that is not running it).
CONFIG_CANDIDATES = (HOME / "litellm" / "config.yaml", HOME / ".litellm" / "config.yaml", HOME / ".config" / "litellm" / "config.yaml",
                     Path("/etc/litellm/config.yaml"))
SECTIONS = ("litellm_settings", "router_settings", "general_settings")  # what the config declares besides its models
CALLBACKS = ("success_callback", "failure_callback", "callbacks", "service_callback")
ENV_REFERENCE = "os.environ/"  # how its config says "the value is in this environment variable"
SHOWN = 160  # characters of a value shown in a summary
# How a gateway in a container names this machine: its own names for it, and the addresses of Docker's bridges
# (172.16.0.0/12 by default), which are this machine seen from a container.
THIS_MACHINE = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "host.docker.internal", "host-gateway", "gateway.docker.internal"}
DOCKER_BRIDGES = ipaddress.ip_network("172.16.0.0/12")


def server_url(gateway_id: str) -> str:
    """Where a gateway listens, and where its listener in the proxy sends the calls (parsers/local_server.py): the port of
    the settings, else its default."""
    gateway = BY_ID[gateway_id]
    return f"http://127.0.0.1:{settings.saved('proxy').get(gateway.target_key, gateway.default_target)}"


#### [scan] ####
def scan() -> list[ProfileItem]:
    return [*_litellm()]


#### [asking it] ####
def _get(url: str, limit: int | None = None) -> tuple[int | None, bytes]:
    """(status, the first `limit` bytes of the body) of a local URL, never through a proxy; (None, b"") when it does not answer."""
    if not url.startswith(("http://127.0.0.1:", "http://localhost:")):
        raise ValueError(f"not a local URL: {url}")
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=HTTP_TIMEOUT) as response:
            return response.status, response.read(limit)
    except urllib.error.HTTPError as e:
        return e.code, b""
    except OSError:
        return None, b""


def _version(url: str) -> str | None:
    """The version its API description gives (info.version of /openapi.json, which answers without a key). Only the start
    of the document is read: it is a couple of megabytes."""
    status, head = _get(f"{url}/openapi.json", 16_384)
    found = re.search(rb'"info"\s*:\s*\{.*?"version"\s*:\s*"([^"]+)"', head, re.DOTALL) if status == 200 else None
    return found.group(1).decode() if found else None


#### [its process] ####
def processes() -> list[tuple[int, list[str]]]:
    """(pid, command line) of every process of this machine, those of containers included: their command lines are
    visible from here."""
    out = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit() and int(entry.name) != os.getpid():
            try:
                out.append((int(entry.name), (entry / "cmdline").read_bytes().decode(errors="replace").split("\0")[:-1]))
            except OSError:  # gone since the listing, or not readable
                continue
    return out


def _option(args: list[str], name: str) -> str | None:
    """The value of `--name X` or `--name=X` in a command line."""
    for n, arg in enumerate(args):
        if arg == name and n + 1 < len(args):
            return args[n + 1]
        if arg.startswith(name + "="):
            return arg[len(name) + 1:]
    return None


def find_process() -> dict | None:
    """The LiteLLM proxy running on this machine, in a container or not: {pid, config (as the process names it), port}.
    The program is the command or the script it runs (`litellm`, `python /app/.venv/bin/litellm`, `python -m
    litellm.proxy.proxy_cli`): a command that only mentions the name (a search, an editor) is not it."""
    for pid, args in processes():
        names = [PurePath(a).name for a in args[:2]]
        module = len(args) > 2 and args[1] == "-m" and args[2].startswith("litellm")
        if args and (LITELLM_PROGRAMS & set(names) or module) and _option(args, "--config") is not None:
            return {"pid": pid, "config": _option(args, "--config"), "port": _option(args, "--port")}
    return None


#### [its config file] ####
def _unescape(text: str) -> str:
    """mountinfo writes a space, a tab, a newline and a backslash as \\040 \\011 \\012 \\134."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), text)


def _mounts(pid: str) -> list[tuple[str, str, str]]:
    """(device, root, mount point) of the mounts of a process: root is the place on the device's file system that is mounted."""
    try:
        lines = Path(f"/proc/{pid}/mountinfo").read_text().splitlines()
    except OSError:
        return []
    return [(f[2], _unescape(f[3]), _unescape(f[4])) for f in (line.split(" ") for line in lines) if len(f) > 6]


def host_path(pid: int, path: str) -> Path | None:
    """Where a file a process names is on this machine. A process in a container names it by the path it has in there: the
    mount that holds it says which place of which device it is (a bind of the config file or of its folder), and a mount of
    this machine on the same device says where that place is. None when the file is part of the container's image."""
    inside = [m for m in _mounts(str(pid)) if path == m[2] or path.startswith(m[2].rstrip("/") + "/")]
    if not inside:
        return None
    device, root, mount = max(inside, key=lambda m: len(m[2]))
    place = posixpath.normpath(posixpath.join(root, posixpath.relpath(path, mount)))
    for there, base, point in _mounts("self"):
        if there == device and (place == base or place.startswith(base.rstrip("/") + "/")):
            found = Path(point) / place[len(base):].lstrip("/")
            if found.is_file():
                return found
    return None


def find_config(process: dict | None) -> tuple[Path | None, str | None]:
    """(the config file on this machine, how it was found): from the process, else from the usual places."""
    if process and process["config"]:
        path = host_path(process["pid"], process["config"])
        if path:
            return path, f"its process: --config {process['config']}, a mount of its container"
        if Path(process["config"]).is_file():
            return Path(process["config"]), "its process: --config"
    found = next((p for p in CONFIG_CANDIDATES if p.is_file()), None)
    return found, ("a usual place" if found else None)


def _yaml(path: Path) -> dict | None:
    """The YAML of a config file as a dict. ruamel.yaml comes with mitmproxy; None when it is not there or the file is not YAML."""
    try:
        from ruamel.yaml import YAML
        data = YAML(typ="safe").load(path.read_text(encoding="utf-8"))
    except (ImportError, OSError, UnicodeDecodeError):
        return None
    except Exception:  # noqa: BLE001 - whatever the parser raises on a file that is not YAML
        return None
    return data if isinstance(data, dict) else None


#### [what it declares] ####
def credential(value) -> str:
    """What a reader may see of a credential in its config: the variable it comes from, or that it is there, hidden."""
    if isinstance(value, str) and value.startswith(ENV_REFERENCE):
        return f"from the environment variable {value[len(ENV_REFERENCE):]}"
    if value in (None, ""):
        return "none in the config"
    return f"set in the file, hidden ({len(str(value))} chars)"


def shown(key: str, value):
    """A setting as the page shows it: a credential by what `credential` says of it, anything else with its secrets masked."""
    if SECRET_NAME.search(str(key)) and not isinstance(value, (dict, list, bool, int, float)):
        return credential(value)
    return masked(value)


def _short(value) -> str:
    text = value if isinstance(value, str) else repr(value) if not isinstance(value, (dict, list)) else str(value)
    return text if len(text) <= SHOWN else text[:SHOWN - 1] + "…"


def models(config: dict, path: Path) -> list[ProfileItem]:
    """The models it routes to: the alias a harness asks for, and where it goes (the provider's model, the address)."""
    out = []
    for entry in config.get("model_list") or []:
        if not isinstance(entry, dict) or not entry.get("model_name"):
            continue
        params = entry.get("litellm_params") if isinstance(entry.get("litellm_params"), dict) else {}
        target, base = params.get("model"), params.get("api_base")
        host = urlparse(str(base)).netloc if base else None
        out.append(ProfileItem(
            "gateways", "litellm", "model", str(entry["model_name"]), ["scan"], section="models", status="configured",
            paths=[home(path)], summary=" · ".join(filter(None, [f"→ {target}" if target else None, host and f"at {host}"])),
            detail={"alias": entry["model_name"], "model": target, "address": masked(base) if base else None,
                    "api key": credential(params.get("api_key")),
                    "other parameters": {k: shown(k, v) for k, v in params.items() if k not in ("model", "api_base", "api_key")},
                    "model info": masked(entry.get("model_info")) if entry.get("model_info") else None}))
    return out


def settings_items(config: dict, path: Path) -> list[ProfileItem]:
    """Its settings and callbacks, one item each, section by section (litellm_settings, router_settings, general_settings)."""
    out = []
    for section in SECTIONS:
        values = config.get(section)
        for key, value in (values.items() if isinstance(values, dict) else []):
            if section == "litellm_settings" and key in CALLBACKS:
                for callback in (value if isinstance(value, list) else [value]):
                    out.append(ProfileItem("gateways", "litellm", "callback", str(callback), ["scan"], section=key, status="configured",
                                           paths=[home(path)], summary=f"declared in {section}.{key}"))
                continue
            what = shown(key, value)
            out.append(ProfileItem("gateways", "litellm", "setting", str(key), ["scan"], section=section, status="configured",
                                   paths=[home(path)], summary=_short(what), detail={"value": what}))
    return out


#### [where it sends the models] ####
def _this_machine(host: str) -> bool:
    if host in THIS_MACHINE:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address in DOCKER_BRIDGES


def destinations(config: dict, opts: dict, machine: str | None = None) -> list[dict]:
    """Where it sends the models it routes, one entry per place with the aliases that go there. kind: "provider" (on the
    internet: its provider prefix, and its address when it gives one), "server" (a local server LucidIA knows, reached
    on its own port), "listener" (the reverse listener LucidIA keeps in front of that server: then LucidIA sees that leg
    too), "local" (another port of the gateway's machine). `config`: its model_list, from its config file or its admin
    API (the same shape). `opts`: the proxy's options, for the ports. `machine`: the gateway's address when it runs on
    another machine: then "localhost" in its routes is that machine, never one of LucidIA's servers."""
    places: dict[str, dict] = {}
    for entry in config.get("model_list") or []:
        if not isinstance(entry, dict) or not entry.get("model_name"):
            continue
        params = entry.get("litellm_params") if isinstance(entry.get("litellm_params"), dict) else {}
        model = str(params.get("model") or "")
        provider = model.split("/", 1)[0] if "/" in model else model or "?"
        base = urlparse(str(params["api_base"])) if params.get("api_base") else None
        host = base.hostname if base else None
        place = {"kind": "provider", "id": f"provider:{provider}", "name": provider}
        if host and _this_machine(host):
            port = base.port or (443 if base.scheme == "https" else 80)
            listener = None if machine else next((s for s in SERVERS if enabled(s, opts) and port == int(opts[s.port_key])), None)
            server = None if machine else next((s for s in SERVERS if port == int(opts[s.target_key])), None)
            if listener:
                place = {"kind": "listener", "id": f"listener:{listener.id}", "name": listener.name, "server": listener.id}
            elif server:
                place = {"kind": "server", "id": f"server:{server.id}", "name": server.name, "server": server.id}
            else:
                place = {"kind": "local", "id": f"local:{port}", "name": f"{host}:{port}", "port": port, "machine": machine}
        elif host:
            place |= {"id": f"provider:{provider}@{host}", "host": host}
        entry_place = places.setdefault(place["id"], {**place, "aliases": []})
        entry_place["aliases"].append(str(entry["model_name"]))
        info = entry.get("model_info") if isinstance(entry.get("model_info"), dict) else {}
        if info.get("db_model"):  # added in its web interface (kept in its database), not in its config file
            entry_place.setdefault("added", []).append(str(entry["model_name"]))
    return list(places.values())


def view(opts: dict, seen_ids: set[str] | None = None) -> list[dict]:
    """The gateways as the network map draws them: whether each answers, where it sends its models, and who calls it
    (`consumers`, see below). `opts`: the proxy's options (where each gateway runs, the listeners' ports). `seen_ids`: the
    gateway's ids of the calls LucidIA captured on its listener (LLMContract.gateway_call_id), to tell the consumers
    that go through LucidIA from those that call the gateway straight. Its routes come from one place only: its admin
    API (/model/info, with the admin key of the settings), which gives every model, the ones added in its web interface
    included, wherever it runs. No key, or a key it refuses: its routes are not known, and `problem` says why."""
    from ...parsers.local_server import is_this_machine, target_host, target_url
    from .base import program_json

    gateway = BY_ID["litellm"]
    host = target_host(gateway, opts)
    here = is_this_machine(host)
    url = target_url(gateway, opts)
    status, _ = program_json(f"{url}{gateway.health}")
    running = status == 200
    key = settings.secret(gateway.secret_key) if gateway.secret_key else None
    auth = {"Authorization": f"Bearer {key}"} if key else {}
    places, problem, routed = [], None, {}
    if not key:
        problem = "no admin key: its routes are not read (settings › proxy › gateway · LiteLLM › admin key)"
    elif not running:
        problem = "it does not answer: its routes are not read"
    else:
        code, data = program_json(f"{url}/model/info", auth)
        if code == 200 and isinstance(data, dict) and isinstance(data.get("data"), list):
            places = destinations({"model_list": data["data"]}, opts, None if here else host)
            routed = routed_models({"model_list": data["data"]})
        else:
            problem = (f"its admin API refused the key ({code}): a master or admin key is needed" if code in (401, 403)
                       else f"its admin API answered {code}" if code else "its admin API did not answer")
    if here and any(d["kind"] == "local" for d in places):
        # another port of this machine: whether something listens there (/proc/net/tcp, no privileges)
        from .runtime import listeners
        open_ports = listeners()
        for d in places:
            if d["kind"] == "local":
                d["listening"] = d["port"] in open_ports
    found = consumers(url, auth, seen_ids or set()) if problem is None else []
    return [{"id": gateway.id, "name": gateway.name, "running": running, "url": url, "host": host, "remote": not here,
             "routes": problem is None, "problem": problem, "key": bool(key), "destinations": places, "models": routed,
             "consumers": found}]


def routed_models(config: dict) -> dict[str, str]:
    """The provider's model id behind each alias it routes ("mistral-large" -> "mistral/mistral-large-latest"): the
    model its answers are priced at, since it answers with the alias. An alias routed to several different models
    (load balancing, fallbacks) is left out: which one answered is not known."""
    targets: dict[str, set[str]] = {}
    for entry in config.get("model_list") or []:
        params = entry.get("litellm_params") if isinstance(entry, dict) and isinstance(entry.get("litellm_params"), dict) else {}
        if entry.get("model_name") and params.get("model"):
            targets.setdefault(str(entry["model_name"]), set()).add(str(params["model"]))
    return {alias: next(iter(models)) for alias, models in targets.items() if len(models) == 1}


#### [consumers] ####
# Who calls a gateway: the harnesses, programs and scripts its own logs name, whether they go through LucidIA's
# listener or straight to it. Read from LiteLLM's spend logs (/spend/logs/v2, admin key: one row per call, with the
# User-Agent among its request tags, the address it came from, the key it used as a hash, the session), the keys'
# names from /key/list. A call LucidIA captured has the same id in both (x-litellm-call-id = litellm_call_id). Asked at
# most once a minute: the map polls every few seconds.
CONSUMER_DAYS = 30
CONSUMER_TTL = 60.0  # seconds a reading is kept
CONSUMER_PAGES = 20  # pages of 100 calls read at most: the most recent 2 000 calls of the period
UA_TAG = "User-Agent: "
# How the map names a program by the product of its User-Agent, when no harness recognises it (else: the product).
PROGRAM_NAMES = {"Mozilla": "web browser", "curl": "curl", "python-requests": "Python script", "python-httpx": "Python script",
                 "aiohttp": "Python script", "node-fetch": "Node script", "node": "Node script", "OpenAI": "OpenAI SDK",
                 "AsyncOpenAI": "OpenAI SDK", "Anthropic": "Anthropic SDK", "AsyncAnthropic": "Anthropic SDK"}
NO_AGENT = "no User-Agent"
_consumers: dict[str, tuple[float, list[dict]]] = {}


def consumers(url: str, auth: dict, seen_ids: set[str]) -> list[dict]:
    """The consumers of the gateway at `url`, the most calls first, one per way they took: {id, harness (its id, when a
    harness LucidIA knows recognises its User-Agent), name (the harness's, else the program's), program (its User-Agent
    product/version), interface, key (the name of the key it used), through_lucidia (True: these calls went through
    LucidIA's listener, which captured them; False: straight to the gateway), from (the addresses they came from),
    calls, sessions, models (the most asked first), spend ($, as the gateway counts it), last_at}."""
    import time

    now = time.monotonic()
    kept = _consumers.get(url)
    if kept and now - kept[0] < CONSUMER_TTL:
        rows = kept[1]
    else:
        rows = _spend_logs(url, auth)
        _consumers[url] = (now, rows)
    return group_consumers(rows, _key_names(url, auth), seen_ids)


def _spend_logs(url: str, auth: dict) -> list[dict]:
    from datetime import date, timedelta

    from .base import program_json

    start, end = (date.today() - timedelta(days=CONSUMER_DAYS)).isoformat(), (date.today() + timedelta(days=1)).isoformat()
    rows: list[dict] = []
    for page in range(1, CONSUMER_PAGES + 1):
        code, data = program_json(f"{url}/spend/logs/v2?start_date={start}&end_date={end}&page={page}&page_size=100", auth)
        batch = data.get("data") if code == 200 and isinstance(data, dict) else None
        if not isinstance(batch, list):
            break
        rows += [r for r in batch if isinstance(r, dict)]
        if page >= (data.get("total_pages") or 0):
            break
    return rows


def _key_names(url: str, auth: dict) -> dict[str, str]:
    """The hash of each key -> its name (its alias, else LiteLLM's short form of it, "sk-...8rAQ")."""
    from .base import program_json

    code, data = program_json(f"{url}/key/list?return_full_object=true&size=100", auth)
    keys = data.get("keys") if code == 200 and isinstance(data, dict) else None
    return {k["token"]: (k.get("key_alias") or "").strip() or k.get("key_name") or "unnamed key"
            for k in keys or [] if isinstance(k, dict) and k.get("token")}


def group_consumers(rows: list[dict], key_names: dict[str, str], seen_ids: set[str]) -> list[dict]:
    """Spend log rows -> one consumer per (harness or program, key). Pure: the tests give it rows."""
    import hashlib
    from collections import Counter

    from ... import clients
    from ...analysis.attribution import UA

    groups: dict[tuple, dict] = {}
    for r in rows:
        tags = r.get("request_tags") if isinstance(r.get("request_tags"), list) else []
        agent = max((t[len(UA_TAG):] for t in tags if isinstance(t, str) and t.startswith(UA_TAG)), key=len, default="")
        match = UA.match(agent)
        product, version = (match.group("product"), match.group("version")) if match else (agent or None, None)
        comment = [p.strip() for p in (match.group("comment") or "").split(",")] if match else []
        harness, interface = None, None
        for client in clients.CLIENTS.values():
            seen = client.user_agent(product, comment) if client.user_agent and product else None
            if seen:  # the interface it was reached from, as the pages name it (knowledge "interfaces")
                harness, interface = client, (client.knowledge.get("interfaces") or {}).get(seen, seen)
                break
        token = r.get("api_key") or ""
        key = key_names.get(token) or ("no key" if not token else "key not listed")
        name = harness.name if harness else PROGRAM_NAMES.get(product, product) if product else NO_AGENT
        who = harness.id if harness else name
        # the way the call took: through LucidIA's listener (LucidIA captured it) or straight to the gateway
        watched = r.get("litellm_call_id") in seen_ids or r.get("request_id") in seen_ids
        g = groups.setdefault((who, key, watched), {
            "harness": harness.id if harness else None, "name": name,
            "program": f"{product}/{version}" if product and version else product, "interface": Counter(), "key": key,
            "through_lucidia": watched, "from": Counter(), "calls": 0, "sessions": set(), "models": Counter(), "spend": 0.0,
            "last_at": None})
        g["calls"] += 1
        if interface:
            g["interface"][interface] += 1
        if r.get("requester_ip_address"):
            g["from"][r["requester_ip_address"]] += 1
        if r.get("session_id"):
            g["sessions"].add(r["session_id"])
        g["models"][r.get("model_group") or r.get("model") or "?"] += 1
        g["spend"] += r.get("spend") if isinstance(r.get("spend"), (int, float)) else 0
        at = r.get("startTime")
        if isinstance(at, str) and (g["last_at"] is None or at > g["last_at"]):
            g["last_at"] = at
    out = []
    for (who, key, watched), g in groups.items():
        out.append({**g, "id": hashlib.sha1(f"{who}\0{key}\0{watched}".encode()).hexdigest()[:10],
                    "interface": [i for i, _ in g["interface"].most_common()], "from": [a for a, _ in g["from"].most_common()],
                    "sessions": len(g["sessions"]), "models": [m for m, _ in g["models"].most_common()]})
    return sorted(out, key=lambda g: g["calls"], reverse=True)


#### [LiteLLM] ####
def _litellm() -> list[ProfileItem]:
    url = server_url("litellm")
    process = find_process()
    status, _ = _get(f"{url}/health/liveliness")
    running = status == 200
    path, found_by = find_config(process)
    if not running and not process and not path:
        return []  # nothing of it on this machine
    version = _version(url) if running else None
    ready = local_json(f"{url}/health/readiness") if running else None
    config = _yaml(path) if path else None
    found = models(config, path) + settings_items(config, path) if config else []
    callbacks = [i for i in found if i.kind == "callback"]
    listed = [i for i in found if i.kind == "model"]
    summary = " · ".join(filter(None, [
        f"answering on {url[7:]}" if running else f"not answering on {url[7:]}",
        f"{len(listed)} models" if config else ("config file not read" if path else "config file not found"),
        f"{len(callbacks)} callbacks" if callbacks else None,
        f"database {ready['db']}" if isinstance(ready, dict) and ready.get("db") else None]))
    head = ProfileItem(
        "gateways", "litellm", "runtime", "LiteLLM", ["scan"], version=version, status="running" if running else "stopped",
        paths=[home(path)] if path else [], summary=summary,
        detail={"url": url, "process": {"pid": process["pid"], "config (in its container)": process["config"], "port": process["port"]}
                if process else None, "config file found by": found_by, "readiness": ready})
    return [head, *found, *_routes()]


def _routes() -> list[ProfileItem]:
    """The harnesses that are set to reach their model through it, and whether LucidIA sees their calls (core/connect.py)."""
    from ...core import connect
    out = []
    for c in connect.status_all():
        if c.get("path") and c["path"].startswith("litellm"):
            watched = c["path"].endswith("+lucidia")
            out.append(ProfileItem(
                "gateways", "litellm", "route", c["name"], ["scan"], section="harnesses", status=c["state"],
                summary=f"reaches its model through it, {'watched by LucidIA' if watched else 'LucidIA does not see its calls'}",
                detail={"harness": c["id"], "path": c["path"], "wants": c["want"], "file": home(c["file"]), "state": c["state"],
                        "credential variables in its file (names only)": c.get("credentials", [])}))
    return out
