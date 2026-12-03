# What Hermes's log shows in use, for the stack page: the tools it called (an MCP tool names its server:
# mcp__<server>__<tool>, tools/mcp_tool_schema.py), the skills it loaded (skill_view(name=...)); uses() finds the
# calls behind each count, for the "where it was used" drawer.
import re
import sqlite3
from collections import Counter

from ...contract.profile_contract import ProfileItem

GROUP = "hermes"
MCP = re.compile(r"^mcp__(.+?)__")


def observe(conn: sqlite3.Connection, events: list[dict]) -> list[ProfileItem]:
    from ...analysis import flow  # the engine reads the clients: imported on call
    tools, servers, skills = Counter(), Counter(), Counter()
    last: dict[tuple[str, str], str] = {}  # (kind, name) -> the last time it was used

    def used(kind: str, name: str, e: dict) -> None:
        last[(kind, name)] = max(last.get((kind, name), ""), e.get("started_at") or "")

    for e in events:
        if e["event"] != "tool_call" or not e.get("name"):
            continue
        tools[e["name"]] += 1
        used("tool", e["name"], e)
        if found := MCP.match(e["name"]):
            servers[found.group(1)] += 1
            used("mcp_server", found.group(1), e)
        elif e["name"] == "skill_view" and (target := flow.event_target(conn, e)):
            skills[target] += 1
            used("skill", target, e)
    return ([ProfileItem("extensions", GROUP, "tool", name, ["harness"], uses=n, last_used=last.get(("tool", name)),
                         summary=f"called {n} times") for name, n in tools.items()]
            + [ProfileItem("extensions", GROUP, "mcp_server", name, ["harness"], uses=n, last_used=last.get(("mcp_server", name)),
                           summary=f"{n} tool calls") for name, n in servers.items()]
            + [ProfileItem("extensions", GROUP, "skill", name, ["harness"], uses=n, last_used=last.get(("skill", name)),
                           summary=f"loaded {n} times") for name, n in skills.items()])


PREVIEW = 90  # what a use shows of a tool call's target (a command, a path)


def uses(conn: sqlite3.Connection, events: list[dict], item: dict, scanned_hooks: list[dict]) -> list[dict]:
    """The tool calls of its log where one item of the stack was used, oldest first, counted as observe() counts
    them: a tool's calls, the calls of an MCP server's tools, the loads of a skill. `item`: kind, name, detail
    (aliases). Hermes logs no hook run: scanned_hooks is not used."""
    from ...analysis import flow

    kind = item["kind"]
    names = {item["name"].lower(), *(a.lower() for a in (item.get("detail") or {}).get("aliases") or [])}
    found = []
    for e in events:
        if e["event"] != "tool_call" or not e.get("name"):
            continue
        tool, what = e["name"], None
        if kind == "tool" and tool.lower() in names:
            what = " ".join((flow.event_target(conn, e) or "").split())[:PREVIEW] or tool
        elif kind == "mcp_server" and (found_mcp := MCP.match(tool)) and found_mcp.group(1).lower() in names:
            what = tool
        elif kind == "skill" and tool == "skill_view" and (flow.event_target(conn, e) or "").lower() in names:
            what = f"{tool} {flow.event_target(conn, e)}"
        if what:
            found.append({"seq": e["seq"], "session_id": e.get("session_id"), "at": e.get("started_at"), "what": what,
                          "ok": e.get("ok")})
    return found
