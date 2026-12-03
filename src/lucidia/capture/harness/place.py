# Where a stored log entry sits in its log file, read now: its line number and the lines around it, secrets masked
# as when it was collected. The entry is the line the collector read (redacted), so the line it came from is the one
# that, redacted the same way, is equal to it: only the lines holding its id are compared, every line if none matches
# (an entry with no id in its text).
from pathlib import Path

from ..redact import redact_body

CONTEXT_CHARS = 300      # a line around the entry is cut there: the log lines can be tens of kB long
ENTRY_CHARS = 200_000    # the entry itself, past this: cut


def locate(path: Path, stored: bytes, entry_id: str | None, around: int = 12) -> dict:
    """The line of `stored` in `path` (1-based, None when the file no longer holds it), the file's size and line
    count, and the lines around it (`around` before and after), each cut when long."""
    data = path.read_bytes()
    lines = data.splitlines()
    key = entry_id.encode() if entry_id else None
    index = _find(lines, stored, key)
    if index is None:
        return {"path": str(path), "bytes": len(data), "lines": len(lines), "line": None, "first_line": None, "rows": []}
    start, stop = max(0, index - around), min(len(lines), index + around + 1)
    rows = [_row(n + 1, redact_body(lines[n]), ENTRY_CHARS if n == index else CONTEXT_CHARS) for n in range(start, stop)]
    return {"path": str(path), "bytes": len(data), "lines": len(lines), "line": index + 1, "first_line": start + 1, "rows": rows}


def _find(lines: list[bytes], stored: bytes, key: bytes | None) -> int | None:
    want = stored.strip()
    if key:
        for n, line in enumerate(lines):
            if key in line and redact_body(line.strip()) == want:
                return n
    for n, line in enumerate(lines):
        if redact_body(line.strip()) == want:
            return n
    return None


def _row(number: int, line: bytes, limit: int) -> dict:
    text = line.decode("utf-8", errors="replace")
    return {"n": number, "text": text[:limit], "cut": max(0, len(text) - limit)}
