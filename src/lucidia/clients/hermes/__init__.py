# Hermes (Nous Research's agent). Its logs (log.py): the hook files LucidIA's plugin writes (hermes_plugin/, installed
# by plugin.py) and its state database, read by its parser (parsers/harness/hermes.py); its requests are joined to
# their session through them (wire.py); routed through the proxy by connect.py; described for the pages (knowledge.py,
# integration.py).
from ...parsers.harness.hermes import HermesParser
from ..base import Client
from .integration import INTEGRATION
from .knowledge import KNOWLEDGE
from .log import CLIENT as CLIENT_ID
from .log import home, logs, read_log
from .observe import observe, uses
from .plugin import PLUGIN
from .scan import scan
from .wire import wire_fields

CLIENT = Client(
    id=CLIENT_ID, name="Hermes", short="hermes",
    parser=HermesParser(),
    logs=logs, logs_dir=home(), read_log=read_log, log_kind="database",
    knowledge=KNOWLEDGE,
    wire_fields=wire_fields, observe=observe, uses=uses, scan=scan,
    group_titles={CLIENT_ID: "Hermes"},
    integration=INTEGRATION,
    plugin=PLUGIN,
)
