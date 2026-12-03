# Exact token counts, asked of a provider on demand (a button of the session page), never during capture. One module
# per API format that has a counting endpoint: it rebuilds the whole context of a captured call, says what the
# endpoint accepts of it and asks for the count. A format without one is not counted.
from . import anthropic
from .base import CountError  # noqa: F401 - what the callers catch

# LLMContract.api_format -> its counter (credentials, index, rebuild, payload, count)
COUNTERS = {"anthropic_messages": anthropic}
