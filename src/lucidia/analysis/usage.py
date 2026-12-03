# What each provider has consumed, for the strip of the top bar of every page (/api/usage): the tokens of the day, the
# week and the month, the plan windows a provider reports (the share of its 5 h and 7 d windows used) and the API price
# of the calls.
#
# Provider-agnostic. A provider appears as soon as a call of it is stored. What it reports comes from the generic
# `ratelimit_*` fields of its calls (contract/llm_contract.py) and from its price list (pricing.py): a provider whose
# parser fills those fields shows its windows, one with a price list shows its cost, one with neither shows its tokens.
# A new kind of window is one row of WINDOWS (and its fields in the contract); a new provider is its own parser.
#
# Nothing is declared by the owner: everything is read from the calls LucidIA stored. A provider's own usage API (an
# admin key, an organisation account) would also count traffic that does not pass through the proxy; none is queried.
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .. import pricing
from ..config import call_cost
from . import metrics

RECENT = timedelta(days=7)  # a provider with no call this recent is not in the strip


@dataclass(frozen=True)
class Window:
    """A plan window a provider reports on its responses: the share of it used (0-1), and when it resets."""
    id: str
    label: str
    used: str  # LLMContract field: the share used
    reset: str  # LLMContract field: when the window resets (None when the provider does not say)
    length: timedelta  # a reading older than this is of a window that has ended


WINDOWS = (Window("5h", "5 h", "ratelimit_5h_utilization", "ratelimit_5h_reset_at", timedelta(hours=5)),
           Window("7d", "7 d", "ratelimit_7d_utilization", "ratelimit_7d_reset_at", timedelta(days=7)))


#### [compute] ####
def _new_tokens(call: dict) -> dict:
    """What a call put through the model: input (not read from the cache), output, and the cache read and write, which are
    shown apart. `new` is what the model really processed: input, cache write and output."""
    t_in, t_out = call.get("tokens_in") or 0, call.get("tokens_out") or 0
    read, write = call.get("cache_read_tokens") or 0, call.get("cache_creation_tokens") or 0
    return {"new": t_in + write + t_out, "input": t_in, "output": t_out, "cache_read": read, "cache_write": write}


def _zero() -> dict:
    return {"new": 0, "input": 0, "output": 0, "cache_read": 0, "cache_write": 0}


def compute(conn: sqlite3.Connection, now: datetime | None = None) -> dict:
    """{at, providers: [{id, name, calls (this week), last_at, strip, tokens: {day, week, month}, cost: {day, week, month,
    unpriced} (None: no price list), meters: [...]}]}. Day and month are the local ones, the week is the last 7 days. A
    meter: {id, label, kind: "share" (used: 0-1) | "money" (used: $), headline, ...}; the headline ones are what the strip
    shows of a provider: its plan windows, else its cost of the month."""
    now = (now or datetime.now(timezone.utc)).astimezone()
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month0 = day0.replace(day=1)
    week0 = now - RECENT
    since = min(month0, week0)
    priced = {p["provider"] for p in pricing.providers()}

    seen: dict[str, dict] = {}

    def row(vendor: str) -> dict:
        return seen.setdefault(vendor, {"calls": 0, "last_at": None, "tokens": {k: _zero() for k in ("day", "week", "month")},
                                        "cost": {"day": 0.0, "week": 0.0, "month": 0.0, "unpriced": 0}, "readings": {}})

    cursor = conn.execute(f"SELECT source, payload FROM events WHERE {metrics.CALL} AND started_at >= ? ORDER BY started_at",
                          (since.astimezone(timezone.utc).isoformat(),))
    for vendor, payload in cursor:
        call = json.loads(payload)
        at = datetime.fromisoformat(call["started_at"]).astimezone()
        r = row(vendor)
        cost = call_cost(call)
        total = cost["total"] if cost else None
        for period, start in (("day", day0), ("week", week0), ("month", month0)):
            if at >= start:
                for k, v in _new_tokens(call).items():
                    r["tokens"][period][k] += v
                if total is not None:
                    r["cost"][period] += total
                if period == "month" and total is None and call.get("tokens_in") is not None:
                    r["cost"]["unpriced"] += 1
        if at >= week0:
            r["calls"] += 1
            r["last_at"] = at.isoformat()
            for w in WINDOWS:  # the calls come oldest first: the last reading of a window wins
                if call.get(w.used) is not None:
                    r["readings"][w.id] = (at, call)
    for vendor in priced:  # a priced provider is listed before its first call
        row(vendor)

    from ..parsers.llm import VENDOR_NAMES  # the provider modules: imported on call
    out = []
    for vendor, r in seen.items():
        meters = []
        for w in WINDOWS:
            if w.id not in r["readings"]:
                continue
            at, call = r["readings"][w.id]
            reset = datetime.fromisoformat(call[w.reset]).astimezone() if call.get(w.reset) else None
            expired = (reset <= now) if reset else at + w.length <= now
            meters.append({"id": w.id, "label": w.label, "kind": "share", "used": 0.0 if expired else call[w.used],
                           "resets_at": None if expired else reset.isoformat() if reset else None,
                           "seen_at": at.isoformat(), "expired": expired})
        has_cost = vendor in priced or r["cost"]["month"] > 0
        if has_cost:
            meters.append({"id": "cost", "label": "Month", "kind": "money", "used": r["cost"]["month"]})
        headline = [m for m in meters if m["kind"] == "share"] or [m for m in meters if m["id"] == "cost"]
        for m in meters:
            m["headline"] = any(m is h for h in headline)
        name = VENDOR_NAMES.get(vendor, vendor)
        out.append({"id": vendor, "name": name.removesuffix(" API"), "calls": r["calls"], "last_at": r["last_at"],
                    "strip": r["calls"] > 0, "tokens": r["tokens"],
                    "cost": {**r["cost"]} if has_cost else None, "meters": meters})
    out.sort(key=lambda p: (-p["tokens"]["week"]["new"], p["id"]))
    return {"at": now.isoformat(), "providers": out}
