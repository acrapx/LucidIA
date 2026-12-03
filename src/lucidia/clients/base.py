# A client: the program that talks to the model and logs what it does (Claude Code, Hermes...). Everything LucidIA
# knows about one client lives in its own folder under clients/: where its logs are, how to read them, what each kind
# of event means and why the client sends it. The shared code (engines, routes, pages) only asks the client.
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..contract.integration_contract import Integration
from ..contract.plugin_contract import HarnessPlugin
from ..contract.profile_contract import ProfileItem
from ..contract.wire_contract import WireExchange
from ..parsers.harness.base import HarnessParser


# How often a harness sends a text into the context, typed next to its "when" in the harness's knowledge ("freq"): the
# pages show it as a mark, the "when" text says the detail. Every "when" has one (tests/test_provenance.py).
FREQUENCIES = {
    "once": "once",                          # once in the session (auto mode turned on, after a compaction)
    "start_change": "start, then changes",   # at session start, then only when it changes
    "change": "when it changes",             # whenever its source changes (a server connects, the shape of a request)
    "each_turn": "each turn",                # after each message and tool result
    "each_request": "each request",          # before or with every request
    "event": "on an event",                  # when a harness event fires (a hook)
    "with": "with another line",             # goes with what it belongs to (your message, the next request)
    "periodic": "periodically",              # after some rounds
}


#### [Client] ####
@dataclass(frozen=True)
class Client:
    id: str                         # value of HarnessContract.client in its events, and its layer in the layer rules
    name: str                       # "Claude Code": in sentences
    short: str                      # "claude code": on an author chip
    parser: HarnessParser
    logs: Callable[[Path | None, set[str] | None], list[Path]]  # its log files (folder override, only these sessions)
    logs_dir: Path | None = None    # where its logs are by default
    # A log that is not a file of JSON lines (a database): what is new since each cursor, read by the collector
    # (capture/harness/collector.py, collect_read): (log path, only these sessions, cursor of a key) -> a list of
    # (cursor key, new cursor, entries). None: its logs are files of lines, read by byte offset.
    read_log: Callable[[Path, set[str] | None, Callable[[str], int]], list[tuple[str, int, list[dict]]]] | None = None
    log_kind: str = "lines"         # "lines" (a file the pages can show line by line) or "database"
    # What the pages say about its events (see clients/claude_code/knowledge.py for the keys). Served as is.
    knowledge: dict = field(default_factory=dict)
    # The tags it wraps around a text it adds to a turn in its log, absent on the wire ("<system-reminder>", ...).
    envelope: tuple[str, str] | None = None
    # Stack page: what its logs show in use (conn, its events), the interface a User-Agent of its names (the value its
    # log gives, a key of its knowledge "interfaces"; None: not its own), and what the proxy saw of it on the wire (conn).
    observe: Callable[[sqlite3.Connection, list[dict]], list[ProfileItem]] | None = None
    # Where its logs show one item of the stack used (conn, its events, the item, the scanned hooks): the events.
    uses: Callable[[sqlite3.Connection, list[dict], dict, list[dict]], list[dict]] | None = None
    user_agent: Callable[[str, list[str]], str | None] | None = None
    wire: Callable[[sqlite3.Connection], list[ProfileItem]] | None = None
    # What it says about itself in a request the proxy captured: (path, lowercase headers, request JSON, response
    # JSON) -> contract fields (session_id, session_source, request_class...). {} or all empty: not one of its requests.
    wire_fields: Callable[[str, dict, dict, dict], dict] | None = None
    # A client that keeps no log LucidIA can read (a page in a browser): its log, rebuilt from its traffic. One
    # exchange the proxy saw (conn: what was already rebuilt) -> the entries it gives, each with its own "id"; [] when
    # the exchange is not one of its own. The entries are stored (source "wire:<flow id>") and read by its parser
    # like the lines of a log file. See capture/harness/wire.py.
    wire_log: Callable[[sqlite3.Connection, WireExchange], list[dict]] | None = None
    # What the stack scan reads of it on this machine (its files, settings, extensions): its scan.py, run by capture/stack.
    scan: Callable[[], list[ProfileItem]] | None = None
    # Stack groups its scanner and its observation use, with their titles ("settings": "Claude Code settings files").
    group_titles: dict[str, str] = field(default_factory=dict)
    # Its card in System › Integrations and in docs/integrations/ (its folder's integration.py).
    integration: Integration | None = None
    # A plugin LucidIA installs into it so that it writes its own log from its hooks (`lucidia harness plugin`).
    plugin: HarnessPlugin | None = None

    #### [page] ####
    def page(self) -> dict:
        """What the pages get: its names, whether its log is a file (not when rebuilt from its traffic), then its
        knowledge."""
        return {"id": self.id, "name": self.name, "short": self.short,
                "log_file": self.wire_log is None and self.log_kind == "lines", **self.knowledge}

    #### [unwrap] ####
    def wrapped(self, text: str) -> bool:
        return bool(self.envelope) and text.lstrip().startswith(self.envelope[0])

    def unwrap(self, text: str | None) -> str:
        """A text as the model reads it: the harness's envelope removed (it logs an added text wrapped, the wire may
        carry it bare)."""
        text = (text or "").strip()
        if self.envelope and text.startswith(self.envelope[0]) and text.endswith(self.envelope[1]):
            text = text[len(self.envelope[0]):-len(self.envelope[1])].strip()
        return text

    #### [hooks] ####
    def hook_trigger(self, trigger: str | None) -> tuple[str, str | None]:
        """A logged hook run's trigger -> (event, value): "PreToolUse:Skill" -> ("PreToolUse", "Skill"),
        "Stop" -> ("Stop", None)."""
        sep = (self.knowledge.get("hooks") or {}).get("separator", ":")
        event, _, value = (trigger or "").partition(sep)
        return event, value or None

    def hook_matcher(self, matcher: str | None) -> tuple[str, list[str] | str | None]:
        """How the harness reads a hook matcher: ("every", None), ("names", [names]) or ("pattern", regex)."""
        rules = self.knowledge.get("hooks") or {}
        m = (matcher or "").strip()
        if m in rules.get("every", ["", "*"]):
            return "every", None
        if re.match(rules.get("names", r"^[\w\s,|-]*$"), m):
            return "names", [n.strip() for n in re.split(rules.get("split", r"[|,]"), m) if n.strip()]
        return "pattern", m

    def hook_matches(self, matcher: str | None, value: str | None) -> bool:
        """Whether a hook declared with this matcher fires for this value. No value (an event without a matcher):
        every hook of the event fires."""
        kind, arg = self.hook_matcher(matcher)
        if kind == "every" or value is None:
            return True
        if kind == "names":
            return value in arg
        try:
            return re.search(arg, value) is not None
        except re.error:
            return False

    #### [mcp] ####
    def mcp_server(self, tool: str) -> str | None:
        """The MCP server of a tool, from the name the harness gives it; None for a tool of its own."""
        mcp = self.knowledge.get("mcp")
        if not mcp or not tool.startswith(mcp["prefix"]):
            return None
        raw = tool[len(mcp["prefix"]):].split(mcp["separator"])[0]
        for alias, shown in mcp.get("aliases", {}).items():
            if raw.startswith(alias):
                return shown + raw[len(alias):].replace("_", " ")
        return raw

    def mcp_prefix(self, server: str) -> str | None:
        """The start of the names of a server's tools, the reverse of mcp_server()."""
        mcp = self.knowledge.get("mcp")
        if not mcp:
            return None
        for alias, shown in mcp.get("aliases", {}).items():
            if server.startswith(shown):
                server = alias + server[len(shown):].replace(" ", "_")
                break
        return mcp["prefix"] + server + mcp["separator"]


# What the pages say when a session's client is not registered: neutral words, no knowledge.
UNKNOWN = {"id": None, "name": "the harness", "short": "harness", "log": "the harness's log"}
