import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property


#### [WireExchange] ####
@dataclass
class WireExchange:
    """One HTTP exchange the proxy saw (request + response), as a client reads it: no proxy type, bodies decoded and
    parsed only when asked (most exchanges are not the client's own and are dropped after a look at the path)."""

    id: str                                       # id of the captured flow
    method: str
    path: str                                     # query string included
    headers: dict[str, str]                       # request headers, lowercase names
    status: int
    started_at: datetime                          # request sent by the client
    ended_at: datetime | None                     # full response received
    # () -> (request body, response body), decoded: called on first use only
    bodies: Callable[[], tuple[bytes | None, bytes | None]] = field(default=lambda: (None, None), repr=False)

    @cached_property
    def _bodies(self) -> tuple[bytes | None, bytes | None]:
        return self.bodies()

    @property
    def request_body(self) -> bytes | None:
        return self._bodies[0]

    @property
    def response_body(self) -> bytes | None:
        return self._bodies[1]

    @property
    def route(self) -> str:
        return self.path.split("?")[0]

    @cached_property
    def request(self) -> dict:
        """The request body as a JSON object, {} when it is not one."""
        return _json(self.request_body)

    @cached_property
    def response_text(self) -> str:
        return (self.response_body or b"").decode("utf-8", errors="replace")

    @cached_property
    def response(self) -> dict:
        """The response body as a JSON object, {} when it is not one (a stream: see response_text)."""
        return _json(self.response_body)

    @property
    def duration_ms(self) -> int | None:
        return round((self.ended_at - self.started_at).total_seconds() * 1000) if self.ended_at else None


def _json(raw: bytes | None) -> dict:
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
