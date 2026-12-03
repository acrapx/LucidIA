# Hooks across the stack scan and the client logs. The scan knows each declaration: its event, its matcher, its type.
# A log line names a hook by its script when it has one, else only by its trigger "<event>:<value>" (PreToolUse:Skill:
# the event, and the value its matcher was tested against). Both meet on "<event>:<value>": a declaration of that
# event whose matcher accepts the value fires there. How a matcher is read is the client's (Client.hook_matches).
#
#   scriptless_candidates  the declared hooks an unnamed log line may stand for (one: that hook, several: one of them)
#   event_tree             the hooks of one client by event, then by value: which ones fire on PreToolUse:Bash
from collections import OrderedDict


def _get(item, key):
    """A field of a hook item, a ProfileItem or its dict (as stored in the scan)."""
    return item.get(key) if isinstance(item, dict) else getattr(item, key)


def declarations(item) -> list[dict]:
    return (_get(item, "detail") or {}).get("declarations") or []


#### [scriptless_candidates] ####
def scriptless_candidates(scanned_hooks: list, client, trigger: str) -> list:
    """The scanned hooks a log line naming only its trigger may stand for: declared on its event, of a type without a
    script (a hook with a script would have been named by it), with a matcher that accepts its value."""
    event, value = client.hook_trigger(trigger)
    types = set((client.knowledge.get("hooks") or {}).get("scriptless_types") or [])
    return [i for i in scanned_hooks if _get(i, "section") == event
            and any(d.get("type") in types and client.hook_matches(d.get("matcher"), value) for d in declarations(i))]


#### [event_tree] ####
def _seen(item) -> dict:
    """What the logs recorded of a hook: its own detail when only the logs know it, else what joined the scanned item."""
    detail = _get(item, "detail") or {}
    return detail.get("seen") or {} if "scan" in (_get(item, "sources") or []) else detail


def event_tree(items: list, client) -> list[dict]:
    """The hooks of one client by event, then by value, as indexes into `items` (one event's items are contiguous).

    [{event, flat, hooks, values: [{value, key, hooks, runs, failed, declared, seen, known, in_scan}], every,
      patterns: [{matcher, hooks}], others}]
    flat: an event without values (Stop): its hooks directly. A value comes from a list matcher (declared), from the
    logs (seen) or from the values the client documents for the event (known: why a session opened). A hook on every
    value is listed once (every), a pattern matcher once (patterns) and again under each value it accepts. others:
    hooks placed nowhere else (seen only, on no value)."""
    known_values = {}
    opening = client.knowledge.get("opening") if client else None
    if opening:
        known_values[opening["trigger"]] = list(opening.get("sources") or {})
    events: OrderedDict[str, list[int]] = OrderedDict()
    for n, item in enumerate(items):
        events.setdefault(_get(item, "section") or "", []).append(n)
    tree = []
    for event, idxs in events.items():
        every, patterns, names, seen_at = [], {}, {}, {}
        values: OrderedDict[str, dict] = OrderedDict()
        for n in idxs:
            kinds = [client.hook_matcher(d.get("matcher")) for d in declarations(items[n])]
            if any(k == "every" for k, _ in kinds):
                every.append(n)
            for k, arg in kinds:
                if k == "names":
                    names[n] = names.get(n, []) + arg
                elif k == "pattern":
                    patterns.setdefault(arg, []).append(n)
            seen_at[n] = _seen(items[n]).get("triggers") or {}
        for n, listed in names.items():
            for v in listed:
                values.setdefault(v, {"declared": True})["declared"] = True
        for n, triggers in sorted(seen_at.items(), key=lambda kv: -sum(kv[1].values())):
            for trigger in triggers:
                ev, v = client.hook_trigger(trigger)
                if v is not None and ev == event:
                    values.setdefault(v, {})
        for v in known_values.get(event, []):
            values.setdefault(v, {})["known"] = True
        if not values and not patterns:
            tree.append({"event": event, "flat": True, "hooks": idxs})
            continue
        sep = (client.knowledge.get("hooks") or {}).get("separator", ":")
        placed, rows = set(every), []
        for v, flags in values.items():
            key = f"{event}{sep}{v}"
            specific = [n for n in idxs if n not in every and (v in names.get(n, [])
                        or any(client.hook_matches(m, v) and n in members for m, members in patterns.items())
                        or key in seen_at[n])]
            placed.update(specific)
            fired = specific + every
            runs = sum(seen_at[n].get(key, 0) for n in idxs)
            failed = sum(((_seen(items[n]).get("failed_triggers") or {}).get(key, 0)) for n in idxs)
            rows.append({"value": v, "key": key, "hooks": specific, "runs": runs, "failed": failed,
                         "declared": bool(flags.get("declared")), "seen": runs > 0, "known": bool(flags.get("known")),
                         "in_scan": any("scan" in (_get(items[n], "sources") or []) for n in fired)})
        for members in patterns.values():
            placed.update(members)
        rows.sort(key=lambda r: (not r["seen"], not r["declared"], -r["runs"], r["value"].lower()))
        tree.append({"event": event, "flat": False, "values": rows, "every": every,
                     "patterns": [{"matcher": m, "hooks": members} for m, members in patterns.items()],
                     "others": [n for n in idxs if n not in placed]})
    return tree
