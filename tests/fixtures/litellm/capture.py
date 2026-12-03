# Captures real LiteLLM answers as fixtures for its parser: one JSON file per case, the request as sent and the response as
# received (status, headers, body as text: SSE streams kept line by line). Run it against LucidIA's LiteLLM listener, so the
# answers are the ones the proxy sees (and the calls land in its database too):
#   LITELLM_KEY=sk-... .venv/bin/python tests/fixtures/litellm/capture.py --base http://127.0.0.1:9086 \
#       --chat-model mistral-small --messages-model claude-haiku-4-5
# The key comes from the environment, never from a file here: use a virtual key of its own (a small budget, the two models
# above), made in LiteLLM's interface. It is sent, never written: credential headers are dropped from what is saved.
# Small generations. A newer LiteLLM: capture again and compare (what x-litellm-* headers it sends, on a stream and not).
import argparse
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROMPT = "Dis bonjour en un mot."
SECRET_HEADERS = ("authorization", "x-api-key", "api-key", "set-cookie", "cookie", "x-litellm-api-key")


def cases(chat_model: str, messages_model: str) -> list[tuple[str, str, str, dict | None, bool]]:
    """(name, method, path, body, with the key). A stream and not, the Anthropic format and the OpenAI one, a tool, errors."""
    chat = {"model": chat_model, "messages": [{"role": "user", "content": PROMPT}], "max_tokens": 16, "temperature": 0}
    msg = {"model": messages_model, "max_tokens": 16, "messages": [{"role": "user", "content": PROMPT}]}
    tool = {"name": "get_weather", "description": "Current weather of a city",
            "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}
    return [
        ("models", "GET", "/v1/models", None, True),
        ("chat", "POST", "/v1/chat/completions", chat, True),
        ("chat_again", "POST", "/v1/chat/completions", chat, True),  # the second one: what its cache and its counts say
        ("chat_stream", "POST", "/v1/chat/completions", {**chat, "stream": True}, True),
        ("chat_stream_usage", "POST", "/v1/chat/completions", {**chat, "stream": True, "stream_options": {"include_usage": True}}, True),
        ("messages", "POST", "/v1/messages", msg, True),
        ("messages_stream", "POST", "/v1/messages", {**msg, "stream": True}, True),
        ("messages_tools", "POST", "/v1/messages", {**msg, "max_tokens": 64, "tools": [tool],
                                                    "messages": [{"role": "user", "content": "Quel temps fait-il à Brest ?"}]}, True),
        ("error_no_key", "POST", "/v1/chat/completions", chat, False),
        ("error_unknown_model", "POST", "/v1/chat/completions", {**chat, "model": "no-such-model"}, True),
    ]


def call(base: str, method: str, path: str, body: dict | None, key: str | None) -> dict:
    headers = {"content-type": "application/json", **({"authorization": f"Bearer {key}"} if key else {})}
    request = urllib.request.Request(base + path, method=method, headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=120) as r:
            status, got, text = r.status, list(r.headers.items()), r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        status, got, text = e.code, list(e.headers.items()), e.read().decode(errors="replace")
    return {"status": status, "headers": [[k, v] for k, v in got if k.lower() not in SECRET_HEADERS],
            "content_type": next((v for k, v in got if k.lower() == "content-type"), None), "body": text}


def main() -> None:
    parser = argparse.ArgumentParser(description="Capture real LiteLLM answers as fixtures for its parser (see the top of this file).")
    parser.add_argument("--base", default="http://127.0.0.1:9086", help="LucidIA's LiteLLM listener")
    parser.add_argument("--chat-model", required=True, help="a model of your LiteLLM for the OpenAI format (mistral-small...)")
    parser.add_argument("--messages-model", required=True, help="a model for the Anthropic format (claude-haiku-4-5...)")
    parser.add_argument("--key-env", default="LITELLM_KEY", help="the environment variable holding the virtual key")
    args = parser.parse_args()
    key = os.environ.get(args.key_env)
    if not key:
        raise SystemExit(f"Set {args.key_env} to a virtual key of your LiteLLM (never written here).")
    at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for name, method, path, body, keyed in cases(args.chat_model, args.messages_model):
        answer = call(args.base, method, path, body, key if keyed else None)
        out = {"case": name, "captured_at": at, "through": args.base,
               "request": {"method": method, "path": path, "body": body}, "response": answer}
        (HERE / f"{name}.json").write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
        print(f"{name:<22} HTTP {answer['status']}  {len(answer['body'])} bytes  "
              f"{sum(1 for k, _ in answer['headers'] if k.lower().startswith('x-litellm'))} x-litellm headers")


if __name__ == "__main__":
    main()
