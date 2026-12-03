# /api/explorer + /api/explorer/values (Explorer: the rows a page at a time, what a column's menu offers),
# /api/raw (one call's content), /api/raw-entry (one client log entry), /api/database (System › Data),
# /api/labels (request type labels) + /api/layers (layer rules of client-side events), both in their own database,
# /api/flow + /api/flow/sessions + /api/flow/event (session page: a session as a tree; an event with what it names, `about`),
# /api/prices (API prices, fixed; updated from the provider's page), /api/session/recap (cache and cost of a session), /api/count/round/{seq} + /api/count/session (exact token counts, asked on a click), /api/flow/event/{seq}/log (where an entry sits in its log file) + /api/flow/open-log (a log file of the session, in the editor of this machine),
# /api/attribution (who put each block of a call there, and its cache zone),
# /api/stack + /api/stack/scan + /api/stack/uses (where an item was used) + /api/stack/tree + /api/stack/file + /api/stack/declaration
# (the AI stack),
# /api/usage (what each provider has consumed: tokens, plan windows, API price; the top bar's strip),
# /api/health (this dashboard answers, its pid) + /api/services (state of the background programs; start, stop, restart)
# + /api/settings/services (their settings: ports and options, System › Settings),
# + /api/connections (clients routed through the proxy: connect, disconnect),
# /api/integrations (what LucidIA knows how to read, with what is seen live: integrations.py),
# /api/logos (the marks of the integrations, by the id of their rows),
# /api/stats (everything the proxy and the harness logs hold, counted: analysis/stats.py; `redact` hides what names the machine),
# / /explorer /session /stack /system /stats (pages: the one app built from web/).
import json
import os
import sqlite3
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from ..analysis import attribution, describe, flow, metrics, profile, recap, sessions, tokencount, usage, versions
from ..analysis import stats as usage_stats
from ..capture import stack as stack_scanner
from ..capture.harness import place as log_place
from ..capture.stack import declared as stack_declared, files as stack_files
from ..contract.label_contract import ANY_METHOD, LabelRule
from ..contract.layer_contract import ANY, LayerRule
from .. import bodies, clients, desktop, pricing
from ..capture.mitm import manager
from ..core import services
from ..core import settings as service_settings
from ..counting import CountError
from ..storage import db, labels, layers, repository, rules as rule_db

DIST_DIR = Path(__file__).resolve().parent / "dist"  # the pages, built from web/ (npm run build)
NO_CACHE = {"Cache-Control": "no-cache"}  # the page and the logos: always revalidated, see NoCacheStaticFiles
# The page's index: scripts and styles from this dashboard only, no inline script (Vite builds none).
PAGE_HEADERS = {**NO_CACHE, "Content-Security-Policy": (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
    "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"), "X-Content-Type-Options": "nosniff"}
CLEAR_HEADER = "clear"  # required value of X-Lucidia-Confirm on POST /api/database/clear
SCAN_HEADER = "scan"  # required value of X-Lucidia-Confirm on POST /api/stack/scan
OPEN_HEADER = "open"  # required value of X-Lucidia-Confirm on the POSTs that open a file in the editor
SERVICE_HEADER = "service"  # required value of X-Lucidia-Confirm on POST /api/services/{name}/{action}

router = APIRouter()


def page() -> Response:
    """Every page is the one built app (web/): its router draws the page of the URL."""
    index = DIST_DIR / "index.html"
    if not index.is_file():
        raise HTTPException(503, "The pages are not built: run `npm ci && npm run build` in web/.")
    return FileResponse(index, headers=PAGE_HEADERS)


#### [runtime] ####
@router.get("/api/runtime")
def runtime_view() -> dict:
    """Every program on the way of a call, as System › Running lights them: LucidIA's own (proxy, collector, dashboard:
    state, ports, where each runs) and the programs behind the proxy's listeners, at the ports the settings send them to
    (local model servers, gateways: state, where they listen, version, host, container or VM). capture/stack/runtime.py."""
    from ..capture.stack import runtime
    return {"lucidia": runtime.lucidia(services.status_all()), "programs": runtime.programs(services.effective("proxy"))}


NETWORK_POLLS = ("/api/traffic", "/api/runtime", "/api/connections", "/api/settings/services", "/api/map/harnesses",
                 "/api/usage")  # System › Running's polling, and the consumption strip of every page's top bar


@router.get("/api/traffic")
def traffic(request: Request, window: float = 10) -> dict:
    """The calls of the last `window` seconds (1 to 3600), grouped by the way they took, for the packets moving on the
    network map: {harness (None: not known yet), interface (its session was reached from, as its log says; None when not
    said), entry ("forward", or the program whose listener it came in on), gateway, alias (asked of the gateway), vendor
    (that answered), calls, last_at}; a call counts by its end (it is recorded
    when its answer is over). With them: `collected`, the events the collector wrote from each harness's log in that
    window ({harness: count}; the entries the proxy rebuilt from a harness's traffic are not the collector's);
    `layered`, the events of the layers on top of each harness ({harness: {layer: count}}); `reads`, how many times
    the pages read the database (System › Running's own polling left out); `names`, the harnesses named; `arrivals`,
    the last ARRIVALS calls one by one, for the prices that rise where each reached its model ({seq, end, the way as
    in a trail, tokens: everything it counted, input of every cache status and output, cost: its API price in $, None
    when its model has no price})."""
    import time
    from datetime import datetime, timedelta, timezone
    from ..parsers.local_server import LOCAL_SERVERS, target_url
    window = min(max(window, 1), 3600)
    options = services.effective("proxy")
    by_port = {target_url(s, options): s.id for s in LOCAL_SERVERS}  # where each listener forwards: its program
    since = (datetime.now(timezone.utc) - timedelta(seconds=window)).isoformat()
    conn = db.connect(request.app.state.db_path)
    try:
        calls = repository.recent_calls(conn, since)
        collected = repository.collected(conn, since)
        layered: dict[str, dict[str, int]] = {}
        for row in repository.layers_by_harness(conn, since):
            layered.setdefault(row["harness"], {})[row["layer"]] = row["events"]
        # the interfaces of the sessions that wrote in the window, or made a call in it: {harness: [interface id]}
        interfaced: dict[str, set[str]] = {}
        for sid, harness, _ in repository.sessions_since(conn, since):
            found = _interfaces(conn, [sid], retry=True).get(sid)
            if found:
                interfaced.setdefault(harness, set()).add(found["id"])
        by_session = _interfaces(conn, sorted({c["session"] for c in calls if c["session"]}), retry=True)
    finally:
        conn.close()
    start = time.monotonic() - window
    reads = sum(1 for t in getattr(request.app.state, "reads", ()) if t >= start)
    trails: dict[tuple, dict] = {}
    arrivals = []
    way = ("harness", "interface", "entry", "gateway", "alias", "vendor")
    for c in calls:
        entry = c["gateway"] or by_port.get(c["to"] or "") or ("forward" if (c["to"] or "").startswith("https://") else None)
        iface = (by_session.get(c["session"]) or {}).get("id") if c["harness"] else None
        if iface:
            interfaced.setdefault(c["harness"], set()).add(iface)
        key = (c["harness"], iface, entry, c["gateway"], c["alias"], c["vendor"])
        t = trails.setdefault(key, dict(zip(way, key), calls=0, last_at=c["at"]))
        t["calls"] += 1
        t["last_at"] = max(t["last_at"], c["at"])
        u = c["usage"]
        counts = [u[k] for k in ("tokens_in", "cache_read_tokens", "cache_creation_tokens", "tokens_out")]
        cost = pricing.call_cost(u)
        arrivals.append({**dict(zip(way, key)), "seq": c["seq"], "end": c["end"],
                         "tokens": sum(n or 0 for n in counts) if any(n is not None for n in counts) else None,
                         "cost": cost["total"] if cost else None})
    arrivals = sorted(arrivals, key=lambda a: a["end"])[-ARRIVALS:]
    seen = {t["harness"] for t in trails.values()} | set(collected) | set(layered)
    names = {h: getattr(clients.CLIENTS.get(h), "name", h) for h in seen if h}
    return {"window": window, "trails": list(trails.values()), "collected": collected, "layered": layered, "reads": reads,
            "names": names, "interfaced": {h: sorted(ids) for h, ids in interfaced.items()}, "arrivals": arrivals}


ARRIVALS = 40  # the calls /api/traffic lists one by one (the prices rising on the map): the last ones of the window


# What a session's log says of its interface does not change: read once per session (clients.session_facts reads its
# first entries), kept for the life of the dashboard. Not said: `retry` (the sessions live now) asks again after
# INTERFACE_RETRY seconds, so a new session gets its interface once the collector has read its first lines.
_SESSION_INTERFACE: dict[str, dict] = {}
_NO_INTERFACE: dict[str, float] = {}  # session -> when its log was last found saying none (time.monotonic)
INTERFACE_DAYS = 30  # the interfaces drawn: the ones of the sessions of the last 30 days
INTERFACE_RETRY = 60


def _interfaces(conn, session_ids: list[str], retry: bool = False) -> dict[str, dict | None]:
    import time
    now = time.monotonic()
    todo = [s for s in session_ids if s not in _SESSION_INTERFACE
            and (s not in _NO_INTERFACE or (retry and now - _NO_INTERFACE[s] >= INTERFACE_RETRY))]
    if todo:
        facts = clients.session_facts(conn, todo)
        for sid in todo:
            found = facts.get(sid, {}).get("interface")
            if found:
                _SESSION_INTERFACE[sid] = found
                _NO_INTERFACE.pop(sid, None)
            else:
                _NO_INTERFACE[sid] = now
    return {sid: _SESSION_INTERFACE.get(sid) for sid in session_ids}


@router.get("/api/map/harnesses")
def map_harnesses(request: Request) -> dict:
    """What the network map (System › Running) draws around each harness: the layers seen on top of it ({harness, layer, name, events,
    last_at}), the interfaces it was reached from in the last INTERFACE_DAYS days ({harness, id, name, sessions,
    last_at}: terminal, VS Code, a desktop app..., as its log says), and the providers the forward listener reached in
    that time, the most called first ({vendor, name, host, models: the most called first, harnesses: those seen calling
    it, calls, last_at}; only the addresses a model was called at, not their telemetry)."""
    from datetime import datetime, timedelta, timezone
    from ..parsers.harness import LAYER_INTEGRATIONS
    from ..parsers.llm import VENDOR_NAMES
    names = {i.id: i.name for i in LAYER_INTEGRATIONS}
    since = (datetime.now(timezone.utc) - timedelta(days=INTERFACE_DAYS)).isoformat()
    conn = db.connect(request.app.state.db_path)
    try:
        layers = [{**row, "name": names.get(row["layer"], row["layer"])} for row in repository.layers_by_harness(conn)]
        sessions = repository.sessions_since(conn, since)
        found = _interfaces(conn, [sid for sid, _, _ in sessions])
        direct = repository.direct_calls(conn, since)
    finally:
        conn.close()
    providers: dict[tuple, dict] = {}
    for row in direct:
        if not row["model"]:
            continue
        host = row["url"].split("://", 1)[1]
        p = providers.setdefault((row["vendor"], host), {"vendor": row["vendor"], "name": VENDOR_NAMES.get(row["vendor"], row["vendor"]),
                                                          "host": host, "models": Counter(), "harnesses": set(), "calls": 0, "last_at": row["last_at"]})
        p["models"][row["model"]] += row["calls"]
        if row["harness"]:
            p["harnesses"].add(row["harness"])
        p["calls"] += row["calls"]
        p["last_at"] = max(p["last_at"], row["last_at"])
    providers_seen = [{**p, "models": [m for m, _ in p["models"].most_common()], "harnesses": sorted(p["harnesses"])}
                      for p in sorted(providers.values(), key=lambda p: -p["calls"])]
    interfaces: dict[tuple, dict] = {}
    for sid, harness, last in sessions:
        i = found.get(sid)
        if not i:
            continue
        row = interfaces.setdefault((harness, i["id"]), {"harness": harness, "id": i["id"], "name": i["name"], "sessions": 0, "last_at": last})
        row["sessions"] += 1
        row["last_at"] = max(row["last_at"], last)
    return {"layers": layers, "interfaces": sorted(interfaces.values(), key=lambda r: (r["harness"], -r["sessions"])),
            "providers": providers_seen}


#### [stats] ####
@router.get("/stats")
def stats_page():
    return page()


@router.get("/api/stats")
def stats(request: Request, since: str | None = None, until: str | None = None, redact: bool = False) -> dict:
    """The stats of the page, for the period (`since`, `until`: days YYYY-MM-DD, both included, both optional). `redact`: the
    names of folders, files, commands, servers, skills, hooks and sessions come out as labels, and no link to another page."""
    conn = db.connect(request.app.state.db_path)
    try:
        return usage_stats.compute(conn, layers.LayerMatcher(_layer_rules(request)), since or None, until or None, redact)
    except ValueError:
        raise HTTPException(400, "`since` and `until` are days written YYYY-MM-DD.")
    finally:
        conn.close()


#### [explorer] ####
# Explorer (IA/PLAN_REFONTE.md, page 4): the rows a page at a time, filtered, sorted and counted here
# (analysis/explorer.py), so the page never loads the whole database nor counts on its own.
@router.get("/")
@router.get("/explorer")
def explorer_page():
    return page()


def _explorer_view(conn: sqlite3.Connection, tab: str, source: str | None, other: bool, q: str | None, bodies: bool,
                   filters: str | None) -> tuple[str, list]:
    """The WHERE clause of one view of Explorer (analysis/explorer.where), its text search in the bodies run first."""
    from ..analysis import explorer
    try:
        wanted = json.loads(filters) if filters else {}
        if not isinstance(wanted, dict):
            raise ValueError
    except ValueError:
        raise explorer.BadQuery("`filters` is a JSON object {field: expression or {in|out: [values]}}.")
    if bodies and q:
        explorer.find_in_bodies(conn, q)
    return explorer.where(tab, source, other, q, wanted, bool(bodies and q))


@router.get("/api/explorer")
def explorer_rows(request: Request, response: Response, tab: str = "calls", source: str | None = None, other: bool = False,
                  q: str | None = None, bodies: bool = False, filters: str | None = None, sort: str = "seq",
                  dir: str = "desc", page: int = 1, size: int = 100, after: int = 0) -> dict:
    """One page of a view: {rows, page, last_page, counters (the glossary's figures for every row the view keeps),
    sources (what the tab can be narrowed to), tabs (rows per tab)}. `bodies`: `q` is also looked for in the raw
    content; `filters`: a JSON object {field: expression or {in|out: [values]}}; `after`: only the rows stored after
    that seq (the live feed). A 400 names the column it is about: {detail: {message, field}}."""
    from ..analysis import explorer
    conn = db.connect(request.app.state.db_path)
    try:
        response.headers["X-Lucidia-Generation"] = str(repository.generation(conn))
        clause, args = _explorer_view(conn, tab, source, other, q, bodies, filters)
        found = explorer.rows(conn, clause, args, sort, dir != "asc", page, size, after)
        figures = explorer.counters(conn, tab, clause, args)
        size = max(1, min(size, explorer.MAX_PAGE_SIZE))
        out = {"rows": found, "page": page, "last_page": max(1, -(-figures["rows"] // size)), "counters": figures,
               "sources": explorer.sources(conn, tab, other), "tabs": explorer.tabs(conn)}
    except explorer.BadQuery as e:
        raise HTTPException(400, {"message": str(e), "field": e.field}) from e
    finally:
        conn.close()
    _with_layers(_with_labels(out["rows"], labels.LabelMatcher(_rules(request))), layers.LayerMatcher(_layer_rules(request)))
    return out


@router.get("/api/explorer/values")
def explorer_values(request: Request, field: str, tab: str = "calls", source: str | None = None, other: bool = False,
                    q: str | None = None, bodies: bool = False, filters: str | None = None, search: str | None = None) -> dict:
    """What the menu of a column offers for the rows the view keeps (its own filter left out by the page):
    {values: [{value, label, rows}], more, min?, max?} (analysis/explorer.values)."""
    from ..analysis import explorer
    conn = db.connect(request.app.state.db_path)
    try:
        clause, args = _explorer_view(conn, tab, source, other, q, bodies, filters)
        return explorer.values(conn, field, clause, args, search)
    except explorer.BadQuery as e:
        raise HTTPException(400, {"message": str(e), "field": e.field}) from e
    finally:
        conn.close()


#### [labels] ####
# Request type labels live in their own database (storage/labels.py): clearing the captured data keeps them.
# Each call row carries label_id, the rule that labels it (None: unlabeled); the page shows the rule's label.
# POST and PUT take a JSON body and DELETE is not a simple method: all need a CORS preflight, never granted here.
class RuleIn(BaseModel):
    vendor: str
    method: str = ANY_METHOD
    path: str
    label: str
    description: str = ""


def _rules(request: Request) -> list[LabelRule]:
    conn = rule_db.connect(request.app.state.labels_path)
    try:
        return labels.store.list(conn)
    finally:
        conn.close()


def _with_labels(rows: list[dict], matcher: labels.LabelMatcher) -> list[dict]:
    """LLM calls get label_id and their API price (cost, $: pricing.py); harness events are left as they are."""
    for row in rows:
        if row.get("kind", "llm") != "llm":
            continue
        rule = matcher.match(row.get("vendor"), row.get("http_method"), row.get("endpoint"))
        row["label_id"] = rule.id if rule else None
        priced = pricing.call_cost(row)
        row["cost"] = priced["total"] if priced else None
    return rows


def _assignments(conn: sqlite3.Connection, matcher: labels.LabelMatcher) -> dict[int, int | None]:
    """seq -> id of the rule labelling that call (None: unlabeled), for every stored call."""
    assigned = {}
    for seq, vendor, method, endpoint in repository.list_call_routes(conn):
        rule = matcher.match(vendor, method, endpoint)
        assigned[seq] = rule.id if rule else None
    return assigned


@router.get("/api/labels")
def list_labels(request: Request) -> list[dict]:
    """Every rule, with `calls`: how many stored calls it labels now."""
    rules = _rules(request)
    conn = db.connect(request.app.state.db_path)
    try:
        counts = Counter(_assignments(conn, labels.LabelMatcher(rules)).values())
    finally:
        conn.close()
    return [{**asdict(rule), "calls": counts.get(rule.id, 0)} for rule in rules]


@router.get("/api/labels/call/{seq}")
def call_label(request: Request, seq: int) -> dict:
    """Label form of one call: the rule labelling it (None if any), and the rule a new one would start from."""
    conn = db.connect(request.app.state.db_path)
    try:
        call = repository.get_llm_call(conn, seq)
    finally:
        conn.close()
    if call is None:
        raise HTTPException(404, "No such call.")
    rule = labels.LabelMatcher(_rules(request)).match(call["vendor"], call["http_method"], call["endpoint"])
    return {
        "rule": asdict(rule) if rule else None,
        "suggestion": {"vendor": call["vendor"], "method": call["http_method"], "path": labels.suggest_path(call["endpoint"])},
    }


@router.get("/api/labels/preview")
def preview_label(request: Request, vendor: str, path: str, method: str = ANY_METHOD, seq: int | None = None) -> dict:
    """Before saving a pattern: how many stored calls it matches (rules already there not taken into account),
    and whether it matches the call `seq` it is written from."""
    if not path.startswith("/"):
        raise HTTPException(400, "path: starts with /")
    matcher = labels.LabelMatcher([LabelRule(vendor=vendor, method=method.upper() or ANY_METHOD, path=path, label="")])
    conn = db.connect(request.app.state.db_path)
    try:
        matched = {s for s, v, m, e in repository.list_call_routes(conn) if matcher.match(v, m, e)}
    finally:
        conn.close()
    return {"matches": len(matched), "this_call": seq in matched if seq is not None else None}


@router.post("/api/labels")
def create_label(request: Request, body: RuleIn) -> dict:
    return asdict(_save_rule(request, LabelRule(**body.model_dump())))


@router.put("/api/labels/{rule_id}")
def update_label(request: Request, rule_id: int, body: RuleIn) -> dict:
    return asdict(_save_rule(request, LabelRule(**body.model_dump(), id=rule_id)))


@router.delete("/api/labels/{rule_id}")
def delete_label(request: Request, rule_id: int) -> dict:
    conn = rule_db.connect(request.app.state.labels_path)
    try:
        if not labels.store.delete(conn, rule_id):
            raise HTTPException(404, "No such rule.")
    finally:
        conn.close()
    return {"deleted": rule_id}


def _save_rule(request: Request, rule: LabelRule) -> LabelRule:
    conn = rule_db.connect(request.app.state.labels_path)
    try:
        return labels.store.save(conn, rule)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except rule_db.RuleConflict as e:
        raise HTTPException(409, str(e))
    except LookupError:
        raise HTTPException(404, "No such rule.")
    finally:
        conn.close()


#### [flow] ####
# A session as a tree (analysis/flow.py): exchanges, calls, tool runs, what entered the context and what ran beside it.
# Read by the session page.
@router.get("/api/flow/sessions")
def flow_sessions(request: Request) -> list[dict]:
    """Sessions with harness events, most recent first, with their LLM calls seen by the proxy (if any): the
    clients that ran them and the providers that answered (inference backend), by id and by name, and the models."""
    from ..parsers.llm import GATEWAY_NAMES, VENDOR_NAMES

    conn = db.connect(request.app.state.db_path)
    try:
        calls = {s["session_id"]: s for s in sessions.seen(conn)}
        # What tells a session apart in the picker: its title when the client gives one, else your first message.
        named = sessions.names(conn)
        # what its log says of it: where it was reached from (a terminal, an editor...), its folder, the harness's
        # release; and what it did (messages, tools, the layers on top of the harness)
        facts = clients.session_facts(conn)
        activity = repository.session_activity(conn)
        # who started it: "program" (a hook or a script sent every message), "person", or None (its harness does not say)
        starters = clients.session_starters(conn)
        # the extensions it used ({kind: [names]}: tools, MCP servers, skills, agents, hooks), for the list's filters
        used = flow.session_extensions(conn)
        from ..parsers.harness import LAYER_INTEGRATIONS
        layer_names = {i.id: i.name for i in LAYER_INTEGRATIONS}
        out = []
        for s in repository.harness_sessions(conn):
            sid = s["session_id"]
            seen, said, name = calls.get(sid, {}), facts.get(sid, {}), named.get(sid, {})
            out.append({**s, "title": name.get("title"), "interface": said.get("interface"), "started_by": starters.get(sid),
                        "workdir": said.get("workdir"), "version": said.get("version"),
                        "prompt": name.get("prompt"),
                        **activity.get(sid, {"prompts": 0, "tool_calls": 0, "tool_errors": 0, "layers": []}),
                        "main": seen.get("main", 0), "models": seen.get("models", []),
                        **{k: seen.get(k, 0) for k in ("max_context", "tokens_in", "tokens_out", "cache_read")},
                        "cost": seen.get("cost"),
                        "layers": [{"id": l, "name": layer_names.get(l, l)} for l in activity.get(sid, {}).get("layers", [])],
                        "extensions": used.get(sid, {}),
                        "clients": [{"id": c, "name": getattr(clients.CLIENTS.get(c), "name", c)} for c in s["clients"]],
                        "vendors": [{"id": v, "name": VENDOR_NAMES.get(v, v)} for v in seen.get("vendors", [])],
                        "gateways": [{"id": g, "name": GATEWAY_NAMES.get(g, g)} for g in seen.get("gateways", [])]})
        return out
    finally:
        conn.close()


@router.get("/api/flow")
def session_flow(request: Request, session: str) -> dict:
    matcher = layers.LayerMatcher(_layer_rules(request))
    conn = db.connect(request.app.state.db_path)
    try:
        # logs: the files its client-side events were read from, most events first (the page links to them);
        # sources: its clients, and the providers and models that answered it (the head of the page)
        return {**flow.session_flow(conn, matcher, session), "logs": repository.session_log_files(conn, session),
                "sources": {**_named_sources(sessions.sources(conn, session)),
                            "interface": clients.session_interfaces(conn, [session]).get(session)}}
    finally:
        conn.close()


def _named_sources(sources: dict) -> dict:
    """sessions.sources with the names the pages show: the harness's own, the provider's (VENDOR_NAMES), the gateway's
    (GATEWAY_NAMES, and what each field of what it says of a call is: GATEWAY_DETAIL_LABELS)."""
    from ..parsers.llm import GATEWAY_DETAIL_LABELS, GATEWAY_NAMES, VENDOR_NAMES, maker_of

    vendors = list(dict.fromkeys(m["vendor"] for m in sources["models"] if m["vendor"]))
    return {"clients": [{"id": c, "name": getattr(clients.CLIENTS.get(c), "name", c)} for c in sources["clients"]],
            "vendors": [{"id": v, "name": VENDOR_NAMES.get(v, v)} for v in vendors],
            "gateways": [{"id": g, "name": GATEWAY_NAMES.get(g, g), "labels": GATEWAY_DETAIL_LABELS.get(g, {})}
                         for g in sources.get("gateways", [])],
            "models": [{**m, "vendor_name": VENDOR_NAMES.get(m["vendor"], m["vendor"]), "maker": maker_of(m["vendor"], m["model"])}
                       for m in sources["models"]]}


@router.get("/api/flow/event/{seq}")
def flow_event(request: Request, seq: int) -> dict:
    """One harness event: its fields (layer resolved), its readable text and what the harness built it from (the
    fields of an attachment), read again from its log entry."""
    matcher = layers.LayerMatcher(_layer_rules(request))
    conn = db.connect(request.app.state.db_path)
    try:
        event = repository.get_harness_event(conn, seq)
        if event is None:
            raise HTTPException(404, "No such harness event.")
        event["layer"] = matcher.layer(event)
        return {"event": event, "text": flow.event_text(conn, event), "inputs": flow.event_inputs(conn, event),
                "about": describe.describe(conn, event, clients.get(event.get("client")))}
    finally:
        conn.close()


#### [prices] ####
# The API prices every cost is computed with (pricing.py): each provider's list, fixed; the update button reads the
# provider's page again (a request to the web, hence the confirm header).
PRICES_HEADER = "prices"


@router.get("/api/prices")
def prices_get() -> dict:
    return {"providers": pricing.providers()}


@router.post("/api/prices/{provider}/update")
def prices_update(request: Request, provider: str, x_lucidia_confirm: str | None = Header(default=None)) -> dict:
    if x_lucidia_confirm != PRICES_HEADER:
        raise HTTPException(403, "Updating the prices reads the provider's page: use the button of System › Prices.")
    conn = db.connect(request.app.state.db_path)
    try:
        return {"update": pricing.update(conn, provider), "providers": pricing.providers()}
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except (ValueError, OSError) as e:  # the page changed shape, or could not be read: the list in force is kept
        raise HTTPException(502, f"The prices were not updated: {e}") from e
    finally:
        conn.close()


@router.get("/api/session/recap")
def session_recap(request: Request, session: str) -> dict:
    """The cache and cost of one session at a glance (analysis/recap.py): the top of the session page, asked again
    every few seconds while it is open."""
    conn = db.connect(request.app.state.db_path)
    try:
        return recap.session_recap(conn, session)
    finally:
        conn.close()


#### [token counts] ####
# Exact counts asked of the provider (analysis/tokencount.py), on a click only: the context of a round is sent to its
# counting endpoint with the credentials of this machine. Reading what was counted is free; counting needs the
# custom header (no other website can send it).
COUNT_HEADER = "count"


@router.get("/api/count/round/{seq}")
def count_round_get(request: Request, seq: int) -> dict:
    conn = db.connect(request.app.state.db_path)
    try:
        return {"count": tokencount.stored(conn, seq)}
    finally:
        conn.close()


@router.post("/api/count/round/{seq}")
def count_round_post(request: Request, seq: int, force: bool = False,
                     x_lucidia_confirm: str | None = Header(default=None)) -> dict:
    if x_lucidia_confirm != COUNT_HEADER:
        raise HTTPException(403, "Counting sends the context to the provider: confirm with the page's button.")
    conn = db.connect(request.app.state.db_path)
    try:
        return {"count": tokencount.count_round(conn, seq, force=force)}
    except (ValueError, CountError) as e:
        raise HTTPException(502 if isinstance(e, CountError) else 404, str(e)) from e
    finally:
        conn.close()


@router.get("/api/count/session")
def count_session_get(request: Request, session: str) -> dict:
    conn = db.connect(request.app.state.db_path)
    try:
        return tokencount.session_rows(conn, session)
    finally:
        conn.close()


@router.post("/api/count/session")
def count_session_post(request: Request, session: str, x_lucidia_confirm: str | None = Header(default=None)) -> dict:
    if x_lucidia_confirm != COUNT_HEADER:
        raise HTTPException(403, "Counting sends the context to the provider: confirm with the page's button.")
    conn = db.connect(request.app.state.db_path)
    try:
        return tokencount.count_session(conn, session)
    except (ValueError, CountError) as e:
        raise HTTPException(502 if isinstance(e, CountError) else 404, str(e)) from e
    finally:
        conn.close()


@router.get("/api/flow/event/{seq}/log")
def flow_event_log(request: Request, seq: int, around: int = 12) -> dict:
    """Where the log entry of a harness event sits in its log file, read now: its line number and the lines
    around it (secrets masked as when collected, long lines cut)."""
    conn = db.connect(request.app.state.db_path)
    try:
        event = repository.get_harness_event(conn, seq)
        entry = repository.get_raw_entry(conn, repository.entry_ref(event["raw_ref"])) if event else None
    finally:
        conn.close()
    if entry is None:
        raise HTTPException(404, "No log entry stored for this event.")
    if entry.source.startswith(repository.WIRE_SOURCE):
        raise HTTPException(404, "Rebuilt from the harness's traffic: it has no log file. The entry tab shows it.")
    path = Path(entry.source)
    if not path.is_file():
        raise HTTPException(404, f"The log file is gone: {path}")
    return log_place.locate(path, entry.entry, event.get("event_id"), max(0, min(around, 200)))


class OpenLogRequest(BaseModel):
    session: str
    path: str
    line: int | None = None


@router.post("/api/flow/open-log")
def flow_open_log(request: Request, body: OpenLogRequest, x_lucidia_confirm: str | None = Header(None)) -> dict:
    """Open a log file of a session (one its harness events were read from) in the text editor of this machine,
    at a line when the editor takes one. Nothing else; same guard as the stack page (a custom header)."""
    if x_lucidia_confirm != OPEN_HEADER:
        raise HTTPException(403, f"Missing header X-Lucidia-Confirm: {OPEN_HEADER}")
    conn = db.connect(request.app.state.db_path)
    try:
        known = repository.session_log_files(conn, body.session)
    finally:
        conn.close()
    if body.path not in known or not Path(body.path).is_file():
        raise HTTPException(404, "Not a log file of this session, or gone.")
    try:
        used = desktop.open_path(Path(body.path), body.line)
    except (desktop.NoEditor, OSError) as e:
        raise HTTPException(409, str(e)) from e
    return {"opened": body.path, "with": used}


#### [attribution] ####
@router.get("/api/attribution/{seq}")
def call_attribution(request: Request, seq: int) -> dict:
    """Every block of one call with its author, the proof, the call it was born on and its cache zone."""
    matcher = layers.LayerMatcher(_layer_rules(request))
    conn = db.connect(request.app.state.db_path)
    try:
        found = attribution.call_attribution(conn, matcher, seq)
    finally:
        conn.close()
    if found is None:
        raise HTTPException(404, "No such LLM call.")
    return found


@router.get("/api/attribution/{seq}/block")
def attribution_block(request: Request, seq: int, section: str, index: int, message: int | None = None) -> dict:
    """One block of a call in full (session page, deepest zoom)."""
    conn = db.connect(request.app.state.db_path)
    try:
        found = attribution.block_content(conn, seq, section, index, message)
    finally:
        conn.close()
    if found is None:
        raise HTTPException(404, "No such block in this call.")
    return found


#### [session_page] ####
# Sessions (IA/PLAN_REFONTE.md, page 3): the sessions in the rail, one session as messages, rounds, what a round sent /
# received / ran. Links: ?session=<id>&event=<seq>.
@router.get("/session")
def session_page():
    return page()


#### [stack] ####
# The AI stack of this machine (analysis/profile.py): the last stack scan merged with what the proxy and the client
# logs saw. Reading the page never reads the machine: only POST /api/stack/scan does, when asked.
@router.get("/stack")
def stack_page():
    return page()


#### [system] ####
# System (IA/PLAN_REFONTE.md, page 2): the programs and the map, the routing, the data folder, the rules, the prices,
# the settings.
@router.get("/system")
def system_page():
    return page()


@router.get("/api/data")
def data_inventory() -> dict:
    """System › Data: every file of the data folder (the database table by table), what LucidIA reads outside it, what
    it writes outside it (core/datafiles.py), with the retention of the raw content."""
    from ..core import datafiles
    keep = services.effective("collector").get("keep_days")
    return datafiles.inventory(keep_days=int(keep) if keep is not None else datafiles.KEEP_DAYS)


@router.get("/api/data/tree")
def data_tree(id: str) -> dict:
    """The files of an element of the inventory, for the reader: a folder walked, a harness's logs as LucidIA reads
    them. 404 for anything the inventory does not list as readable."""
    from ..core import datafiles
    out = datafiles.tree(id)
    if out is None:
        raise HTTPException(404, "Not an element whose content is shown.")
    return out


@router.get("/api/data/file")
def data_file(id: str, path: str) -> dict:
    """One file of that tree, read now, secrets masked; a log from its end. Any other file: 404."""
    from ..core import datafiles
    out = datafiles.read(id, path)
    if out is None:
        raise HTTPException(404, "Not a file of this element.")
    return out


class DataOpen(BaseModel):
    id: str


@router.post("/api/data/open")
def data_open(body: DataOpen, x_lucidia_confirm: str | None = Header(None)) -> dict:
    """Open an element of the inventory: a folder in the file manager, a text file in the editor. Only what the
    inventory lists as openable; same guard as the other actions."""
    from ..core import datafiles
    if x_lucidia_confirm != OPEN_HEADER:
        raise HTTPException(403, f"Missing header X-Lucidia-Confirm: {OPEN_HEADER}")
    path = datafiles.openable(body.id)
    if path is None or not path.exists():
        raise HTTPException(404, "Not an element that opens, or gone.")
    try:
        used = desktop.open_path(path)
    except (desktop.NoEditor, OSError) as e:
        raise HTTPException(409, str(e)) from e
    return {"opened": str(path), "with": used}


BACKUP_HEADER = "backup"  # required value of X-Lucidia-Confirm on POST /api/data/backup


@router.post("/api/data/backup")
def data_backup(request: Request, x_lucidia_confirm: str | None = Header(None)) -> dict:
    """A consistent copy of the database (VACUUM INTO, while the proxy writes) in snapshots/ of the data folder,
    readable by its owner only. One file: what to copy elsewhere."""
    from datetime import datetime
    if x_lucidia_confirm != BACKUP_HEADER:
        raise HTTPException(403, f"Missing header X-Lucidia-Confirm: {BACKUP_HEADER}")
    path = Path(request.app.state.db_path)
    folder = path.parent / "snapshots"
    folder.mkdir(mode=0o700, exist_ok=True)
    dest = folder / f"{path.stem}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.sqlite"
    if dest.exists():
        raise HTTPException(409, f"{dest.name} exists: try again in a second.")
    conn = sqlite3.connect(path)
    try:
        conn.execute("VACUUM INTO ?", (str(dest),))
    except sqlite3.Error as e:
        raise HTTPException(500, f"Not copied: {e}") from e
    finally:
        conn.close()
    dest.chmod(0o600)
    return {"path": str(dest), "bytes": dest.stat().st_size}


#### [integrations] ####
@router.get("/api/integrations")
def integrations_list(request: Request) -> dict:
    """Every integration card (its connect steps with the ports of the settings) and what the database has seen of
    it (a provider: its models seen on the wire); the traffic the proxy saw (hosts, harness versions, SDK, betas, auth,
    request types); the categories and statuses in the order and words the page shows them."""
    from .. import integrations
    from ..contract.integration_contract import CATEGORIES, STATUSES

    matcher = layers.LayerMatcher(_layer_rules(request))
    conn = db.connect(request.app.state.db_path)
    try:
        live = integrations.live(conn, matcher.layer)
        wire = profile.wire_profile(conn, labels.LabelMatcher(_rules(request)))
    finally:
        conn.close()
    port_values = integrations.ports()
    models = wire["models"]
    return {"categories": [{"id": k, "title": t, "what": w} for k, (t, w) in CATEGORIES.items()], "statuses": STATUSES,
            "integrations": [{**integrations.card(i, port_values), "live": live[i.id],
                              "models": models.get(i.seen[1], []) if i.category == "provider" and i.seen else []}
                             for i in integrations.all_integrations()],
            "traffic": wire["traffic"], "problems": integrations.check()}


#### [logos] ####
@router.get("/api/logos")
def logos() -> dict[str, str]:
    """The marks of the integrations, by the id of their rows: {id: URL under /logos/}."""
    from .. import integrations

    return integrations.logos()


#### [health] ####
@router.get("/api/health")
def health() -> dict:
    """This dashboard answers, and which process it is: `lucidia status` compares the pid with its run file. With the
    machine it observes (config.machine: its id and name)."""
    from ..config import machine
    return {"app": "lucidia", "pid": os.getpid(), "machine": machine()}


#### [health summary] ####
SYSTEM_PAGE = "/system"  # where the programs are driven


@router.get("/api/health/summary")
def health_summary(request: Request) -> dict:
    """The one health mark of every page: what needs a look, decided here. {state: ok | check | down, items: [{kind,
    name, reason, href}]}: a program not running as it should (down when it is the proxy or the collector), a parser
    that may be out of date, the forward listener still open to the network (a proxy started before it was bound to
    127.0.0.1)."""
    from ..config import PID_FILE
    from ..core.process import read_run
    items, down = [], False
    for s in services.status_all():
        if s["state"] != "running":
            items.append({"kind": "program", "name": s["name"], "reason": s["state"], "href": SYSTEM_PAGE})
            down = down or s["name"] in ("proxy", "collector")
    conn = db.connect(request.app.state.db_path)
    try:
        alerts = [i for i in versions.parser_status(conn)["items"] if i.get("alert")]
    finally:
        conn.close()
    for i in alerts:
        items.append({"kind": "parser", "name": i["name"], "reason": "newer version" if i.get("newer") else "names not understood",
                      "href": f"{SYSTEM_PAGE}?select=integration:{i['id']}#integrations"})
    run = read_run(PID_FILE)
    if run and any(a.startswith("regular@") and ":" not in a for a in run.argv):
        items.append({"kind": "exposure", "name": "forward listener", "reason": "open to the network until the proxy restarts",
                      "href": SYSTEM_PAGE})
    return {"state": "down" if down else "check" if items else "ok", "items": items}


#### [usage] ####
# What each provider has consumed (analysis/usage.py): the strip of every top bar, left of the health mark.


@router.get("/api/usage")
def usage_view(request: Request) -> dict:
    conn = db.connect(request.app.state.db_path)
    try:
        return usage.compute(conn)
    finally:
        conn.close()


#### [services] ####
# The background programs (core/services.py), as `lucidia status` shows them: the strip of every top bar.
@router.get("/api/services")
def services_status() -> dict:
    return {"services": services.status_all(), "self": os.getpid()}


@router.post("/api/services/{name}/{action}")
def services_action(name: str, action: str, x_lucidia_confirm: str | None = Header(default=None)):
    """start, stop or restart a program, then its state. The dashboard only restarts itself: a separate process does
    it once this answer is sent (202), the page waits for the new one. Behind a custom header, as the other actions."""
    if x_lucidia_confirm != SERVICE_HEADER:
        raise HTTPException(403, f"Missing header X-Lucidia-Confirm: {SERVICE_HEADER}")
    if name not in services.SERVICES or action not in ("start", "stop", "restart"):
        raise HTTPException(404, f"Unknown service or action: {name} {action}")
    if name == "dashboard":
        if action != "restart":
            raise HTTPException(400, "From its page the dashboard only restarts itself: stop it with `lucidia stop dashboard`.")
        if services.status("dashboard")["pid"] != os.getpid():
            raise HTTPException(409, "This dashboard was not started by LucidIA's core (by hand with another data folder, "
                                     "or by an older version): restart it where it runs.")
        return _restart_dashboard()
    try:
        if action == "start":
            services.start(name)
        elif action == "stop":
            services.stop(name)
        else:
            services.restart(name)
    except (services.AlreadyRunning, services.PortBusy) as e:
        raise HTTPException(409, str(e)) from e
    except manager.MitmdumpNotFound as e:
        raise HTTPException(500, str(e)) from e
    except services.StartFailed as e:
        return JSONResponse({"detail": str(e), "status": e.status}, status_code=502)
    return services.status(name)


def _restart_dashboard() -> JSONResponse:
    """A separate process restarts this dashboard once this answer is sent (202): with its settings, maybe on
    another port, which the page is told so it can follow."""
    try:
        services.check_ports("dashboard")  # else it would stop, then fail to start again
    except services.PortBusy as e:
        raise HTTPException(409, str(e)) from e
    helper = services.restart_later("dashboard")
    target = services.effective("dashboard")
    return JSONResponse({"restarting": "dashboard", "pid": os.getpid(), "helper": helper, "port": target["port"],
                         "host": target["host"]}, status_code=202)


#### [clients routed through the proxy] ####
# core/connect.py: which clients are connected, and connect or disconnect one, behind the same header as the services.
@router.get("/api/connections")
def connections(request: Request) -> dict:
    """Each client's state, with the last call the proxy saw in its sessions (last_call: {last_at, calls} or None);
    the reverse listener of each local server: where it listens, where it forwards to, the models seen answering there;
    the listeners the running proxy has open (listening: {"forward": bool, <server id>: bool}, {} when it is not running)
    and whether the forward one is there to connect a harness through (forward: the running proxy's, else the settings);
    and each gateway: whether it answers, where it sends its models, who calls it (capture/stack/gateways.py)."""
    from datetime import datetime, timedelta, timezone

    from ..capture.mitm import manager
    from ..capture.stack import gateways
    from ..core import connect
    from ..parsers.llm import VENDOR_NAMES
    from ..parsers.local_server import LOCAL_SERVERS, enabled, target_url
    options = services.effective("proxy")
    proxy = services.status("proxy")
    run = proxy.get("options") if proxy["state"] in ("running", "unhealthy") else None
    listening = {"forward": manager.forward_on(run), **{s.id: enabled(s, run) for s in LOCAL_SERVERS}} if run else {}
    conn = db.connect(request.app.state.db_path)
    try:
        seen = repository.last_call_by_client(conn)
        reverse = []
        for server in LOCAL_SERVERS:
            target = target_url(server, options).removeprefix("http://")  # as capture/mitm/manager.py starts it
            models = repository.models_behind(conn, f"http://{target}")
            reverse.append({"id": server.id, "name": server.name, "kind": server.kind, "enabled": enabled(server, options),
                            "listen": f"{options['reverse_host']}:{options[server.port_key]}", "target": target,
                            "models": [{**m, "vendor_name": VENDOR_NAMES.get(m["vendor"], m["vendor"])} for m in models]})
        since = (datetime.now(timezone.utc) - timedelta(days=gateways.CONSUMER_DAYS + 1)).isoformat()
        seen_ids = repository.gateway_call_ids(conn, since)  # to tell the gateways' consumers that go through LucidIA
        gws = gateways.view(options, seen_ids)
        for g in gws:  # the models behind its aliases: what a call it answered with an alias is priced at
            if g.get("models"):
                pricing.remember_aliases(conn, g["models"])
    finally:
        conn.close()
    return {"clients": [{**c, "last_call": seen.get(c["id"])} for c in connect.status_all()],
            "proxy": proxy["state"], "reverse": reverse, "listening": listening,
            "forward": manager.forward_on(connect.options()),  # what a harness is connected through (core/connect.py)
            "gateways": gws, "paths": connect.paths(), "models": _models_behind(options, gws)}


def _models_behind(options: dict, gws: list[dict]) -> dict[str, list[str]]:
    """The models a harness can ask for through each program: a local server's own (its /v1/models, when it answers),
    a gateway's aliases (read from its admin API with its key: none without it)."""
    from ..capture.stack.base import program_json
    from ..parsers.local_server import SERVERS, target_url
    out = {g["id"]: sorted({a for d in g["destinations"] for a in d["aliases"]}) for g in gws}
    for s in SERVERS:
        found = program_json(f"{target_url(s, options)}{s.models}")[1]
        data = found.get("data") if isinstance(found, dict) else None
        out[s.id] = sorted({m["id"] for m in data if isinstance(m, dict) and isinstance(m.get("id"), str)}) if isinstance(data, list) else []
    return out


class ReachIn(BaseModel):
    path: str  # direct | lucidia | <program> | <program>+lucidia (core/connect.py: paths())
    model: str | None = None  # the model it asks for through that program (a local server: needed)


@router.post("/api/connections/{client}/{action}")
def connection_action(client: str, action: str, body: ReachIn | None = None,
                      x_lucidia_confirm: str | None = Header(default=None)) -> dict:
    """connect, disconnect, or `route` (set the way it reaches its model: body {"path": "<gateway>+lucidia"}) one client,
    then its state and what was done (a restart of its service, when to apply)."""
    from ..core import connect
    if x_lucidia_confirm != SERVICE_HEADER:
        raise HTTPException(403, f"Missing header X-Lucidia-Confirm: {SERVICE_HEADER}")
    if action not in ("connect", "disconnect", "route"):
        raise HTTPException(404, f"Unknown action: {action}")
    if action == "route" and body is None:
        raise HTTPException(422, 'Give the way in the body: {"path": ' + " | ".join(f'"{p}"' for p in connect.paths()) + "}")
    if action == "route":
        try:
            connect.parse_path(body.path)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
    try:
        if action == "route":
            return connect.reach(client, body.path, body.model)
        return connect.connect(client) if action == "connect" else connect.disconnect(client)
    except KeyError as e:
        raise HTTPException(404, str(e.args[0])) from e
    except connect.NotConnectable as e:
        raise HTTPException(409, str(e)) from e
    except (OSError, ValueError) as e:
        raise HTTPException(500, f"{client}: {e}") from e


#### [service settings] ####
# System › Settings: each service's ports and options (core/settings.py, services.json).
@router.get("/api/settings/services")
def service_settings_get() -> dict:
    from ..parsers.local_server import LOCAL_SERVERS
    return {"services": [{**services.settings_view(name), "status": services.status(name)} for name in services.SERVICES],
            "local_servers": [asdict(s) for s in LOCAL_SERVERS],  # the proxy's reverse listeners: the map and groups follow them
            "file": str(service_settings.SERVICES_FILE), "self": os.getpid()}


class ServiceSettingsIn(BaseModel):
    values: dict[str, Any] = {}
    apply: bool = False  # restart it now (else: at its next start)


@router.put("/api/settings/services/{name}")
def service_settings_put(name: str, body: ServiceSettingsIn, x_lucidia_confirm: str | None = Header(default=None)):
    """Check, then write the settings of one service ({} = its defaults); with apply, restart it with them. 400 with
    one message per wrong field: nothing written then."""
    if x_lucidia_confirm != SERVICE_HEADER:
        raise HTTPException(403, f"Missing header X-Lucidia-Confirm: {SERVICE_HEADER}")
    if name not in services.SERVICES:
        raise HTTPException(404, f"Unknown service: {name}")
    try:
        services.save_settings(name, body.values)
    except service_settings.Invalid as e:
        return JSONResponse({"detail": "Not saved: " + str(e), "errors": e.errors}, status_code=400)
    if not body.apply:
        return {**services.settings_view(name), "status": services.status(name)}
    if name == "dashboard":
        if services.status("dashboard")["pid"] != os.getpid():
            raise HTTPException(409, "Saved, but this dashboard was not started by LucidIA's core: restart it where it runs.")
        return _restart_dashboard()
    try:
        services.restart(name)
    except (services.PortBusy, manager.MitmdumpNotFound) as e:
        raise HTTPException(409, f"Saved, but not started again: {e}") from e
    except services.StartFailed as e:
        return JSONResponse({"detail": f"Saved, but {e}", "status": e.status}, status_code=502)
    return {**services.settings_view(name), "status": services.status(name)}


# Are the parsers up to date (analysis/versions.py): the health mark of every page (each row of System › Integrations
# gets its item through /api/integrations), and the acknowledge button of those rows.
@router.get("/api/versions")
def versions_status(request: Request) -> dict:
    conn = db.connect(request.app.state.db_path)
    try:
        return versions.parser_status(conn)
    finally:
        conn.close()


ACK_HEADER = "ack"  # required value of X-Lucidia-Confirm on POST /api/versions/{tool}/ack


@router.post("/api/versions/{tool}/ack")
def versions_ack(request: Request, tool: str, x_lucidia_confirm: str | None = Header(default=None)) -> dict:
    """What is seen now for one tool is looked at: no alert until another version or another unknown name shows up.
    Behind the custom header, as the other actions: another website cannot silence an alert."""
    if x_lucidia_confirm != ACK_HEADER:
        raise HTTPException(403, f"Missing header X-Lucidia-Confirm: {ACK_HEADER}")
    conn = db.connect(request.app.state.db_path)
    try:
        ack = versions.acknowledge(conn, tool)
    finally:
        conn.close()
    if ack is None:
        raise HTTPException(404, "No such parsed tool.")
    return ack


@router.get("/api/stack")
def stack(request: Request) -> dict:
    """The profile, and the home folder: the page shows paths from ~ and copies them in full."""
    conn = db.connect(request.app.state.db_path)
    try:
        found = profile.stack_profile(conn, layers.LayerMatcher(_layer_rules(request)), labels.LabelMatcher(_rules(request)))
        return {**found, "home": str(Path.home())}
    finally:
        conn.close()


def _scanned_item(request: Request, group: str, kind: str, name: str, section: str):
    conn = db.connect(request.app.state.db_path)
    try:
        stored = repository.get_meta(conn, stack_scanner.META_KEY)
    finally:
        conn.close()
    item = stack_files.find(stored, group, kind, name, section)
    if item is None:
        raise HTTPException(404, "No such item in the last scan.")
    return item


USES_SHOWN = 300  # the most recent uses of an item listed; the total is always said


@router.get("/api/stack/uses")
def stack_uses(request: Request, group: str, kind: str, name: str, section: str = "",
               path: list[str] = Query([]), alias: list[str] = Query([])) -> dict:
    """Where the harness logs show one item of the stack used (a hook's runs, a tool's calls, a skill started...), the
    most recent first: seq, session, time, what, ok. The stack page links each to the session and calls pages."""
    client = clients.get(group)
    if client is None or client.uses is None:
        return {"total": 0, "uses": []}
    conn = db.connect(request.app.state.db_path)
    try:
        stored = repository.get_meta(conn, stack_scanner.META_KEY)
        scanned = [i for i in (json.loads(stored) if stored else {}).get("items", []) if i.get("kind") == "hook" and i.get("group") == group]
        item = {"kind": kind, "name": name, "section": section, "paths": path, "detail": {"aliases": alias}}
        mine = [e for e in repository.list_harness_events(conn) if e.get("client") == group]  # as observe() counts them
        found = client.uses(conn, mine, item, scanned)
        found.reverse()
        shown = found[:USES_SHOWN]
        # each session by the name the Sessions page gives it: its title, else your first message
        named = sessions.names(conn, {u["session_id"] for u in shown if u.get("session_id")})
    finally:
        conn.close()
    return {"total": len(found), "uses": shown,
            "sessions": {sid: n.get("title") or n.get("prompt") for sid, n in named.items()}}


@router.get("/api/stack/paths")
def stack_paths(request: Request, group: str, kind: str, name: str, section: str = "") -> dict:
    """The paths of an item of the last scan as they are now: {paths: [{path, exists, type (folder | file | link),
    bytes, changed}]}. `changed` is when the path was last written: for the folder of a version, when that version was
    installed. Only the item's own paths (stack_files.openable)."""
    from datetime import datetime, timezone
    item = _scanned_item(request, group, kind, name, section)
    out = []
    for shown in item.paths:
        path = shown.split("  ")[0]  # a path may carry a note after two spaces
        try:
            real = stack_files.openable(item, path)
            if real is None:
                out.append({"path": path, "exists": False})
                continue
            link = stack_files.expand(path).is_symlink()
            st = real.stat()
        except OSError:  # a folder another user owns (a system service's models): there, not readable
            out.append({"path": path, "exists": True, "type": "not readable"})
            continue
        out.append({"path": path, "exists": True, "type": "link" if link else "folder" if real.is_dir() else "file",
                    "target": str(real) if link else None, "bytes": None if real.is_dir() else st.st_size,
                    "changed": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()})
    return {"paths": out}


@router.get("/api/stack/tree")
def stack_tree(request: Request, group: str, kind: str, name: str, section: str = "") -> dict:
    """The files behind an item of the last scan (a hook's scripts, a skill or plugin folder...), listed now."""
    return stack_files.tree(_scanned_item(request, group, kind, name, section))


@router.get("/api/stack/file")
def stack_file(request: Request, group: str, kind: str, name: str, path: str, section: str = "") -> dict:
    """Content of one file of that tree, read now, secrets of known formats masked. Any other file is refused:
    this is not a file reader."""
    if not stack_files.allowed(_scanned_item(request, group, kind, name, section), path):
        raise HTTPException(404, "Not a file of this item.")
    return stack_files.read(path)


@router.get("/api/stack/declaration")
def stack_declaration(request: Request, group: str, kind: str, name: str, section: str = "", key: str | None = None) -> dict:
    """The file that declares an item of the last scan (settings.json for a hook...), read now, secrets blanked,
    with the lines of the declaration to highlight. key: one setting of a settings file to highlight (`model`)."""
    return stack_declared.declaration(_scanned_item(request, group, kind, name, section), key)


@router.post("/api/stack/scan")
def stack_scan(request: Request, x_lucidia_confirm: str | None = Header(None)) -> dict:
    """Read the AI stack of this machine now (config files, `--version` of known binaries, local services), keep it,
    and return the profile. Same guard as the clear: a custom header, so another website cannot trigger a scan."""
    if x_lucidia_confirm != SCAN_HEADER:
        raise HTTPException(403, f"Missing header X-Lucidia-Confirm: {SCAN_HEADER}")
    found = stack_scanner.scan()
    conn = db.connect(request.app.state.db_path)
    try:
        repository.set_meta(conn, stack_scanner.META_KEY, json.dumps(found))
    finally:
        conn.close()
    return stack(request)


#### [database] ####
@router.get("/api/database")
def database(request: Request) -> dict:
    """What each store holds, and its size on disk: the captured data and the results kept beside it (one file), the
    rules (their own file)."""
    path, rules_path = request.app.state.db_path, request.app.state.labels_path
    conn = db.connect(path)
    try:
        counted = metrics.totals(conn)  # the glossary's words: the same numbers as the other pages
        stats = {**counted, "harness_events": counted["events"],
                 "raw_flows": conn.execute("SELECT COUNT(*) FROM raw_flows").fetchone()[0]}
        kept = repository.kept_results(conn)
    finally:
        conn.close()
    rconn = rule_db.connect(rules_path)
    try:
        rules = {"request types": len(labels.store.list(rconn)), "layers": len(layers.store.list(rconn))}
    finally:
        rconn.close()
    return {**stats, "path": str(path), "size_bytes": db.disk_size(path), "labels_path": str(rules_path),
            "labels_size_bytes": db.disk_size(rules_path), "kept": kept, "rules": rules}


#### [clear_database] ####
CLEAR_TARGETS = ("data", "kept", "rules", "all")


@router.post("/api/database/clear")
def clear_database(request: Request, target: str = "data", x_lucidia_confirm: str | None = Header(None)) -> dict:
    """Delete one store, or all of them: data (every captured call, harness event and raw content, then the file is
    shrunk), kept (the results kept beside it: stack scan, prices read, exact counts, layouts, acknowledged alerts),
    rules (request types and layers, their own file), all. The files themselves are kept: a running proxy holds the
    database open and would go on writing into a deleted file."""
    # A browser only sends a custom header cross-origin after a CORS preflight, which this app never grants:
    # another website open in the same browser cannot wipe the database.
    if x_lucidia_confirm != CLEAR_HEADER:
        raise HTTPException(403, f"Missing header X-Lucidia-Confirm: {CLEAR_HEADER}")
    if target not in CLEAR_TARGETS:
        raise HTTPException(400, f"target is one of {', '.join(CLEAR_TARGETS)}")
    path = request.app.state.db_path
    size_before = db.disk_size(path)
    out: dict = {"target": target}
    conn = db.connect(path)
    try:
        if target in ("data", "all"):
            out["deleted"] = repository.clear_all(conn)
        if target in ("kept", "all"):
            out["kept_deleted"] = repository.clear_kept(conn)
            pricing.load(conn)  # back to the shipped price lists
        try:
            db.compact(conn)
            out["compacted"] = True
        except sqlite3.OperationalError:  # database busy (e.g. proxy writing): data is gone, the file stays big
            out["compacted"] = False
    finally:
        conn.close()
    if target in ("rules", "all"):
        rconn = rule_db.connect(request.app.state.labels_path)
        try:
            out["rules_deleted"] = labels.store.clear(rconn) + layers.store.clear(rconn)
        finally:
            rconn.close()
    return {**out, "size_before": size_before, "size_after": db.disk_size(path)}


#### [raw] ####
@router.get("/api/raw/{raw_ref}")
def raw(request: Request, raw_ref: str, decode: bool = True) -> dict:
    """Start lines, headers (credentials already redacted) and bodies of one call.
    Bodies are parsed (JSON, SSE events) by default, or returned as stored text with decode=false (raw view).
    Start lines are None for calls captured before they were stored."""
    conn = db.connect(request.app.state.db_path)
    try:
        content = repository.get_raw_contract(conn, raw_ref)
    finally:
        conn.close()
    if content is None:
        raise HTTPException(404, "No raw content stored for this call.")
    body = bodies.decode_body if decode else bodies.body_text
    return {
        "request_line": content.request_line,
        "response_line": content.response_line,
        "request_headers": content.request_headers,
        "response_headers": content.response_headers,
        "request_body": body(content.request_body),
        "response_body": body(content.response_body),
    }


#### [layers] ####
# Layer rules (storage/layers.py): who produced a client-side event. Same database and same CORS reasoning as labels.
class LayerRuleIn(BaseModel):
    client: str = ANY
    event: str = ANY
    name: str = ANY
    path: str = ""
    layer: str
    description: str = ""


@router.get("/api/layers")
def list_layers(request: Request) -> list[dict]:
    """Every rule, with `events`: how many collected harness events it resolves now."""
    rules = _layer_rules(request)
    matcher = layers.LayerMatcher(rules)
    conn = db.connect(request.app.state.db_path)
    try:
        counts = Counter((rule.id if (rule := matcher.match(e)) else None) for e in repository.list_harness_events(conn)
                         if not e.get("layer"))
    finally:
        conn.close()
    return [{**asdict(rule), "events": counts.get(rule.id, 0)} for rule in rules]


@router.post("/api/layers")
def create_layer(request: Request, body: LayerRuleIn) -> dict:
    return asdict(_save_layer(request, LayerRule(**body.model_dump())))


@router.put("/api/layers/{rule_id}")
def update_layer(request: Request, rule_id: int, body: LayerRuleIn) -> dict:
    return asdict(_save_layer(request, LayerRule(**body.model_dump(), id=rule_id)))


@router.delete("/api/layers/{rule_id}")
def delete_layer(request: Request, rule_id: int) -> dict:
    conn = rule_db.connect(request.app.state.labels_path)
    try:
        if not layers.store.delete(conn, rule_id):
            raise HTTPException(404, "No such rule.")
    finally:
        conn.close()
    return {"deleted": rule_id}


def _save_layer(request: Request, rule: LayerRule) -> LayerRule:
    conn = rule_db.connect(request.app.state.labels_path)
    try:
        return layers.store.save(conn, rule)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except rule_db.RuleConflict as e:
        raise HTTPException(409, str(e))
    except LookupError:
        raise HTTPException(404, "No such rule.")
    finally:
        conn.close()


#### [raw_entry] ####
@router.get("/api/raw-entry/{raw_ref}")
def raw_entry(request: Request, raw_ref: str, decode: bool = True) -> dict:
    """The harness log entry a harness event was read from (secrets already redacted): `raw_ref` is the event's.
    Parsed JSON by default, the line as stored with decode=false (raw view)."""
    conn = db.connect(request.app.state.db_path)
    try:
        entry = repository.get_raw_entry(conn, repository.entry_ref(raw_ref))
    finally:
        conn.close()
    if entry is None:
        raise HTTPException(404, "No log entry stored for this event.")
    text = entry.entry.decode("utf-8", errors="replace")
    return {"source": entry.source, "entry": bodies.decode_body(entry.entry) if decode else text}


def _layer_rules(request: Request) -> list[LayerRule]:
    conn = rule_db.connect(request.app.state.labels_path)
    try:
        return layers.store.list(conn)
    finally:
        conn.close()


def _with_layers(rows: list[dict], matcher: layers.LayerMatcher) -> list[dict]:
    """Client-side events get their layer resolved (the parser's value first, then the rules)."""
    for row in rows:
        if row.get("kind") == "harness":
            row["layer"] = matcher.layer(row)
    return rows


