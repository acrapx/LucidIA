# What LucidIA reads of a local server itself, right after each of its calls (capture/mitm/server.py runs it in a thread
# of its own): llama-server's slots, Ollama's models in memory... One module per server here, registered in AFTER_CALL by
# the id of the server (parsers/local_server.py). A server without one is only recorded through its calls.
from datetime import datetime

from ....contract.server_contract import ServerContract


#### [AfterCall] ####
class AfterCall:
    """The reading of one local server after a call. Override what the server has: nothing to read by default."""

    def reads(self, base: str, versioned: bool) -> list[tuple[str, str]]:
        """The routes to GET after a call, [(path, route)]. `versioned`: the route "version" was already read on this
        server in this run (it is asked once)."""
        return []

    def build(self, route: str, path: str, status: int, body: bytes, started: datetime, latency_ms: int, base: str,
              raw_ref: str, call: str) -> tuple[ServerContract, bytes | None]:
        """The record of one route's answer (parsers/server/<server>.py), and the copy kept of its body."""
        raise NotImplementedError

    def prepare(self, flow, call):
        """What the addon takes from the flow and the stored call, in its own thread, for `extra` (the flow is not read
        elsewhere). None: nothing more to do after the reads."""
        return None

    def extra(self, conn, base: str, prepared) -> None:
        """What is read or computed after the routes, in the reader's thread (its own connection)."""


from .llama import LlamaAfterCall  # noqa: E402
from .ollama import OllamaAfterCall  # noqa: E402

AFTER_CALL: dict[str, AfterCall] = {"llamacpp": LlamaAfterCall(), "ollama": OllamaAfterCall()}
