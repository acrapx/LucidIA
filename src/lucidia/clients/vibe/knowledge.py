# What Mistral Vibe's events mean, for the pages. Read in Vibe 3.1.3's sources (its Python app server and its local
# harness, mistralai_vibe_local_harness), in the reference it ships for itself (vibe/plugins/builtins/vibe/skills/vibe/
# SKILL.md) and in sessions and requests it made on this machine on 2026-11-18. Same keys as
# clients/claude_code/knowledge.py; the pages fill {name} and {log}.

VIBE = "Vibe"

KNOWLEDGE = {
    "read_from": "Mistral Vibe 3.1.3: its sources, its own reference (SKILL.md), its session store and its requests",
    # The release the parser (parsers/harness/vibe.py, clients/vibe/) was last checked against: a newer one in its log
    # or in its User-Agent is flagged (analysis/versions.py).
    "checked": {"version": "3.1.3", "on": "2026-11-18",
                "what": "its session store (public history, journal: calls, tool runs, hooks) and the metadata of its "
                        "requests (session, call type, entry point)"},
    "log": "its session store (~/.vibe/logs/session/unified/)",
    # Where it was reached from: `agent_entrypoint` of the metadata of its requests (its own list, vibe/utils). Its
    # session store does not say it; its User-Agent is the same for all ("unknown" below: a request of its own whose
    # interface the User-Agent does not give).
    "interfaces": {"cli": "terminal", "acp": "editor (ACP: VS Code, Zed...)", "desktop": "Vibe desktop app",
                   "programmatic": "one-shot command (vibe -p)", "unknown": "not said by its User-Agent"},
    "labels": {"start": "session start", "title": "session title", "user": "your message", "text": "reply",
               "thinking": "reasoning", "empty": "empty reply", "notice": "notice from Vibe",
               "hook_context": "a hook's context", "agents_md": "AGENTS.md of the folder", "vibe_warning": "warning from Vibe",
               "hook_output": "text added by a hook"},
    # Its hooks (hooks.toml, its hooks reference): a run is logged under its type (pre_tool, post_tool...), with no value.
    # A matcher is a glob (bash, read_*), "re:" + a regular expression matched in full, "*" or absent for every value.
    # guards: the types whose hooks can refuse (a failure blocks with strict = true): the stack page lists them.
    "hooks": {"separator": ":", "every": ["", "*"], "names": r"^[\w\s,|.-]*$", "split": r"[|,]",
              "guards": ["pre_tool", "pre_agent", "pre_llm", "post_llm"]},
    # How it names the tools of an MCP server in its log: mcp_<server>.<tool> (anything but letters, digits, _ and $
    # replaced by _); the model gets mcp_<server>_<tool>.
    "mcp": {"prefix": "mcp_", "separator": "."},
    # The instruction files it reads: ~/.vibe/AGENTS.md and each AGENTS.md from the project root down.
    "instructions_name": "AGENTS.md files",
    # A tool whose call runs an element of your stack: the skill or the subagent named in its input.
    "tool_runs": {"skill.read": "skill", "skill": "skill", "agents.spawn": "agent"},
    # What a tool call does, for the stats page (analysis/stats.py), by its name in the log.
    "tool_kinds": {"file_system.read_file": "read", "file_system.write_file": "edit", "file_system.edit": "edit",
                   "file_system.bash": "command", "process.start": "command", "file_system.grep": "search",
                   "search_tool_functions": "search", "connector_web_search_search": "web", "web_fetch": "web",
                   "web_search": "web"},
    # Its session store names no request: a reply is joined to the main call that left just before it
    # (analysis/flow.py). Its requests name their session (metadata.session_id, x-affinity): see wire.py.
    "joins": "time",
    "request_parts": {
        "tools": "Built by Vibe: its own tools (file system, shell, processes, skills, subagents, search of further "
                 "tools), those of your MCP servers and connectors.",
        "system": "Written by Vibe: its instructions, your AGENTS.md files, your skills list, its runtime notes.",
    },
    # The fields of its request body besides its content (Mistral's chat completions), and where their value comes from.
    "request_fields": {
        "model": {"logged": True, "from": "config.toml › active_model (an alias: its [[models]] entry gives the name), or /model"},
        "temperature": {"logged": False, "from": "The model's entry in config.toml ([[models]] › temperature)."},
        "stream": {"logged": False, "from": "Vibe: always streams the reply."},
        "metadata": {"logged": False, "from": "Vibe: its session, the type of call (main, follow-up, title, approval "
                                              "classifier), its entry point, its version, the system."},
        "tools": {"logged": False, "from": "Vibe: its tools and those of your MCP servers."},
        "parallel_tool_calls": {"logged": False, "from": "Vibe: on whenever tools are sent."},
        "reasoning_effort": {"logged": False, "from": "The model's thinking level: config.toml › [[models]] › thinking, or /thinking."},
        "top_p": {"logged": False, "from": "The model's entry in config.toml."},
        "max_tokens": {"logged": False, "from": "The model's entry in config.toml, when it sets one."},
    },
    "events": {
        "prompt": {"by": "You", "why": "What you typed (or a program, when Vibe says it injected it). Sent with the whole "
                                       "conversation.", "noStack": True},
        "model_turn": {"by": "The model", "why": "Part of its reply: its reasoning, its text.", "noStack": True},
        "tool_call": {"by": "The model", "why": "Asks Vibe to run one of its tools (files, shell, processes, skills, "
                                                 "subagents, MCP servers...). Vibe runs it and sends the result with the "
                                                 "next call.",
                      "links": [{"rel": "the tool", "target": "tool"}]},
        "tool_result": {"by": "The tool, run by Vibe", "why": "Its output. Sent with the next call.",
                        "links": [{"rel": "the tool", "target": "tool"}]},
        "hook": {"by": "Your hook {name}", "why": "A command of your hooks.toml on this event. Only what it returns as "
                                                  "context reaches the model.",
                 "freq": "event", "when": "On {trigger}.", "links": [{"rel": "the hook", "target": "hook"}]},
        "injection": {"by": VIBE, "why": "Unknown: not described yet."},
        "session": {"by": VIBE, "why": "A fact about the session: its start (model, agent, folder), its title, a notice. "
                                       "Not sent to the model.", "noStack": True},
    },
    # The texts Vibe adds to what goes to the model, by their name.
    "origins": {
        "hook_context": {"short": "context from a session_start hook", "by": "One of your hooks",
            "why": "What a session_start hook printed as additional_context: added to your message.",
            "freq": "event", "when": "With your first message after the session opens (startup, resume, clear, fork).",
            "from": "A hook of type session_start in ~/.vibe/hooks.toml or the project's .vibe/hooks.toml.",
            "links": [{"rel": "one of", "target": "hook"}]},
        "agents_md": {"short": "the AGENTS.md of a folder", "by": VIBE,
            "why": "The instructions of the folder a file was read in, below the project root. Vibe 3.1.3 then sends "
                   "this block as the tool's whole result: the file's own content is not sent with it (seen on the wire, "
                   "2026-11-18).",
            "freq": "event", "when": "After read_file reads a file under a folder whose AGENTS.md was not sent yet: added "
                                     "to the tool's result.",
            "from": "The AGENTS.md files between the file and the project root."},
        "vibe_warning": {"short": "a warning from Vibe", "by": VIBE,
            "why": "A note Vibe adds to a tool's result, in a <vibe_warning> block.",
            "freq": "event", "when": "When a tool's result calls for it."},
        "hook_output": {"short": "text added by a hook", "by": "One of your hooks",
            "why": "What a hook added to a tool's result or to your message.",
            "freq": "event", "when": "When the hook runs.", "links": [{"rel": "one of", "target": "hook"}]},
    },
}
