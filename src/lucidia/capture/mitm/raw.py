from datetime import datetime, timezone

from mitmproxy.http import Headers, HTTPFlow

from ...contract.raw_contract import RawContract
from ...contract.wire_contract import WireExchange
from ..redact import REDACTED, redact_body

# Header values never written to disk (compared lowercase), also at the end of a longer name: a proxy that forwards
# headers under a prefix of its own (x-<proxy>-header-authorization) carries the same credentials.
REDACTED_HEADERS = {"authorization", "proxy-authorization", "x-api-key", "api-key", "x-auth-token", "cookie", "set-cookie"}


#### [to_raw_contract] ####
def to_raw_contract(flow: HTTPFlow) -> RawContract:
    """Copy a flow's start lines, headers and decoded bodies, with credentials redacted."""
    req, resp = flow.request, flow.response
    return RawContract(
        raw_ref=flow.id,
        request_headers=_redact_headers(req.headers),
        response_headers=_redact_headers(resp.headers) if resp else [],
        request_body=redact_body(req.get_content(strict=False)),
        response_body=redact_body(resp.get_content(strict=False)) if resp else None,
        request_line=redact_body(f"{req.method} {req.pretty_url} {req.http_version}".encode()).decode(),
        # HTTP/2 has no reason phrase: the line then ends with the status code.
        response_line=f"{resp.http_version} {resp.status_code} {resp.reason}".rstrip() if resp else None,
    )


def _redact_headers(headers: Headers) -> list[tuple[str, str]]:
    return [(k, REDACTED if secret_header(k) else v) for k, v in headers.items(multi=True)]


def secret_header(name: str) -> bool:
    name = name.lower()
    return name in REDACTED_HEADERS or any(name.endswith("-" + h) for h in REDACTED_HEADERS)


#### [to_exchange] ####
def to_exchange(flow: HTTPFlow) -> WireExchange:
    """A flow as the clients read it (clients/base.py, wire_log): decoded bodies, lowercase headers, credentials out."""
    req, resp = flow.request, flow.response
    return WireExchange(
        id=flow.id, method=req.method, path=req.path,
        headers={k.lower(): v for k, v in req.headers.items() if not secret_header(k)},
        status=resp.status_code if resp else 0,
        started_at=datetime.fromtimestamp(req.timestamp_start, tz=timezone.utc),
        ended_at=datetime.fromtimestamp(resp.timestamp_end, tz=timezone.utc) if resp and resp.timestamp_end else None,
        bodies=lambda: (req.get_content(strict=False), resp.get_content(strict=False) if resp else None),
    )
