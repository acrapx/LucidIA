from . import llama as _llama
from . import ollama as _ollama
from .llama import LlamaServerParser
from .ollama import OllamaServerParser

# Every parser of a model server's other routes (not a call to the model), tried in order by the addon after the LLM
# parsers. New server = new file + one entry here.
SERVER_PARSERS = [LlamaServerParser(), OllamaServerParser()]

# Their cards in System › Integrations and in docs/integrations/ (integrations.py).
SERVER_INTEGRATIONS = [_llama.INTEGRATION, _ollama.INTEGRATION]
