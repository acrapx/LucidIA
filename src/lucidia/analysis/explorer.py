# Explorer (IA/PLAN_REFONTE.md, page 4): every stored row, a page at a time, filtered, sorted and counted here. The
# page shows what this gives: a tab (all, calls, gateway, events, server) is a definition of the glossary
# (analysis/metrics.py), its counters are the glossary's figures for exactly the rows the filters keep, so a figure
# here and the same figure on Stats agree.
#
#   tab      all | calls (inference; `other` adds the requests that carried no messages) | gateway (requests through
#            a gateway) | events (harness log lines) | server (a local server's other routes)
#   source   one provider, harness, gateway or server of that tab (its id)
#   q        text in the row's fields; with `bodies`, or in its raw content (start lines, headers, bodies, log entry)
#   filters  {field: expression}: 1000, >1000, <=50, !=0, 10..200, null, !null, text, !text; a date: a..b (ISO, an
#            end may be left out), -15m / -1h / -7d (the last 15 minutes, hour, 7 days, counted when asked)
#   sort     a field of FIELDS, asc or desc (default: newest first)
import json
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .. import clients, pricing
from ..parsers.llm import GATEWAY_NAMES, VENDOR_NAMES, maker_of
from ..parsers.local_server import BY_ID as SERVERS
from ..storage import repository
from . import metrics

PAGE_SIZE = 100
MAX_PAGE_SIZE = 500

TABS = {
    "all": "1",
    "calls": metrics.CALL,
    "gateway": f"{metrics.REQUEST} AND json_extract(payload, '$.gateway') IS NOT NULL",
    "events": metrics.EVENT,
    "server": metrics.SERVER_REQUEST,
}
OTHER_REQUESTS = f"{metrics.REQUEST} AND json_extract(payload, '$.message_count') IS NULL"  # calls tab, `other` on


def _json(field: str) -> str:
    return f"json_extract(payload, '$.{field}')"


# The fields a filter or a sort may name, and the SQL that reads each. The type and the layer (by) are not here: their
# rules live in another database and are applied after the query. The API price is, through a function ready() gives
# the connection (pricing.py: the same figure as the row's `cost`).
NUMBERS = ("tokens", "inputs", "dimensions", "gateway_cost", "gateway_overhead_ms", "gateway_retries",
           "gateway_fallbacks", "status_code", "message_count", "tokens_in", "cache_read_tokens",
           "cache_creation_tokens", "tokens_out", "thinking_tokens", "latency_ms", "gen_tps", "prefill_tps",
           "prefill_ms", "generation_ms", "chars", "duration_ms")
TEXTS = ("event", "name", "hook_event", "hook_matcher", "route", "summary", "origin", "slot_action", "after_call",
         "api_format", "http_method", "endpoint", "model", "gateway", "gateway_model", "gateway_call_id",
         "gateway_detail", "session_source", "remote_session_id", "request_class", "tool_calls", "request_id",
         "client_request_id", "vendor")


@dataclass(frozen=True)
class Field:
    sql: str
    number: bool
    date: bool = False


# The context of a call: what the model read, new or from the cache (in + cache read + cache write); none when the
# provider gave none of the three. The cache share: what of it came from the cache.
_PARTS = [_json(p) for p in ("tokens_in", "cache_read_tokens", "cache_creation_tokens")]
CONTEXT_SQL = (f"(CASE WHEN {' AND '.join(f'{p} IS NULL' for p in _PARTS)} THEN NULL "
               f"ELSE {' + '.join(f'COALESCE({p}, 0)' for p in _PARTS)} END)")
CACHE_SHARE_SQL = f"(CAST(COALESCE({_PARTS[1]}, 0) AS REAL) / NULLIF({CONTEXT_SQL}, 0))"

FIELDS = {"seq": Field("rowid", True), "kind": Field("kind", False), "source": Field("source", False),
          "started_at": Field("started_at", False, date=True), "session_id": Field("session_id", False),
          "ctx_tokens": Field(CONTEXT_SQL, True), "cache_hit": Field(CACHE_SHARE_SQL, True),
          "cost": Field("(CASE WHEN kind = 'llm' THEN lucidia_cost(payload) END)", True),
          **{f: Field(_json(f), True) for f in NUMBERS}, **{f: Field(_json(f), False) for f in TEXTS}}


def _cost(payload: str) -> float | None:
    priced = pricing.call_cost(json.loads(payload))
    return priced["total"] if priced else None


def ready(conn: sqlite3.Connection) -> sqlite3.Connection:
    """The connection, able to run what FIELDS asks of it (the API price of a call)."""
    conn.create_function("lucidia_cost", 1, _cost, deterministic=True)
    return conn


def context_of(record: dict) -> int | None:
    """The context of one call, as CONTEXT_SQL counts it."""
    parts = [record.get(p) for p in ("tokens_in", "cache_read_tokens", "cache_creation_tokens")]
    return None if all(v is None for v in parts) else sum(v or 0 for v in parts)


def _worked_out(record: dict) -> dict:
    """What the page shows and does not work out itself: the context, the cache share, the names of the source and
    of the gateway."""
    ctx = context_of(record)
    record["ctx_tokens"] = ctx
    record["cache_hit"] = (record.get("cache_read_tokens") or 0) / ctx if ctx else None
    record["source_name"] = name_of(record["kind"], record.get("source") or record.get("vendor") or record.get("client") or "")
    if record["kind"] == "llm" and record.get("model"):
        record["model_maker"] = maker_of(record.get("vendor"), record["model"])  # whose model: the key of its mark
    if record.get("gateway"):
        record["gateway_name"] = name_of("gateway", record["gateway"])
    return record

_RANGE = re.compile(r"^(-?\d+(?:\.\d+)?)\s*\.\.\s*(-?\d+(?:\.\d+)?)$")
_COMPARE = re.compile(r"^(>=|<=|!=|>|<|=)?\s*(-?\d+(?:\.\d+)?)$")
_SINCE = re.compile(r"^-(\d+)\s*([mhdw])$")
_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}
_DATE_HELP = "a date: a..b (ISO, an end may be left out), or -15m, -1h, -7d"


class BadQuery(ValueError):
    """A tab, a field or a filter this module does not know. `field`: the column it is about, if one."""

    def __init__(self, message: str, field: str | None = None):
        super().__init__(message)
        self.field = field


def condition(field: str, expr: str | dict) -> tuple[str, list]:
    """The SQL condition one column filter makes, with its parameters. `expr`: a text expression (1000, >1000, <=50,
    !=0, 10..200, null, !null, text, !text), or the values picked in a column's menu: {"in": [...]} keeps the rows
    with one of them, {"out": [...]} the others; None among them stands for no value."""
    f = FIELDS.get(field)
    if f is None:
        raise BadQuery(f"unknown field: {field}", field)
    if isinstance(expr, dict):
        return _picked(field, f, expr)
    expr = expr.strip()
    if expr == "null":
        return f"{f.sql} IS NULL", []
    if expr == "!null":
        return f"{f.sql} IS NOT NULL", []
    if f.date:
        return _dated(field, f, expr)
    if f.number:
        if m := _RANGE.match(expr):
            return f"{f.sql} BETWEEN ? AND ?", [float(m[1]), float(m[2])]
        if m := _COMPARE.match(expr):
            op = m[1] or "="
            return f"{f.sql} {op} ?", [float(m[2])]
        raise BadQuery("a number, >n, <=n, !=n, a..b, null or !null", field)
    if expr.startswith("!"):
        return f"({f.sql} IS NULL OR {f.sql} NOT LIKE ? ESCAPE '\\')", [f"%{_like(expr[1:])}%"]
    return f"{f.sql} LIKE ? ESCAPE '\\'", [f"%{_like(expr)}%"]


def _instant(text: str, field: str) -> str:
    """An ISO date or date and time, as UTC in the stored form (2026-11-18T10:06:57+00:00); without a zone: UTC."""
    try:
        t = datetime.fromisoformat(text.strip())
    except ValueError:
        raise BadQuery(_DATE_HELP, field) from None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(timezone.utc).isoformat()


def _dated(field: str, f: Field, expr: str) -> tuple[str, list]:
    """a..b (either end may be left out: from a, up to b, b excluded), or -Nm / -Nh / -Nd / -Nw: the rows of the last
    N minutes, hours, days or weeks, counted when asked. Compared through julianday(), whatever the zone and the
    precision a row was stored with."""
    if m := _SINCE.match(expr):
        since = datetime.now(timezone.utc) - timedelta(**{_UNITS[m[2]]: int(m[1])})
        return f"julianday({f.sql}) >= julianday(?)", [since.isoformat()]
    a, sep, b = expr.partition("..")
    if not sep or not (a.strip() or b.strip()):
        raise BadQuery(_DATE_HELP, field)
    parts, args = [], []
    if a.strip():
        parts.append(f"julianday({f.sql}) >= julianday(?)")
        args.append(_instant(a, field))
    if b.strip():
        parts.append(f"julianday({f.sql}) < julianday(?)")
        args.append(_instant(b, field))
    return f"({' AND '.join(parts)})", args


def _picked(field: str, f: Field, expr: dict) -> tuple[str, list]:
    """{"in": values} or {"out": values}: a value list, None for the rows without a value."""
    if len(expr) != 1 or next(iter(expr)) not in ("in", "out") or not isinstance(next(iter(expr.values())), list):
        raise BadQuery('{"in": [values]} or {"out": [values]}', field)
    (way, values), = expr.items()
    if not values or any(not isinstance(v, (str, int, float)) and v is not None for v in values):
        raise BadQuery("a list of values (text, numbers, null)", field)
    plain = [v for v in values if v is not None]
    has_null = len(plain) < len(values)
    listed = f"{f.sql} IN ({', '.join('?' * len(plain))})" if plain else "0"
    if way == "in":
        return f"({listed}{f' OR {f.sql} IS NULL' if has_null else ''})", plain
    # NOT IN leaves out the rows without a value: they stay unless null is among the values left out
    return f"(NOT {listed}{f' AND {f.sql} IS NOT NULL' if has_null else f' OR {f.sql} IS NULL'})", plain


def _like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def where(tab: str, source: str | None = None, other: bool = False, q: str | None = None,
          filters: dict[str, str | dict] | None = None, bodies: bool = False) -> tuple[str, list]:
    """The WHERE clause (without the word) and its parameters for one view of the explorer. `bodies`: `q` also matches
    the raw content, through the rows find_in_bodies() put on the connection first."""
    if tab not in TABS:
        raise BadQuery(f"unknown tab: {tab}")
    parts, args = [f"({TABS[tab]})" if not (tab == "calls" and other) else f"({metrics.REQUEST})"], []
    if source:
        if tab == "gateway":
            parts.append(f"{_json('gateway')} = ?")
        else:
            parts.append("source = ?")
        args.append(source)
    if q:
        in_bodies = f" OR rowid IN (SELECT seq FROM temp.{HITS_TABLE})" if bodies else ""
        parts.append(f"(payload LIKE ? ESCAPE '\\'{in_bodies})")
        args.append(f"%{_like(q)}%")
    for field, expr in (filters or {}).items():
        if expr is None or (not isinstance(expr, dict) and not str(expr).strip()):
            continue
        sql, extra = condition(field, expr if isinstance(expr, dict) else str(expr))
        parts.append(sql)
        args += extra
    return " AND ".join(parts), args


def rows(conn: sqlite3.Connection, clause: str, args: list, sort: str = "seq", desc: bool = True,
         page: int = 1, size: int = PAGE_SIZE, after: int = 0) -> list[dict]:
    """One page of rows, as the calls table always had them: the record's fields + seq + kind."""
    f = FIELDS.get(sort)
    if f is None:
        raise BadQuery(f"unknown field: {sort}", sort)
    ready(conn)
    size = max(1, min(int(size), MAX_PAGE_SIZE))
    order = f"{f.sql} {'DESC' if desc else 'ASC'} NULLS LAST, rowid {'DESC' if desc else 'ASC'}"
    sql = (f"SELECT rowid, kind, source, payload FROM events WHERE {clause}{' AND rowid > ?' if after else ''} "
           f"ORDER BY {order} LIMIT ? OFFSET ?")
    params = args + ([after] if after else []) + [size, (max(1, int(page)) - 1) * size]
    out = [_worked_out({**json.loads(payload), "seq": seq, "kind": kind, "source": source})
           for seq, kind, source, payload in conn.execute(sql, params)]
    _harnesses(conn, out)
    return out


def _harnesses(conn: sqlite3.Connection, records: list[dict]) -> None:
    """The harness of each call, the one whose session it is (its log names it): `harness` (its id, the key of its
    mark) and `harness_name`. A harness's own event: itself. A call no harness log tells of: neither."""
    sessions = sorted({r["session_id"] for r in records if r["kind"] == "llm" and r.get("session_id")})
    found: dict[str, str] = {}
    for i in range(0, len(sessions), 500):
        part = sessions[i:i + 500]
        found.update(conn.execute(f"SELECT session_id, MIN(source) FROM events WHERE kind = 'harness' AND session_id IN "
                                  f"({','.join('?' * len(part))}) GROUP BY session_id", part).fetchall())
    for r in records:
        harness = r["source"] if r["kind"] == "harness" else found.get(r.get("session_id") or "")
        if harness:
            r["harness"], r["harness_name"] = harness, name_of("harness", harness)


def count(conn: sqlite3.Connection, clause: str, args: list) -> int:
    return ready(conn).execute(f"SELECT COUNT(*) FROM events WHERE {clause}", args).fetchone()[0]


def counters(conn: sqlite3.Connection, tab: str, clause: str, args: list) -> dict:
    """The glossary's figures for the rows a view keeps, and only those of its tab: rows and sessions everywhere;
    calls, context, cache share, output, API price, latency p50 / p95 and errors where there are calls; events and
    the characters they add; server requests. Latency and price: calls (inferences) only."""
    out = {"rows": count(conn, clause, args),
           "sessions": conn.execute(f"SELECT COUNT(DISTINCT session_id) FROM events WHERE ({clause}) AND session_id IS NOT NULL"
                                    f" AND {metrics.SESSION_MEMBER}", args).fetchone()[0]}
    if tab in ("calls", "gateway", "all"):
        calls = [json.loads(p) for (p,) in conn.execute(f"SELECT payload FROM events WHERE ({clause}) AND {metrics.CALL}", args)]
        ctx = sum(context_of(c) or 0 for c in calls)
        read = sum(c.get("cache_read_tokens") or 0 for c in calls)
        priced = [p["total"] for c in calls if (p := pricing.call_cost(c))]
        lat = sorted(c["latency_ms"] for c in calls if c.get("latency_ms") is not None)
        out.update(calls=len(calls), context=ctx, cache_share=read / ctx if ctx else None,
                   tokens_out=sum(c.get("tokens_out") or 0 for c in calls),
                   cost=sum(priced) if priced else None, unpriced=len(calls) - len(priced),
                   latency_p50=lat[(len(lat) - 1) // 2] if lat else None,
                   latency_p95=lat[min(len(lat) - 1, int(0.95 * len(lat)))] if lat else None,
                   errors=sum(1 for c in calls if (c.get("status_code") or 0) >= 400))
    if tab in ("events", "all"):
        ev, chars = conn.execute(f"SELECT COUNT(*), SUM({_json('chars')}) FROM events WHERE ({clause}) AND {metrics.EVENT}",
                                 args).fetchone()
        out.update(events=ev, chars=chars or 0)
    if tab in ("server", "all"):
        out["server_requests"] = conn.execute(f"SELECT COUNT(*) FROM events WHERE ({clause}) AND {metrics.SERVER_REQUEST}",
                                              args).fetchone()[0]
    return out


def name_of(kind: str, source: str) -> str:
    """The name a page shows for a row's source: the provider, the harness, the server or the gateway."""
    if kind == "harness":
        c = clients.get(source)
        return c.name if c else source
    if kind == "server":
        s = SERVERS.get(source)
        return s.name if s else source
    if kind == "gateway":
        return GATEWAY_NAMES.get(source, source)
    return VENDOR_NAMES.get(source, source)


def sources(conn: sqlite3.Connection, tab: str, other: bool = False) -> list[dict]:
    """The sources a tab can be narrowed to, with their rows, most rows first: [{id, name, rows}]. None for `all`:
    a provider and a server of the same product would read as one name twice."""
    if tab == "all":
        return []
    base, _ = where(tab, other=other)
    if tab == "gateway":
        found = conn.execute(f"SELECT {_json('gateway')}, COUNT(*) FROM events WHERE {base} GROUP BY 1 ORDER BY 2 DESC")
        return [{"id": g, "name": name_of("gateway", g), "rows": n} for g, n in found]
    found = conn.execute(f"SELECT kind, source, COUNT(*) FROM events WHERE {base} GROUP BY 1, 2 ORDER BY 3 DESC")
    return [{"id": s, "name": name_of(k, s), "kind": k, "rows": n} for k, s, n in found]


# Numbers a column menu lists value by value (a few distinct values each); the other numbers get their range.
LISTED_NUMBERS = ("status_code", "gateway_retries", "gateway_fallbacks")
VALUES_LIMIT = 100


def values(conn: sqlite3.Connection, field: str, clause: str, args: list, search: str | None = None,
           limit: int = VALUES_LIMIT) -> dict:
    """What a column's menu offers for the rows a view keeps: {values: [{value, label, rows}], more} most rows first
    (label: the name a page shows, for a source or a gateway), and for a number its {min, max}. `search`: only the
    values holding that text."""
    f = FIELDS.get(field)
    if f is None:
        raise BadQuery(f"unknown field: {field}", field)
    ready(conn)
    out: dict = {"values": [], "more": False}
    if f.number or f.date:  # a date: its first and last, never the list of its instants
        out["min"], out["max"] = conn.execute(f"SELECT MIN({f.sql}), MAX({f.sql}) FROM events WHERE {clause}", args).fetchone()
        if f.date or field not in LISTED_NUMBERS:
            return out
    narrow, extra = "", []
    if search:
        narrow, extra = f" AND CAST({f.sql} AS TEXT) LIKE ? ESCAPE '\\'", [f"%{_like(search)}%"]
    if field == "source":  # one name per source, whatever the kinds of its rows
        found = conn.execute(f"SELECT source, MIN(kind), COUNT(*) FROM events WHERE ({clause}){narrow} GROUP BY source"
                             f" ORDER BY 3 DESC, 1 LIMIT ?", args + extra + [limit + 1]).fetchall()
        listed = [{"value": s, "label": name_of(k, s or ""), "rows": n} for s, k, n in found]
    else:
        found = conn.execute(f"SELECT {f.sql} AS v, COUNT(*) FROM events WHERE ({clause}){narrow} GROUP BY v"
                             f" ORDER BY 2 DESC, 1 LIMIT ?", args + extra + [limit + 1]).fetchall()
        label = {"gateway": lambda v: name_of("gateway", v), "vendor": lambda v: VENDOR_NAMES.get(v, v)}.get(field)
        listed = [{"value": v, "label": label(v) if label and v is not None else None, "rows": n} for v, n in found]
    out["values"], out["more"] = listed[:limit], len(listed) > limit
    return out


def tabs(conn: sqlite3.Connection) -> dict:
    """Rows per tab, for the tab bar; `other`: the requests the calls tab leaves out unless asked."""
    out = {t: count(conn, f"({sql})", []) for t, sql in TABS.items()}
    out["other"] = count(conn, OTHER_REQUESTS, [])
    return out


# ---------- text in the raw content ----------
# A scan of every body (repository.search_raw) takes seconds on a big database, and the page asks again for each page
# of rows and every 3 s when live: the rows found are kept per text, and only the rows stored since are read again.
HITS_TABLE = "explorer_body_hits"
_FOUND: dict[tuple[str, str], tuple[float, int, int, set[int]]] = {}  # (database, text) -> (since, generation, up to, seqs)
_KEEP_S = 600  # then read in full again: the retention purge may have removed bodies that matched
_KEEP_TEXTS = 8


def find_in_bodies(conn: sqlite3.Connection, text: str) -> int:
    """Put on the connection the rows whose raw content holds `text` (case-insensitive), for where(bodies=True).
    Returns how many."""
    key = (conn.execute("PRAGMA database_list").fetchone()[2], text)
    generation = repository.generation(conn)
    newest = conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM events").fetchone()[0]
    since, gen, upto, seqs = _FOUND.get(key, (0.0, -1, 0, set()))
    if gen != generation or time.monotonic() - since > _KEEP_S or newest < upto:
        since, upto, seqs = time.monotonic(), 0, set()
    if newest > upto:
        seqs = seqs | {f["seq"] for f in repository.search_raw(conn, text, after=upto)}
        upto = newest
    _FOUND.pop(key, None)  # the most recent last: the oldest text goes first
    _FOUND[key] = (since, generation, upto, seqs)
    while len(_FOUND) > _KEEP_TEXTS:
        _FOUND.pop(next(iter(_FOUND)))
    conn.execute(f"CREATE TEMP TABLE IF NOT EXISTS {HITS_TABLE} (seq INTEGER PRIMARY KEY)")
    conn.execute(f"DELETE FROM temp.{HITS_TABLE}")
    conn.executemany(f"INSERT INTO temp.{HITS_TABLE} VALUES (?)", ((s,) for s in seqs))
    return len(seqs)
