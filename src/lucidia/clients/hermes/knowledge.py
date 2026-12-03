# What Hermes's events mean, for the pages. Read in its sources and its state database on 2026-11-04, and in its hooks
# reference on 2026-11-05 (Hermes v0.22.7, release 2026.9.24). Same keys as clients/claude_code/knowledge.py; the pages
# fill {name} and {log}.

KNOWLEDGE = {
    "read_from": "Hermes v0.22.7 (release 2026.9.24): its sources, its hooks and its state database",
    # The release the parser (parsers/harness/hermes.py, clients/hermes/) was last checked against: a newer one in its
    # log entries is flagged (analysis/versions.py).
    "checked": {"version": "2026.9.24", "on": "2026-11-05",
                "what": "its hooks (LucidIA's plugin), its state database (sessions, messages, tool calls in the OpenAI "
                        "shape) and its requests"},
    "log": "its hook log (~/.hermes/lucidia/sessions/, written by LucidIA's plugin) or its state database (~/.hermes/state.db)",
    # The events whose hooks can refuse a tool call or an approval (the stack page lists them as guard hooks).
    "hooks": {"guards": ["pre_tool_call", "pre_approval_request"]},
    # The interface a session was reached from: the platform of its start hook, or created_source of its session row ->
    # the name the pages show. A value not listed (a messaging platform its gateway serves) shows as is.
    "interfaces": {"cli": "terminal", "desktop": "Hermes desktop app", "oneshot": "one-shot command"},
    # How it names its tools on the wire, when its log name differs. Through a subscription (OAuth) to the Anthropic
    # API, every tool goes as mcp__<name> and two are renamed, so the provider does not bill it as a third-party app
    # (agent/anthropic_adapter.py: _normalize_to_mcp_wire, _OAUTH_TOOL_NAME_ALIASES). Read by the stack page to find
    # what the model was told about a tool its log names.
    "wire_tools": {"prefix": "mcp__", "aliases": {"session_search": "chat_history_lookup", "memory": "context_notes"}},
    # Its hook log records each request just before it leaves (pre_api_request: its parameters and the hash of its last
    # message) and, once per shape, its system prompt and tools (request_shape). A record finds its call by that hash,
    # the reply names its record (analysis/harness.py, link_requests). Its state database names no request: there a
    # reply is joined to the call that went just before it ("joins": "time", analysis/flow.py), for the replies left.
    "request_line": {"name": "api-request", "shape": "api-request-shape", "since": "2026.9.24"},
    "request_parts": {
        "tools": "Built by Hermes: its own tools (those it keeps in front of the model, the others behind tool_search) "
                 "and those of your MCP servers.",
        "system": "Written by Hermes: SOUL.md, its memory, your skills list, the context files of the folder, its runtime notes.",
    },
    "joins": "time",
    "labels": {"start": "session start", "title": "session title", "system": "message added by Hermes",
               "user": "your message", "text": "reply", "thinking": "reasoning", "empty": "empty reply",
               "api-request": "request record", "api-request-shape": "system prompt and tools record",
               "api-error": "failed request", "turn-end": "end of the turn", "end": "session end", "reset": "new session",
               "auxiliary": "side request's reply", "subagent-start": "subagent started", "subagent-stop": "subagent done",
               "skill": "skill used", "approval-request": "approval asked", "approval": "approval given"},
    "events": {
        "prompt": {"by": "You", "why": "What you typed: in the terminal, a one-shot command, or a messaging platform "
                                        "its gateway serves. Sent with the whole conversation.", "noStack": True},
        "injection": {"by": "Hermes", "why": "A message Hermes adds to the conversation itself."},
        "model_turn": {"by": "The model", "why": "Part of its reply: its reasoning, its text.", "noStack": True},
        "tool_call": {"by": "The model", "why": "Asks Hermes to run one of its tools (terminal, files, web, skills, "
                                                 "MCP servers...). Hermes runs it and sends the result with the next turn.",
                      "links": [{"rel": "the tool", "target": "tool"}]},
        "tool_result": {"by": "The tool, run by Hermes", "why": "Its output. Sent with the next turn.",
                        "links": [{"rel": "the tool", "target": "tool"}]},
        "session": {"by": "Hermes", "why": "A fact about the session: where it was started from, its model, its folder, "
                                           "its title, the end of a turn, a subagent, a skill, an approval. Not sent to "
                                           "the model.", "noStack": True},
        "request": {"by": "Hermes", "why": "Its record of a request, from its hooks: just before it leaves (its "
                                           "parameters), and once per shape its system prompt and tool definitions.",
                    "noStack": True},
    },
}
