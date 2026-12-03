# What the addon keeps of a local model server beside the calls to its model: the requests to its other routes
# (parsers/server: slots, models in memory, embeddings, tokenize...), and, read by LucidIA itself right after each call,
# the state of the server (capture/mitm/servers/: one module per server says what it reads).
import logging
import queue
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

from mitmproxy.http import HTTPFlow

from ...contract.raw_contract import RawContract
from ...parsers.local_server import base_of
from ...parsers.server import SERVER_PARSERS
from ...storage import db, repository
from ..redact import REDACTED, redact_body
from .raw import secret_header, to_raw_contract
from .servers import AFTER_CALL

log = logging.getLogger("lucidia")
READ_TIMEOUT = 2.0  # seconds
OFF_FOR = 60.0  # a route that does not answer (server gone, or a route turned off): asked again after this


#### [record] ####
def record(conn, flow: HTTPFlow) -> bool:
    """Store a request to a server's other routes, with its raw copy (embeddings: without the vectors). False when
    no parser keeps it."""
    parser = next((p for p in SERVER_PARSERS if p.matches(flow)), None)
    if parser is None:
        return False
    contract, body = parser.parse(flow)
    raw = to_raw_contract(flow)
    raw.response_body = redact_body(body)
    repository.insert_raw_contract(conn, raw)
    repository.insert_server_contract(conn, contract)
    return True


#### [AfterCallReader] ####
class AfterCallReader:
    """Reads the state of a local server after each of its calls, in a thread of its own: the answer to the client
    never waits for it. What is read is the server's own (capture/mitm/servers/). One reading per call (origin
    "lucidia", after_call = the call). A server whose route does not answer is left alone for OFF_FOR seconds."""

    def __init__(self):
        self.jobs: queue.Queue = queue.Queue()
        self.off_until: dict[str, float] = {}
        self.versioned: set[str] = set()  # servers whose version was read in this run
        threading.Thread(target=self._run, name="lucidia-after-call", daemon=True).start()

    def after_call(self, flow: HTTPFlow, call, server: str) -> None:
        """`call`: the LLMContract of the call just stored; `server`: its id (parsers/local_server.py). A server with
        nothing to read is left alone."""
        reader = AFTER_CALL.get(server)
        if reader is not None:
            self.jobs.put((server, base_of(flow), call.raw_ref, reader.prepare(flow, call)))

    def stop(self) -> None:
        self.jobs.put(None)

    def _run(self) -> None:
        conn = None
        while (job := self.jobs.get()) is not None:
            server, base, call, prepared = job
            reader = AFTER_CALL[server]
            conn = conn or db.connect()  # its own connection: a connection is not shared between threads
            for path, route in reader.reads(base, base in self.versioned):
                try:
                    if self._read(conn, reader, base, path, route, call) and route == "version":
                        self.versioned.add(base)
                except Exception as e:  # the thread never dies: the next call is read again
                    log.error(f"[lucidia] {path} of {base} after {call}: {e!r}")
            if prepared is not None:
                try:
                    reader.extra(conn, base, prepared)
                except Exception as e:
                    log.error(f"[lucidia] after {call} on {base}: {e!r}")
        if conn is not None:
            conn.close()

    def _read(self, conn, reader, base: str, path: str, route: str, call: str) -> bool:
        """GET one route of the server and store it. False when it was not read."""
        url = f"{base}{path}"
        if time.monotonic() < self.off_until.get(url, 0):
            return False
        started, t0 = datetime.now(timezone.utc), time.monotonic()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # directly, never through a proxy
        try:
            with opener.open(url, timeout=READ_TIMEOUT) as r:
                status, headers, body = r.status, list(r.headers.items()), r.read()
        except urllib.error.HTTPError as e:
            status, headers, body = e.code, list(e.headers.items()), e.read()
        except OSError as e:
            self.off_until[url] = time.monotonic() + OFF_FOR
            log.info(f"[lucidia] {url} does not answer ({e!r}): not read for {OFF_FOR:.0f} s")
            return False
        if status in (404, 501):  # no such route, or turned off (llama-server --no-slots)
            self.off_until[url] = time.monotonic() + OFF_FOR
            log.info(f"[lucidia] {url}: HTTP {status}, not read for {OFF_FOR:.0f} s")
            return False
        ref = f"{route}-{uuid.uuid4()}"
        latency = round((time.monotonic() - t0) * 1000)
        contract, kept = reader.build(route, path, status, body, started, latency, base, ref, call)
        repository.insert_raw_contract(conn, RawContract(
            raw_ref=ref, request_headers=[], response_headers=[(k, REDACTED if secret_header(k) else v) for k, v in headers],
            request_body=None, response_body=redact_body(kept), request_line=f"GET {url} HTTP/1.1",
            response_line=f"HTTP/1.1 {status}"))
        repository.insert_server_contract(conn, contract)
        return True
