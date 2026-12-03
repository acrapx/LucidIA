# What a call cost, at the provider's API prices. Each provider module ships its price list and the page it comes
# from (parsers/llm PRICE_BOOKS). The prices are not edited by hand: System › Prices reads the provider's page again
# on a click (update), and the list read then is kept (meta "prices.<provider>": the list, when and where it was read;
# a clear of the captured data keeps it), with what changed. Until then, the shipped list is in force.
# A row: model (a model id prefix: the longest one that matches wins), name, $ per million tokens for input, 5 min
# cache write, 1 h cache write, cache read and output, and an optional tier ("above": the prices a request pays, all
# of it, when its prompt is over `tokens`). No row for a model: no price (never a guess).
import json
import sqlite3
from datetime import datetime, timezone

from .storage import repository

KEY = "prices."
ALIASES = "gateway_aliases"  # meta: a gateway's alias -> the provider's model behind it, as its routes said last
FIELDS = ("input", "cache_write", "cache_write_1h", "cache_read", "output")
_read: dict[str, dict] = {}  # provider -> {"at", "url", "rows", "changes"}: the last list read from its page
_aliases: dict[str, str] = {}


def _books() -> dict:
    from .parsers.llm import PRICE_BOOKS  # the provider modules: imported on call
    return PRICE_BOOKS


#### [lists] ####
def load(conn: sqlite3.Connection) -> None:
    """Read the lists last read from the providers' pages: on start, and after each update."""
    global _read, _aliases
    _read = {k[len(KEY):]: json.loads(v) for k, v in repository.list_meta(conn, KEY).items()}
    _aliases = json.loads(repository.list_meta(conn, ALIASES).get(ALIASES) or "{}")


def remember_aliases(conn: sqlite3.Connection, routed: dict[str, str]) -> None:
    """Keep what a gateway's routes say of its aliases (capture/stack/gateways.py: routed_models), so that a call it
    answered with an alias is priced at the model behind it, even when the gateway no longer answers. Added to the
    ones kept: an alias it no longer routes keeps the model it had."""
    merged = {**_aliases, **routed}
    if merged != _aliases:
        repository.set_meta(conn, ALIASES, json.dumps(merged, sort_keys=True))
        _aliases.clear()
        _aliases.update(merged)


def providers() -> list[dict]:
    """Each provider's list in force: where it comes from, when it was checked, its rows, the last changes found."""
    out = []
    for provider, book in _books().items():
        read = _read.get(provider)
        out.append({"provider": provider, "title": book["title"], "url": book["url"], "updatable": bool(book.get("fetch")),
                    "checked": read["at"] if read else book["checked"], "from": "page" if read else "shipped",
                    "rows": read["rows"] if read else book["prices"], "changes": (read or {}).get("changes")})
    return out


def update(conn: sqlite3.Connection, provider: str) -> dict:
    """Read the provider's page again, keep the list it gives, and say what changed against the list in force."""
    book = _books().get(provider)
    if not book or not book.get("fetch"):
        raise KeyError(f"No price page is known for {provider}.")
    rows = book["fetch"]()
    before = {r["model"]: r for r in (_read.get(provider) or {}).get("rows") or book["prices"]}
    after = {r["model"]: r for r in rows}
    changes = {"added": [after[m]["name"] for m in after if m not in before],
               "removed": [before[m]["name"] for m in before if m not in after],
               "changed": [{"name": after[m]["name"], "what": diff} for m in after if m in before
                           and (diff := _diff(before[m], after[m]))]}
    record = {"at": datetime.now(timezone.utc).isoformat(), "url": book["url"], "rows": rows, "changes": changes}
    repository.set_meta(conn, f"{KEY}{provider}", json.dumps(record))
    load(conn)
    return {"provider": provider, **changes, "at": record["at"]}


def _diff(old: dict, new: dict) -> list[str]:
    """What changed in one row, for a reader: "cache read $0.2 → $0.1"."""
    money = lambda v: "none" if v is None else f"${v:g}"  # noqa: E731
    out = [f"{f.replace('_', ' ').replace(' 1h', ' 1 h')} {money(old.get(f))} → {money(new.get(f))}"
           for f in FIELDS if old.get(f) != new.get(f)]
    a, b = old.get("above") or {}, new.get("above") or {}
    if a != b:
        out.append(f"tier {('over ' + format(a['tokens'], ',')) if a else 'none'} → {('over ' + format(b['tokens'], ',')) if b else 'none'}"
                   if a.get("tokens") != b.get("tokens") else "tier prices")
    return out


#### [call_cost] ####
def price_of(vendor: str | None, model: str | None) -> dict | None:
    """The row for a model: the longest model id prefix among the rows of its provider (any provider when the call
    does not say which). A gateway may name the model after its provider ("mistral/mistral-large-latest"): that
    prefix is not part of the provider's model id. A gateway may also answer with its own alias ("mistral-large"):
    with no row for it, the model its routes send that alias to (remember_aliases)."""
    def row(model: str) -> dict | None:
        if vendor and model.startswith(f"{vendor}/"):
            model = model[len(vendor) + 1:]
        matches = [r for p in providers() if vendor is None or p["provider"] == vendor for r in p["rows"] if model.startswith(r["model"])]
        return max(matches, key=lambda r: len(r["model"])) if matches else None

    found = row(model or "")
    return found if found or model not in _aliases else row(_aliases[model])


def call_cost(call: dict) -> dict | None:
    """API price of one call in $, split the way the bill is: cache read, cache write, full-price input, output.
    `no_cache`: the same input at the base price. None when the model has no price row. A cache write without its 1 h
    share known is priced as 5 min writes. A tier applies to the whole request when its prompt is over its threshold."""
    row = price_of(call.get("vendor"), call.get("model"))
    if row is None or call.get("tokens_in") is None:
        return None
    read, write, fresh = call.get("cache_read_tokens") or 0, call.get("cache_creation_tokens") or 0, call.get("tokens_in") or 0
    prompt = read + write + fresh
    tier = row.get("above") if row.get("above") and prompt > row["above"]["tokens"] else None
    p = tier or row
    write_1h = min(call.get("cache_write_1h_tokens") or 0, write)
    cost = {"read": read * p["cache_read"], "write": (write - write_1h) * p["cache_write"] + write_1h * p["cache_write_1h"],
            "uncached": fresh * p["input"], "output": (call.get("tokens_out") or 0) * p["output"]}
    cost = {k: v / 1e6 for k, v in cost.items()}
    return {**cost, "total": sum(cost.values()), "no_cache": prompt * p["input"] / 1e6,
            "write_1h_known": call.get("cache_write_1h_tokens") is not None,
            **({"tier": f"prompt over {tier['tokens']:,} tokens"} if tier else {})}
