# Hermes's card in System › Integrations and in docs/integrations/ (contract/integration_contract.py).
from ...contract.integration_contract import Integration
from .knowledge import KNOWLEDGE

INTEGRATION = Integration(
    id="hermes", name="Hermes", category="client", status="partial",
    summary="Nous Research's agent: its hooks (through LucidIA's plugin), its state database and its requests.",
    captures=(
        "Live turns (hooks)",
        "System prompt, tools",
        "Sessions, messages, tools",
        "Requests",
        "Config files",
    ),
    connect=(
        "`lucidia harness plugin install hermes`",
        "`lucidia connect hermes`",
    ),
    limits=(
        "No plugin: requests joined by time",
        "Tool strings cut at 8,000",
        "Shell hooks: not logged",
    ),
    code=("clients/hermes/", "clients/hermes/hermes_plugin/", "parsers/harness/hermes.py"),
    checked=KNOWLEDGE["checked"], seen=("client", "hermes"), version="hermes",
    logo="hermes.png",
)
