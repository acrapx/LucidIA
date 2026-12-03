import uuid
from dataclasses import dataclass, field
from datetime import datetime


#### [LLMContract] ####
@dataclass
class LLMContract:
    """Normalized record of one LLM call (one request/response), identical across vendors."""

    # --- Source ---
    vendor: str                                   # "anthropic" | "mistral" | "llamacpp" | ...
    api_format: str                               # "anthropic_messages" | "openai_chat"
    raw_ref: str                                  # id of the raw flow stored separately (full prompt, response)

    # --- HTTP ---
    http_method: str
    endpoint: str                                 # request path, query string included (e.g. /v1/messages?beta=true)
    status_code: int
    streamed: bool
    request_bytes: int
    response_bytes: int

    # --- Timing ---
    started_at: datetime                          # request sent by the client
    latency_ms: int | None = None                 # full response received - sent
    prefill_ms: int | None = None                 # time the server says it spent reading the prompt (a local server: llama-server timings)
    generation_ms: int | None = None              # time the server says it spent generating the output

    # --- Client ---
    session_id: str | None = None                 # client-side session id (as the client sends it: a header, a body field), only when certain
    session_source: str | None = None             # where session_id comes from: "header" | "body" | "remote_control" | "log" (the client's log)
    request_class: str | None = None              # client-side call role (e.g. "main" | "auxiliary")
    remote_session_id: str | None = None          # client's remote session this record belongs to (a remote-control feature of the client)

    # --- Links: keys joining this call to other records ---
    request_id: str | None = None                 # vendor-side id of the call (e.g. Anthropic "request-id" header)
    client_request_id: str | None = None          # client-side id of the call (e.g. x-client-request-id)
    tool_use_ids: list[str] = field(default_factory=list)     # tool calls requested in the response
    tool_result_ids: list[str] = field(default_factory=list)  # tool calls answered by this request (its new input only)
    prev_tool_durations_ms: list[tuple[str, int]] = field(default_factory=list)  # tools run since the previous call
    linked_request_ids: list[str] = field(default_factory=list)  # request_id of other calls quoted by this record

    # --- Model ---
    model: str | None = None                      # as returned in the response
    model_detail: str | None = None               # SaaS snapshot or local quantization
    model_file: str | None = None                 # a local server: path of the model file it runs (read for its layers)

    # --- Tokens ---
    tokens_in: int | None = None
    tokens_out: int | None = None
    thinking_tokens: int | None = None            # reasoning tokens, already included in tokens_out
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    cache_write_1h_tokens: int | None = None      # part of cache_creation_tokens kept 1 hour (the rest: 5 minutes), priced higher

    # --- Context ---
    context_window: int | None = None             # what the server says (a local server), else the static per-model table (config.py)
    message_count: int | None = None              # number of messages sent in the request
    tool_calls: list[str] = field(default_factory=list)  # names of tools requested by the model

    # --- Rate limit SaaS ---
    ratelimit_tokens_remaining: int | None = None     # API-key auth
    ratelimit_requests_remaining: int | None = None   # API-key auth
    ratelimit_5h_utilization: float | None = None     # subscription auth: fraction (0-1) of the 5h window used
    ratelimit_7d_utilization: float | None = None     # subscription auth: fraction (0-1) of the 7d window used
    ratelimit_reset_at: datetime | None = None        # when the binding limit resets
    ratelimit_5h_reset_at: datetime | None = None     # subscription auth: when the 5h window resets, when the provider says
    ratelimit_7d_reset_at: datetime | None = None     # subscription auth: when the 7d window resets, when the provider says

    # --- Gateway: a program between the client and the provider that routes the call (LiteLLM...). The record is the
    # client's leg: what it sent to the gateway and what the gateway answered. `vendor` stays who ran the model. ---
    gateway: str | None = None                    # id of the gateway the call went through (parsers/local_server.py: GATEWAYS)
    gateway_call_id: str | None = None            # the gateway's own id of the call: where to find it in its logs and its pages
    gateway_model: str | None = None              # the model the client asked the gateway for (an alias: `model` is what answered)
    gateway_cost: float | None = None             # the price in $ the gateway says the call cost, when it says
    gateway_overhead_ms: int | None = None        # time the gateway itself added (its own work, not the provider's)
    gateway_retries: int | None = None            # times the gateway tried again behind this call
    gateway_fallbacks: int | None = None          # models it fell back to behind this call
    gateway_cache_hit: bool | None = None         # answered from the gateway's own cache: no provider was called
    gateway_detail: dict = field(default_factory=dict)  # the rest it says (deployment, key, team, limits...): see its parser

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
