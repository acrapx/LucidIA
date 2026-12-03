# Mistral Vibe (Mistral's coding agent, the `vibe` command). Its log: its session store (log.py), read by its parser
# (parsers/harness/vibe.py); its requests name their session (wire.py); routed through the proxy by connect.py; what
# is installed (scan.py) and seen in use (observe.py) for the stack page; described for the pages (knowledge.py,
# integration.py).
from ...parsers.harness.vibe import VibeParser
from ..base import Client
from .integration import INTEGRATION
from .knowledge import KNOWLEDGE
from .log import CLIENT as CLIENT_ID
from .log import home, logs, read_log
from .observe import observe, user_agent, uses
from .scan import scan
from .wire import wire_fields

CLIENT = Client(
    id=CLIENT_ID, name="Mistral Vibe", short="vibe",
    parser=VibeParser(),
    logs=logs, logs_dir=home(), read_log=read_log, log_kind="database",
    knowledge=KNOWLEDGE,
    wire_fields=wire_fields, observe=observe, uses=uses, user_agent=user_agent, scan=scan,
    group_titles={CLIENT_ID: "Mistral Vibe"},
    integration=INTEGRATION,
)
