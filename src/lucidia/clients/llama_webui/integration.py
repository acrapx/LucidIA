# The llama.cpp web UI's card in System › Integrations and in docs/integrations/ (contract/integration_contract.py).
from ...contract.integration_contract import Integration
from .knowledge import KNOWLEDGE

INTEGRATION = Integration(
    id="llama_webui", name="llama.cpp web UI", category="client", status="done",
    summary="llama-server's chat page: no log on disk, rebuilt from its traffic.",
    captures=(
        "Prompts, system prompt",
        "Replies, reasoning, tools",
        "Conversation = session",
    ),
    connect=(
        "Open `http://127.0.0.1:{reverse_port}/`",
    ),
    limits=(
        "Earlier conversations",
        "Own tools: no duration",
        "Server tools: matched by name",
    ),
    code=("clients/llama_webui/", "parsers/harness/llama_webui.py", "capture/harness/wire.py"),
    checked=KNOWLEDGE["checked"], seen=("client", "llama_webui"), version="llama_webui",
    logo="llamacpp.svg",
)
