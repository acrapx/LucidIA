# Mistral Vibe's card in System › Integrations and in docs/integrations/ (contract/integration_contract.py).
from ...contract.integration_contract import Integration
from .knowledge import KNOWLEDGE

INTEGRATION = Integration(
    id="vibe", name="Mistral Vibe", category="client", status="partial",
    summary="Mistral's coding agent: its session store and its requests (session, call type).",
    captures=(
        "Messages, reasoning, replies",
        "Tool runs: input, output, status",
        "Usage of each call (live)",
        "AGENTS.md and hook context added",
        "Your hooks' runs",
        "Requests: session, main or side call",
        "Config, hooks, skills, MCP servers",
    ),
    connect=(
        "`lucidia connect vibe`",
        "then start `vibe` again",
    ),
    limits=(
        "Interface: in its requests, not its log",
        "Call usage: only while the journal holds it",
        "Subagents: their own sessions",
        "Vibe 2 sessions (messages.jsonl): not read",
        "Project .vibe/ folders: not scanned",
    ),
    code=("clients/vibe/", "parsers/harness/vibe.py"),
    checked=KNOWLEDGE["checked"], seen=("client", "vibe"), version="vibe",
    logo="mistral.svg",
)
