# How Hermes is routed through LucidIA's proxy (core/connect.py). Its command and its gateway (the background service
# that calls the model) load $HERMES_HOME/.env into their environment when they start (hermes_cli/env_loader.py,
# read in Hermes's sources on 2026-11-04): the gateway is restarted so it reads it again. Its unit is not changed.
import os
import shutil
import subprocess
from pathlib import Path

from ...contract.connect_contract import Connector

GATEWAY_UNIT = "hermes-gateway"


def _home() -> Path:
    return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()


def _restart_gateway() -> str | None:
    """Restart the gateway when it runs as a user service: it reads .env again. None when it does not run."""
    if not shutil.which("systemctl"):
        return None
    active = subprocess.run(["systemctl", "--user", "is-active", GATEWAY_UNIT], capture_output=True, text=True)
    if active.stdout.strip() != "active":
        return None
    done = subprocess.run(["systemctl", "--user", "restart", GATEWAY_UNIT], capture_output=True, text=True, timeout=60)
    return f"{GATEWAY_UNIT} restarted" if done.returncode == 0 else f"{GATEWAY_UNIT} not restarted: {done.stderr.strip()}"


CONNECTOR = Connector(
    id="hermes", name="Hermes", file=lambda: _home() / ".env", format="dotenv",
    installed=lambda: _home().is_dir(),
    applies="its gateway is restarted now; a hermes command already open keeps the old environment",
    reload=_restart_gateway,
    # No route through a gateway yet: behind an address that is not anthropic.com it sends the OAuth token of a Claude Code
    # subscription as an API key, and the provider refuses it (agent/anthropic_adapter.py, read on 2026-11-04). Its
    # OpenAI-compatible provider would need its own settings (config.yaml), not a variable of its .env.
    gateway_note="Hermes sends its subscription token as an API key behind any address but anthropic.com: refused")
