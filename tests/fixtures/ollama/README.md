# Ollama fixtures

Real answers of Ollama 0.40.6 (gemma4:latest, 8.0B Q4_K_M), captured on 2026-11-04 through LucidIA's Ollama reverse
listener by `capture.py`. One JSON file per case: the request as sent, the response as received (streams kept line by
line). They are what the Ollama parser is written and checked against.

| Case | Route | What it shows |
| --- | --- | --- |
| `version` | `GET /api/version` | the server's version |
| `generate`, `generate_stream` | `/api/generate` | native text completion, one object or NDJSON |
| `chat`, `chat_again` | `/api/chat` | native chat; the same request twice in a row |
| `chat_stream` | `/api/chat` | NDJSON: the counts come in the last object (`done: true`) only |
| `chat_tools` | `/api/chat` | a tool call (`message.tool_calls`, arguments as an object, not a string) |
| `v1_chat`, `v1_chat_stream`, `v1_chat_stream_usage` | `/v1/chat/completions` | OpenAI-compatible, streamed without and with `include_usage` |
| `v1_completions` | `/v1/completions` | OpenAI-compatible text completion |
| `error_unknown_model` | `/api/chat` | 404, `{"error": ...}` |
| `ps`, `show` | `/api/ps`, `/api/show` | the loaded model (context, VRAM, expiry) and the model's own metadata |

What Ollama reports, as read in these answers (nothing more is to be shown):

- Native routes: `prompt_eval_count` (prompt tokens), `prompt_eval_cached_count` (of those, taken from the cache),
  `eval_count` (generated), `prompt_eval_duration`, `eval_duration`, `load_duration`, `total_duration` (nanoseconds).
- `/v1` routes: `usage.prompt_tokens`, `usage.prompt_tokens_details.cached_tokens`, `usage.completion_tokens`. A stream
  without `stream_options.include_usage` carries no counts at all. With it, the usage chunk also carries `timings`,
  where `prompt_n` is the whole prompt (21), not what was computed as llama-server's `prompt_n` is.
- No cache write count, no slots route.
- The model held this prompt already when these were captured: every case on it reports 21 prompt tokens, 16 from
  the cache. `chat_tools` (another prompt): 64, none from the cache.

`prompt_eval_count` is the whole prompt, the cached tokens included (read in the v0.40.6 sources: llama.cpp runner
`llm/llama_server.go` promptEvalCount = cache_n + prompt_n; MLX runner `mlxrunner/pipeline.go` len(request.Tokens)).
What a call computed is `prompt_eval_count − prompt_eval_cached_count`: what the parser records as computed.
