# LiteLLM fixtures

**None captured yet.** The LiteLLM parser (`src/lucidia/parsers/llm/litellm.py`) is written from LiteLLM's documented response
headers (`x-litellm-*`, read on 2026-11-12 in its docs, version 1.108.5) and from the providers' own formats; its tests
(`tests/test_litellm_parser.py`) build their flows from that, not from recorded answers. The other fixtures of this project
are real answers (Ollama's: `tests/fixtures/ollama/`); these have to become real too.

To record them, with a virtual key of its own (a small budget, the two models below) made in LiteLLM's interface, and LucidIA's
proxy running (`lucidia start proxy`, its LiteLLM listener on `:9086`):

```bash
LITELLM_KEY=sk-... .venv/bin/python tests/fixtures/litellm/capture.py \
    --chat-model mistral-small --messages-model claude-haiku-4-5
```

It writes one JSON file per case here (the request as sent, the response with its headers and body; credential headers are
dropped). Then read them against what the parser assumes:

| To confirm | Where the parser assumes it | If it differs |
| --- | --- | --- |
| `x-litellm-model-api-base` names the provider's address, so `vendor` is found | `vendor_of`, `_route` | read it from another header (`llm_provider-*`) or the model |
| On a stream, `x-litellm-response-cost` is absent and `usage.cost` is not there either | `_route` (`gateway_cost`) | the price of a stream comes from the headers of the answer, or from LiteLLM's logs |
| `x-litellm-cache-key` is on a response served from its cache, and only then | `_route` (`gateway_cache_hit`) | another marker, or leave `gateway_cache_hit` empty |
| A `/v1/messages` answer keeps the provider's usage (`cache_read_input_tokens`...) whoever runs the model | `AnthropicParser`, reused | read LiteLLM's own fields |
| A chat completion to an Anthropic model gives `cache_read_input_tokens` and `cache_creation_input_tokens` in `usage` | `_chat` | read `prompt_tokens_details` only |
| `x-litellm-attempted-retries` and `-fallbacks` are there when it retried | `_route` | they are only in its logs |
| llama-server behind it: `system_fingerprint` (`b11046-...`) survives, and `timings` do not | `vendor_of` | the KV-cache counts of a local model are lost behind a gateway |

What a real Claude Code does behind a gateway was recorded on 2026-11-12 against a stand-in written from the same
documentation (not LiteLLM): it sends `X-Claude-Code-Session-Id` with every call, and with no `request-id` in the answer its log
has `requestId: null`; the call is then joined to its log by the hash of its last message (`analysis/harness.py`:
`link_requests`), which worked. Whether the real LiteLLM sends `request-id` is among the things to confirm.
