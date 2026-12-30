# The AI stack of this machine, for the stack page: the last stack scan (stored, run on demand only) merged with
# what the proxy saw on the wire and what the clients recorded in their logs (read from the database on every call).
# An item found by several sources is shown once, with all of them.
import json
import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import asdict, fields

from .. import clients
from ..capture.stack import GROUP_TITLES as SCANNED_TITLES, META_KEY, declared, files, local_models
from ..contract.profile_contract import FAMILIES, ProfileItem
from ..parsers.harness import LAYER_SOURCES
from ..parsers.llm import GATEWAY_NAMES, VENDOR_NAMES, WIRE_FACTS
from ..parsers.local_server import BY_ID
from ..storage import repository
from ..storage.labels import LabelMatcher
from ..storage.layers import LayerMatcher
from . import attribution, hooks as hook_links, metrics, states

FAMILY_TITLES = {
    "machine": "Machine", "providers": "Local model servers", "stores": "Model files", "clients": "Harnesses, interfaces and layers",
    "gateways": "Gateways between a harness and its provider",
    "extensions": "Extensions: MCP servers, hooks, skills, agents…", "context": "What the stack puts in front of the model",
    "traffic": "Traffic seen by the proxy", "environment": "Environment and permissions",
}
# Titles of the groups: the generic ones, then those of the scanners (products found on this machine) and those of
# the clients (their own groups).
GROUP_TITLES = {
    "machine": "This machine", **VENDOR_NAMES, **GATEWAY_NAMES,
    "variables": "Environment variables", "permissions": "Permissions",
    **{f"request_{cid}": "What it puts in front of the model" for cid in clients.CLIENTS},
    "hosts": "Hosts contacted", "user_agents": "Harnesses on the wire", "sdk": "SDK", "betas": "API betas", "labels": "Request types",
    "auth": "Authentication",
    **SCANNED_TITLES,
    **{k: v for layer in LAYER_SOURCES for k, v in layer.group_titles.items()},
    **{k: v for c in clients.CLIENTS.values() for k, v in {c.id: c.name, **c.group_titles}.items()},
}
KIND_TITLES = {
    "mcp_server": "MCP servers", "hook": "hooks", "skill": "skills", "agent": "agents", "command": "slash commands",
    "plugin": "plugins", "marketplace": "plugin marketplaces", "instructions": "instruction files",
    "status_line": "status line", "tool": "tools", "toolset": "toolsets", "settings_file": "settings files",
    "scheduled_task": "scheduled tasks", "platform": "messaging platforms",
}
# Kinds a reader expects to see used when sessions were captured: configured but never seen is worth a flag. Not
# hooks: a client may log only some of their runs (those that return something), so no record proves nothing.
USAGE_KINDS = ("skill", "agent", "mcp_server", "tool")
# Kinds the stack scan reads from the machine: one seen in use but absent from the last scan is worth a flag (built
# into the client, or declared where the scan does not read). Not tools: the scan does not list them.
SCANNED_KINDS = ("hook", "skill", "agent", "mcp_server", "command")


#### [stack_profile] ####
def stack_profile(conn: sqlite3.Connection, layer_matcher: LayerMatcher, label_matcher: LabelMatcher) -> dict:
    stored = repository.get_meta(conn, META_KEY)
    scan = json.loads(stored) if stored else None
    scanned = [_item(d) for d in (scan or {}).get("items", [])]
    observed, facts = _observed(conn, layer_matcher, label_matcher)
    _link_unnamed_hooks(scanned, observed)
    # The stack page holds what is on this machine: local model servers, not SaaS providers, and not the traffic on the
    # wire. Those are on Stats (wire_profile).
    items = [i for i in _merge(scanned, observed) if i.family != "traffic"
             and not (i.family == "providers" and not _local(i.group, scanned))]
    _shared_skills(items)
    wired = {i.group for i in items if i.family == "providers" and "api" in i.sources}  # providers seen on the wire
    gateway_wired = {i.group for i in items if i.family == "gateways" and "api" in i.sources}  # gateways seen on the wire
    for item in items:
        client = clients.get(item.group)
        if item.kind in ("hook", "instructions") and client and not item.layer:
            # A client does not say who wrote a hook or an instruction file: the layer rules decide, as for the logs.
            event = {"client": client.id, "event": "hook" if item.kind == "hook" else "injection",
                     "name": item.name if item.kind == "hook" else client.knowledge.get("instructions_event"), "paths": item.paths}
            rule = layer_matcher.match(event)
            if rule:
                item.layer = rule.layer
                condition = f"path {rule.path}" if rule.path else f"any {rule.event}" + (f" named {rule.name}" if rule.name != "*" else "")
                item.layer_rule = f"layer rule #{rule.id} ({condition} → {rule.layer}): {rule.description}"
        if facts["harness_events"] and item.kind in USAGE_KINDS and not ({"api", "harness"} & set(item.sources)):
            item.detail["unseen"] = True
        if scan and item.kind in SCANNED_KINDS and "scan" not in item.sources and not item.detail.get("candidates"):
            item.detail["not_in_scan"] = True
        # A local runtime running, none of whose calls the proxy saw: they do not go through LucidIA (the harness
        # calls the runtime's own port, not its reverse listener).
        if item.family == "providers" and item.kind == "runtime" and item.status == "running" and item.group not in wired:
            item.detail["not_captured"] = True
        # Same for a gateway that runs: none of the calls the harnesses send it came through its listener in the proxy.
        if item.family == "gateways" and item.kind == "runtime" and item.status == "running" and item.group not in gateway_wired:
            item.detail["not_captured"] = True
        item.state, item.state_reason = states.of_item(item)  # decided here, shown as is by the pages
    # The harnesses LucidIA reads, by id, with their names and how they call their events: the page names them with
    # these. used: their sessions by interface ({value: {name, sessions, last_at}}), what the stack page shows beside
    # the interfaces the scan found.
    known = {cid: {k: v for k, v in c.page().items() if k in ("id", "name", "short", "labels", "instructions_name", "interfaces", "hooks")}
             for cid, c in clients.CLIENTS.items()}
    last = {s["session_id"]: s["last_at"] for s in repository.harness_sessions(conn)}
    for sid, via in clients.session_interfaces(conn).items():
        used = known[via["client"]].setdefault("used", {}).setdefault(via["id"], {"name": via["name"], "sessions": 0, "last_at": None})
        used["sessions"] += 1
        used["last_at"] = max(filter(None, [used["last_at"], last.get(sid)]), default=None)
    return {"scan": {k: v for k, v in scan.items() if k != "items"} if scan else None, "observed": facts,
            "clients": known, "families": _families(items)}


def _shared_skills(items: list[ProfileItem]) -> None:
    """A skill several harnesses load from one folder (~/.agents/skills, or links to one repository of skills) stays an
    item of each, as each decides whether to use it; each says which others load it too (detail.also_loaded_by)."""
    by_path: dict[str, set[str]] = defaultdict(set)
    skills = [i for i in items if i.kind == "skill" and "scan" in i.sources]
    for i in skills:
        for path in i.paths:
            by_path[path].add(i.group)
    for i in skills:
        others = set().union(*(by_path[p] for p in i.paths)) - {i.group}
        if others:
            i.detail["also_loaded_by"] = sorted((c.name if (c := clients.get(g)) else g) for g in others)


def _local(group: str, scanned: list[ProfileItem]) -> bool:
    """A provider group that runs on this machine: a local server LucidIA reads, or a runtime the scan found."""
    return group in BY_ID or any(i.family == "providers" and i.group == group for i in scanned)


#### [wire_profile] ####
def wire_profile(conn: sqlite3.Connection, label_matcher: LabelMatcher) -> dict:
    """What the proxy saw on the wire, for System › Integrations and Stats: the models seen per provider ({vendor: [items]}),
    and the traffic by group (hosts, harness versions, SDK, betas, auth, request types)."""
    calls = repository.list_llm_calls(conn)
    models = defaultdict(list)
    for i in _providers(calls):
        if i.kind == "model":
            models[i.group].append(asdict(i))
    traffic = [i for i in _wire(conn, calls, label_matcher) if i.family == "traffic"]
    families = _families(traffic)
    return {"models": dict(models), "traffic": families[0] if families else None}


# Groups a stored scan may still carry under an older id: the id of the provider's calls since, so both meet in one group.
RENAMED_GROUPS = {"llama_cpp": "llamacpp"}


def _item(data: dict) -> ProfileItem:
    known = {f.name for f in fields(ProfileItem)}
    item = ProfileItem(**{k: v for k, v in data.items() if k in known})
    item.group = RENAMED_GROUPS.get(item.group, item.group)
    if item.family == "providers" and item.group in local_models.STORES:  # a scan stored before the stores family
        item.family = "stores"
    return item


#### [unnamed hooks] ####
def _link_unnamed_hooks(scanned: list[ProfileItem], observed: list[ProfileItem]) -> None:
    """A hook the logs name only by its trigger (PreToolUse:Skill: no script) takes the name of the one scanned hook
    that fires there without a script, so the merge joins them. Several such hooks: they are listed, none is chosen."""
    for o in observed:
        if o.kind != "hook" or not o.detail.get("unnamed") or not (client := clients.get(o.group)):
            continue
        found = hook_links.scriptless_candidates([s for s in scanned if s.kind == "hook" and s.group == o.group], client, o.name)
        if len(found) == 1:
            o.detail["deduced"] = (f"its log lines name only {o.name}: {found[0].name} is the one hook without a script "
                                   f"declared on {o.section} whose matcher accepts that value")
            o.name = found[0].name
        elif found:
            o.detail["candidates"] = [c.name for c in found]


#### [merge] ####
def _merge(scanned: list[ProfileItem], observed: list[ProfileItem]) -> list[ProfileItem]:
    """Observed items join the scanned item with the same key; one observed without a section (the logs do not say
    where a skill or an MCP server is declared) joins the first scanned item of that name."""
    items = {i.key(): i for i in scanned}
    by_name = {}
    for i in scanned:
        for name in [i.name, *(i.detail.get("aliases") or [])]:  # aliases: another name it is called by (a skill's folder)
            by_name.setdefault((i.family, i.group, i.kind, name.lower()), i)
    for o in observed:
        target = items.get(o.key()) or (by_name.get((o.family, o.group, o.kind, o.name.lower())) if not o.section else None)
        if target is None:
            items[o.key()] = o
            continue
        target.sources += [s for s in o.sources if s not in target.sources]
        target.uses = (target.uses or 0) + (o.uses or 0) if o.uses is not None else target.uses
        target.last_used = max(filter(None, (target.last_used, o.last_used)), default=None)
        target.paths += [p for p in o.paths if p not in target.paths]
        if o.version and target.version and o.version != target.version:
            target.detail["version_seen"] = o.version
        target.version = target.version or o.version
        target.summary = target.summary or o.summary
        target.detail["seen"] = o.detail
    return list(items.values())


#### [families] ####
def _families(items: list[ProfileItem]) -> list[dict]:
    """Families -> groups -> items, in display order. In extensions a group is one kind of one client (the hooks of
    a harness); elsewhere one product (Ollama) or one topic (variables)."""
    out = []
    for family in FAMILIES:
        members = [i for i in items if i.family == family]
        if not members:
            continue
        groups: dict[tuple, list[ProfileItem]] = defaultdict(list)
        for i in members:
            groups[(i.group, i.kind) if family == "extensions" else (i.group,)].append(i)
        built = []
        # Providers seen on the wire first: they are the ones in use.
        for key, group in sorted(groups.items(), key=lambda kv: not any("api" in i.sources for i in kv[1])):
            title = GROUP_TITLES.get(key[0], key[0])
            if family == "extensions":
                title = f"{KIND_TITLES.get(key[1], key[1])} · {title}"
            group.sort(key=lambda i: (i.section or "", -(i.uses or 0), i.name.lower()))
            built.append({"title": title, "summary": _group_summary(family, group), "sources": _sources(group),
                          "items": [{**asdict(i), "contents": _contents(i)} for i in group]})
            if family == "extensions" and key[1] == "hook" and (client := clients.get(key[0])):
                built[-1]["events"] = hook_links.event_tree(group, client)  # by event, then by value
        out.append({"family": family, "title": FAMILY_TITLES[family], "summary": _family_summary(family, members),
                    "sources": _sources(members), "groups": built})
    return out


def _contents(item: ProfileItem) -> list[str]:
    """What the page can show of the item on demand: the file that declares it, its files (a tree), the definitions
    the model received. An instruction file nothing imports gets the drawer too: it says why no file declares it."""
    declares = declared.places(item) or (item.kind == "instructions" and "scan" in item.sources)
    return (["declared"] if declares else []) + (["files"] if files.roots(item, check=False) else []) \
        + (["definitions"] if item.kind in ("tool", "mcp_server") else [])


def _sources(items: list[ProfileItem]) -> list[str]:
    return [s for s in ("scan", "api", "harness") if any(s in i.sources for i in items)]


HEAD_KINDS = ("runtime", "provider", "gateway", "client", "layer", "host")


def _group_summary(family: str, group: list[ProfileItem]) -> str:
    heads = [i for i in group if i.kind in HEAD_KINDS]
    used = sum(1 for i in group if i.uses)
    unseen = sum(1 for i in group if i.detail.get("unseen"))
    if family == "extensions":
        parts = [_n(len(group), "item")]
        if used:
            parts.append(f"{used} with runs recorded in the logs" if group[0].kind == "hook" else f"{used} seen in use")
        if unseen:
            parts.append(f"{unseen} never seen in the captured sessions")
        return " · ".join(parts)
    if family == "context":  # one harness's first request: its weight
        total = next((i for i in group if i.kind == "total"), None)
        return total.summary if total else _n(len(group), "item")
    if family in ("providers", "gateways") and len(heads) > 1:  # its runtime found by the scan, and its calls seen on the wire
        runtime = next((i for i in heads if i.kind == "runtime"), heads[0])
        calls = sum(i.uses or 0 for i in heads if i.kind in ("provider", "gateway"))
        return " · ".join(filter(None, [runtime.version and f"v{runtime.version}", runtime.status, runtime.summary,
                                        calls and f"{calls} calls through the proxy"]))
    if len(heads) == 1 and heads[0].summary:
        head = heads[0]
        return " · ".join(filter(None, [head.version and f"v{head.version}", head.status, head.summary]))
    return _n(len(group), "item") + (f" · {used} seen in use" if used else "")


def _family_summary(family: str, items: list[ProfileItem]) -> str:
    def of(kind):
        return [i for i in items if i.kind == kind]
    if family == "machine":
        return " · ".join(filter(None, [i.name if i.kind == "cpu" else i.summary.split(" · ")[0] if i.kind == "memory"
                                        else f"{i.name} {i.summary.split(' · ')[0]}" if i.kind == "gpu" else None for i in items]))
    if family in ("providers", "stores", "clients", "gateways"):
        # Providers and gateways: one entry per group, a provider seen on the wire and its runtime found by the scan being
        # one product ("Ollama (4 calls, running)"). Harnesses: one entry per harness or layer.
        heads: dict = defaultdict(list)
        for i in items:
            if i.kind in HEAD_KINDS:
                heads[i.group if family != "clients" else id(i)].append(i)
        parts = []
        for key, members in sorted(heads.items(), key=lambda kv: not any("api" in i.sources for i in kv[1])):
            name = GROUP_TITLES.get(key, members[0].name) if family != "clients" else members[0].name
            version = members[0].version if family == "clients" else None
            calls = sum(i.uses or 0 for i in members)
            states = ([f"{calls} calls"] if calls else []) + [i.status for i in members if i.status in ("running", "stopped")]
            parts.append(name + (f" {version}" if version else "") + (f" ({', '.join(states)})" if states else ""))
        return " · ".join(parts)
    if family == "extensions":
        counts = Counter(i.kind for i in items)
        return " · ".join(f"{n} {KIND_TITLES.get(k, k).split(' (')[0]}" for k, n in counts.most_common())
    if family == "context":
        total = next((i for i in items if i.kind == "total"), None)
        return total.summary if total else ""
    if family == "traffic":
        hosts = of("host")
        return " · ".join(filter(None, [f"{_n(sum(h.uses or 0 for h in hosts), 'request')} to {_n(len(hosts), 'host')}" if hosts else None,
                                        _n(len(of("user_agent")), "harness version") if of("user_agent") else None,
                                        _n(len(of("beta")), "API beta") if of("beta") else None]))
    if family == "environment":
        items = [i for i in items if not i.detail.get("client")]  # a harness's own settings: in its card

        def of(kind):
            return [i for i in items if i.kind == kind]
        mode = next((i.summary for i in of("permission_mode")), None)
        rules = {i.name.split()[0]: i.summary.split()[0] for i in of("permission_rules")}
        return " · ".join(filter(None, [mode and f"permission mode {mode}",
                                        " / ".join(f"{n} {k}" for k, n in rules.items()) + " rules" if rules else None,
                                        f"{len(of('variable'))} variables"]))
    return ""


#### [observed] ####
def _observed(conn: sqlite3.Connection, layer_matcher: LayerMatcher, label_matcher: LabelMatcher) -> tuple[list[ProfileItem], dict]:
    calls = repository.list_llm_calls(conn)
    events = repository.list_harness_events(conn)
    facts = {"llm_calls": len(calls), "harness_events": len(events),  # llm_calls: every request the proxy stored
             "sessions": metrics.session_count([*(("llm", c) for c in calls), *(("harness", e) for e in events)]),
             "first_at": min((c["started_at"] for c in calls), default=None),
             "last_at": max((c["started_at"] for c in calls), default=None)}
    items = _providers(calls) + _gateways(calls) + _wire(conn, calls, label_matcher) + _harness(conn, events) \
        + _context(conn, calls, layer_matcher)
    items += [i for c in clients.CLIENTS.values() if c.wire for i in c.wire(conn)]
    return items, facts


def _gateways(calls: list[dict]) -> list[ProfileItem]:
    """What went through each gateway: the calls, and for each model a harness asked it for, what answered (the model, the
    provider) and what it said of it (price, time added, retries)."""
    items = []
    by_gateway = defaultdict(list)
    for c in calls:
        if c.get("gateway") and c.get("message_count") is not None:
            by_gateway[c["gateway"]].append(c)
    for gateway, group in by_gateway.items():
        last = max(c["started_at"] for c in group)
        asked = Counter(c.get("gateway_model") or c.get("model") for c in group)
        priced = [c["gateway_cost"] for c in group if c.get("gateway_cost") is not None]
        items.append(ProfileItem("gateways", gateway, "gateway", GATEWAY_NAMES.get(gateway, gateway), ["api"], uses=len(group),
                                 status="seen", summary=f"{len(group)} requests · {len(asked)} models asked for · last {last[:16].replace('T', ' ')}",
                                 detail={"first_at": min(c["started_at"] for c in group), "last_at": last,
                                         "cost reported": round(sum(priced), 6) if priced else None,
                                         "retries": sum(c.get("gateway_retries") or 0 for c in group),
                                         "fallbacks": sum(c.get("gateway_fallbacks") or 0 for c in group),
                                         "answered from its cache": sum(1 for c in group if c.get("gateway_cache_hit"))}))
        for alias, n in asked.most_common():
            mine = [c for c in group if (c.get("gateway_model") or c.get("model")) == alias]
            answered = Counter((c.get("model"), c.get("vendor")) for c in mine)
            costs = [c["gateway_cost"] for c in mine if c.get("gateway_cost") is not None]
            overhead = sorted(c["gateway_overhead_ms"] for c in mine if c.get("gateway_overhead_ms") is not None)
            items.append(ProfileItem(
                "gateways", gateway, "model", alias, ["api"], section="models seen", uses=n,
                last_used=max(c["started_at"] for c in mine),
                summary=f"{n} calls → " + ", ".join(f"{m} ({VENDOR_NAMES.get(v, v)})" for (m, v), _ in answered.most_common(3)),
                detail={"answered by": [{"model": m, "provider": v, "calls": k} for (m, v), k in answered.most_common()],
                        "cost reported": round(sum(costs), 6) if costs else None,
                        "time it added, median (ms)": overhead[len(overhead) // 2] if overhead else None,
                        "retries": sum(c.get("gateway_retries") or 0 for c in mine),
                        "tokens_in": sum(c.get("tokens_in") or 0 for c in mine),
                        "cache_read_tokens": sum(c.get("cache_read_tokens") or 0 for c in mine),
                        "tokens_out": sum(c.get("tokens_out") or 0 for c in mine)}))
    return items


def _providers(calls: list[dict]) -> list[ProfileItem]:
    items = []
    by_vendor = defaultdict(list)
    for c in calls:
        by_vendor[c["vendor"]].append(c)
    for vendor, group in by_vendor.items():
        models = Counter(c["model"] for c in group if c.get("model"))
        last = max(c["started_at"] for c in group)
        items.append(ProfileItem("providers", vendor, "provider", VENDOR_NAMES.get(vendor, vendor), ["api"], uses=len(group),
                                 status="seen", summary=f"{len(group)} requests · {len(models)} models · last {last[:16].replace('T', ' ')}",
                                 detail={"first_at": min(c["started_at"] for c in group), "last_at": last}))
        for model, n in models.most_common():
            mine = [c for c in group if c.get("model") == model]
            items.append(ProfileItem("providers", vendor, "model", model, ["api"], section="models seen", uses=n,
                                     last_used=max(c["started_at"] for c in mine),
                                     summary=f"{n} calls · {sum(c.get('tokens_out') or 0 for c in mine):,} tokens out"
                                     + (f" · window {mine[0]['context_window']:,}" if mine[0].get("context_window") else ""),
                                     detail={"tokens_in": sum(c.get("tokens_in") or 0 for c in mine),
                                             "cache_read_tokens": sum(c.get("cache_read_tokens") or 0 for c in mine),
                                             "tokens_out": sum(c.get("tokens_out") or 0 for c in mine)}))
    return items


#### [wire] ####
UA = re.compile(r"^(?P<product>[\w.-]+(?:/(?!\d)[\w.-]+)*)/(?P<version>[\w.-]+)(?:\s*\((?P<comment>[^)]*)\))?")


def _wire(conn: sqlite3.Connection, calls: list[dict], label_matcher: LabelMatcher) -> list[ProfileItem]:
    """Hosts, client versions, SDK, what each provider's headers add (betas...), auth mode and request types, read from
    the request headers."""
    hosts, agents, sdks, facts = Counter(), Counter(), Counter(), Counter()
    agent_last = {}
    rows = conn.execute("SELECT r.request_line, r.request_headers, e.started_at, e.source FROM raw_flows r "
                        "JOIN events e ON e.raw_ref = r.raw_ref WHERE e.kind = 'llm'").fetchall()
    for line, headers_json, at, vendor in rows:
        headers = {}
        for name, value in json.loads(headers_json):
            headers[name.lower()] = value
        host = headers.get("host") or (re.search(r"//([^/\s]+)", line or "") or [None, None])[1]
        hosts[host] += 1
        if headers.get("user-agent"):
            agents[headers["user-agent"]] += 1
            agent_last[headers["user-agent"]] = max(at, agent_last.get(headers["user-agent"], at))
        if headers.get("x-stainless-package-version"):  # the header of the SDKs generated by Stainless
            sdks[(vendor, headers.get("x-stainless-lang"), headers["x-stainless-package-version"], headers.get("x-stainless-runtime"),
                  headers.get("x-stainless-runtime-version"), headers.get("x-stainless-os"), headers.get("x-stainless-arch"))] += 1
        told = WIRE_FACTS.get(vendor, lambda _: [])(headers)  # what this provider's own headers say (its betas...)
        for fact in told:
            facts[fact] += 1
        if not any(group == "auth" for group, _, _ in told):  # the provider did not name the auth mode
            if "x-api-key" in headers:
                facts[("auth", "auth", "API key (x-api-key)")] += 1
            elif "authorization" in headers:
                facts[("auth", "auth", "bearer token")] += 1
    items = [ProfileItem("traffic", "hosts", "host", host or "?", ["api"], uses=n, summary=f"{n} requests")
             for host, n in hosts.most_common()]
    for agent, n in agents.most_common():
        match = UA.match(agent)
        comment = [p.strip() for p in (match.group("comment") or "").split(",")] if match else []
        items.append(ProfileItem("traffic", "user_agents", "user_agent", agent, ["api"], uses=n,
                                 version=match.group("version") if match else None,
                                 summary=f"{n} requests · last {agent_last[agent][:16].replace('T', ' ')}"))
        for client in clients.CLIENTS.values():
            via = client.user_agent(match.group("product"), comment) if match and client.user_agent else None
            if via:  # an interface of the harness, named as on its scanned line (knowledge "interfaces")
                name = (client.knowledge.get("interfaces") or {}).get(via, via)
                items.append(ProfileItem("clients", client.id, "interface", name, ["api"], version=match.group("version"), uses=n,
                                         detail={"interface": via, "user_agent": agent, "requests": n}))
    for (vendor, lang, version, runtime, runtime_version, os_name, arch), n in sdks.most_common():
        items.append(ProfileItem("traffic", "sdk", "sdk", f"SDK ({lang}) for {VENDOR_NAMES.get(vendor, vendor)}", ["api"],
                                 version=version, uses=n, summary=f"{runtime} {runtime_version} · {os_name} {arch} · {n} requests"))
    order = ("betas", "auth")  # then any other group a provider adds
    for group in sorted({g for g, _, _ in facts}, key=lambda g: order.index(g) if g in order else len(order)):
        items += [ProfileItem("traffic", group, kind, name, ["api"], uses=n, summary=f"{n} requests")
                  for (g, kind, name), n in facts.most_common() if g == group]
    labels = Counter()
    for c in calls:
        rule = label_matcher.match(c.get("vendor"), c.get("http_method"), c.get("endpoint"))
        labels[rule.label if rule else "(no label)"] += 1
    items += [ProfileItem("traffic", "labels", "label", label, ["api"], uses=n, summary=f"{n} requests")
              for label, n in labels.most_common()]
    return items


#### [harness] ####
def _harness(conn: sqlite3.Connection, events: list[dict]) -> list[ProfileItem]:
    """What the harness logs show in use, each client reading its own events."""
    by_client = defaultdict(list)
    for e in events:
        by_client[e.get("client")].append(e)
    return [i for cid, mine in by_client.items() if (c := clients.get(cid)) and c.observe for i in c.observe(conn, mine)]


#### [context] ####
def _context(conn: sqlite3.Connection, calls: list[dict], layer_matcher: LayerMatcher) -> list[ProfileItem]:
    """What the stack puts in front of the model before your first word, per harness: the blocks of the first main
    call of its most recent session (tool definitions, system prompt, injections), with their estimated tokens."""
    main = [c for c in calls if c.get("request_class") == "main" and c.get("tokens_in") is not None and c.get("session_id")]
    by_client: dict[str, list[dict]] = defaultdict(list)
    for sid in {c["session_id"] for c in main}:
        client = clients.of_session(conn, sid)
        by_client[client.id if client else "client"] += [c for c in main if c["session_id"] == sid]
    items = []
    for mine in by_client.values():
        session = max(mine, key=lambda c: c["started_at"])["session_id"]
        items += _first_request(conn, min((c for c in mine if c["session_id"] == session), key=lambda c: c["started_at"]),
                                layer_matcher)
    return items


def _first_request(conn: sqlite3.Connection, first: dict, layer_matcher: LayerMatcher) -> list[ProfileItem]:
    """The blocks of one call, by part and author, under the group of its harness (request_<id>)."""
    found = attribution.call_attribution(conn, layer_matcher, first["seq"])
    if not found or found.get("missing"):
        return []
    parts: dict[tuple, dict] = {}
    conversation = 0
    # The client of the session writes the tools and the system prompt; an author "client" is that client.
    client = clients.of_session(conn, first["session_id"])
    me = client.id if client else "client"
    group, owner = f"request_{me}", {"client": me} if client else {}
    # The tools the model may call, as the client declared them in this request: sent in full, or by name only
    # (loaded on demand through tool search).
    # Named as its log names it (a harness may rename its tools on the wire: knowledge wire_tools), so the tool seen in
    # the request and the one seen in the log are one line.
    tools = [ProfileItem("extensions", me, "tool", log_tool_name(client, b["label"]), ["api"],
                         summary="definition sent in every full request" if b["in_context"] else "declared, loaded on demand",
                         detail={"definition_chars": b["chars"], "sent_in_full": b["in_context"], "seen_on_call": first["seq"],
                                 **({"name_on_the_wire": b["label"]} if log_tool_name(client, b["label"]) != b["label"] else {})})
             for b in found["blocks"] if b["section"] == "tools" and b.get("label")]
    for b in found["blocks"]:
        if not b["in_context"]:
            continue
        tokens = b.get("tokens") or 0
        if b["section"] in ("tools", "system"):
            key = ("tool definitions", me) if b["section"] == "tools" else ("system prompt", me)
            _add(parts, key, tokens, b["chars"], b.get("label"))
        elif b.get("author") in ("human", "model", "tool") or b.get("author", "").startswith("mcp:"):
            conversation += tokens
        elif b.get("parts"):
            total = sum(p["chars"] for p in b["parts"]) or 1
            for p in b["parts"]:
                _add(parts, (p["name"], p.get("layer") or me), tokens * p["chars"] / total, p["chars"], None)
        else:
            _add(parts, (b.get("label") or b["type"], _author(b.get("author"), me)), tokens, b["chars"], None)
    stack = sum(p["tokens"] for p in parts.values())
    context = (first.get("tokens_in") or 0) + (first.get("cache_read_tokens") or 0) + (first.get("cache_creation_tokens") or 0)
    items = [ProfileItem("context", group, "total", "stack weight", ["api", "harness"],
                         summary=f"≈{_k(stack)} tokens from the stack, read by the model before your first message "
                                 f"(≈{_k(conversation)} tok), on call #{first['seq']}, first call of session {first['session_id'][:8]}",
                         detail={**owner, "seq": first["seq"], "session_id": first["session_id"], "context_tokens": context,
                                 "stack_tokens": round(stack), "conversation_tokens": round(conversation)})]
    for (name, layer), p in sorted(parts.items(), key=lambda kv: -kv[1]["tokens"]):
        items.append(ProfileItem("context", group, "context_part", name, ["api", "harness"], layer=_author(layer, me),
                                 uses=p["count"], summary=f"≈{_k(p['tokens'])} tok · {p['chars']:,} chars"
                                 + (f" · {p['count']} blocks" if p["count"] > 1 else ""),
                                 detail={**owner, "tokens": round(p["tokens"]), "chars": p["chars"], "blocks": p["count"],
                                         **({"names": p["names"][:60]} if p["names"] else {})}))
    return items + tools


def _add(parts: dict, key: tuple, tokens: float, chars: int, name: str | None) -> None:
    p = parts.setdefault(key, {"tokens": 0.0, "chars": 0, "count": 0, "names": []})
    p["tokens"] += tokens
    p["chars"] += chars
    p["count"] += 1
    if name:
        p["names"].append(name)


def _author(author: str | None, client: str) -> str:
    """The harness as an author: the engine says "client" when only the API contract proves it."""
    return client if author in (None, "client") else author


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _k(n: float) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(round(n))


#### [wire tool names] ####
def log_tool_name(client, wire_name: str) -> str:
    """A tool's name in its harness's log, from its name on the wire (knowledge wire_tools: a prefix the harness adds,
    names it changes); the name itself when the harness renames nothing."""
    wire = ((client.knowledge if client else None) or {}).get("wire_tools")
    if not wire or not wire_name.startswith(wire.get("prefix", "")):
        return wire_name
    bare = wire_name[len(wire.get("prefix", "")):]
    return {v: k for k, v in (wire.get("aliases") or {}).items()}.get(bare, bare)
