# llama-server after a call: GET /slots (its slots and their KV cache), then, for a chat, the prompt of the call in
# tokens (read_layout: what its parts are, where the cache stopped).
import json
import time
import uuid
from datetime import datetime, timezone

from ....contract.raw_contract import RawContract
from ....contract.server_contract import ServerContract
from ....parsers.llm import CACHE_RULES
from ....parsers.llm import llama as llama_llm
from ....parsers.server.llama import build
from ....storage import repository
from . import AfterCall


#### [read_layout] ####
def read_layout(conn, base: str, call: dict, body: dict) -> dict | None:
    """The prompt of a chat call in tokens (parsers/llm/llama.py: prompt_layout), asked to the server that answered
    it, stored as a server event of route "prompt" (origin lucidia, after_call = the call). None when the server
    does not answer or the call is not a chat. Used after each call, and for calls captured before (cli: layouts)."""
    started, t0 = datetime.now(timezone.utc), time.monotonic()
    pieces = llama_llm.read_prompt(base, body)
    if pieces is None:
        return None
    rule = CACHE_RULES[call.get("vendor") or "llamacpp"](call)
    layout = llama_llm.prompt_layout(pieces, body, call.get("cache_read_tokens") or 0, rule)
    ref, kept = f"prompt-{uuid.uuid4()}", json.dumps(layout, ensure_ascii=False).encode()
    marks = [m for m in layout["marks"] if m["kind"] == "cache"]
    contract = ServerContract(
        vendor="llamacpp", route="prompt", raw_ref=ref, http_method="POST", endpoint="/apply-template + /tokenize",
        status_code=200, request_bytes=0, response_bytes=len(kept), started_at=started,
        latency_ms=round((time.monotonic() - t0) * 1000), origin="lucidia", after_call=call.get("raw_ref"),
        model=call.get("model"), tokens=layout["tokens"], layout=layout,
        summary=f"{layout['tokens']} tokens, {len(layout['parts'])} parts"
                + (f", cache stopped at token {marks[0]['at']}" if marks else ", nothing taken back from the cache"))
    repository.insert_raw_contract(conn, RawContract(
        raw_ref=ref, request_headers=[], response_headers=[], request_body=None, response_body=kept,
        request_line=f"POST {base}/apply-template, then /tokenize", response_line="HTTP/1.1 200"))
    repository.insert_server_contract(conn, contract)
    return layout


#### [LlamaAfterCall] ####
class LlamaAfterCall(AfterCall):
    def reads(self, base, versioned):
        return [("/slots", "slots")]

    def build(self, route, path, status, body, started, latency_ms, base, raw_ref, call):
        return build(route, "GET", path, status, None, body, started, latency_ms, base, raw_ref, 0, len(body),
                     origin="lucidia", after_call=call)

    def prepare(self, flow, call):
        """A chat: its request body and the stored call's fields, for the prompt in tokens."""
        if call.api_format != "openai_chat":
            return None
        body = llama_llm.load_json(flow.request.get_content(strict=False))
        return ({"vendor": call.vendor, "model": call.model, "model_detail": call.model_detail,
                 "model_file": call.model_file, "cache_read_tokens": call.cache_read_tokens, "raw_ref": call.raw_ref}, body)

    def extra(self, conn, base, prepared):
        read_layout(conn, base, *prepared)
