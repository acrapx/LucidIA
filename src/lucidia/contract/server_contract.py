import uuid
from dataclasses import dataclass, field
from datetime import datetime


#### [ServerContract] ####
@dataclass
class ServerContract:
    """One request to a model server that is not a call to the model: the state of its slots (their KV cache) or of
    its loaded models, an embedding, a tokenization, the server's version. Seen on the reverse listener (sent by a
    client), or asked by LucidIA itself after each call (llama-server: its slots; Ollama: its loaded models). Stored
    as events of kind "server"."""

    # --- Source ---
    vendor: str                                   # "llamacpp" | "ollama"
    route: str                                    # llama-server: "slots" | "slot_action" | "tokenize" | "detokenize"
                                                  # | "prompt" (LucidIA: the prompt of a call, in tokens)
                                                  # Ollama: "loaded" (/api/ps) | "models" | "show" | "version" | "model_action"
                                                  # both: "embeddings"
    raw_ref: str                                  # id of the raw request and response stored apart (raw_flows)

    # --- HTTP ---
    http_method: str
    endpoint: str                                 # request path, query string included
    status_code: int
    request_bytes: int
    response_bytes: int                           # as received (embeddings: before the vectors are cut out of the copy)
    started_at: datetime
    latency_ms: int | None = None

    # --- Who asked ---
    origin: str = "client"                        # "client" (through the proxy) | "lucidia" (read by LucidIA after a call)
    after_call: str | None = None                 # origin lucidia: raw_ref of the call this reading follows

    # --- What it says ---
    model: str | None = None
    summary: str | None = None                    # one line, for the table
    tokens: int | None = None                     # embeddings: tokens read; tokenize: tokens returned; detokenize: tokens sent
    inputs: int | None = None                     # embeddings: texts embedded
    dimensions: int | None = None                 # embeddings: size of one vector
    slots: list[dict] = field(default_factory=list)  # slots: one dict per slot, see parsers/server/llama.py
    slot_action: str | None = None                # slot_action: save | restore | erase
    layout: dict | None = None                    # prompt: its parts and marks in tokens (parsers/llm/llama.py: prompt_layout)
    loaded: list[dict] = field(default_factory=list)  # loaded: one dict per model in memory, see parsers/server/ollama.py
    version: str | None = None                    # version: the server's version
    models: int | None = None                     # models: how many the server lists

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
