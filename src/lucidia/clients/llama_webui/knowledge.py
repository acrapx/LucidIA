# What the llama.cpp web UI's events mean, for the pages. Read in its code (the bundle llama-server serves, build
# below) and on the wire. Same keys as clients/claude_code/knowledge.py; the pages fill {name} and {log}.

UI = "the llama.cpp web UI"

KNOWLEDGE = {
    "read_from": "llama.cpp web UI b11046: its code (the page llama-server serves) and its traffic",
    # The build the parser (parsers/harness/llama_webui.py, clients/llama_webui/wire.py) was last checked against.
    # The UI ships with llama-server: a newer build in its responses is flagged (analysis/versions.py).
    "checked": {"version": "b11046", "on": "2026-10-30",
                "what": "its requests (chat completions with X-Conversation-Id, /tools, /cors-proxy), rebuilt as a log"},
    # It keeps its conversations in the browser: there is no file to read, its log is rebuilt by the proxy.
    "log": "its traffic (rebuilt by the proxy, the UI keeps no log on disk)",
    "labels": {"system prompt": "system prompt"},
    "events": {
        "prompt": {"by": "You", "why": "What you typed in the page. Sent with the whole conversation.", "noStack": True},
        "injection": {"by": "You, in the settings of the page",
                      "why": "The system prompt of the page settings. Sent first, with every turn."},
        "tool_call": {
            "by": "The model",
            "why": "Asks the page to run a tool. The page runs it (its own tools), or asks llama-server (--agent, --tools) "
                   "or an MCP server, then sends the result with the next turn.",
            "links": [{"rel": "the tool", "target": "tool"}]},
        "tool_result": {
            "by": "The tool (run in the page, by llama-server, or by an MCP server)",
            "why": "Its output. Sent with the next turn. Its duration and outcome are known when llama-server or an MCP "
                   "server ran it (the page's own tools report nothing).",
            "links": [{"rel": "the tool", "target": "tool"}]},
        "model_turn": {"by": "The model", "why": "Part of its reply. Its reasoning goes back to the model with the next turns.",
                       "noStack": True},
    },
}
