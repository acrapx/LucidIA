# One integration: something LucidIA knows how to read (a client, a provider's API, a local server's other routes, a
# layer on top of a client), described by its own module. System › Integrations, `lucidia integrations` and
# docs/integrations/ are built from these cards (integrations.py): what is written here is what the user reads, so
# each line of captures, connect and limits is a few words (the page shows them side by side on one row), at most
# LINE_MAX characters. `code` in backticks is shown as code.
from dataclasses import dataclass

from ..parsers.local_server import LOCAL_SERVERS

# The categories, in the order they are shown (the order a call travels: harness, gateway, provider), with what each one is.
CATEGORIES = {
    "client": ("Harnesses", "Programs that build the context sent to the model and run the loop."),
    "gateway": ("Gateways", "Programs between a harness and its provider that route the call."),
    "provider": ("Providers", "Who runs the model."),
    "server": ("Local servers", "A local server's other routes."),
    "layer": ("Layers", "What sits on top of a harness."),
}
STATUSES = {
    "done": "works",
    "partial": "works, with gaps (see its limits)",
    "stub": "placeholder only",
}
# Placeholders a connect step may use, filled with the ports of the settings (or the defaults, in the docs): the
# forward listener, the dashboard and the two ports of each local server (named by their proxy option key).
PORTS = ("forward_port", "dashboard_port",
         *(key for server in LOCAL_SERVERS for key in (server.port_key, server.target_key)))
LINE_MAX = 50  # characters of one line of captures, connect or limits, as written (placeholders not filled)


#### [Integration] ####
@dataclass(frozen=True)
class Integration:
    id: str                              # unique: also the name of its page in docs/integrations/
    name: str
    category: str                        # one of CATEGORIES
    status: str                          # one of STATUSES
    summary: str                         # one sentence: what it is, how LucidIA sees it
    captures: tuple[str, ...] = ()       # what LucidIA gets from it, a few words per line
    connect: tuple[str, ...] = ()        # how to plug it in, one step per line ({forward_port}... see PORTS)
    limits: tuple[str, ...] = ()         # what it does not do (yet), a few words per line
    code: tuple[str, ...] = ()           # where its code lives, paths under src/lucidia/
    checked: dict | None = None          # what its reader was last checked against: {"version", "on", "what", "label"?}
    seen: tuple[str, str] | None = None  # how the live state finds it: (category, id of its rows: client id, vendor, layer)
    version: str | None = None           # its id among the parser versions (analysis/versions.py), when it has one
    logo: str | None = None              # its official mark, a small file of dashboard/logos/ (pages: by its seen id)
    version_from: dict | None = None     # where its version is seen (analysis/versions.py), when it is not in a harness's log:
    #   {"calls": vendor of the calls to read, then one or more of
    #    "request_header": header of the requests that carries the version,
    #    "response_header": header of the responses that carries the version (with "gateway": only the calls through
    #                       that gateway, instead of "calls"),
    #    "response_pattern": regex on the last response, group 1 = the version,
    #    "server": source of the server rows + "field": their payload field + "where": how the page words it,
    #    "unknown_values": {"header": header whose comma list is checked, "known": key of `checked` listing the known
    #                       values, "kind": how an unknown one is named}}

    #### [problems] ####
    def problems(self) -> list[str]:
        """What is missing or wrong in this card (`lucidia integrations check`). A stub needs less: it does nothing."""
        out = []
        if self.category not in CATEGORIES:
            out.append(f"category {self.category!r} is not one of {', '.join(CATEGORIES)}")
        if self.status not in STATUSES:
            out.append(f"status {self.status!r} is not one of {', '.join(STATUSES)}")
        if not self.summary or len(self.summary) > 100:
            out.append("summary: one short line, at most 100 characters")
        required = ("code", "limits") if self.status == "stub" else ("captures", "connect", "code")
        out += [f"{name}: empty" for name in required if not getattr(self, name)]
        if self.status != "stub" and self.category != "layer" and not (self.checked or {}).get("version"):
            out.append("checked: the version and day its reader was last checked against")
        for name in ("captures", "connect", "limits"):
            long = [line for line in getattr(self, name) if len(line) > LINE_MAX]
            if long:
                out.append(f"{name}: a line over {LINE_MAX} characters (a few words, not a sentence): {long[0][:40]}...")
        for step in self.connect:
            for hole in _holes(step):
                if hole not in PORTS:
                    out.append(f"connect: unknown placeholder {{{hole}}} (known: {', '.join(PORTS)})")
        return out


def _holes(text: str) -> list[str]:
    """The {placeholders} of a connect step."""
    out, rest = [], text
    while "{" in rest and "}" in rest.split("{", 1)[1]:
        hole, rest = rest.split("{", 1)[1].split("}", 1)
        out.append(hole)
    return out
