# What Mistral Vibe's log shows in use, for the stack page: the tools it ran (an MCP tool names its server:
# mcp_<server>.<tool>), the skills it loaded (skill.read, its name in the input), the subagents it spawned
# (agents.spawn, config_name), the hooks of yours that ran; uses() finds the events behind each count, for the "where
# it was used" drawer. user_agent() says whether a User-Agent is its own.
import re
import sqlite3
from collections import Counter

from ...contract.profile_contract import ProfileItem
from .knowledge import KNOWLEDGE

GROUP = "vibe"
MCP = re.compile(r"^mcp_([^.]+)\.")
SKILLS = {"skill.read", "skill"}
SPAWN = "agents.spawn"


def observe(conn: sqlite3.Connection, events: list[dict]) -> list[ProfileItem]:
    from ...analysis import flow  # the engine reads the clients: imported on call
    counts: dict[str, Counter] = {"tool": Counter(), "mcp_server": Counter(), "skill": Counter(), "agent": Counter(),
                                  "hook": Counter()}
    last: dict[tuple[str, str], str] = {}

    def used(kind: str, name: str, e: dict) -> None:
        counts[kind][name] += 1
        last[(kind, name)] = max(last.get((kind, name), ""), e.get("started_at") or "")

    for e in events:
        if e["event"] == "hook":
            for name in (e.get("detail") or {}).get("hooks") or []:
                used("hook", name, e)
            continue
        if e["event"] != "tool_call" or not e.get("name"):
            continue
        used("tool", e["name"], e)
        if found := MCP.match(e["name"]):
            used("mcp_server", found.group(1), e)
        elif e["name"] in SKILLS and (target := flow.event_target(conn, e)):
            used("skill", target, e)
        elif e["name"] == SPAWN and (target := flow.event_target(conn, e)):
            used("agent", target, e)
    words = {"tool": "called {n} times", "mcp_server": "{n} tool calls", "skill": "loaded {n} times",
             "agent": "spawned {n} times", "hook": "ran {n} times"}
    return [ProfileItem("extensions", GROUP, kind, name, ["harness"], uses=n, last_used=last.get((kind, name)),
                        summary=words[kind].format(n=n))
            for kind, counter in counts.items() for name, n in counter.items()]


PREVIEW = 90  # what a use shows of a tool call's target (a command, a path)


def uses(conn: sqlite3.Connection, events: list[dict], item: dict, scanned_hooks: list[dict]) -> list[dict]:
    """The events of its log where one item of the stack was used, oldest first, counted as observe() counts them."""
    from ...analysis import flow

    kind = item["kind"]
    names = {item["name"].lower(), *(a.lower() for a in (item.get("detail") or {}).get("aliases") or [])}
    found = []
    for e in events:
        what = None
        if kind == "hook" and e["event"] == "hook":
            if names & {n.lower() for n in (e.get("detail") or {}).get("hooks") or []}:
                what = f"{e.get('name')}"
        elif e["event"] == "tool_call" and e.get("name"):
            tool = e["name"]
            if kind == "tool" and tool.lower() in names:
                what = " ".join((flow.event_target(conn, e) or "").split())[:PREVIEW] or tool
            elif kind == "mcp_server" and (m := MCP.match(tool)) and m.group(1).lower() in names:
                what = tool
            elif kind in ("skill", "agent") and tool in (SKILLS if kind == "skill" else {SPAWN}) \
                    and (flow.event_target(conn, e) or "").lower() in names:
                what = f"{tool} {flow.event_target(conn, e)}"
        if what:
            found.append({"seq": e["seq"], "session_id": e.get("session_id"), "at": e.get("started_at"), "what": what,
                          "ok": e.get("ok")})
    return found


#### [user_agent] ####
def user_agent(product: str, comment: list[str]) -> str | None:
    """mistral-client-python/Mistral-Vibe/3.1.3 -> "unknown": a request of Vibe's own, whose User-Agent does not say the
    interface (the metadata of its body does). None when not Vibe's."""
    if not product.lower().endswith("/mistral-vibe"):
        return None
    return "unknown" if "unknown" in (KNOWLEDGE.get("interfaces") or {}) else None
