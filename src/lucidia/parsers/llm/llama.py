# llama-server parser (OpenAI-compatible format): same usage/stream constraints as Mistral, see _openai_compat.py.
# The calls come through the reverse listener (it only forwards to llama-server). llama-server adds `timings` to the
# last response object, streamed or not, whatever stream_options says: its own count of the KV cache of the slot, and
# how long it read the prompt and generated. Its /props says what the call cannot: the context of a slot (n_ctx) and
# the model file with its quantization.
# Two parsers: the chat completions (messages), and the text completions (a prompt to continue: its own /completion,
# /completions and /infill, and the OpenAI-style /v1/completions), with the same timings. Its other routes (slots,
# embeddings, tokenize): parsers/server/llama.py.
import json
import os
import re
import time
import urllib.request
from dataclasses import replace
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path, PurePath

from mitmproxy.http import HTTPFlow

from ... import clients
from ..local_server import LLAMACPP, local_server
from ...contract.cache_contract import CacheDetail, CacheMemory, CacheRule
from ...modelfiles import gguf
from ...contract.context_contract import ContextSnapshot
from ...contract.llm_contract import LLMContract
from ._openai_compat import _block, load_json, new_tool_results, read_response

ENDPOINTS = ("/v1/chat/completions", "/chat/completions")
# Text completions, by path: the api_format of the record. /infill (code fill-in) answers like /completion.
COMPLETION_ENDPOINTS = {"/completion": "llama_completion", "/completions": "llama_completion",
                        "/infill": "llama_completion", "/v1/completions": "openai_completion"}
NAME = "llama.cpp"  # how the pages name this provider (VENDOR_NAMES)
PROPS_TTL = 60.0  # seconds a /props answer is kept: a restarted server (another -c, another model) is seen within a minute
_props: dict[str, tuple[float, dict]] = {}

# The llama-server build this parser was last checked against (its responses say it: system_fingerprint "b11046-…"),
# and when. A newer build seen on the wire is flagged (analysis/versions.py): check the parser, then raise this.
# Text completions, slots, embeddings and tokenize were added on 2026-11-02, read in the b11030 sources
# (tools/server: server.cpp routes, server-task.cpp answers, server-context.cpp slots) and on a b11011 server.
CHECKED = {"version": "b11046", "on": "2026-10-28",
           "what": "chat completions, streamed or not, and their timings (text completions, slots, embeddings and "
                   "tokenize added on 2026-11-02 from the b11030 sources and a b11011 server)"}


#### [cache_rule] ####
# How llama-server reuses an earlier call (contract/cache_contract.py, applied by analysis/cache.py). A slot keeps in its
# KV cache everything a call read and generated; the next call takes back the longest start it shares with it
# (timings.cache_n) and computes the rest (prompt_n). Nothing is reported as written. Read in the sources of
# 2026-09-18 (tools/server/server-context.cpp).
# Models whose memory cannot be cut back at any token (recurrent or hybrid layers), or that only keep a sliding window
# of attention (without --swa-full), resume only at a checkpoint the server saved: at the start of user messages, and
# 4 tokens (then 4 + n_ubatch) before the end of each prompt. So a call that continues the previous one takes back
# that prompt minus 4 tokens. /props does not give the architecture: these families are told by the model's name.
PREFIX_RULE = CacheRule(
    id="prefix", name="longest shared start", stops="token", keeps="all", source="the provider",
    explain="The server keeps in the slot everything a call read and wrote. The next call takes back the longest start "
            "it shares with it, to the token, and computes the rest.")
CHECKPOINT_RULE = CacheRule(
    id="checkpoints", name="checkpoints only", stops="checkpoint", keeps="all", behind=4,
    explain="This model cannot cut its memory back at any token (recurrent or hybrid layers, or a sliding window): the "
            "server saves checkpoints, at the start of user messages and 4 tokens before the end of each prompt, and a "
            "later call resumes at the last one it shares. It takes back a little less than the shared start.")
CHECKPOINT_MODELS = re.compile(
    r"qwen3[._-]?5|qwen3[._-]?next|mamba|jamba|rwkv|falcon[._-]?h1|granite[._-]?4(?:[._-]0)?[._-]h|lfm[._-]?2|"
    r"nemotron[._-]?h|plamo[._-]?2|kimi[._-]?linear|minimax[._-]?(?:text[._-]?)?01|"      # recurrent or hybrid layers
    r"gemma[._-]?[34]|gpt[._-]?oss|command[._-]?a|cohere2|llama[._-]?4", re.I)              # sliding window of attention


def cache_rule(call: dict) -> CacheRule:
    """From the model file when it can be read: checkpoints when some layers keep a recurrent state or a sliding
    window, the longest shared start when all are attention layers. Without the file: by the model's name (families
    listed above)."""
    shape = model_structure(call)
    if shape and shape.layers:
        if shape.recurrent:
            return replace(CHECKPOINT_RULE, source=f"model file: {shape.recurrent} of its {shape.layers} layers keep a recurrent state")
        if shape.window:
            return replace(CHECKPOINT_RULE, source=f"model file: {shape.window} of its {shape.layers} layers keep a sliding "
                                                   f"window (unless the server runs with --swa-full)")
        return replace(PREFIX_RULE, source="model file: attention layers only")
    found = CHECKPOINT_MODELS.search(f"{call.get('model') or ''} {call.get('model_detail') or ''}")
    if found:
        return replace(CHECKPOINT_RULE, source=f"model family {found.group(0)!r}: its memory cannot be cut back at any token")
    return PREFIX_RULE


#### [cache_detail] ####
# What the model of a call keeps during inference, layer by layer, read from its model file (modelfiles/gguf.py). The
# storage type of the KV cache is a launch option (--cache-type-k/-v) the server does not report: its default is
# assumed until the server log is read. The recurrent state is always f32 (src/llama-model.cpp: recurrent_type_r/_s).
KV_DTYPE_SOURCE = "assumed: the server's default, set at launch with --cache-type-k and --cache-type-v"


def cache_detail(call: dict) -> CacheDetail | None:
    path = model_file(call)
    shape = gguf.structure(path) if path else None
    if not shape or not shape.layers:
        return None
    memories = []
    if shape.attention:
        memories.append(CacheMemory("kv", shape.attention, bytes_per_token=gguf.kv_bytes(shape.kv_values_per_token),
                                    dtype=gguf.KV_DEFAULT, dtype_source=KV_DTYPE_SOURCE))
    if shape.window:
        memories.append(CacheMemory("window", shape.window, bytes_per_token=gguf.kv_bytes(shape.window_values_per_token),
                                    window=shape.window_tokens, dtype=gguf.KV_DEFAULT, dtype_source=KV_DTYPE_SOURCE))
    if shape.recurrent:
        memories.append(CacheMemory("state", shape.recurrent, bytes_fixed=shape.state_bytes, dtype="f32",
                                    dtype_source="fixed by the server"))
    return CacheDetail(layers=shape.layers, memories=tuple(memories), architecture=shape.architecture,
                       source=f"header of the model file ({PurePath(path).name})", unknown=shape.unknown)


#### [prompt_layout] ####
# The prompt of a call as the model read it, in tokens. The server renders the request with its chat template
# (/apply-template: the same parsing as a chat completion) and cuts it into tokens (/tokenize, with the text of
# each). Its parts, the template's opening (system prompt, tools) then each message, are placed by finding the text
# of each message in the rendered prompt, in order: a part starts where its text starts, so the role markers of the
# template stay with the part before. Marks, with the text on each side:
#   cache      where the reuse stopped: the tokens the server reports as taken back (timings.cache_n), exact
#   checkpoint for a model that resumes only at checkpoints, where the server saved one while reading this prompt,
#              from its rules (tools/server/server-context.cpp, 2026-09-18): at the start of the last user message,
#              and at the start of an earlier one CHECKPOINT_MIN_STEP tokens or more past the previous checkpoint,
#              then 4 + n_ubatch and 4 tokens before the end. Only past the reuse: what was taken back is not read again
N_UBATCH = 512                # llama.cpp's default micro-batch (common.h), a launch option the server does not report
CHECKPOINT_MIN_STEP = 8192    # llama.cpp's default --checkpoint-min-step
EXCERPT = 12                  # tokens of text shown on each side of a mark
LAYOUT_TIMEOUT = 10.0         # seconds, each of the two requests


def read_prompt(base: str, body: dict) -> list[bytes] | None:
    """The tokens of the prompt the server builds from this request body, as the bytes of each. None when the server
    does not answer, or the request is not a chat (no messages). Asked directly, never through a proxy."""
    if not isinstance(body.get("messages"), list):
        return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def post(path: str, data: dict) -> dict:
        request = urllib.request.Request(f"{base}{path}", data=json.dumps(data).encode(),
                                         headers={"Content-Type": "application/json"})
        with opener.open(request, timeout=LAYOUT_TIMEOUT) as r:
            return json.load(r)

    try:
        prompt = post("/apply-template", body).get("prompt")
        if not isinstance(prompt, str):
            return None
        # add_special as a chat completion tokenizes its prompt (a BOS token when the model wants one)
        tokens = post("/tokenize", {"content": prompt, "add_special": True, "with_pieces": True}).get("tokens") or []
    except (OSError, ValueError):
        return None
    return [bytes(p) if isinstance(p := t.get("piece"), list) else str(p).encode() for t in tokens if isinstance(t, dict)]


def prompt_layout(pieces: list[bytes], body: dict, read: int, rule: CacheRule) -> dict:
    """Parts, marks and size of a prompt (see above). `read`: the tokens the call took back from the cache."""
    prompt = b"".join(pieces)
    starts, at = [], 0
    for p in pieces:
        starts.append(at)
        at += len(p)
    token_at = lambda offset: max(0, _bisect(starts, offset))  # noqa: E731  (the token holding that byte)
    n = len(pieces)
    parts, cursor = [], 0
    messages = [m for m in body.get("messages") or [] if isinstance(m, dict)]
    for i, m in enumerate(messages):
        head = _message_text(m)[:80].encode()
        found = prompt.find(head, cursor) if head else -1
        if found < 0:
            continue  # not found (a message the template leaves out or rewrites): it stays in the part before
        parts.append({"label": m.get("role") or "?", "message": i, "start": token_at(found)})
        cursor = found + len(head)
    opening = "tools and template" if body.get("tools") else "template"
    if not parts or parts[0]["start"] > 0:
        parts.insert(0, {"label": opening, "message": None, "start": 0})
    for part, after in zip(parts, parts[1:] + [{"start": n}]):
        part["end"] = after["start"]
    parts = [p for p in parts if p["end"] > p["start"]]

    def excerpt(position: int) -> dict:
        text = lambda a, b: b"".join(pieces[max(a, 0):min(b, n)]).decode("utf-8", errors="replace")  # noqa: E731
        return {"before": text(position - EXCERPT, position), "after": text(position, position + EXCERPT)}

    marks = []
    if read:
        marks.append({"at": read, "kind": "cache", "certain": True, **excerpt(read)})
    if rule.stops == "checkpoint":
        user_starts = [p["start"] for p in parts if p["label"] == "user"]
        last = read
        for i, s in enumerate(user_starts):
            if s > read and (i == len(user_starts) - 1 or s > last + CHECKPOINT_MIN_STEP):
                marks.append({"at": s, "kind": "checkpoint", "certain": False, "why": "start of a user message", **excerpt(s)})
                last = s
        for back in (4 + N_UBATCH, 4):
            if n - back > max(read, 0):
                marks.append({"at": n - back, "kind": "checkpoint", "certain": False,
                              "why": f"{back} tokens before the end of the prompt", **excerpt(n - back)})
    return {"tokens": n, "parts": parts, "marks": sorted(marks, key=lambda m: m["at"]),
            "checkpoint_rules": {"n_ubatch": N_UBATCH, "min_step": CHECKPOINT_MIN_STEP} if rule.stops == "checkpoint" else None}


def _bisect(starts: list[int], offset: int) -> int:
    lo, hi = 0, len(starts)
    while lo < hi:
        mid = (lo + hi) // 2
        if starts[mid] <= offset:
            lo = mid + 1
        else:
            hi = mid
    return lo - 1


def _message_text(m: dict) -> str:
    """The first words of a message as the template writes them: its text, else the name of the first tool it calls."""
    content = m.get("content")
    if isinstance(content, list):
        content = "".join(p.get("text") or "" for p in content if isinstance(p, dict))
    if isinstance(content, str) and content.strip():
        return content.strip()
    calls = m.get("tool_calls") or []
    first = calls[0] if calls and isinstance(calls[0], dict) else {}
    return ((first.get("function") or {}).get("name") or "").strip()


def model_structure(call: dict) -> gguf.Structure | None:
    path = model_file(call)
    return gguf.structure(path) if path else None


def model_file(call: dict) -> str | None:
    """The model file of a call: the path the server gave (/props), else its file name looked up in the folder where
    the server keeps the models it downloads (calls recorded before the path was kept)."""
    if call.get("model_file"):
        return call["model_file"]
    name = next((p for p in (call.get("model_detail") or "").split(", ") if p.endswith(".gguf")), None)
    return _find(name) if name else None


@lru_cache(maxsize=64)
def _find(name: str) -> str | None:
    """A model file by name in llama.cpp's download folder (common/hf-cache.cpp: the first of these variables that is
    set). Several copies: the newest."""
    home = Path.home()
    for var, sub in (("LLAMA_CACHE", ""), ("HF_HUB_CACHE", ""), ("HUGGINGFACE_HUB_CACHE", ""), ("HF_HOME", "hub"),
                     ("XDG_CACHE_HOME", "huggingface/hub")):
        if os.environ.get(var):
            root = Path(os.environ[var]) / sub
            break
    else:
        root = home / ".cache" / "huggingface" / "hub"
    found = [p for p in [root / name, *root.glob(f"*/snapshots/*/{name}")] if p.exists()]
    return str(max(found, key=lambda p: p.stat().st_mtime)) if found else None


def on_reverse(flow: HTTPFlow, paths) -> bool:
    """A response seen on llama-server's reverse listener (not Ollama's: parsers/local_server.py), for one of `paths`."""
    return (flow.response is not None and local_server(flow) == LLAMACPP
            and flow.request.path.split("?")[0] in paths)


#### [LlamaParser] ####
class LlamaParser:
    def matches(self, flow: HTTPFlow) -> bool:
        """Chat completions seen on the reverse listener (text completions: LlamaCompletionParser)."""
        return on_reverse(flow, ENDPOINTS)

    def parse(self, flow: HTTPFlow) -> LLMContract:
        is_sse = "text/event-stream" in flow.response.headers.get("content-type", "")
        data, tools = read_response(flow.response.get_text(), is_sse)
        body = load_json(flow.request.get_content())
        messages = body.get("messages") if isinstance(body.get("messages"), list) else None
        return _contract(flow, "openai_chat", body, data, is_sse, tools, messages)


#### [LlamaCompletionParser] ####
class LlamaCompletionParser:
    def matches(self, flow: HTTPFlow) -> bool:
        """Text completions seen on the reverse listener: a prompt to continue, no messages."""
        return on_reverse(flow, COMPLETION_ENDPOINTS)

    def parse(self, flow: HTTPFlow) -> LLMContract:
        is_sse = "text/event-stream" in flow.response.headers.get("content-type", "")
        data = read_completion(flow.response.get_text(), is_sse)
        api_format = COMPLETION_ENDPOINTS[flow.request.path.split("?")[0]]
        return _contract(flow, api_format, load_json(flow.request.get_content()), data, is_sse, [], None)


#### [contract] ####
def _contract(flow: HTTPFlow, api_format: str, body: dict, data: dict, is_sse: bool, tools: list[dict],
              messages: list | None) -> LLMContract:
    """The record of one call, chat or text completion. `data`: the response as one object (a stream folded)."""
    req, resp = flow.request, flow.response
    usage, timings = data.get("usage") or {}, data.get("timings") or {}
    links = clients.wire_fields(req.path, {k.lower(): v for k, v in req.headers.items()}, body, {} if is_sse else data)
    # timings: prompt_n tokens computed on this call, cache_n reused from the KV cache of the slot. Without them
    # (an error, an older server): usage, where prompt_tokens counts both and cached_tokens the reused part.
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    prompt = usage.get("prompt_tokens")
    model = data.get("model") or body.get("model")
    props = _model_props(server_props(base_url(flow)), model) if resp.status_code < 400 else {}

    return LLMContract(
        vendor="llamacpp",
        api_format=api_format,
        raw_ref=flow.id,
        http_method=req.method,
        endpoint=req.path,
        status_code=resp.status_code,
        streamed=is_sse,
        request_bytes=len(req.raw_content or b""),
        response_bytes=len(resp.raw_content or b""),
        started_at=datetime.fromtimestamp(req.timestamp_start, tz=timezone.utc),
        latency_ms=round((resp.timestamp_end - req.timestamp_start) * 1000) if resp.timestamp_end else None,
        prefill_ms=_ms(timings.get("prompt_ms")),
        generation_ms=_ms(timings.get("predicted_ms")),
        **links,
        request_id=data.get("id"),
        client_request_id=req.headers.get("x-client-request-id"),
        tool_use_ids=[t["id"] for t in tools if t["id"]],
        tool_result_ids=new_tool_results(messages or []),
        model=model,
        model_detail=props.get("detail"),
        model_file=props.get("file"),
        context_window=props.get("n_ctx"),
        tokens_in=timings.get("prompt_n", prompt - (cached or 0) if prompt is not None else None),
        tokens_out=usage.get("completion_tokens", timings.get("predicted_n", data.get("tokens_predicted"))),
        cache_read_tokens=timings.get("cache_n", cached),
        message_count=len(messages) if messages is not None else None,
        tool_calls=[t["name"] for t in tools],
    )


def base_url(flow: HTTPFlow) -> str:
    """The local server a reverse flow went to: scheme://host:port."""
    return f"{flow.request.scheme}://{flow.request.host}:{flow.request.port}"


#### [read_completion] ####
def read_completion(text: str | None, streamed: bool) -> dict:
    """A text completion's response as one object, the generated text in `content`. Native answer ({content,
    timings, model, tokens_predicted...}) or OpenAI one (choices[0].text, usage); a stream is folded the same way
    (the text of every chunk, the other fields from the chunks that carry them: timings come in the last one).
    Several prompts in one request (a list of answers): their texts one after the other, their counts added."""
    if streamed:
        data, content = {}, ""
        for line in (text or "").splitlines():
            if line.startswith("data:"):
                chunk = load_json(line[5:])  # "[DONE]": skipped
                content += _completion_text(chunk)
                data.update({k: v for k, v in chunk.items() if k not in ("content", "choices") and v is not None})
        return {**data, "content": content}
    try:
        parsed = json.loads(text or "{}")
    except ValueError:
        return {}
    items = [i for i in (parsed if isinstance(parsed, list) else [parsed]) if isinstance(i, dict)]
    if not items:
        return {}
    data = {**items[0], "content": "\n\n".join(_completion_text(i) for i in items)}
    if len(items) > 1:
        keys = ("prompt_n", "cache_n", "predicted_n", "prompt_ms", "predicted_ms")
        data["timings"] = {k: sum((i.get("timings") or {}).get(k) or 0 for i in items) for k in keys}
        data["tokens_predicted"] = sum(i.get("tokens_predicted") or 0 for i in items)
    return data


def _completion_text(item: dict) -> str:
    """The text of one answer or chunk: native `content`, or OpenAI `choices[0].text`."""
    if isinstance(item.get("content"), str):
        return item["content"]
    choices = item.get("choices")
    first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    return first["text"] if isinstance(first.get("text"), str) else ""


#### [completion readers] ####
def completion_context(body: dict) -> ContextSnapshot | None:
    """A text completion's request as context: its prompt as one block (no system, no tools). /infill: the code
    before the cursor, a <fill here> mark, the code after it."""
    prompt = body.get("prompt")
    if isinstance(prompt, list):  # token ids, or several prompts
        prompt = (f"<{len(prompt)} token ids>" if all(isinstance(p, int) for p in prompt)
                  else "\n\n".join(p if isinstance(p, str) else f"<{len(p)} token ids>" if isinstance(p, list) else str(p)
                                   for p in prompt))
    if "input_prefix" in body or "input_suffix" in body:
        prompt = f"{body.get('input_prefix') or ''}<fill here>{body.get('input_suffix') or ''}{prompt or ''}"
    if not isinstance(prompt, str):
        return None
    block = _block("messages", 0, {"role": "user", "content": prompt}, "prompt")
    return ContextSnapshot(system=[], tools=[], messages=[block])


#### [server_props] ####
def server_props(base: str) -> dict:
    """llama-server's /props, read again at most every PROPS_TTL seconds; {} when it does not answer (within 1 s).
    Asked directly, never through a proxy of the environment."""
    now = time.monotonic()
    hit = _props.get(base)
    if hit and now - hit[0] < PROPS_TTL:
        return hit[1]
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"{base}/props", timeout=1) as r:
            data = json.load(r)
    except (OSError, ValueError):
        data = {}
    _props[base] = (now, data if isinstance(data, dict) else {})
    return _props[base][1]


def _model_props(props: dict, model: str | None) -> dict:
    """What /props says of the model that answered: the context of one slot (what one request can hold), and the
    quantization with the model file. {} when /props names another model (a server that switches models)."""
    alias = props.get("model_alias")
    if not props or (alias and model and alias != model):
        return {}
    n_ctx = (props.get("default_generation_settings") or {}).get("n_ctx")
    path = props["model_path"] if isinstance(props.get("model_path"), str) else None
    detail = ", ".join(v for v in (props.get("model_ftype"), PurePath(path).name if path else None) if v) or None
    return {"n_ctx": n_ctx if isinstance(n_ctx, int) else None, "detail": detail, "file": path}


def _ms(value) -> int | None:
    return round(value) if isinstance(value, (int, float)) else None


#### [integration] ####
from ...contract.integration_contract import Integration  # noqa: E402  (the card reads CHECKED above)

INTEGRATION = Integration(
    id="llamacpp", name=NAME, category="provider", status="done",
    summary="Local llama-server: chat and text completions, through the reverse proxy.",
    captures=(
        "Chat and text completions",
        "Tokens computed, reused",
        "Cache: shared start, checkpoints",
        "Model layers (file header)",
        "Prompt in tokens",
        "Prefill and generation speed",
    ),
    connect=(
        "llama-server on :{local_target_port}",
        "Client on `http://127.0.0.1:{reverse_port}`",
    ),
    limits=(
        "No price",
        "No cache write",
        "KV cache type: f16 assumed",
        "Checkpoints: inferred",
        "Request as sent: not shown",
    ),
    code=("parsers/llm/llama.py", "parsers/llm/_openai_compat.py", "modelfiles/gguf.py"),
    checked=CHECKED, seen=("provider", "llamacpp"), version="llamacpp", logo="llamacpp.svg",
    # the build its most recent response names (system_fingerprint "b11046-60081bb2b")
    version_from={"calls": "llamacpp", "response_pattern": r'"system_fingerprint"\s*:\s*"(b\d+)'},
)
