from .base import HarnessParser

# The parser of each client is part of that client: see clients/ (Client.parser).
__all__ = ["HarnessParser", "LAYER_INTEGRATIONS", "LAYER_SOURCES"]

# Layers on top of a client: their cards in System › Integrations and in docs/integrations/ (integrations.py).
from . import lifeos as _lifeos  # noqa: E402

LAYER_INTEGRATIONS = [_lifeos.INTEGRATION]  # Hermes is a client: clients/hermes/
# Layers whose own logs are read (by the collector, like a client's): their events are marked with the layer.
LAYER_SOURCES = [_lifeos.SOURCE]
