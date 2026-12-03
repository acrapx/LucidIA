# The services' settings: their ports and options, edited in System › Settings or by hand in
# services.json. What `lucidia start` and `lucidia restart` start each service with. Only what differs from the
# defaults (core/services.py) is written. Options given on the command line (`lucidia proxy start --forward-port`,
# `lucidia dashboard --port`) are for that run only.
import ipaddress
import json
import os
import re

from ..capture.mitm.manager import FORWARD_KEY, forward_on
from ..config import SERVICES_FILE
from ..parsers.local_server import LOCAL_SERVERS, enabled

# The keys a setting of type "secret" holds (a gateway's admin key): in their own file, readable by its owner only,
# never in services.json, never in the options a service is started with (so never in its pid file), never sent back to
# the pages (they see whether one is set).
SECRETS_FILE = SERVICES_FILE.with_name("secrets.json")
CLEAR = "-"  # typed in a secret's field: remove it


def _listener_fields(s) -> list[dict]:
    """The settings of one reverse listener (parsers/local_server.py): the switch that opens it, the port a harness is
    sent to, the port the program listens on."""
    switch = [{"key": s.enabled_key, "label": f"{s.name} listener", "type": "bool",
               "help": (f"Open the listener that watches {s.name}: a harness sent to it goes through {s.name} with LucidIA "
                        "seeing every call. Off: the proxy opens no port for it, and a harness cannot be routed through it.")
               if s.kind == "gateway" else
               (f"Open the listener in front of {s.program}: a program sent to it reaches {s.program} with LucidIA seeing "
                f"every call. Off: the proxy opens no port for it; point the programs at {s.program} itself.")}] \
        if s.enabled_key else []
    where = [{"key": s.host_key, "label": f"{s.name} address", "type": "address",
              "help": f"The machine {s.program} runs on: 127.0.0.1 (this one), or another one's IP or name. On another "
                      f"machine LucidIA reads nothing of its process (no command line, no container): only what its API "
                      f"answers."}] if s.host_key else []
    target = {"key": s.target_key, "label": f"{s.name} port", "type": "port",
              "help": f"Where {s.program} listens: its reverse listener forwards everything there."}
    secret = [{"key": s.secret_key, "label": f"{s.name} admin key", "type": "secret",
               "help": f"A key of {s.program} allowed to read its routes (its master key, or an admin key): LucidIA then "
                       f"reads every model it routes from its API, the ones set in its web interface included, wherever "
                       f"it runs. Kept in {SECRETS_FILE} (readable by you only), never shown again. Empty: kept as "
                       f"is; \"-\": removed. Without it, LucidIA does not know where {s.program} sends its models: the "
                       f"System › Running shows that it answers, at which address, and nothing of its routes."}] \
        if s.secret_key else []
    if s.kind == "gateway":
        return [*switch,
                {"key": s.port_key, "label": f"{s.name} reverse port", "type": "port",
                 "help": f"Where a harness sends its requests to go through {s.name} with LucidIA watching, instead of "
                         f"{s.program} itself ({s.reach.format(port='<port>')}). Same interface as the other reverse listeners."},
                *where, target, *secret]
    return [
        *switch,
        {"key": s.port_key, "label": f"{s.name} reverse port", "type": "port",
         "help": f"Where the harnesses of {s.name} send their requests, instead of {s.program} itself ({s.reach.format(port='<port>')}). "
                 "Same interface as the other reverse listeners."},
        *where, target, *secret]


# The ports of each local server and gateway: where a harness is sent, and where the program listens.
SERVER_FIELDS = [field for s in LOCAL_SERVERS for field in _listener_fields(s)]

# What can be set, per service, in the order the page shows it. type: port | host | bool | seconds.
FIELDS: dict[str, list[dict]] = {
    "proxy": [
        {"key": FORWARD_KEY, "label": "forward listener", "type": "bool",
         "help": "Open the forward listener: a harness of a provider API sent to it (HTTPS_PROXY) reaches its provider "
                 "with LucidIA seeing every call. Off: the proxy opens no port for it, and a harness cannot be watched "
                 "on its way to its provider (a harness through a gateway still can, by the gateway's listener)."},
        {"key": "forward_port", "label": "forward port", "type": "port",
         "help": "Where the harnesses of the SaaS providers send their traffic: HTTPS_PROXY=http://127.0.0.1:<port>. "
                 "Changed: give the harnesses the new value (lucidia proxy env prints it)."},
        {"key": "reverse_host", "label": "reverse interface", "type": "host",
         "help": "The interface of the reverse listeners. 127.0.0.1: this machine only. Any other: open to the network, "
                 "with no authentication, the servers' tools included (a server that runs tools runs them for anyone)."},
        *SERVER_FIELDS,
        {"key": "web", "label": "mitmweb", "type": "bool",
         "help": "Run mitmweb (mitmproxy's own web interface, to look at the flows) instead of mitmdump."},
        {"key": "web_port", "label": "mitmweb port", "type": "port", "help": "The port of mitmweb's interface (with mitmweb only)."},
        {"key": "save", "label": "save every flow", "type": "bool",
         "help": "Also write every flow to flows/<time>.mitm in the data folder, a new file at each start. UNREDACTED: credentials "
                 "included (Authorization, cookies, API keys)."},
    ],
    "collector": [
        {"key": "interval", "label": "read every", "type": "seconds", "min": 0.5, "max": 30,
         "help": "Seconds between two reads of the harnesses' logs. Shorter: the harness events show up sooner."},
        {"key": "keep_days", "label": "keep raw content", "type": "days", "min": 0, "max": 3650,
         "help": "Days the bodies of the calls and the entries of the logs are kept; counts, tokens and costs stay. "
                 "0: kept forever."},
    ],
    "dashboard": [
        {"key": "host", "label": "interface", "type": "host",
         "help": "127.0.0.1 or ::1: this machine only, until the pages have authentication."},
        {"key": "port", "label": "port", "type": "port", "help": "The port of the pages."},
    ],
}
LOOPBACK = {"127.0.0.1", "::1"}


def is_loopback(host: str) -> bool:
    """Whether an interface is this machine's loopback: 127.0.0.1, ::1 (any of 127.0.0.0/8), or the name localhost."""
    text = str(host).strip().strip("[]").lower()
    if text == "localhost":
        return True
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        return False


class Invalid(Exception):
    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = errors  # field key -> why


#### [saved] ####
def saved_all() -> dict[str, dict]:
    """What is written in services.json, per service ({} when there is no file, or it cannot be read)."""
    try:
        data = json.loads(SERVICES_FILE.read_text())
    except (FileNotFoundError, ValueError, OSError):
        return {}
    return {name: values for name, values in data.items() if name in FIELDS and isinstance(values, dict)} \
        if isinstance(data, dict) else {}


def saved(name: str) -> dict:
    """The settings of one service that differ from its defaults, only the keys that can be set."""
    keys = {f["key"] for f in FIELDS.get(name, [])}
    return {k: v for k, v in saved_all().get(name, {}).items() if k in keys}


#### [validate] ####
def validate(name: str, values: dict, defaults: dict, others: dict[str, dict]) -> dict:
    """The values of one service, checked and typed (missing keys: the default). `others`: the settings of the other
    services, so no port is taken twice. Raise Invalid with one message per wrong field."""
    errors, out = {}, {}
    for f in FIELDS[name]:
        key, value = f["key"], values.get(f["key"], defaults[f["key"]])
        try:
            out[key] = _typed(f, value)
        except ValueError as e:
            errors[key] = str(e)
    if errors:
        raise Invalid(errors)
    if name == "dashboard" and not is_loopback(out["host"]):  # the pages have no authentication yet
        raise Invalid({"host": "127.0.0.1 or ::1 only, until the pages have authentication"})
    taken = {}  # port -> who uses it, in the other services
    for other, opts in others.items():
        for key, label in _ports(other, opts):
            taken[opts[key]] = f"{other} {label}"
    mine = _ports(name, out)
    for i, (key, label) in enumerate(mine):
        if out[key] in taken:
            errors[key] = f"already the {taken[out[key]]}"
        elif any(out[key] == out[k] for k, _ in mine[:i]):
            errors[key] = f"same port as another field of the {name}"
    if name == "proxy":
        listens = {out[key] for key, _ in mine}
        for target in TARGETS:
            if out[target] in listens:
                errors[target] = "the proxy would forward to itself"
        if not forward_on(out) and not any(enabled(s, out) for s in LOCAL_SERVERS):
            errors[FORWARD_KEY] = "every listener is off: open one, or stop the proxy"
    if errors:
        raise Invalid(errors)
    return out


TARGETS = tuple(s.target_key for s in LOCAL_SERVERS)  # the local servers' ports: where the proxy sends, not listens


def _ports(name: str, opts: dict) -> list[tuple[str, str]]:
    """The ports a service listens on with these options: (key, label). The local servers' ports are not."""
    return [(f["key"], f["label"]) for f in FIELDS[name] if f["type"] == "port" and f["key"] not in TARGETS
            and (f["key"] != "web_port" or opts.get("web"))]


def _typed(field: dict, value):
    kind = field["type"]
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError("yes or no")
        return value
    if kind == "port":
        if isinstance(value, bool):
            raise ValueError("a port number")
        try:
            port = int(value)
        except (TypeError, ValueError):
            raise ValueError("a port number") from None
        if port != value and str(port) != str(value).strip():
            raise ValueError("a whole number")
        if not 1 <= port <= 65535:
            raise ValueError("between 1 and 65535")
        return port
    if kind == "host":
        try:
            return str(ipaddress.ip_address(str(value).strip()))
        except ValueError:
            raise ValueError("an IP address: 127.0.0.1 (this machine), 0.0.0.0 (every interface)...") from None
    if kind == "address":
        text = str(value).strip().strip("[]")
        try:
            return str(ipaddress.ip_address(text))
        except ValueError:
            pass
        if re.fullmatch(r"(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*", text):
            return text.lower()
        raise ValueError("an IP address or a machine name: 127.0.0.1 (this machine), 192.168.1.20, litellm.lan...")
    if kind == "secret":
        text = str(value or "").strip()
        if any(c.isspace() for c in text):
            raise ValueError("a key has no spaces")
        return text
    if kind == "days":
        if isinstance(value, bool):
            raise ValueError("a number of days")
        try:
            days = int(value)
        except (TypeError, ValueError):
            raise ValueError("a number of days") from None
        if str(days) != str(value).strip() and days != value:
            raise ValueError("a whole number of days")
        if not field["min"] <= days <= field["max"]:
            raise ValueError(f"between {field['min']} and {field['max']} days")
        return days
    if kind == "seconds":
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            raise ValueError("a number of seconds") from None
        if not field["min"] <= seconds <= field["max"]:
            raise ValueError(f"between {field['min']} and {field['max']} seconds")
        return seconds
    raise ValueError(f"unknown type {kind}")


#### [save] ####
def save(name: str, values: dict, defaults: dict) -> dict:
    """Write the settings of one service (already validated): only what differs from its defaults; {} = defaults. Its
    secrets go to the secrets file: an empty one keeps the key set before, "-" removes it."""
    secret_keys = {f["key"] for f in FIELDS[name] if f["type"] == "secret"}
    for key in secret_keys:
        if values.get(key):
            set_secret(key, None if values[key] == CLEAR else values[key])
    values = {k: v for k, v in values.items() if k not in secret_keys}
    data = saved_all()
    diff = {k: v for k, v in values.items() if defaults.get(k) != v}
    if diff:
        data[name] = diff
    else:
        data.pop(name, None)
    SERVICES_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SERVICES_FILE.with_name(SERVICES_FILE.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(SERVICES_FILE)
    return diff


#### [secrets] ####
def _secrets() -> dict[str, str]:
    try:
        data = json.loads(SECRETS_FILE.read_text())
    except (FileNotFoundError, ValueError, OSError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}


def secret(key: str) -> str | None:
    """A secret setting (a gateway's admin key), or None when none is set. For the code that uses it only."""
    return _secrets().get(key) or None


def set_secret(key: str, value: str | None) -> None:
    """Set (or, with None, remove) a secret, in a file readable by its owner only (created so: never readable first)."""
    data = _secrets()
    if value is None:
        data.pop(key, None)
    else:
        data[key] = value
    SECRETS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SECRETS_FILE.with_name(SECRETS_FILE.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(data, indent=2) + "\n")
    os.chmod(tmp, 0o600)
    tmp.replace(SECRETS_FILE)


def exposed(name: str, values: dict) -> list[str]:
    """The fields that open a service to the network (an interface other than this machine)."""
    return [f["key"] for f in FIELDS[name] if f["type"] == "host" and values.get(f["key"]) not in LOOPBACK]
