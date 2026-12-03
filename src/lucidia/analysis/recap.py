# The cache and the cost of one session at a glance, for the top of the session page: where its context stands now
# (the last round of the conversation: its size, its window, how that call split it between the cache and the rest),
# how much of what the model read in the whole session came from the cache, and what it all cost, split the way the
# bill is. Read from the stored calls on every request: cheap enough to be asked again and again.
import sqlite3

from ..config import call_cost, context_window
from ..storage import repository
from . import cache as prompt_cache

ZONES = ("read", "write", "uncached", "output")


def session_recap(conn: sqlite3.Connection, session_id: str) -> dict:
    calls = [c for c in repository.list_session_calls(conn, session_id) if c.get("message_count") is not None]
    tokens = dict.fromkeys(ZONES, 0) | {"thinking": 0}
    cost = dict.fromkeys(ZONES, 0.0) | {"total": 0.0, "no_cache": 0.0}
    by_class = {"main": {"calls": 0, "cost": 0.0}, "other": {"calls": 0, "cost": 0.0}}
    unpriced = errors = 0
    last = None
    for c in calls:
        group = by_class["main" if c.get("request_class") in ("main", None) else "other"]
        group["calls"] += 1
        errors += (c.get("status_code") or 0) >= 400
        tokens["read"] += c.get("cache_read_tokens") or 0
        tokens["write"] += c.get("cache_creation_tokens") or 0
        tokens["uncached"] += c.get("tokens_in") or 0
        tokens["output"] += c.get("tokens_out") or 0
        tokens["thinking"] += c.get("thinking_tokens") or 0
        priced = call_cost(c)
        if priced is None:
            unpriced += c.get("tokens_in") is not None
        else:
            for k in cost:
                cost[k] += priced[k]
            group["cost"] += priced["total"]
        if c.get("request_class") in ("main", None) and c.get("status_code") == 200 and c.get("tokens_in") is not None:
            last = c
    now = None
    if last:
        context = (last.get("tokens_in") or 0) + (last.get("cache_read_tokens") or 0) + (last.get("cache_creation_tokens") or 0)
        priced = call_cost(last)
        # its window: what the server said for this call (a local server), else the table of the provider's models
        # (config.context_window); window_from says which, None when neither knows the model
        table = context_window(last.get("model"))
        window = last.get("context_window") or table
        now = {"seq": last["seq"], "at": last["started_at"], "model": last.get("model"), "context": context, "window": window,
               "window_from": None if window is None else "table" if window == table else "server",
               "read": last.get("cache_read_tokens") or 0, "write": last.get("cache_creation_tokens") or 0,
               "uncached": last.get("tokens_in") or 0, "cost": priced["total"] if priced else None}
    # What the providers of its calls keep of what they computed: "all" when every one keeps it whole (the tokens filed
    # as computed stay in the cache all the same), "marked" otherwise.
    keeps = "all" if calls and all(prompt_cache.rule_of(c).keeps == "all" for c in calls) else "marked"
    return {"session_id": session_id, "calls": len(calls), "errors": errors, "by_class": by_class, "tokens": tokens,
            "cost": cost, "unpriced": unpriced, "now": now, "last_at": calls[-1]["started_at"] if calls else None,
            "keeps": keeps}
