# Secrets removed before anything is written to disk, for every capture (HTTP flows, client logs).
import re

REDACTED = "<redacted>"

# Secrets inside bodies, matched on bytes so every format is covered (JSON, SSE, form, text):
# 1. string value of a JSON key naming a credential: access_token, refreshToken, worker_jwt, client_secret, api_key...
#    The key must END with the word, so counters like max_tokens or input_tokens are kept.
SECRET_JSON_FIELD = re.compile(
    rb'("[A-Za-z0-9_]*(?:token|jwt|secret|password|api_?key|code_verifier)"\s*:\s*)"(?:[^"\\]|\\.)*"', re.IGNORECASE)
# 2. known credential formats, wherever they appear (prompts included): JWTs, Anthropic API keys and OAuth tokens, and
#    the `sk-` keys of the other providers and of gateways (a LiteLLM virtual key is `sk-` and 22 characters: a harness
#    that reads the gateway's own .env puts it in a prompt). 20 characters or more after `sk-`, so a short word that
#    starts with it is kept.
SECRET_VALUE = re.compile(rb"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}|\bsk-ant-[\w-]{16,}|\bsk-[A-Za-z0-9][\w-]{19,}")


#### [redact_body] ####
def redact_body(body: bytes | None) -> bytes | None:
    """Replace secrets (SECRET_JSON_FIELD, SECRET_VALUE) with <redacted>; everything else is kept byte for byte."""
    if not body:
        return body
    body = SECRET_JSON_FIELD.sub(rb'\1"' + REDACTED.encode() + rb'"', body)
    return SECRET_VALUE.sub(REDACTED.encode(), body)
