import uuid
from dataclasses import dataclass, field
from datetime import datetime

# What a client-side event is, identical across clients. A parser maps its own entry types onto these.
EVENT_KINDS = (
    "prompt",       # message typed by the human
    "injection",    # text the client adds to the context: instruction files, reminders, hook output, skill listing...
    "model_turn",   # what the model returned, as the client recorded it (joins the LLM call through request_id)
    "tool_call",    # tool the model asked to run
    "tool_result",  # what the tool returned into the context
    "hook",         # a hook run by the client (command, duration, exit code)
    "session",      # session-level fact: title, mode, model or config change...
    "request",      # the client's own record of an LLM request it sends: its parameters, its system prompt and tools
    "other",        # kept, but not understood yet
)


#### [HarnessContract] ####
@dataclass
class HarnessContract:
    """Normalized record of one client-side event (prompt, injection, tool run, hook...), identical across clients.
    The client is the program that talks to the model (see clients/); `layer` says who produced the event on top of
    it (the client itself, or a configuration layer installed on it)."""

    # --- Source ---
    client: str                                   # a client id, one of clients.CLIENTS
    raw_ref: str                                  # unique id of the source entry: makes re-reading a log idempotent
    event: str                                    # one of EVENT_KINDS
    started_at: datetime                          # when the client recorded it
    name: str | None = None                       # what, inside the kind: tool name, hook event, injection type...
    layer: str | None = None                      # who produced it, when the parser knows for sure; else resolved when read (layer rules)

    # --- Client ---
    session_id: str | None = None                 # same id as LLMContract.session_id
    event_id: str | None = None                   # client-side id of the entry
    parent_id: str | None = None                  # client-side id of the previous entry in the conversation
    subagent: bool = False                        # recorded inside a subagent's side conversation

    # --- Links: keys joining this event to other records ---
    request_id: str | None = None                 # the LLM call it belongs to (= LLMContract.request_id)
    tool_use_id: str | None = None                # tool call it is, or answers (= LLMContract.tool_use_ids / tool_result_ids)

    # --- Origin ---
    paths: list[str] = field(default_factory=list)  # files behind the event: hook command, instruction files... ($HOME -> ~)

    # --- Measures ---
    chars: int | None = None                      # size of the text it puts into the context (None: puts nothing)
    duration_ms: int | None = None                # tool or hook run time, when the client reports it
    ok: bool | None = None                        # False: tool error, hook failure, non-zero exit code

    # --- Client-specific ---
    detail: dict = field(default_factory=dict)    # fields only this client has (hook name, exit code, model...), as is

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
