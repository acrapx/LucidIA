# What Claude Code's events mean, for the pages. Read in Claude Code's own code (version below: when it creates each
# attachment, how it words it, the descriptions of its settings) and in the fields of its log entries. Check it again
# when Claude Code changes: a new attachment type shows as its raw name until it is described here.
#
# The pages fill {name}, {trigger}, {log} in the texts. An origin: short (the hint on the line), by (who writes it),
# why, when, from (what it is built from, beyond the fields of its log entry), links (what of your stack feeds or
# triggers it: rel, target on the stack page, note), noStack (no "stack" line: nothing of a stack is behind it).
# Style of the texts: short and direct, a fact per sentence, no story (they are read in a small box, line after line).

CC = "Claude Code"
RECORD = "Claude Code, for its log only (never sent)"

KNOWLEDGE = {
    "read_from": "Claude Code 2.1.304 (request lines and fields: 2.1.312; file, invoked_skills, remote_session_change, command_permissions, compact_boundary, informational, turn_duration: 2.1.318): its own code (when it creates each attachment, how it words it) and the descriptions of its settings",
    # The version the parser (parsers/harness/claude_code.py) and this knowledge were last checked against, and when.
    # A newer version in its log or on the wire is flagged (analysis/versions.py): check the parser, then raise this.
    "checked": {"version": "2.1.318", "on": "2026-11-04",
                "what": "its log (entry types, attachments, request records), its request headers and body fields"},
    "log": "Claude Code's log",
    # The interface a session was reached from: `entrypoint` of its log lines -> the name the pages show. A value not
    # listed shows as is. sdk-cli: Claude Code run by another program (a hook, a script) from a terminal; run from
    # VS Code, such a program inherits claude-vscode. claude-desktop: the Code tab of the desktop app, local-agent:
    # its Cowork (both in the program's own list of entrypoints, 2.1.197 bundled by the app). The interface does not tell
    # a typed session from a program's: who started a turn is `turnOrigin` of its log line (parsers/harness/claude_code.py,
    # TURN_ORIGINS), checked on 2.1.318 to 2.1.322 against the request's `cc_turn_origin`.
    "interfaces": {"cli": "terminal", "claude-vscode": "VS Code", "sdk-cli": "launched by a program",
                   "sdk-ts": "launched by a program", "sdk-py": "launched by a program",
                   "claude-desktop": "Claude Desktop", "local-agent": "Claude Desktop Cowork"},

    # How the pages name an event of the log, by its name (an injection, a record) or a part of a request.
    "labels": {
        "instructions": "CLAUDE.md files", "hook_additional_context": "hook output", "skill_listing": "skill list",
        "agent_listing_delta": "agent list", "deferred_tools_delta": "deferred tool list", "total_tokens_reminder": "tokens left",
        "api-request": "request record", "api-request-shape": "system prompt and tools record",
        "environment": "environment", "session_context": "session context", "date": "date", "edited_text_file": "edited file notice",
        "mcp_instructions_delta": "MCP instructions", "silent_turn_reminder": "silent turn reminder", "model": "model notice",
        "auto_mode": "auto mode notice", "queued_command": "queued message",
        "file": "file", "invoked_skills": "skills used, given back", "remote_session_change": "commit and PR attribution",
        "command_permissions": "tools a command allows", "compact_boundary": "compaction", "informational": "notice",
        "turn_duration": "turn duration",
    },
    # A text Claude Code wrote into your turn itself (isMeta in its log): its log calls it "text", like the model's text,
    # so it gets its own label (in "labels" it would also rename your own text blocks of a request).
    "own_text": {"event": "text", "label": "text in your turn"},
    # Event names with a role the pages need to know.
    "hook_output_event": "hook_additional_context",   # what a hook printed, added to the turn
    "instructions_event": "instructions",              # the instruction files read at the start
    "deferred_tools_event": "deferred_tools_delta",    # the tools named only, loaded on demand
    # The event Claude Code runs its hooks on when a session opens, and why it opened: the value its hooks get (their
    # matcher), as its hooks documentation lists them. The session page draws an opening mark there.
    "opening": {
        "trigger": "SessionStart",
        "sources": {"startup": "new session", "resume": "session resumed (--resume, --continue or /resume)",
                    "clear": "after /clear", "compact": "after a compaction of the context",
                    "fork": "new session forked from another one"},
        "why": "Claude Code starts on this session and runs the SessionStart hooks. On a resume, the conversation goes on.",
    },
    # A tool whose call runs an element of your stack: the skill or the agent named in its input.
    "tool_runs": {"Skill": "skill", "Agent": "agent", "Task": "agent"},
    # What a tool call does, for the stats page (analysis/stats.py): "read" and "edit" act on the file its target names,
    # "command" runs the command its target names, "search" and "web" look something up. A tool not listed is counted by
    # name only.
    "tool_kinds": {"Read": "read", "Edit": "edit", "Write": "edit", "MultiEdit": "edit", "NotebookEdit": "edit",
                   "Bash": "command", "Glob": "search", "Grep": "search", "WebFetch": "web", "WebSearch": "web"},
    # How it names a hook run and reads a hook matcher (its hooks documentation, checked 2026-10-30). A run is logged
    # under "<event>:<value>" (PreToolUse:Skill, SessionStart:startup), or "<event>" alone for an event without a
    # matcher (Stop). A matcher "*", "" or absent fires on every value; one made only of letters, digits, _, -,
    # spaces, commas and | is a name or a list of names (split on | and ,); anything else is a JavaScript regular
    # expression, tested anywhere in the value. A run whose log line names no command (an http, mcp_tool, prompt
    # or agent hook) carries the event and the value only.
    # guards: the events whose hooks can refuse a tool call or answer a permission prompt (exit code 2, or a block
    # decision): the stack page lists them as guard hooks. The others observe or add text.
    "hooks": {"separator": ":", "every": ["", "*"], "names": r"^[\w\s,|-]*$", "split": r"[|,]",
              "scriptless_types": ["http", "mcp_tool", "prompt", "agent"], "guards": ["PreToolUse", "PermissionRequest"]},
    # How it names the tools of an MCP server: mcp__<server>__<tool>; claude.ai connectors get claude_ai_ first.
    "mcp": {"prefix": "mcp__", "separator": "__", "aliases": {"claude_ai_": "claude.ai "}},
    # The name of the instruction files, for the stack links ("the CLAUDE.md files of ...").
    "instructions_name": "CLAUDE.md files",

    # Its own record of each request, since 2.1.301 (none in the logs of 2.1.296 and before, on this machine): an
    # api-request line (the fields marked logged below, the betas, where the cache marks go), an api-request-shape
    # line (system prompt and tools, once per shape), api-request-blob lines (message contents, not read: the
    # messages have their own lines). The collector reads the first two (events "request"), joined to their call by
    # analysis/harness.link_requests. The billing header (first system block) and the wire-only fields are in none.
    "request_line": {"name": "api-request", "shape": "api-request-shape", "since": "2.1.301"},
    # The parts of a request with no line LucidIA reads: shown from the request itself.
    "request_parts": {
        "tools": "Built by Claude Code: its own tools and those of your MCP servers.",
        "system": "Written by Claude Code.",
    },
    # A system block starting with this is added when the request leaves: in no line of the log.
    "wire_only_system": {"starts": "x-anthropic-billing-header",
                         "why": "Billing header (version, entry point, hash, prompt id): added when the request leaves, in no line of the log."},
    # The fields of the request body besides its content: logged (in its api-request line, not read by LucidIA yet) or
    # only on the wire, and where their value comes from. Checked on 2.1.312 against this machine's settings.
    "request_fields": {
        "model": {"logged": True, "from": "settings.json › model, read at session start (an alias like “opus”: the latest of that family)",
                  "links": [{"rel": "set in", "target": {"kind": "settings_file", "name": "settings.json", "key": "model"}, "note": "or /model, --model"}]},
        "metadata": {"logged": False, "from": "Your device id (~/.claude.json, userID), your claude.ai account, the session id."},
        "max_tokens": {"logged": True, "from": "Claude Code's output limit for this model (CLAUDE_CODE_MAX_OUTPUT_TOKENS changes it)."},
        "thinking": {"logged": True, "from": "Claude Code: on for models that support it, unless alwaysThinkingEnabled is false."},
        "context_management": {"logged": True, "from": "Claude Code: which old thinking blocks the API may drop."},
        "safeguards": {"logged": False, "from": "Claude Code: context for the API's dangerous-tool classifier (permission mode, platform, folder, home).",
                       "links": [{"rel": "permission mode set by", "target": {"kind": "permission_mode", "name": "default mode"}, "note": "or Shift+Tab"}]},
        "output_config": {"logged": True, "from": "Effort: settings.json › modelSettings › effortLevel (or /effort).",
                          "links": [{"rel": "set in", "target": {"kind": "settings_file", "name": "settings.json", "key": "modelSettings"}}]},
        "thread": {"logged": False, "from": "Claude Code: create on the first call after your message, then continue the previous reply."},
        "diagnostics": {"logged": False, "from": "Claude Code: the id of the previous reply."},
        "stream": {"logged": False, "from": "Claude Code: always streams the reply."},
    },

    # Where each event comes from, by the kind of event. Injections and records: by their name, in "origins".
    "events": {
        "hook_output": {
            "by": "One of your hooks",
            "why": "What the hook returned as additionalContext. Added to your turn: the only way a hook reaches the model.",
            "freq": "event", "when": "On {trigger}. The log names the event, not the script.",
            "links": [{"rel": "one of", "target": "hook"}]},
        "hook": {
            "by": "Your hook {name}",
            "why": "A command declared on this event. Its output is not sent, except additionalContext (a “hook output” line).",
            "freq": "event", "when": "On {trigger}.",
            "links": [{"rel": "the hook", "target": "hook"}]},
        "hook_async": {
            "by": "One of your hooks (async)",
            "why": "A command declared on this event, run in the background. Its output is not sent, except additionalContext.",
            "freq": "event", "when": "Its late reply. It ran on {trigger}, Claude Code did not wait. The log names the event, not the script.",
            "links": [{"rel": "one of", "target": "hook"}]},
        "prompt": {"by": "You", "why": "What you typed. Sent with what Claude Code adds around it (the next lines).", "noStack": True},
        "tool_call": {
            "by": "The model",
            "why": "Asks Claude Code to run a tool. The result goes with the next request.",
            "links": [{"rel": "the tool", "target": "tool"}]},
        "tool_result": {
            "by": "The tool (run by Claude Code, or by its MCP server)",
            "why": "Its output. Sent with the next request.",
            "links": [{"rel": "the tool", "target": "tool"}]},
        "model_turn": {"by": "The model", "why": "Part of its reply.", "noStack": True},
        "injection": {"by": "Claude Code", "why": "Unknown: not described yet."},
        "session": {"by": RECORD, "why": "Unknown: not described yet."},
    },

    # The model only knows what the request carries: Claude Code adds what it needs to know (where it works, which
    # model it is, which skills, agents and tools exist, your standing instructions, what changed meanwhile) as texts
    # at the end of your turn. Said once, then only what changed: what is said stays in the conversation, and adding at
    # the end leaves the beginning of the request, hence the prompt cache, untouched.
    "origins": {
        "environment": {"short": "where Claude Code runs", "by": CC,
            "why": "The model can't see your machine.",
            "freq": "start_change", "when": "Session start. Then only what changed (“Environment update”, e.g. the folder after a cd).",
            "from": "Working folder, .git, OS, shell, session scratchpad."},
        "model": {"short": "which model runs", "by": CC,
            "why": "The model doesn't know which model it is.",
            "freq": "start_change", "when": "Session start, and after /model.",
            "from": "Claude Code's own table of models: name, id, knowledge cutoff.",
            "links": [{"rel": "set in", "target": {"kind": "settings_file", "name": "settings.json", "key": "model"},
                       "note": "or /model, --model"}]},
        "auto_mode": {"short": "how to work in auto mode", "by": CC,
            "why": "Auto mode: the model acts without asking. Here: prefer Bash for simple reads and edits.",
            "freq": "once", "when": "Once, when auto mode is on.",
            "links": [{"rel": "set by", "target": {"kind": "permission_mode", "name": "default mode"},
                       "note": "or Shift+Tab"}]},
        "total_tokens_reminder": {"short": "budget countdown, not context left", "by": CC,
            "why": "Helps the model pace long work. Not the room left in the context window.",
            "freq": "each_turn", "when": "After each tool result and each message you type.",
            "from": "Tokens used, counted down from a budget set by Anthropic (15,000,000 by default). Override: CLAUDE_CODE_TOTAL_TOKENS_REMINDER."},
        "silent_turn_reminder": {"short": "no news for you for a while", "by": CC,
            "why": "The model worked several rounds without writing to you.",
            "freq": "periodic", "when": "After N silent rounds (CLAUDE_CODE_SILENT_TURN_REMINDER_TURNS, or a remote setting)."},
        "date": {"short": "today's date", "by": CC,
            "why": "The model doesn't know the date.",
            "freq": "start_change", "when": "Session start, then if the date changes.",
            "from": "This machine's clock."},
        "session_context": {"short": "who you are", "by": CC,
            "why": "Who you are, to attribute work to you.",
            "freq": "start_change", "when": "Session start, then if it changes.",
            "from": "The claude.ai account you are logged in with (not a setting)."},
        "edited_text_file": {"short": "a file it read changed on disk", "by": CC,
            "why": "Else the model keeps working on the old version.",
            "freq": "each_request", "when": "Before a request, for each file it read that changed on disk."},
        "file": {"short": "a file in your turn", "by": CC,
            "why": "The model reads the file without asking for it: Claude Code read it and put it in your turn.",
            "freq": "with", "when": "A file you named with @ in your message, or one read before a compaction, given back after it.",
            "from": "The file (its first lines when it is long)."},
        "invoked_skills": {"short": "skills used earlier, given back", "by": CC,
            "why": "After a compaction, the skills the session already used would be gone from the context: their text is "
                   "sent again so the model keeps following them.",
            "freq": "once", "when": "After a compaction, once.",
            "links": [{"rel": "gives back", "target": {"kind": "skill"}}]},
        "remote_session_change": {"short": "how to sign commits and PRs", "by": CC,
            "why": "The lines to end a commit message and a pull request with, and (when the session can be followed from "
                   "another device) how to send a file there.",
            "freq": "start_change", "when": "Session start, then when it changes. Restated in full: it replaces the earlier one."},
        "command_permissions": {"short": "tools a command allows", "by": RECORD,
            "why": "A skill or a slash command ran: the tools it allows without asking, and the model it asks for."},
        "compact_boundary": {"short": "the conversation was compacted", "by": RECORD,
            "why": "The conversation was summed up to free the context: what started it (auto or you), tokens before and "
                   "after, how long it took, which messages were kept as they were."},
        "informational": {"short": "a notice shown to you", "by": RECORD,
            "why": "A line Claude Code shows on screen (e.g. compacted while idle). Not sent to the model."},
        "turn_duration": {"short": "how long the turn took", "by": RECORD,
            "why": "Written at the end of a turn: its duration, the messages it held, the background agents still running."},
        "queued_command": {"short": "arrived while the model worked", "by": CC,
            "why": "Delivered without interrupting the model.",
            "freq": "with", "when": "With the next request: a background task that finished, or a message you typed during the turn."},
        "skill_listing": {"short": "skills it may load", "by": "Claude Code, from your skills",
            "why": "Which skills exist: names and descriptions only. The body is read when the model calls Skill.",
            "freq": "start_change", "when": "Session start, then new or changed skills.",
            "links": [{"rel": "lists", "target": {"kind": "skill"}},
                      {"rel": "size capped by", "target": {"kind": "settings_file", "name": "settings.json", "key": "skillListingBudgetFraction"},
                       "note": "1% of the context by default; beyond, descriptions are cut"}]},
        "agent_listing_delta": {"short": "agents it may start", "by": "Claude Code, from its agents and yours",
            "why": "Which agents the Agent tool can start, and what each is for.",
            "freq": "start_change", "when": "Session start, then agents added or removed.",
            "links": [{"rel": "lists", "target": {"kind": "agent"}}]},
        "deferred_tools_delta": {"short": "tools it may load", "by": "Claude Code, from its tools and your MCP servers",
            "why": "Tools named only, loaded with ToolSearch when needed: keeps the request small.",
            "freq": "start_change", "when": "Session start, then when tools come or go (an MCP server connects, fails, needs a login).",
            "links": [{"rel": "lists", "target": {"kind": "tool"}}, {"rel": "and", "target": {"kind": "mcp_server"}}]},
        "mcp_instructions_delta": {"short": "how to use your MCP servers", "by": "Claude Code, from your MCP servers",
            "why": "How to use each server, in its own words.",
            "freq": "change", "when": "When a server connects or its instructions change.",
            "links": [{"rel": "from", "target": {"kind": "mcp_server"}}]},
        "instructions": {"by": "Claude Code, from your CLAUDE.md files",
            "why": "Your standing instructions. A CLAUDE.md applies to every session started under it.",
            "freq": "start_change", "when": "Session start, then when a file changes.",
            "links": [{"rel": "read from", "target": {"kind": "instructions"}, "note": "each opens on the @ line that imports it"}]},
        "text": {"short": "written by Claude Code, not typed", "by": CC,
            "why": "A note Claude Code adds to your turn (isMeta): image size, slash command output...",
            "freq": "with", "when": "With what it describes."},
        "deferred_tools_record": {"short": "Claude Code's bookkeeping", "by": RECORD,
            "why": "How it sent tool inputs and deferred tools, to rebuild the conversation later."},
        "api_error": {"short": "a request that failed", "by": RECORD,
            "why": "A request it could not complete (network, overload, rate limit), and its retries."},
        "prompt_snapshot": {"short": "copy of the system prompt", "by": RECORD,
            "why": "Copy of the system prompt. The real one goes in each request (SENT, system prompt)."},
        "credential_org": {"short": "organization of the account", "by": RECORD,
            "why": "The organization of the account the requests use."},
        "api-request": {"short": "the request it sends", "by": RECORD,
            "why": "Its record of the request: model, limits, thinking, effort, betas, where the cache marks go. The messages by hash.",
            "freq": "each_request", "when": "Just before the request leaves, once per request. The fields not here are added as it leaves (wire)."},
        "api-request-shape": {"short": "system prompt and tools", "by": RECORD,
            "why": "The system prompt and the tool definitions of its requests. Each request names the shape it uses.",
            "freq": "change", "when": "Once per shape: again only when the system prompt or the tools change."},
    },
}
