# FastAPI app: the JSON API, the pages built from web/ (dist/), the logos of the integrations.
import ipaddress
import time
from collections import deque
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

from .. import pricing
from ..storage import db
from ..integrations import LOGO_DIR
from .routes import DIST_DIR, NETWORK_POLLS, NO_CACHE, router


#### [NoCacheStaticFiles] ####
class NoCacheStaticFiles(StaticFiles):
    """Browser revalidates every file (304 when unchanged): after an update, a cached index.html
    never runs against newer files (or the reverse), which breaks the page silently."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(NO_CACHE)
        return response


#### [local_host] ####
def local_host(header: str | None) -> bool:
    """Whether a Host header names this machine by its loopback: "127.0.0.1:9084", "localhost:9084", "[::1]:9084".
    A page of another website sends its own name, even when that name resolves to 127.0.0.1 (DNS rebinding): refused,
    it can neither read the pages' data nor send their confirmation headers."""
    host = (header or "").strip().lower()
    if host.startswith("["):  # [::1]:9084
        host = host[1:host.index("]")] if "]" in host else ""
    elif host.count(":") == 1:  # 127.0.0.1:9084, localhost:9084
        host = host.split(":")[0]
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


#### [create_app] ####
def create_app(db_path: Path, labels_path: Path) -> FastAPI:
    app = FastAPI(title="LucidIA")
    app.state.db_path = db_path
    app.state.labels_path = labels_path
    # When the pages read the database (the network map lights the dashboard's line with them). System › Running's
    # own polling is left out: it would keep that line lit by itself.
    app.state.reads = deque(maxlen=4096)

    @app.middleware("http")
    async def count_reads(request: Request, call_next):
        path = request.url.path
        if request.method == "GET" and path.startswith("/api/") and path not in NETWORK_POLLS:
            app.state.reads.append(time.monotonic())
        return await call_next(request)

    # Declared last, so it runs first: nothing of the app answers a request that names another host.
    @app.middleware("http")
    async def this_machine_only(request: Request, call_next):
        if not local_host(request.headers.get("host")):
            return PlainTextResponse("Invalid Host header", status_code=400)
        return await call_next(request)

    conn = db.connect(db_path)
    try:
        pricing.load(conn)  # the prices edited in System › Prices, over the providers' lists
    finally:
        conn.close()
    app.include_router(router)
    # the pages, built by Vite from web/ (their files carry a hash of their content: a new build, new names)
    app.mount("/assets", StaticFiles(directory=DIST_DIR / "assets", check_dir=False), name="assets")
    app.mount("/logos", NoCacheStaticFiles(directory=LOGO_DIR), name="logos")
    return app
