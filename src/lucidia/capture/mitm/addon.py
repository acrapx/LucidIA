# Loaded by mitmdump with -s: absolute imports only (the lucidia package comes from the project venv).
# mitmproxy reads this file again whenever it changes, but not the modules it imports: after a change here, restart
# the proxy (`lucidia restart proxy`), or the new code runs against the old modules.
from mitmproxy import ctx
from mitmproxy.http import HTTPFlow

from lucidia.capture.harness.wire import collect_exchange
from lucidia.capture.mitm import server
from lucidia.capture.mitm.guard import refused
from lucidia.capture.mitm.raw import to_exchange, to_raw_contract
from lucidia.config import context_window
from lucidia.core.services import mark_addon
from lucidia.parsers import local_server
from lucidia.parsers.llm import LLM_PARSERS
from lucidia.storage import db, repository


#### [LucidiaAddon] ####
class LucidiaAddon:
    """Every LLM response is stored raw (redacted), then parsed by the first matching parser into SQLite. A local
    server's other routes (slots, models in memory, embeddings...) are kept too, and its state is read after each call.
    Every exchange is also offered to the clients that keep no log: their log is rebuilt from it (capture/harness/wire.py)."""

    def __init__(self):
        self.conn = db.connect()
        self.after = server.AfterCallReader()
        self.listeners = ("", {})  # the listeners option as read last, and its {port: server id}

    def load(self, loader):
        loader.add_option(local_server.PORTS_OPTION, str, local_server.ports_option(local_server.defaults()),
                          "The reverse listeners as 'server:port' pairs: the flows of each local server are told apart "
                          "by the listener they came in on.")

    def requestheaders(self, flow: HTTPFlow):
        """Which local server a reverse flow goes to, written in the flow (parsers/local_server.py)."""
        text = getattr(ctx.options, local_server.PORTS_OPTION)
        if text != self.listeners[0]:
            self.listeners = (text, local_server.read_ports(text))
        local_server.mark(flow, self.listeners[1])

    def server_connect(self, data):
        """Just before a connection to a destination: the forward listener never relays to this machine nor to a
        link-local address (capture/mitm/guard.py). Setting the server's error makes mitmproxy drop the connection."""
        address = data.server.address
        why = refused(data.client.proxy_mode.type_name, address[0] if address else None)
        if why:
            data.server.error = why
            ctx.log.warn(f"[lucidia] {why}")

    def running(self):
        """Called by mitmproxy once the proxy is up: tells `lucidia status` this addon is loaded in this process."""
        try:
            mark_addon()
        except OSError as e:  # the status says "not loaded"; the capture itself is not affected
            ctx.log.error(f"[lucidia] addon mark not written: {e!r}")

    def response(self, flow: HTTPFlow):
        """Called by mitmproxy on every response received, on all listeners (forward and reverse)."""
        if not self.llm_call(flow):
            try:
                server.record(self.conn, flow)
            except Exception as e:  # same: a server's other routes are never worth the traffic
                ctx.log.error(f"[lucidia] server request {flow.request.path} failed: {e!r}")
        try:
            collect_exchange(self.conn, to_exchange(flow))
        except Exception as e:  # same: a client's log is never worth the traffic
            ctx.log.error(f"[lucidia] client log from flow {flow.id} failed: {e!r}")

    def llm_call(self, flow: HTTPFlow) -> bool:
        """Store the call if a parser knows it. True when one does."""
        parser = next((p for p in LLM_PARSERS if p.matches(flow)), None)
        if parser is None:
            return False
        repository.insert_raw_contract(self.conn, to_raw_contract(flow))  # stored before parsing: kept even if parse fails
        try:
            contract = parser.parse(flow)
        except Exception as e:  # a parser bug must never break the proxied traffic
            ctx.log.error(f"[lucidia] {type(parser).__name__} failed on flow {flow.id}: {e!r}")
            return True
        contract.context_window = contract.context_window or context_window(contract.model)  # parser value wins
        if repository.insert_llm_contract(self.conn, contract):
            ctx.log.info(f"[lucidia] {contract.model} in={contract.tokens_in} "
                         f"cache_rd={contract.cache_read_tokens} cache_wr={contract.cache_creation_tokens} "
                         f"out={contract.tokens_out} {contract.latency_ms}ms")
        # A local server (behind its reverse listener): its state after this call (what it says is its own:
        # capture/mitm/servers/).
        if (kind := local_server.local_server(flow)) and contract.status_code < 400:
            self.after.after_call(flow, contract, kind)
        return True

    def done(self):
        self.after.stop()
        self.conn.close()


addons = [LucidiaAddon()]
