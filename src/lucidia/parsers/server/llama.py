# llama-server's routes that are not a call to the model, seen on its reverse listener: the state of its slots
# (GET /slots) and the actions on one (POST /slots/<id>?action=save|restore|erase), embeddings (/embedding,
# /embeddings, /v1/embeddings), tokenize and detokenize. Its /props and /health are not kept (LucidIA reads /props
# itself), nor the files of its web page. Answers read in the b11030 sources (tools/server) and on a b11011 server.
#
# A slot, as /slots shows it (server-context.cpp, server_slot::to_json): id, n_ctx, is_processing; once it has served
# a request, n_prompt_tokens = the tokens it holds in its KV cache (prompt.tokens: the prompt and reply of its last
# task, kept for the next one), and prompt (that text). n_prompt_tokens_cache (reused), n_prompt_tokens_processed
# (computed) and next_token[0].n_decoded (generated) count the task at work: back to 0 once the slot is released
# (server_slot::reset, stats = {}), so they are kept only while it works. A slot never used: no token count.
import json
import re
from datetime import datetime, timezone

from mitmproxy.http import HTTPFlow

from ...contract.server_contract import ServerContract
from ..local_server import LLAMACPP, base_of, local_server
from ..llm._openai_compat import load_json
from ..llm.llama import server_props

ROUTES = {"/slots": "slots", "/embedding": "embeddings", "/embeddings": "embeddings", "/v1/embeddings": "embeddings",
          "/tokenize": "tokenize", "/detokenize": "detokenize"}
SLOT_ACTION = re.compile(r"/slots/(\d+)")


def route_of(path: str) -> str | None:
    """The route of a request path, None for one LucidIA does not keep."""
    path = path.split("?")[0]
    return ROUTES.get(path) or ("slot_action" if SLOT_ACTION.fullmatch(path) else None)


#### [LlamaServerParser] ####
class LlamaServerParser:
    def matches(self, flow: HTTPFlow) -> bool:
        return (flow.response is not None and local_server(flow) == LLAMACPP
                and route_of(flow.request.path) is not None)

    def parse(self, flow: HTTPFlow) -> tuple[ServerContract, bytes | None]:
        """The record, and the response body to keep (embeddings: the vectors cut out)."""
        req, resp = flow.request, flow.response
        return build(route_of(req.path), req.method, req.path, resp.status_code, req.get_content(strict=False),
                     resp.get_content(strict=False), datetime.fromtimestamp(req.timestamp_start, tz=timezone.utc),
                     round((resp.timestamp_end - req.timestamp_start) * 1000) if resp.timestamp_end else None,
                     base_of(flow), flow.id, len(req.raw_content or b""), len(resp.raw_content or b""))


#### [build] ####
def build(route: str, method: str, endpoint: str, status: int, request: bytes | None, response: bytes | None,
          started_at: datetime, latency_ms: int | None, base: str, raw_ref: str, request_bytes: int,
          response_bytes: int, origin: str = "client", after_call: str | None = None) -> tuple[ServerContract, bytes | None]:
    """One record from a request and its answer, whoever asked (a client through the proxy, or LucidIA)."""
    body = load_json(request)
    try:
        answer = json.loads(response or b"null")
    except ValueError:
        answer = None
    contract = ServerContract(
        vendor="llamacpp", route=route, raw_ref=raw_ref, http_method=method, endpoint=endpoint, status_code=status,
        request_bytes=request_bytes, response_bytes=response_bytes, started_at=started_at, latency_ms=latency_ms,
        origin=origin, after_call=after_call, model=server_props(base).get("model_alias"),
    )
    if status >= 400:
        error = answer.get("error") if isinstance(answer, dict) else None
        contract.summary = f"error {status}" + (f": {error.get('message')}" if isinstance(error, dict) else "")
        return contract, response
    if route == "slots":
        contract.slots = [read_slot(s) for s in (answer if isinstance(answer, list) else []) if isinstance(s, dict)]
        contract.summary = slots_summary(contract.slots)
    elif route == "slot_action":
        _slot_action(contract, endpoint, answer if isinstance(answer, dict) else {})
    elif route == "embeddings":
        response = _embeddings(contract, body, answer, response)
    elif route == "tokenize":
        tokens = answer.get("tokens") if isinstance(answer, dict) else None
        contract.tokens = len(tokens) if isinstance(tokens, list) else None
        contract.summary = f"{contract.tokens} tokens" if contract.tokens is not None else None
    elif route == "detokenize":
        tokens, content = body.get("tokens"), answer.get("content") if isinstance(answer, dict) else None
        contract.tokens = len(tokens) if isinstance(tokens, list) else None
        contract.summary = f"{contract.tokens} tokens → {len(content)} characters" if isinstance(content, str) else None
    return contract, response


#### [slots] ####
def read_slot(s: dict) -> dict:
    """One slot: kv_tokens = what it holds in its KV cache; reused, computed, generated only while it works (the
    server zeroes them once the slot is released)."""
    next_token = s.get("next_token")
    first = next_token[0] if isinstance(next_token, list) and next_token and isinstance(next_token[0], dict) else {}
    out = {"id": s.get("id"), "n_ctx": s.get("n_ctx"), "processing": s.get("is_processing"), "task": s.get("id_task"),
           "kv_tokens": s.get("n_prompt_tokens")}
    if s.get("is_processing"):
        out |= {"reused": s.get("n_prompt_tokens_cache"), "computed": s.get("n_prompt_tokens_processed"),
                "generated": first.get("n_decoded")}
    return {k: v for k, v in out.items() if v is not None}


def slots_summary(slots: list[dict]) -> str:
    """'slot 3: 12 of 8192 tokens in KV cache · 3 unused'; a slot at work: 'slot 0 busy: 1234 tokens (1100 reused,
    134 computed), 56 generated'."""
    used = [s for s in slots if "kv_tokens" in s]
    parts = []
    for s in used:
        if s.get("processing"):
            counts = ", ".join(f"{s[k]} {k}" for k in ("reused", "computed") if s.get(k) is not None)
            parts.append(f"slot {s.get('id')} busy: {s['kv_tokens']} tokens" + (f" ({counts})" if counts else "")
                         + (f", {s['generated']} generated" if s.get("generated") is not None else ""))
        else:
            parts.append(f"slot {s.get('id')}: {s['kv_tokens']} of {s.get('n_ctx')} tokens in KV cache")
    unused = len(slots) - len(used)
    if unused:
        parts.append(f"{unused} unused" if used else f"{unused} slots, none used yet")
    return " · ".join(parts) or "no slot"


def _slot_action(contract: ServerContract, endpoint: str, answer: dict) -> None:
    """POST /slots/<id>?action=save|restore|erase: what was done to that slot's KV cache."""
    query = endpoint.partition("?")[2]
    action = next((v for k, _, v in (p.partition("=") for p in query.split("&")) if k == "action"), None)
    contract.slot_action = action
    count = next((answer[k] for k in ("n_erased", "n_saved", "n_restored") if isinstance(answer.get(k), int)), None)
    contract.tokens = count
    slot = SLOT_ACTION.fullmatch(endpoint.split("?")[0]).group(1)
    file = f" ({answer['filename']})" if answer.get("filename") else ""
    contract.summary = f"slot {slot} {action or '?'}" + (f": {count} tokens" if count is not None else "") + file


#### [embeddings] ####
def _embeddings(contract: ServerContract, body: dict, answer, response: bytes | None) -> bytes | None:
    """Inputs, tokens and size of the vectors; the stored answer keeps everything but the vectors themselves
    (each one: '<4096 floats>'), which can weigh megabytes and say nothing a reader can use."""
    text = body.get("input", body.get("content"))
    contract.inputs = len(text) if isinstance(text, list) and not all(isinstance(t, int) for t in text) else 1 if text else None
    if isinstance(answer, dict):  # OpenAI form: {data: [{embedding}], usage, model}
        items = [d for d in answer.get("data") or [] if isinstance(d, dict)]
        contract.tokens = (answer.get("usage") or {}).get("prompt_tokens")
        contract.model = answer.get("model") or contract.model
    elif isinstance(answer, list):  # native form: [{index, embedding: [[...]] or [...]}]
        items = [d for d in answer if isinstance(d, dict)]
        counts = [d.get("tokens_evaluated") for d in items if isinstance(d.get("tokens_evaluated"), int)]
        contract.tokens = sum(counts) if counts else None
    else:
        return response
    first = next((d.get("embedding") for d in items if d.get("embedding") is not None), None)
    while isinstance(first, list) and first and isinstance(first[0], list):  # one vector per token (no pooling)
        first = first[0]
    contract.dimensions = len(first) if isinstance(first, list) else None
    for d in items:
        d["embedding"] = _cut(d.get("embedding"))
    contract.summary = " · ".join(filter(None, (
        f"{contract.inputs} input{'s' if contract.inputs != 1 else ''}" if contract.inputs else None,
        f"{contract.tokens} tokens" if contract.tokens is not None else None,
        f"{contract.dimensions} dimensions" if contract.dimensions else None)))
    return json.dumps(answer).encode()


def _cut(vector) -> str:
    """A vector replaced by what it is: '<4096 floats>', '<12 × 4096 floats>', '<base64, 16384 characters>'."""
    if isinstance(vector, str):
        return f"<base64, {len(vector)} characters>"
    if isinstance(vector, list) and vector and isinstance(vector[0], list):
        return f"<{len(vector)} × {len(vector[0])} floats>"
    return f"<{len(vector) if isinstance(vector, list) else 0} floats>"


#### [integration] ####
from ...contract.integration_contract import Integration  # noqa: E402
from ..llm.llama import CHECKED  # noqa: E402  (checked with the calls: same server, same build)

INTEGRATION = Integration(
    id="llamacpp_server", name="llama.cpp server", category="server", status="done",
    summary="llama-server's other routes: slots (KV cache), embeddings, tokenize.",
    captures=(
        "Slots: tokens in KV cache",
        "Embeddings, tokenize",
        "Slot save, restore, erase",
    ),
    connect=(
        "Nothing more (:{reverse_port})",
        "`--embeddings`, `--slot-save-path`",
    ),
    limits=(
        "Idle slot: what it holds",
        "`/props`, `/health`: not kept",
    ),
    code=("parsers/server/llama.py", "capture/mitm/server.py"),
    checked=CHECKED, seen=("server", "llamacpp"), version="llamacpp", logo="llamacpp.svg",
)
