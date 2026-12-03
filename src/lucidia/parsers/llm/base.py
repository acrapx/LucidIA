from typing import Protocol

from mitmproxy.http import HTTPFlow

from ...contract.llm_contract import LLMContract


#### [LLMParser] ####
class LLMParser(Protocol):
    def matches(self, flow: HTTPFlow) -> bool:
        """Return True if this parser handles this flow (based on host, path...)."""
        ...

    def parse(self, flow: HTTPFlow) -> LLMContract:
        """Turn a raw flow into a normalized LLMContract."""
        ...
