# What is specific to mitmdump as a program: its command line from the proxy's options, and the client settings.
# addon.py = code running INSIDE mitmdump. Starting, stopping and checking it: core/services.py (the "proxy" service).
import sys
from datetime import datetime
from pathlib import Path

from ...config import DEFAULT_ADDON_PATH, DEFAULT_FORWARD_HOST, DEFAULT_FORWARD_PORT, DEFAULT_REVERSE_HOST, DEFAULT_WEB_PORT, FLOWS_DIR
from ...parsers import local_server

# The options of a proxy run and their defaults (System › Settings and services.json change them: core/settings.py).
# The ports of each local server are its own (parsers/local_server.py). Every listener has a switch: the forward one
# (FORWARD_KEY), each reverse one its `enabled_key`.
FORWARD_KEY = "forward_enabled"
DEFAULTS = {
    FORWARD_KEY: True, "forward_port": DEFAULT_FORWARD_PORT, "reverse_host": DEFAULT_REVERSE_HOST, **local_server.defaults(),
    "addon": str(DEFAULT_ADDON_PATH), "web": False, "web_port": DEFAULT_WEB_PORT, "save": False,
}


def forward_on(options: dict) -> bool:
    """Whether the proxy opens its forward listener with these options (a run started before it had a switch: yes)."""
    return bool(options.get(FORWARD_KEY, True))


class MitmdumpNotFound(Exception):
    pass


#### [command] ####
def command(options: dict) -> list[str]:
    """mitmdump (or mitmweb) with the forward listener and one reverse listener per local server and gateway
    (parsers/local_server.py), each that is turned on, the reverse ones on the same interface. With `save`, every flow
    goes to a new file of flows/, never one of an earlier run. Raise MitmdumpNotFound."""
    binary = "mitmweb" if options["web"] else "mitmdump"
    # The binary of the project venv (not PATH), so the addon can import the lucidia package.
    mitm_bin = Path(sys.executable).parent / binary
    if not mitm_bin.exists():
        raise MitmdumpNotFound(f"{binary} not found in the project venv. Run `uv sync`.")
    # With no --mode at all mitmdump would open its own default (regular@8080): the settings refuse every listener off.
    # The forward listener on this machine only: `regular@<port>` alone listens on every interface.
    cmd = [str(mitm_bin), *(["--mode", f"regular@{DEFAULT_FORWARD_HOST}:{options['forward_port']}"] if forward_on(options) else [])]
    for server in local_server.LOCAL_SERVERS:
        if local_server.enabled(server, options):
            cmd += ["--mode", f"reverse:{local_server.target_url(server, options)}@{options['reverse_host']}:{options[server.port_key]}"]
    if "--mode" not in cmd:  # the command line can turn them all off (--no-forward --no-litellm...): it cannot start so
        raise MitmdumpNotFound("every listener is off: open one (forward, or a reverse listener)")
    if options["web"]:
        cmd += ["--web-port", str(options["web_port"]), "--set", "web_open_browser=true"]
    if options["addon"]:
        # The addon tells the local servers apart by the listener a flow came in on (parsers/local_server.py).
        cmd += ["-s", options["addon"], "--set", f"{local_server.PORTS_OPTION}={local_server.ports_option(options)}"]
    if options["save"]:
        cmd += ["-w", str(fresh_flow_file())]
    return cmd


def fresh_flow_file() -> Path:
    """flows/<timestamp>.mitm, with -2, -3... when it exists already: -w overwrites, a restart must not."""
    FLOWS_DIR.mkdir(parents=True, exist_ok=True)
    stem = f"{datetime.now():%Y%m%d-%H%M%S}"
    path, n = FLOWS_DIR / f"{stem}.mitm", 1
    while path.exists():
        n += 1
        path = FLOWS_DIR / f"{stem}-{n}.mitm"
    path.touch()  # taken now: a start in the same second gets the next name
    return path


def save_file(argv: list[str]) -> str | None:
    """The capture file of a run, from its command (-w), None when it does not save."""
    return argv[argv.index("-w") + 1] if "-w" in argv[:-1] else None


#### [env_lines] ####
def env_lines(forward_port: int) -> list[str]:
    """Env vars to export on the client side to route through the forward listener, for a client LucidIA cannot
    connect itself (`lucidia connect` writes them, and more, into the clients it knows: core/connect.py)."""
    return [
        f"export HTTPS_PROXY=http://127.0.0.1:{forward_port}",
        "export NODE_EXTRA_CA_CERTS=~/.mitmproxy/mitmproxy-ca-cert.pem",
    ]
