# What is never written to disk: credential headers (also under a gateway's or a proxy's name) and credential-looking
# strings in bodies, prompts included.
# Run: .venv/bin/python -m unittest discover -s tests
import unittest

from lucidia.capture.mitm.raw import secret_header
from lucidia.capture.redact import REDACTED, redact_body


class HeadersTest(unittest.TestCase):
    def test_credential_headers(self):
        for name in ("Authorization", "x-api-key", "api-key", "Cookie", "set-cookie", "proxy-authorization", "x-auth-token"):
            self.assertTrue(secret_header(name), name)

    def test_a_gateway_key_header(self):
        # LiteLLM's own: `x-litellm-api-key: Bearer sk-...` (the end of the name says it), and what it forwards from a provider
        self.assertTrue(secret_header("x-litellm-api-key"))
        self.assertTrue(secret_header("X-LiteLLM-API-Key"))
        self.assertTrue(secret_header("llm_provider-set-cookie"))

    def test_what_a_gateway_reports_is_not_secret(self):
        for name in ("x-litellm-call-id", "x-litellm-model-api-base", "x-litellm-key-spend", "x-litellm-response-cost",
                     "x-litellm-version", "llm_provider-request-id", "x-ratelimit-remaining-tokens"):
            self.assertFalse(secret_header(name), name)


class BodiesTest(unittest.TestCase):
    def test_a_virtual_key_in_a_prompt(self):
        # a harness that read the gateway's .env: the key sits in a tool result, inside a JSON string
        body = b'{"content": "LITELLM_MASTER_KEY=sk-AbCdEfGhIjKlMnOpQrStUv\\nPOSTGRES_PASSWORD=x"}'
        out = redact_body(body)
        self.assertNotIn(b"sk-AbCdEfGh", out)
        self.assertIn(REDACTED.encode(), out)
        self.assertIn(b"POSTGRES_PASSWORD=x", out)  # only the key goes

    def test_other_keys_still_go(self):
        self.assertNotIn(b"sk-ant-api03-0123456789abcdef", redact_body(b"key sk-ant-api03-0123456789abcdef end"))
        self.assertNotIn(b'"secret-value"', redact_body(b'{"api_key": "secret-value"}'))

    def test_words_that_start_like_a_key_stay(self):
        text = b"sk-learn is a library, a task-list-of-things-to-do, risk-assessment-of-the-whole-system-2026"
        self.assertEqual(redact_body(text), text)

    def test_a_short_key_is_not_recognised(self):
        # `sk-1234`, the master key of the documentation's examples, has no format to recognise: only a header or a JSON
        # key naming a credential catches it
        self.assertEqual(redact_body(b"sk-1234"), b"sk-1234")


if __name__ == "__main__":
    unittest.main()
