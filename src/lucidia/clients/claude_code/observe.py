# What Claude Code's logs and traffic show of your stack, for the stack page: hooks that ran, tools called (MCP ones
# give their server), skills and agents loaded, CLAUDE.md files read; its names in a User-Agent; the connectors of the
# claude.ai account it fetched.
import re
import sqlite3
from collections import Counter, defaultdict

from ... import bodies
from ...contract.profile_contract import ProfileItem
from ...parsers.harness.claude_code import HOOK_FAILED
from ...storage import repository
from .knowledge import KNOWLEDGE

GROUP = "claude_code"


#### [observe] ####
def observe(conn: sqlite3.Connection, events: list[dict]) -> list[ProfileItem]:
    from ...analysis import flow  # the engine reads the clients: imported on call
    from . import CLIENT

    hooks = defaultdict(list)
    tools, servers, skills, agents, loaded = Counter(), Counter(), Counter(), Counter(), Counter()
    listed = set()
    runs = KNOWLEDGE["tool_runs"]
    last: dict[tuple[str, str], str] = {}  # (kind, name) -> the last time it was used

    def used(kind: str, name: str, e: dict) -> None:
        last[(kind, name)] = max(last.get((kind, name), ""), e.get("started_at") or "")

    for e in events:
        if e.get("subagent"):
            continue
        if e["event"] == "hook" and e.get("name"):
            trigger = (e.get("detail") or {}).get("trigger") or ""
            hooks[(trigger.split(":")[0], e["name"])].append(e)
        elif e["event"] == "tool_call" and e.get("name"):
            tools[e["name"]] += 1
            used("tool", e["name"], e)
            server = CLIENT.mcp_server(e["name"])
            if server:
                servers[server] += 1
                used("mcp_server", server, e)
            elif e["name"] in runs:
                target = flow.event_target(conn, e) or ("general-purpose" if runs[e["name"]] == "agent" else None)
                if target:
                    (skills if runs[e["name"]] == "skill" else agents)[target] += 1
                    used(runs[e["name"]], target, e)
        elif e["event"] == "injection" and e.get("name") == KNOWLEDGE["instructions_event"]:
            for path in e.get("paths") or []:
                loaded[path] += 1
                used("instructions", path, e)
        elif e["event"] == "injection" and e.get("name") == KNOWLEDGE["deferred_tools_event"]:
            # MCP servers whose tools Claude Code lists to the model by name, to be loaded on demand
            prefix = re.escape(KNOWLEDGE["mcp"]["prefix"])
            for tool in re.findall(prefix + r"[\w.-]+", flow.event_text(conn, e) or ""):
                if CLIENT.mcp_server(tool):
                    listed.add(CLIENT.mcp_server(tool))
    items = []
    for (trigger, name), ran in hooks.items():
        if name.startswith("async "):
            continue
        timed = [r["duration_ms"] for r in ran if r.get("duration_ms") is not None]
        # failed: also the runs logged before the parser counted a non-blocking error as a failure
        failing = [r for r in ran if r.get("ok") is False or (r.get("detail") or {}).get("kind") in HOOK_FAILED]
        # the values its runs were logged under ("PreToolUse:Bash" × 12), the ones that failed apart
        triggers = Counter((r.get("detail") or {}).get("trigger") or trigger for r in ran)
        failed_at = Counter((r.get("detail") or {}).get("trigger") or trigger for r in failing)
        # no command in its log lines: the log names it by its trigger only (an http, mcp_tool, prompt or agent hook)
        unnamed = all(name == (r.get("detail") or {}).get("trigger") for r in ran)
        items.append(ProfileItem("extensions", GROUP, "hook", name, ["harness"], section=trigger or None, uses=len(ran),
                                 last_used=max((r.get("started_at") or "" for r in ran), default=None) or None,
                                 paths=[p for p in ran[0].get("paths") or [] if p.startswith(("~", "/"))],
                                 detail={"runs": len(ran), "failed": len(failing),
                                         "average_ms": round(sum(timed) / len(timed)) if timed else None,
                                         "triggers": dict(triggers), **({"failed_triggers": dict(failed_at)} if failing else {}),
                                         **({"unnamed": True} if unnamed else {})}))
    items += [ProfileItem("extensions", GROUP, "tool", name, ["harness"], uses=n, last_used=last.get(("tool", name)),
                          summary=f"called {n} times") for name, n in tools.most_common()]
    items += [ProfileItem("extensions", GROUP, "mcp_server", name, ["harness"], uses=n, last_used=last.get(("mcp_server", name)),
                          summary=f"{n} tool calls") for name, n in servers.items()]
    items += [ProfileItem("extensions", GROUP, "mcp_server", name, ["harness"],
                          summary="its tools are listed to the model by name, loaded on demand")
              for name in sorted(listed - set(servers))]
    items += [ProfileItem("extensions", GROUP, "skill", name.split(":")[-1], ["harness"], uses=n, last_used=last.get(("skill", name)),
                          summary=f"loaded {n} times") for name, n in skills.items()]
    items += [ProfileItem("extensions", GROUP, "agent", name, ["harness"], uses=n, last_used=last.get(("agent", name)),
                          summary=f"started {n} times") for name, n in agents.items()]
    items += [ProfileItem("extensions", GROUP, "instructions", path.rsplit("/", 1)[-1], ["harness"], uses=n,
                          last_used=last.get(("instructions", path)), paths=[path], summary=f"loaded in {n} sessions")
              for path, n in loaded.items()]
    return items


#### [uses] ####
PREVIEW = 90  # what a use shows of a tool call's target (a command, a path)


def uses(conn: sqlite3.Connection, events: list[dict], item: dict, scanned_hooks: list[dict]) -> list[dict]:
    """The events of the logs where one item of the stack was used, oldest first, counted as observe() counts them:
    a hook's runs, a tool's calls, the calls of an MCP server's tools, a skill or an agent started, the loads of an
    instruction file. `item`: kind, name, section, paths, detail (aliases). A hook its log lines name only by its
    trigger (no script) is found through the scan, as the stack page joins it (analysis/hooks.py)."""
    from ...analysis import flow
    from ...analysis.hooks import scriptless_candidates
    from . import CLIENT

    kind, name, section = item["kind"], item["name"], item.get("section") or ""
    names = {name.lower(), *(a.lower() for a in (item.get("detail") or {}).get("aliases") or [])}
    runs = KNOWLEDGE["tool_runs"]
    found = []

    def use(e, what, ok=None):
        found.append({"seq": e["seq"], "session_id": e.get("session_id"), "at": e.get("started_at"), "what": what,
                      "ok": e.get("ok") if ok is None else ok})

    resolved = {}  # trigger -> the one scanned hook its unnamed runs stand for
    for e in events:
        if e.get("subagent"):
            continue
        if kind == "hook" and e["event"] == "hook" and e.get("name") and not e["name"].startswith("async "):
            detail = e.get("detail") or {}
            trigger = detail.get("trigger") or ""
            if CLIENT.hook_trigger(trigger)[0] != section:
                continue
            mine = e["name"].lower() in names
            if not mine and e["name"] == trigger:  # no script named: the scan says which hook it was
                if trigger not in resolved:
                    found_hooks = scriptless_candidates(scanned_hooks, CLIENT, trigger)
                    resolved[trigger] = found_hooks[0]["name"] if len(found_hooks) == 1 else None
                mine = (resolved[trigger] or "").lower() in names
            if mine:
                failed = e.get("ok") is False or detail.get("kind") in HOOK_FAILED
                ms = e.get("duration_ms")
                use(e, trigger + (f" · {ms} ms" if ms is not None else ""), ok=not failed)
        elif e["event"] == "tool_call" and e.get("name"):
            tool = e["name"]
            if kind == "tool" and tool.lower() in names:
                target = flow.event_target(conn, e) or ""
                use(e, " ".join(target.split())[:PREVIEW] or tool)
            elif kind == "mcp_server" and (CLIENT.mcp_server(tool) or "").lower() in names:
                use(e, tool)
            elif kind in ("skill", "agent") and runs.get(tool) == kind:
                target = flow.event_target(conn, e) or ("general-purpose" if kind == "agent" else None)
                if target and target.split(":")[-1].lower() in names | {n.split(":")[-1] for n in names}:
                    use(e, f"{tool} {target}")
        elif kind == "instructions" and e["event"] == "injection" and e.get("name") == KNOWLEDGE["instructions_event"]:
            wanted = [p for p in item.get("paths") or []]
            if any(p == w or p.endswith(w.lstrip("~")) or w.endswith(p.lstrip("~")) for p in e.get("paths") or [] for w in wanted):
                use(e, "loaded at the start of the session")
    return found


#### [user_agent] ####
def user_agent(product: str, comment: list[str]) -> str | None:
    """claude-cli/2.1.301 (external, claude-vscode, ...) -> "claude-vscode": the interface it was reached from, the
    same value as `entrypoint` in its log (knowledge "interfaces"); None when not Claude Code."""
    if product != "claude-cli":
        return None
    interfaces = KNOWLEDGE.get("interfaces") or {}
    return next((p for p in comment if p in interfaces), None)


#### [wire] ####
def wire(conn: sqlite3.Connection) -> list[ProfileItem]:
    """MCP connectors of the claude.ai account, from the last answer to GET /v1/mcp_servers seen by the proxy."""
    row = conn.execute("SELECT r.raw_ref FROM raw_flows r JOIN events e ON e.raw_ref = r.raw_ref "
                       "WHERE r.request_line LIKE 'GET %/v1/mcp_servers%' ORDER BY e.started_at DESC LIMIT 1").fetchone()
    raw = repository.get_raw_contract(conn, row[0]) if row else None
    data = bodies.decode_body(raw.response_body) if raw else None
    if not isinstance(data, dict):
        return []
    return [ProfileItem("extensions", GROUP, "mcp_server", f"claude.ai {s.get('display_name')}", ["api"],
                        section="claude.ai account", scope="claude.ai account (remote connector)", status="connected to the account",
                        summary=f"remote · {s.get('url')}",
                        detail={k: s.get(k) for k in ("id", "url", "created_at", "default_max_permission", "enterprise_managed")})
            for s in data.get("data") or [] if isinstance(s, dict) and s.get("display_name")]
