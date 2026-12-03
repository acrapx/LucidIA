# The programs LucidIA sits in front of with a reverse listener: the local model servers (llama.cpp's llama-server,
# Ollama...) and the gateways (LiteLLM...). The proxy has one reverse listener per program, on its own port, forwarding
# to the port the program listens on: which listener a request came in on says which program it is for. The capture
# addon writes it in the flow's metadata when the request comes in; the metadata is saved with the flow
# (`proxy start --save`), so a replay finds it again whatever the settings are then.
#
# Adding a server = one entry in LOCAL_SERVERS, then its parsers (parsers/llm/<id>.py for its model calls,
# parsers/server/<id>.py for its other routes) and what it says after a call (parsers/server/__init__.py: AFTER_CALL).
# Adding a gateway = one entry with kind="gateway", then its parser (parsers/llm/<id>.py) and its card (GATEWAY_INTEGRATIONS).
# The proxy command, its settings (ports), System › Settings and the connect steps all follow from this list.
from dataclasses import dataclass

SERVER, GATEWAY = "server", "gateway"  # the kinds of program behind a reverse listener


#### [LocalServer] ####
@dataclass(frozen=True)
class LocalServer:
    """A program behind a reverse listener. A local model server runs a model. A gateway (kind="gateway") runs none: it
    sits between a harness and the provider that does, and routes the call (LiteLLM). Both are reached the same way."""
    id: str              # LLMContract.vendor and ServerContract.vendor of a server's calls; LLMContract.gateway of a gateway's
    name: str            # how the pages name it
    program: str         # the program, in sentences and on the network map (System › Running)
    port_key: str        # the proxy option holding the port of its reverse listener
    target_key: str      # the proxy option holding the port the program itself listens on
    default_port: int
    default_target: int  # the program's own default port
    reach: str           # how a harness is pointed at the reverse listener, "{port}" filled with it
    kind: str = SERVER   # SERVER | GATEWAY
    enabled_key: str | None = None  # the proxy option that turns its listener on or off; None: always on
    # How System › Running tells it runs (capture/stack/runtime.py): a path of its own port that answers 200 without a
    # key when it is up (its JSON's "version", when it has one, is shown), and the names its process runs under.
    health: str = "/"
    processes: tuple[str, ...] = ()
    models: str = "/v1/models"  # the list of its models (OpenAI-compatible), a local server's: what a harness can ask for
    # The proxy option holding the address the program runs at: this machine (127.0.0.1, the default) or another one
    # (an IP or a name). On another machine, LucidIA reads nothing of its process: only what its API answers.
    host_key: str = ""
    # The setting holding the key its admin API asks for (a gateway's: the routes it was given, from a file or its web
    # interface). Kept out of services.json, in the secrets file (core/settings.py).
    secret_key: str | None = None


# A reverse listener forwards everything to its program with no authentication: keep it on 127.0.0.1 (config.py:
# DEFAULT_REVERSE_HOST), as a server that runs tools (llama-server --agent) or pulls and deletes models (Ollama's
# /api/pull, /api/delete) would do it for anyone who reaches the port.
LLAMACPP, OLLAMA, LITELLM = "llamacpp", "ollama", "litellm"  # the ids shipped, for their own parsers (parsers/llm, parsers/server)
LOCAL_SERVERS = (
    LocalServer(LLAMACPP, "llama.cpp", "llama-server", port_key="reverse_port", target_key="local_target_port",
                default_port=9082, default_target=8090, reach="http://127.0.0.1:{port}", enabled_key="llamacpp_enabled",
                health="/health", processes=("llama-server",), host_key="local_target_host"),
    LocalServer(OLLAMA, "Ollama", "Ollama", port_key="ollama_port", target_key="ollama_target_port",
                default_port=9085, default_target=11434, reach="OLLAMA_HOST=127.0.0.1:{port}", enabled_key="ollama_enabled",
                health="/api/version", processes=("ollama",), host_key="ollama_target_host"),
    # Always after the servers: a reverse flow with no mark is the first server's (see local_server below).
    LocalServer(LITELLM, "LiteLLM", "LiteLLM", port_key="litellm_port", target_key="litellm_target_port",
                default_port=9086, default_target=4000, reach="base URL 127.0.0.1:{port}",
                kind=GATEWAY, enabled_key="litellm_enabled", health="/health/liveliness", processes=("litellm", "litellm-proxy"),
                host_key="litellm_target_host", secret_key="litellm_api_key"),
)
THIS_HOST = "127.0.0.1"  # where a program runs by default: this machine
SERVERS = tuple(s for s in LOCAL_SERVERS if s.kind == SERVER)
GATEWAYS = tuple(s for s in LOCAL_SERVERS if s.kind == GATEWAY)
BY_ID = {s.id: s for s in LOCAL_SERVERS}
KEY = "lucidia_local_server"  # in the flow's metadata
PORTS_OPTION = "lucidia_local_ports"  # the addon option carrying the listeners (ports_option), set by the proxy's command


def defaults() -> dict[str, int | bool]:
    """The proxy options the listeners own, with their defaults: {option key: port, or on/off}."""
    out: dict[str, int | bool | str] = {}
    for s in LOCAL_SERVERS:
        out |= {s.port_key: s.default_port, s.target_key: s.default_target}
        if s.enabled_key:
            out[s.enabled_key] = True
        if s.host_key:
            out[s.host_key] = THIS_HOST
        if s.secret_key:
            out[s.secret_key] = ""  # never in the options themselves: core/settings.py keeps it in the secrets file
    return out


def target_host(server: LocalServer, options: dict) -> str:
    """The address the program runs at with these options: 127.0.0.1 unless it was set to another machine."""
    return str(options.get(server.host_key) or THIS_HOST).strip() if server.host_key else THIS_HOST


def target_url(server: LocalServer, options: dict) -> str:
    """Where its reverse listener forwards to, and where LucidIA asks it: "http://<address>:<port>"."""
    host = target_host(server, options)
    return f"http://{f'[{host}]' if ':' in host else host}:{options[server.target_key]}"


def is_this_machine(host: str) -> bool:
    """Whether an address is this machine's: a loopback, or an address one of its interfaces holds (it can be bound
    to: no privilege needed, nothing is opened). A name is resolved first; one that does not resolve is not."""
    import ipaddress
    import socket

    host = host.strip().strip("[]")
    if host in ("", "localhost"):
        return True
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for family, *_, addr in infos:
        ip = addr[0]
        if ipaddress.ip_address(ip).is_loopback:
            return True
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as s:
                s.bind((ip, 0))
            return True
        except OSError:
            continue
    return False


def enabled(server: LocalServer, options: dict) -> bool:
    """Whether the proxy opens this listener with these options (a listener with no switch is always open)."""
    return server.enabled_key is None or bool(options.get(server.enabled_key, True))


def ports_option(options: dict) -> str:
    """The listeners as the capture addon reads them: "llamacpp:9082,ollama:9085" (it tells the servers apart by port)."""
    return ",".join(f"{s.id}:{options[s.port_key]}" for s in LOCAL_SERVERS)


def read_ports(text: str) -> dict[int, str]:
    """ports_option back: {port: server id}."""
    pairs = (part.split(":") for part in text.split(",") if ":" in part)
    return {int(port): sid for sid, port in pairs if sid in BY_ID and port.isdigit()}


#### [flow] ####
def listener(flow) -> str | None:
    """The id of the program (a server or a gateway) a flow of a reverse listener goes to, None for any other flow (the
    forward listener). A reverse flow with no mark was captured before servers had listeners of their own: the first
    one, the only one then."""
    from mitmproxy.proxy.mode_specs import ReverseMode

    if not isinstance(flow.client_conn.proxy_mode, ReverseMode):
        return None
    return flow.metadata.get(KEY, LOCAL_SERVERS[0].id)


def local_server(flow) -> str | None:
    """The id of the local model server a flow of a reverse listener goes to; None for any other flow (the forward
    listener, a gateway's listener)."""
    found = listener(flow)
    return None if found in {s.id for s in GATEWAYS} else found


def gateway(flow) -> str | None:
    """The id of the gateway a flow of a reverse listener goes through; None for any other flow."""
    found = listener(flow)
    return found if found in {s.id for s in GATEWAYS} else None


def base_of(flow) -> str:
    """The local server a reverse flow went to: scheme://host:port."""
    return f"{flow.request.scheme}://{flow.request.host}:{flow.request.port}"


def mark(flow, ports: dict[int, str]) -> None:
    """Write which server a reverse flow goes to, from the port of the listener it came in on (`ports`: read_ports). A
    flow marked already (a replay) keeps its mark."""
    from mitmproxy.proxy.mode_specs import ReverseMode

    mode = flow.client_conn.proxy_mode
    if isinstance(mode, ReverseMode) and KEY not in flow.metadata:
        flow.metadata[KEY] = ports.get(mode.listen_port(), LOCAL_SERVERS[0].id)
