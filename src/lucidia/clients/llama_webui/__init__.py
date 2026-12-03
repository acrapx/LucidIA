# The llama.cpp web UI (the page llama-server serves): no log on disk, its log is rebuilt from its traffic
# (wire.py), read by its parser (parsers/harness/llama_webui.py), described for the pages (knowledge.py).
from ...parsers.harness.llama_webui import LlamaWebuiParser
from ..base import Client
from .integration import INTEGRATION
from .knowledge import KNOWLEDGE
from .wire import CLIENT as CLIENT_ID
from .wire import wire_fields, wire_log

CLIENT = Client(
    id=CLIENT_ID, name="llama.cpp web UI", short="llama ui",
    parser=LlamaWebuiParser(),
    logs=lambda base, sessions: [],  # nothing on disk
    knowledge=KNOWLEDGE,
    wire_fields=wire_fields, wire_log=wire_log,
    group_titles={CLIENT_ID: "llama.cpp web UI"},
    integration=INTEGRATION,
)
