# How Claude Code is routed through LucidIA's proxy (core/connect.py): it reads the "env" object of its user settings
# when a session opens, and gives it to the programs it runs (tools, hooks). Its config folder moves with
# CLAUDE_CONFIG_DIR.
import os
from pathlib import Path

from ...contract.connect_contract import Connector


def _home() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()


CONNECTOR = Connector(
    id="claude_code", name="Claude Code", file=lambda: _home() / "settings.json", format="json-env",
    installed=lambda: _home().is_dir(),
    applies="from the next session it opens: a running one keeps its settings (in an editor: reload the window)",
    # Its API address (the Messages API a gateway speaks too) and what carries the gateway's credential: a header it adds
    # to every request, or a token it sends as its own. LucidIA writes the address only.
    # Ollama and llama-server speak the Messages API too (/v1/messages): the same address variable reaches them.
    gateways={"litellm": "ANTHROPIC_BASE_URL", "ollama": "ANTHROPIC_BASE_URL", "llamacpp": "ANTHROPIC_BASE_URL"},
    gateway_auth=("ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY"),
    # Its main model, and the ones it picks by itself (background work, sub-agents): all set to the one picked, as a
    # local server would refuse a model name it does not have.
    model_vars=("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
                "ANTHROPIC_DEFAULT_HAIKU_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL"))
