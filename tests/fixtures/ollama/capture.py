# Captures real Ollama answers as fixtures for its parser: one JSON file per case, the request as sent and the
# response as received (body as text: NDJSON and SSE streams kept line by line). Run it against LucidIA's Ollama
# reverse listener, so the answers are the ones the proxy sees:
#   .venv/bin/python tests/fixtures/ollama/capture.py --base http://127.0.0.1:9085 --model gemma4:latest
# Small generations (num_predict / max_tokens 8, temperature 0, fixed seed). A newer Ollama: capture again, compare.
import argparse
import json
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROMPT = "Le cache KV sert à"
OPTIONS = {"num_predict": 8, "temperature": 0, "seed": 42}


def cases(model: str) -> list[tuple[str, str, str, dict | None]]:
    """(name, method, path, body). The same chat twice in a row: the second one reuses the cache."""
    messages = [{"role": "user", "content": PROMPT}]
    chat = {"model": model, "messages": messages, "stream": False, "options": OPTIONS}
    v1 = {"model": model, "messages": messages, "max_tokens": 8, "temperature": 0, "seed": 42}
    tool = {"type": "function", "function": {
        "name": "get_weather", "description": "Current weather of a city",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}
    return [
        ("version", "GET", "/api/version", None),
        ("generate", "POST", "/api/generate", {"model": model, "prompt": PROMPT, "stream": False, "options": OPTIONS}),
        ("generate_stream", "POST", "/api/generate", {"model": model, "prompt": PROMPT, "options": OPTIONS}),
        ("chat", "POST", "/api/chat", chat),
        ("chat_again", "POST", "/api/chat", chat),
        ("chat_stream", "POST", "/api/chat", {**chat, "stream": True}),
        # think off: a thinking model spends its tokens thinking before it calls the tool
        ("chat_tools", "POST", "/api/chat", {**chat, "messages": [{"role": "user", "content": "Quel temps fait-il à Brest ?"}],
                                             "tools": [tool], "think": False, "options": {**OPTIONS, "num_predict": 64}}),
        ("v1_chat", "POST", "/v1/chat/completions", v1),
        ("v1_chat_stream", "POST", "/v1/chat/completions", {**v1, "stream": True}),
        ("v1_chat_stream_usage", "POST", "/v1/chat/completions",
         {**v1, "stream": True, "stream_options": {"include_usage": True}}),
        ("v1_completions", "POST", "/v1/completions", {"model": model, "prompt": PROMPT, "max_tokens": 8, "temperature": 0}),
        ("error_unknown_model", "POST", "/api/chat", {**chat, "model": "no-such-model:latest"}),
        ("ps", "GET", "/api/ps", None),
        ("show", "POST", "/api/show", {"model": model}),
    ]


def send(base: str, method: str, path: str, body: dict | None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"} if data else {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # straight to --base, never an env proxy
    try:
        with opener.open(req, timeout=300) as r:
            status, headers, raw = r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        status, headers, raw = e.code, e.headers, e.read()
    return {"status": status, "content_type": headers.get("Content-Type"), "body": raw.decode("utf-8", errors="replace")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:9085", help="LucidIA's Ollama reverse listener (or Ollama itself)")
    ap.add_argument("--model", default="gemma4:latest")
    args = ap.parse_args()
    version = json.loads(send(args.base, "GET", "/api/version", None)["body"]).get("version")
    for name, method, path, body in cases(args.model):
        response = send(args.base, method, path, body)
        fixture = {"case": name, "ollama_version": version, "model": args.model,
                   "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "through": args.base,
                   "request": {"method": method, "path": path, "body": body}, "response": response}
        (HERE / f"{name}.json").write_text(json.dumps(fixture, ensure_ascii=False, indent=2) + "\n")
        print(f"{name:22} {response['status']} {response['content_type']} {len(response['body'])} chars")


if __name__ == "__main__":
    main()
