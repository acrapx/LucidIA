from .anthropic import AnthropicParser
from .anthropic import context_snapshot as anthropic_context
from .anthropic import response_usage as anthropic_usage
from .base import LLMParser
from ._openai_compat import context_snapshot as openai_context
from .llama import LlamaCompletionParser, LlamaParser
from .llama import completion_context
from . import litellm as _litellm
from . import llama as _llama
from . import mistral as _mistral
from . import ollama as _ollama
from .litellm import LiteLLMParser
from .mistral import MistralParser
from .ollama import OllamaParser

# Every LLM parser the addon tries, in order. New vendor = new file + one entry here. A gateway's parser reads the
# calls that came in on its reverse listener only (parsers/local_server.py), so it never takes another parser's.
LLM_PARSERS: list[LLMParser] = [AnthropicParser(), MistralParser(), LlamaParser(), LlamaCompletionParser(), OllamaParser(),
                                LiteLLMParser()]

# Request body (parsed JSON) -> ContextSnapshot, by LLMContract.api_format. Read by analysis/attribution.py and describe.py.
CONTEXT_READERS = {"anthropic_messages": anthropic_context, "openai_chat": openai_context,
                   "llama_completion": completion_context, "openai_completion": completion_context,
                   "ollama_chat": _ollama.chat_context, "ollama_generate": _ollama.generate_context,
                   "mistral_fim": _mistral.fim_context, "mistral_conversation": _mistral.conversation_context}

# Order in which the vendor builds the prompt prefix from the request sections, by LLMContract.api_format. The prompt
# cache reuses that prefix from its start, so this is the order a reader must draw it in. Read by analysis/attribution.py.
# openai_chat: the chat template of the model decides where the tools go (most put them in or after the system prompt).
PREFIX_ORDER = {"anthropic_messages": ("tools", "system", "messages"), "openai_chat": ("system", "tools", "messages"),
                "ollama_chat": ("system", "tools", "messages"), "mistral_conversation": ("system", "tools", "messages")}

# Stored response body (bytes) -> usage fields added to the contract later, by LLMContract.api_format. Read by `lucidia relink`.
USAGE_READERS = {"anthropic_messages": anthropic_usage}

# The price list of each provider, by LLMContract.vendor (pricing.py): the list shipped with LucidIA and the day it was
# checked, the provider's page it comes from, and how to read that page again (the update button of System › Prices).
# A provider without one: its calls have no price.
from . import anthropic as _anthropic

PRICE_BOOKS = {"anthropic": {"title": "Anthropic API", "url": _anthropic.PRICES_URL, "checked": _anthropic.PRICES_CHECKED,
                             "prices": _anthropic.PRICES, "fetch": _anthropic.fetch_prices},
               "mistral": {"title": "Mistral API", "url": _mistral.PRICES_URL, "checked": _mistral.PRICES_CHECKED,
                           "prices": _mistral.PRICES}}

# What a provider's request headers say beyond the common ones, by LLMContract.vendor: a function of the headers (names
# lowercased) -> [(group, kind, name)] for the proxy traffic of Stats (its betas, its auth
# mode when it says more than "API key" or "bearer token"). A provider without one: the common reading only.
WIRE_FACTS = {"anthropic": _anthropic.wire_facts}

# Context window of the models a provider serves by name (model id prefix -> max input tokens), from its own module
# (config.context_window). A local server gives its own, read from the server: llama.cpp /props n_ctx.
CONTEXT_WINDOWS = {**_anthropic.CONTEXT_WINDOWS, **_mistral.CONTEXT_WINDOWS}

# How the pages name each provider (LLMContract.vendor -> name), from its own module. Unknown: its id.
VENDOR_NAMES = {"anthropic": _anthropic.NAME, "llamacpp": _llama.NAME, "mistral": _mistral.NAME, "ollama": _ollama.NAME}

# How each provider's prompt cache reuses an earlier call (contract/cache_contract.py), by LLMContract.vendor: a
# function of the call, so a provider can tell its models apart. Applied by analysis/cache.py. A provider without one:
# the default rule there (the longest shared start, the common case), said to be assumed.
CACHE_RULES = {"anthropic": _anthropic.cache_rule, "llamacpp": _llama.cache_rule, "mistral": _mistral.cache_rule,
               "ollama": _ollama.cache_rule}
# Every rule those functions may return, checked by `lucidia integrations check`.
ALL_CACHE_RULES = [_anthropic.CACHE_RULE, _llama.PREFIX_RULE, _llama.CHECKPOINT_RULE, _mistral.CACHE_RULE, _ollama.UNREPORTED]

# What a provider can tell of its model's memory, layer by layer (contract/cache_contract.py: CacheDetail), by
# LLMContract.vendor: a function of the call, None when it does not know. Optional: a provider without one shows its
# counts only. Read by analysis/cache.py.
CACHE_DETAILS = {"llamacpp": _llama.cache_detail}

# The card of each provider in System › Integrations and in docs/integrations/ (integrations.py).
PROVIDER_INTEGRATIONS = [_anthropic.INTEGRATION, _llama.INTEGRATION, _mistral.INTEGRATION, _ollama.INTEGRATION]

# Whose model it is, for the mark the pages put next to it: the maker its name says (claude-… → anthropic, mistral-… →
# mistral: the prefixes a gateway's parser already reads a provider from), else the provider that ran it (a local server
# running a model of another family: llamacpp, ollama). A gateway's name for it ("mistral/mistral-large") is read past
# its provider prefix.
def maker_of(vendor: str | None, model: str | None) -> str | None:
    name = (model or "").lower()
    bare = name.split("/", 1)[1] if "/" in name else name
    return next((maker for prefix, maker in _litellm.MODEL_PREFIXES if bare.startswith(prefix)), None) or vendor


# The gateways (LLMContract.gateway): programs between a harness and the provider that routes the call. Their cards, how
# the pages name them, and what each field of their `gateway_detail` is (the pages know no gateway by name).
GATEWAY_INTEGRATIONS = [_litellm.INTEGRATION]
GATEWAY_NAMES = {"litellm": _litellm.NAME}
GATEWAY_DETAIL_LABELS = {"litellm": _litellm.DETAIL_LABELS}

# What a client says about its own requests (session, role of the call...) is read by the clients, whatever the
# provider: see clients.wire_fields.
