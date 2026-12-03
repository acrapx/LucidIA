from dataclasses import dataclass


#### [RawContract] ####
@dataclass
class RawContract:
    """Raw content of one captured call (prompt, response, headers), credentials already redacted."""

    raw_ref: str                                  # same id as LLMContract.raw_ref
    request_headers: list[tuple[str, str]]        # in order, duplicates kept
    response_headers: list[tuple[str, str]]
    request_body: bytes | None                    # decoded (no gzip/br), as sent by the client
    response_body: bytes | None                   # decoded, full SSE stream for streamed calls
    request_line: str | None = None               # as mitmproxy shows it: "POST https://host/path?query HTTP/1.1"
    response_line: str | None = None              # "HTTP/1.1 200 OK". None: captured before start lines were stored


#### [RawEntryContract] ####
@dataclass
class RawEntryContract:
    """One entry of a client log (e.g. a line of a session transcript), secrets already redacted."""

    raw_ref: str                                  # same id as HarnessContract.raw_ref (for an entry giving several events: their common prefix)
    source: str                                   # where it was read: log file path
    entry: bytes                                  # the entry as read (JSON line)
