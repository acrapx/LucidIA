# How a client is routed through LucidIA's proxy (forward mode): the client keeps calling its provider, its HTTPS goes
# through the proxy, and it trusts the proxy's certificate authority. A client only says where it reads its environment
# and how a change reaches it (clients/<client>/connect.py); core/connect.py writes the variables, remembers what it
# changed, and puts back what was there before.
#
# A client has four ways to reach its model (core/connect.py: PATHS), two choices that do not depend on each other:
# its route (straight to the provider, or through a gateway such as LiteLLM) and whether LucidIA watches (through its
# proxy). `direct`, `lucidia` (provider, watched), `litellm` (gateway, not watched), `litellm+lucidia` (gateway, watched).
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

# How the file holding the client's environment is written.
FORMATS = {
    "json-env": "the \"env\" object of a JSON settings file",
    "dotenv": "KEY=value lines",
}


#### [Connector] ####
@dataclass(frozen=True)
class Connector:
    id: str                              # the client's id (clients/), also used on the command line
    name: str                            # in sentences and on the pages
    file: Callable[[], Path]             # the file the client reads its environment from (called: HOME may change)
    format: str                          # a key of FORMATS
    installed: Callable[[], bool]        # the client is on this machine
    applies: str                         # when a change reaches it, said after a connect or a disconnect
    # Makes a change reach it now (a restart of its background service): what was done, or None when nothing was.
    reload: Callable[[], str | None] | None = None
    # The programs behind a listener it can be routed through (parsers/local_server.py: LOCAL_SERVERS, the gateways and
    # the local model servers), by id: the variable of its file that carries that program's address. Empty: it only goes
    # straight to its provider, and `gateway_note` says why.
    gateways: dict[str, str] = field(default_factory=dict)
    gateway_note: str | None = None
    # Variables that give it the credential a gateway asks for (names only: LucidIA never reads or writes their values).
    gateway_auth: tuple[str, ...] = ()
    # Variables that name the model it asks for. Written when a model is picked for a route through a program: a local
    # model server only knows its own models, a gateway its aliases. The first one is read back as the model it uses.
    model_vars: tuple[str, ...] = ()
