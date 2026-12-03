# The log of a client that keeps none LucidIA can read, rebuilt from its traffic (Client.wire_log). Called by the
# proxy addon on every exchange: the first client that recognises it gives its entries, which are then stored and
# parsed exactly like the lines of a log file (collector.py), secrets redacted first. Client-agnostic.
import json
import sqlite3

from ... import clients
from ...contract.raw_contract import RawEntryContract
from ...contract.wire_contract import WireExchange
from ...storage import repository
from ..redact import redact_body

SOURCE_PREFIX = repository.WIRE_SOURCE  # raw_entries.source of a rebuilt entry: "wire:<flow id>"


#### [collect_exchange] ####
def collect_exchange(conn: sqlite3.Connection, exchange: WireExchange) -> int:
    """Store the entries the exchange gives its client, and their events, in one transaction. An entry already stored
    (same id: the same message sent again with the whole history) is skipped. Return the number of new events."""
    for client in clients.CLIENTS.values():
        entries = client.wire_log(conn, exchange) if client.wire_log else []
        if entries:
            with conn:
                return sum(_store(conn, client, entry, SOURCE_PREFIX + exchange.id) for entry in entries)
    return 0


def _store(conn: sqlite3.Connection, client, entry: dict, source: str) -> int:
    line = redact_body(json.dumps(entry, ensure_ascii=False, default=str).encode())
    entry = json.loads(line)
    events = client.parser.parse(entry, source)
    if not events:
        return 0
    stored = repository.insert_raw_entry(conn, RawEntryContract(repository.entry_ref(events[0].raw_ref), source, line), commit=False)
    if not stored:  # already rebuilt from an earlier exchange
        return 0
    return sum(repository.insert_harness_contract(conn, e, commit=False) for e in events)


#### [reparse] ####
def reparse(conn: sqlite3.Connection) -> int:
    """Parse every stored rebuilt entry again, with the current parsers (`harness collect --rebuild`: their events are
    deleted, the entries are kept since no log holds them). Return the number of events stored."""
    stored = 0
    rows = conn.execute("SELECT raw_ref, source, entry FROM raw_entries WHERE substr(source, 1, ?) = ? ORDER BY rowid",
                        (len(SOURCE_PREFIX), SOURCE_PREFIX)).fetchall()
    with conn:
        for raw_ref, source, blob in rows:
            client = clients.get(raw_ref.split(":", 1)[0])
            entry = repository.decompress_entry(blob)
            if client is None or not isinstance(entry, dict):
                continue
            stored += sum(repository.insert_harness_contract(conn, e, commit=False) for e in client.parser.parse(entry, source))
    return stored
