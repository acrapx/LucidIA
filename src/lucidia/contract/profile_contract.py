from dataclasses import dataclass, field

# Families of the AI stack of a machine, in the order the stack page shows them.
FAMILIES = (
    "machine",      # hardware and OS: what bounds a local model (GPU memory, RAM)
    "providers",    # where the models run on this machine: a local server (Ollama, llama.cpp, LM Studio...)
    "stores",       # model files on disk that no server owns: a cache several servers can load from (Hugging Face)
    "clients",      # programs that talk to the models (the clients), and layers configured on top of them
    "gateways",     # programs between a client and its provider that route the call (LiteLLM): its models, its settings, who goes through it
    "extensions",   # what extends a client: MCP servers, hooks, skills, agents, plugins, commands, instruction files
    "context",      # what the stack puts in front of the model on every request: tool definitions, system prompt...
    "traffic",      # what the proxy saw on the wire: hosts, client versions, SDK, betas, auth mode
    "environment",  # environment variables and permissions that shape how the clients run
)

# Who found an item. One item seen by several sources is shown once, with all of them.
SOURCES = (
    "scan",     # read on this machine, on demand (config files, binaries, local services)
    "api",      # seen by the proxy in the traffic with a model provider
    "harness",  # recorded by a client in its own log (a hook that ran, a skill that was loaded)
)


#### [ProfileItem] ####
@dataclass
class ProfileItem:
    """One element of the AI stack of a machine: a runtime, a client, a model, an MCP server, a hook, a skill...
    Identical whoever found it. Merged across sources on key(): the same script on two hook events is two items."""

    family: str                                     # one of FAMILIES
    group: str                                      # what it belongs to: a client id, a product ("ollama"), a provider ("anthropic")...
    kind: str                                       # what it is: "client", "model", "mcp_server", "hook", "skill"...
    name: str
    sources: list[str] = field(default_factory=list)  # SOURCES that found it
    section: str | None = None                      # sub-heading inside its group: a hook's event, a skill's origin...
    version: str | None = None
    status: str | None = None                       # "running" | "stopped" | "installed" | "missing" | "configured"...
    scope: str | None = None                        # where it is declared: "user", "project ~/x", "plugin code-review"...
    layer: str | None = None                        # who put it there: a client id, a layer of the layer rules, a plugin...
    layer_rule: str | None = None                   # how `layer` was decided, for a reader (the layer rule that matched)
    paths: list[str] = field(default_factory=list)  # files and folders behind it ($HOME -> ~)
    summary: str | None = None                      # one line for a reader: a description, a size, a command
    uses: int | None = None                         # times seen in use (calls, hook runs, skill loads...), None = unknown
    last_used: str | None = None                    # ISO, UTC: the last time the logs show it used; None: never seen in use
    detail: dict = field(default_factory=dict)      # as read, kind-specific (secrets masked)
    state: str | None = None                        # analysis/states.py: active | inactive | disabled | problem, set by the stack profile
    state_reason: str | None = None                 # why, when it is a problem: "missing", "declared twice", "fails"...

    def key(self) -> tuple[str, str, str, str, str]:
        return self.family, self.group, self.kind, self.section or "", self.name.lower()
