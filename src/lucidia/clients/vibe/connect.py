# How Mistral Vibe is routed through LucidIA's proxy (core/connect.py). Vibe loads $VIBE_HOME/.env (~/.vibe/.env) into
# its environment when it starts, and its model calls go through the proxy that HTTPS_PROXY names, trusting the
# authorities of SSL_CERT_FILE besides its own (vibe/core/proxy_setup.py, its /proxy-setup command writes the same
# file; mistralai_vibe_local_harness/vibe/_http_transport.py and _ssl.py; read in Vibe 3.1.3 on 2026-11-18).
import os
import shutil
from pathlib import Path

from ...contract.connect_contract import Connector


def _home() -> Path:
    return Path(os.environ.get("VIBE_HOME") or Path.home() / ".vibe").expanduser()


CONNECTOR = Connector(
    id="vibe", name="Mistral Vibe", file=lambda: _home() / ".env", format="dotenv",
    installed=lambda: _home().is_dir() or shutil.which("vibe") is not None,
    applies="from the next vibe it starts: a running one keeps its environment (quit and start it again)",
    # Its providers' addresses are in config.toml ([[providers]] › api_base), not in its environment: a route through
    # a gateway or a local server is a provider entry of its own, written by hand.
    gateway_note="Vibe takes its providers' addresses from config.toml ([[providers]] › api_base), not its environment")
