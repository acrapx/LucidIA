# Reads client logs (JSON lines) into SQLite: each line is redacted, parsed into events, stored with its raw entry.
# Client-agnostic: which files to read and how to parse them come from the client (clients/, Client.logs and .parser).
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from ...contract.raw_contract import RawEntryContract
from ...parsers.harness.base import HarnessParser
from ...storage import repository
from ..redact import redact_body


@dataclass
class CollectStats:
    files: int = 0          # files that had new lines
    entries: int = 0        # lines read
    events: int = 0         # events stored (already stored ones not counted)
    ignored: int = 0        # lines giving no event (bookkeeping entries)
    unreadable: int = 0     # lines that are not JSON

    def add(self, other: "CollectStats") -> None:
        for name in self.__dataclass_fields__:
            setattr(self, name, getattr(self, name) + getattr(other, name))


#### [collect_file] ####
def collect_file(conn: sqlite3.Connection, path: Path, parser: HarnessParser) -> CollectStats:
    """Read the lines added to `path` since the last call (offset kept in harness_sources), in one transaction.
    A line still being written (no newline yet) is left for the next call. A file that shrank (rewritten) is
    read again from the start: stored events are skipped, so nothing is duplicated."""
    stats = CollectStats()
    size = path.stat().st_size
    offset = repository.get_source_offset(conn, str(path))
    if offset > size:
        offset = 0
    if offset == size:
        return stats
    with path.open("rb") as f:
        f.seek(offset)
        data = f.read(size - offset)
    end = data.rfind(b"\n")
    if end < 0:
        return stats
    with conn:
        for line in data[:end + 1].splitlines():
            if not line.strip():
                continue
            stats.entries += 1
            line = redact_body(line)  # before anything is parsed or stored
            try:
                entry = json.loads(line)
            except ValueError:
                stats.unreadable += 1
                continue
            events = parser.parse(entry, str(path)) if isinstance(entry, dict) else []
            if not events:
                stats.ignored += 1
                continue
            repository.insert_raw_entry(conn, RawEntryContract(events[0].raw_ref.rsplit("#", 1)[0], str(path), line), commit=False)
            stats.events += sum(repository.insert_harness_contract(conn, e, commit=False) for e in events)
        repository.set_source_offset(conn, str(path), offset + end + 1, commit=False)
    stats.files = 1
    return stats


def collect(conn: sqlite3.Connection, paths: list[Path], parser: HarnessParser) -> CollectStats:
    total = CollectStats()
    for path in paths:
        total.add(collect_file(conn, path, parser))
    return total


#### [collect_read] ####
def collect_read(conn: sqlite3.Connection, path: Path, client, sessions: set[str] | None) -> CollectStats:
    """A log that is not a file of lines (Client.read_log: a database): what is new since each cursor, one
    transaction per cursor. Each entry is stored as a JSON line, redacted, like a line of a file."""
    stats = CollectStats()
    for key, cursor, entries in client.read_log(path, sessions, lambda k: repository.get_source_offset(conn, k)):
        with conn:
            for entry in entries:
                stats.entries += 1
                line = redact_body(json.dumps(entry, ensure_ascii=False, default=str).encode())
                entry = json.loads(line)
                events = client.parser.parse(entry, str(path))
                if not events:
                    stats.ignored += 1
                    continue
                repository.insert_raw_entry(conn, RawEntryContract(events[0].raw_ref.rsplit("#", 1)[0], str(path), line), commit=False)
                stats.events += sum(repository.insert_harness_contract(conn, e, commit=False) for e in events)
            repository.set_source_offset(conn, key, cursor, commit=False)
        stats.files += 1
    return stats


#### [collect_client] ####
def collect_client(conn: sqlite3.Connection, client, base: Path | None, sessions: set[str] | None) -> CollectStats:
    """Everything new in one client's logs, whatever they are: files of JSON lines (.jsonl), read by offset, and
    the others through the client's read_log (a database). A client can have both (Hermes: its hook files and its
    state database)."""
    paths = client.logs(base, sessions)
    if client.read_log is None:
        return collect(conn, paths, client.parser)
    total = collect(conn, [p for p in paths if p.suffix == ".jsonl"], client.parser)
    for path in (p for p in paths if p.suffix != ".jsonl"):
        total.add(collect_read(conn, path, client, sessions))
    return total
