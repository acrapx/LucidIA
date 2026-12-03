from dataclasses import dataclass, field


#### [ContextPart] ####
@dataclass
class ContextPart:
    """One content piece of a block, vendor-agnostic: what a reader can show as text."""

    kind: str                           # "text" | "thinking" | "tool_call" | "tool_result" | "tool_definition" | "other"
    text: str                           # full readable content (tool call: its input as JSON, tool definition: description + schema)
    name: str | None = None             # tool name for tool_call / tool_definition, content type for "other"


#### [ContextBlock] ####
@dataclass
class ContextBlock:
    """One piece of what a request puts in the model's context: a system block, a tool definition or a message."""

    section: str                        # "system" | "tools" | "messages"
    index: int                          # position in its section
    fingerprint: str                    # hash of the normalized content: equal blocks across calls = same content
    chars: int                          # size of the normalized content (JSON), used to estimate its token share
    label: str                          # role for messages, tool name for tools, "system" for system blocks
    kinds: list[str] = field(default_factory=list)  # content block types (text, tool_use, tool_result, thinking...)
    preview: str = ""                   # short human-readable excerpt
    cache_breakpoint: bool = False      # carries a cache_control marker in this request
    in_context: bool = True             # False for deferred tool definitions (loaded on demand, not in the prompt)
    parts: list[ContextPart] = field(default_factory=list)  # readable content, in order
    description: str = ""               # tools: the definition's own description, as the model reads it (no schema)


#### [ContextSnapshot] ####
@dataclass
class ContextSnapshot:
    """Normalized context of one LLM request, identical across vendors. Normalization removes what changes from one
    call to the next without changing the content (cache markers, string vs block form), so fingerprints can be
    compared between consecutive calls of a conversation."""

    system: list[ContextBlock]
    tools: list[ContextBlock]
    messages: list[ContextBlock]
    context_edits: list[str] = field(default_factory=list)  # server-side context management asked for (e.g. clear_thinking)
    continues: str | None = None        # server-side state this request continues (e.g. last message id of a thread):
                                        # the request then carries only what is new, the API holds the rest

    @property
    def blocks(self) -> list[ContextBlock]:
        return self.system + self.tools + self.messages
