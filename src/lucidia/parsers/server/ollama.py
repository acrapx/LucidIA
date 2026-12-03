# Ollama's routes that are not a call to the model, seen on its own reverse listener: the models in memory
# (GET /api/ps), the models it has (GET /api/tags, GET /v1/models), a model's metadata (POST /api/show), its version
# (GET /api/version), embeddings (/api/embed, /api/embeddings, /v1/embeddings), and the actions on its models (pull,
# push, create, copy, delete). Answers read in tests/fixtures/ollama/ (ps, show, version) and on a 0.40.14 server.
#
# A model in memory, as /api/ps shows it: name, size (bytes it takes, all memories), size_vram (of those, on the GPU),
# context_length (the context it was loaded with: the size of its KV cache, not the model's maximum), expires_at (when
# it is unloaded if no call comes), details (parameter_size, quantization_level), runner. Ollama reports no slot and
# no token held in cache: this is all it says of its memory.
import json
from datetime import datetime, timezone

from mitmproxy.http import HTTPFlow

from ...contract.server_contract import ServerContract
from ..llm._openai_compat import load_json
from ..llm.ollama import CHECKED
from ..local_server import OLLAMA, local_server
from .llama import _cut

ROUTES = {"/api/ps": "loaded", "/api/tags": "models", "/v1/models": "models", "/api/show": "show",
          "/api/version": "version", "/api/embed": "embeddings", "/api/embeddings": "embeddings",
          "/v1/embeddings": "embeddings", "/api/pull": "model_action", "/api/push": "model_action",
          "/api/create": "model_action", "/api/copy": "model_action", "/api/delete": "model_action"}


def route_of(path: str) -> str | None:
    """The route of a request path, None for one LucidIA does not keep."""
    return ROUTES.get(path.split("?")[0])


#### [OllamaServerParser] ####
class OllamaServerParser:
    def matches(self, flow: HTTPFlow) -> bool:
        return (flow.response is not None and local_server(flow) == OLLAMA
                and route_of(flow.request.path) is not None)

    def parse(self, flow: HTTPFlow) -> tuple[ServerContract, bytes | None]:
        """The record, and the response body to keep (embeddings: the vectors cut out)."""
        req, resp = flow.request, flow.response
        return build(route_of(req.path), req.method, req.path, resp.status_code, req.get_content(strict=False),
                     resp.get_content(strict=False), datetime.fromtimestamp(req.timestamp_start, tz=timezone.utc),
                     round((resp.timestamp_end - req.timestamp_start) * 1000) if resp.timestamp_end else None,
                     flow.id, len(req.raw_content or b""), len(resp.raw_content or b""))


#### [build] ####
def build(route: str, method: str, endpoint: str, status: int, request: bytes | None, response: bytes | None,
          started_at: datetime, latency_ms: int | None, raw_ref: str, request_bytes: int, response_bytes: int,
          origin: str = "client", after_call: str | None = None) -> tuple[ServerContract, bytes | None]:
    """One record from a request and its answer, whoever asked (a client through the proxy, or LucidIA)."""
    body = load_json(request)
    answer = _json(response, last_line=route == "model_action")  # pull, push, create: NDJSON progress lines
    contract = ServerContract(
        vendor=OLLAMA, route=route, raw_ref=raw_ref, http_method=method, endpoint=endpoint, status_code=status,
        request_bytes=request_bytes, response_bytes=response_bytes, started_at=started_at, latency_ms=latency_ms,
        origin=origin, after_call=after_call, model=body.get("model") or body.get("name") or body.get("source"),
    )
    if status >= 400:
        error = answer.get("error") if isinstance(answer, dict) else None
        contract.summary = f"error {status}" + (f": {error}" if isinstance(error, str) else "")
        return contract, response
    answer = answer if isinstance(answer, dict) else {}
    if route == "loaded":
        contract.loaded = [read_loaded(m) for m in answer.get("models") or [] if isinstance(m, dict)]
        contract.model = contract.loaded[0]["name"] if len(contract.loaded) == 1 else None
        contract.summary = loaded_summary(contract.loaded)
    elif route == "models":
        listed = answer.get("models") if "models" in answer else answer.get("data")
        contract.models = len(listed) if isinstance(listed, list) else None
        size = sum(m.get("size") or 0 for m in listed or [] if isinstance(m, dict))
        contract.summary = f"{contract.models} models" + (f", {_gib(size)}" if size else "") if contract.models is not None else None
    elif route == "show":
        contract.summary = show_summary(answer)
    elif route == "version":
        contract.version = answer.get("version")
        contract.summary = f"Ollama {contract.version}" if contract.version else None
    elif route == "embeddings":
        response = _embeddings(contract, body, answer, response)
    elif route == "model_action":
        action = endpoint.split("?")[0].rsplit("/", 1)[-1]
        target = body.get("destination") if action == "copy" else contract.model
        contract.summary = " ".join(filter(None, (action, target))) + (f": {answer['status']}" if answer.get("status") else "")
    return contract, response


#### [loaded] ####
def read_loaded(m: dict) -> dict:
    """One model in memory: what /api/ps says of it."""
    details = m.get("details") or {}
    out = {"name": m.get("name") or m.get("model"), "context_length": m.get("context_length"), "size": m.get("size"),
           "size_vram": m.get("size_vram"), "expires_at": m.get("expires_at"), "runner": m.get("runner"),
           "parameter_size": details.get("parameter_size"), "quantization": details.get("quantization_level")}
    return {k: v for k, v in out.items() if v not in (None, "")}


def loaded_summary(loaded: list[dict]) -> str:
    """'gemma4:latest: context 4096 · 3.0 GiB, all on the GPU · unloaded at 09:36'; none: 'no model in memory'."""
    parts = []
    for m in loaded:
        size, vram = m.get("size"), m.get("size_vram")
        where = None
        if size:
            share = (vram or 0) / size
            where = "all on the GPU" if share >= 0.999 else "on the CPU" if not vram else f"{share:.0%} on the GPU"
        until = _clock(m.get("expires_at"))
        parts.append(f"{m.get('name')}: " + " · ".join(filter(None, (
            m.get("context_length") and f"context {m['context_length']}",
            size and f"{_gib(size)}, {where}", until and f"unloaded at {until}"))))
    return " | ".join(parts) or "no model in memory"


def show_summary(answer: dict) -> str | None:
    """'gemma4 · 8.0B Q4_K_M · up to 131072 tokens · completion, vision, tools'."""
    details = answer.get("details") or {}
    info = answer.get("model_info") or {}
    arch = info.get("general.architecture")
    window = info.get(f"{arch}.context_length") if arch else None
    return " · ".join(filter(None, (
        details.get("family"), " ".join(filter(None, (details.get("parameter_size"), details.get("quantization_level")))),
        window and f"up to {window} tokens", ", ".join(answer.get("capabilities") or [])))) or None


#### [embeddings] ####
def _embeddings(contract: ServerContract, body: dict, answer: dict, response: bytes | None) -> bytes | None:
    """Inputs, tokens and size of the vectors; the stored answer keeps everything but the vectors themselves."""
    text = body.get("input", body.get("prompt"))
    contract.inputs = len(text) if isinstance(text, list) else 1 if text else None
    if "data" in answer:  # /v1/embeddings: the OpenAI form
        vectors = [d.get("embedding") for d in answer["data"] if isinstance(d, dict)]
        contract.tokens = (answer.get("usage") or {}).get("prompt_tokens")
        for d in answer["data"]:
            if isinstance(d, dict):
                d["embedding"] = _cut(d.get("embedding"))
    elif "embeddings" in answer:  # /api/embed
        vectors = answer["embeddings"] if isinstance(answer["embeddings"], list) else []
        contract.tokens = answer.get("prompt_eval_count")
        answer["embeddings"] = [_cut(v) for v in vectors]
    elif "embedding" in answer:  # /api/embeddings, the older route: one vector
        vectors = [answer["embedding"]]
        answer["embedding"] = _cut(answer["embedding"])
    else:
        return response
    contract.model = answer.get("model") or contract.model
    first = next((v for v in vectors if isinstance(v, list)), None)
    contract.dimensions = len(first) if first else None
    contract.summary = " · ".join(filter(None, (
        f"{contract.inputs} input{'s' if contract.inputs != 1 else ''}" if contract.inputs else None,
        f"{contract.tokens} tokens" if contract.tokens is not None else None,
        f"{contract.dimensions} dimensions" if contract.dimensions else None)))
    return json.dumps(answer).encode()


#### [helpers] ####
def _json(raw: bytes | None, last_line: bool = False):
    """The answer as JSON; for NDJSON (last_line), its last object."""
    text = (raw or b"").decode("utf-8", errors="replace").strip()
    if last_line and "\n" in text:
        text = text.rsplit("\n", 1)[-1]
    try:
        return json.loads(text or "null")
    except ValueError:
        return None


def _gib(n: int) -> str:
    return f"{n / 2**30:.1f} GiB"


def _clock(stamp: str | None) -> str | None:
    """'2026-11-05T09:36:13.521030673+01:00' -> '09:36', local time (Ollama writes nanoseconds: cut to micro)."""
    if not stamp:
        return None
    try:
        head, _, rest = stamp.partition(".")
        tz = rest[next((i for i, c in enumerate(rest) if c in "+-Z"), len(rest)):] if rest else ""
        return datetime.fromisoformat(head + tz.replace("Z", "+00:00")).astimezone().strftime("%H:%M")
    except ValueError:
        return None


#### [integration] ####
from ...contract.integration_contract import Integration  # noqa: E402

INTEGRATION = Integration(
    id="ollama_server", name="Ollama server", category="server", status="done",
    summary="Ollama's other routes: models in memory (context, VRAM), models, embeddings, version.",
    captures=(
        "Models in memory, GPU share",
        "Models, embeddings, version",
        "Pull, push, create, delete",
    ),
    connect=("Nothing more (:{ollama_port})",),
    limits=(
        "No cached tokens",
        "Version: once per proxy run",
    ),
    code=("parsers/server/ollama.py", "capture/mitm/server.py"),
    checked=CHECKED, seen=("server", OLLAMA), version="ollama", logo="ollama.png",
)
