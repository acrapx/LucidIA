# Claude Code's card in System › Integrations and in docs/integrations/ (contract/integration_contract.py).
from ...contract.integration_contract import Integration
from .knowledge import KNOWLEDGE

INTEGRATION = Integration(
    id="claude_code", name="Claude Code", category="client", status="done",
    summary="Coding agent: its session logs and its calls through the proxy.",
    captures=(
        "Session log",
        "Session and version (headers)",
        "Remote sessions",
        "Config files",
    ),
    connect=(
        "`lucidia start`",
        "Shell: `eval \"$(lucidia proxy env)\"`",
        "Editor: proxy first",
    ),
    limits=(
        "Calls before the proxy: lost",
        "Editor before the proxy: remote MCP fails",
    ),
    code=("clients/claude_code/", "parsers/harness/claude_code.py", "capture/harness/claude_code.py"),
    checked=KNOWLEDGE["checked"], seen=("client", "claude_code"), version="claude_code",
    logo="claude_code.svg",
)
