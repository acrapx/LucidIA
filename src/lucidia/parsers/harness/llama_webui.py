import hashlib
import json
from datetime import datetime

from ...contract.harness_contract import HarnessContract

CLIENT = "llama_webui"

# Field of a tool's arguments naming what it acts on, first match wins: llama-server's tools (read_file, write_file,
# edit_file: path; exec_shell_command: command; grep_search, file_glob_search: pattern / include under path).
TARGET_KEYS = ("command", "path", "pattern", "include", "url", "query")


#### [LlamaWebuiParser] ####
class LlamaWebuiParser:
    """One entry of the llama.cpp web UI's log, rebuilt from its traffic (clients/llama_webui/wire.py) -> events.
    Entries: system (the system prompt), user (your message), assistant (what the model returned: reasoning, text,
    tool calls), tool_result (run in the page, by llama-server, or by an MCP server)."""

    client = CLIENT

    def parse(self, entry: dict, source: str) -> list[HarnessContract]:
        if not entry.get("id") or not entry.get("timestamp"):
            return []
        events = _events(entry)
        for fields in events:
            for key in ("text", "target", "inputs"):  # read on demand only: the stored entry holds them
                fields.pop(key, None)
        common = dict(client=CLIENT, started_at=datetime.fromisoformat(entry["timestamp"]),
                      session_id=entry.get("conversation"), event_id=entry["id"])
        return [HarnessContract(raw_ref=f"{CLIENT}:{entry['id']}#{i}", **common, **fields) for i, fields in enumerate(events)]

    def texts(self, entry: dict) -> list[str | None]:
        return [f.get("text") for f in _events(entry)] if entry.get("id") else []

    def targets(self, entry: dict) -> list[str | None]:
        return [f.get("target") for f in _events(entry)] if entry.get("id") else []

    def inputs(self, entry: dict) -> list[dict | None]:
        return [f.get("inputs") for f in _events(entry)] if entry.get("id") else []


def _events(entry: dict) -> list[dict]:
    kind = entry.get("type")
    if kind == "system":
        text = _text(entry.get("content"))
        return [dict(event="injection", name="system prompt", chars=len(text), text=text)]
    if kind == "user":
        return _user(entry.get("content"))
    if kind == "assistant":
        return _assistant(entry)
    if kind == "tool_result":
        return [_tool_result(entry)]
    return [dict(event="other", name=kind, text=json.dumps(entry, ensure_ascii=False, indent=2))]


def _user(content) -> list[dict]:
    if isinstance(content, str):
        return [dict(event="prompt", name="text", chars=len(content), text=content)]
    events = []
    for part in content or []:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text":
            events.append(dict(event="prompt", name="text", chars=len(part.get("text") or ""), text=part.get("text")))
        else:  # image_url, input_audio, file...: the bytes are not kept (wire.py)
            events.append(dict(event="prompt", name=part.get("type"), text=json.dumps(part, ensure_ascii=False)))
    return events


def _assistant(entry: dict) -> list[dict]:
    common = dict(request_id=entry.get("request_id"), detail={"model": entry.get("model")})
    events = []
    if entry.get("reasoning"):
        events.append(dict(event="model_turn", name="thinking", chars=len(entry["reasoning"]), text=entry["reasoning"], **common))
    if entry.get("content"):
        text = _text(entry["content"])
        events.append(dict(event="model_turn", name="text", chars=len(text), text=text, **common))
    for call in entry.get("tool_calls") or []:
        args = call.get("arguments") or ""
        parsed = _json(args)
        events.append(dict(event="tool_call", name=call.get("name"), tool_use_id=call.get("id"), chars=len(args),
                           text=json.dumps(parsed, ensure_ascii=False, indent=2) if parsed else args,
                           target=_target(parsed), request_id=entry.get("request_id"),
                           detail={"model": entry.get("model"), "args_key": args_key(args)}))
    return events


def _tool_result(entry: dict) -> dict:
    text = _text(entry.get("content"))
    detail = {k: entry[k] for k in ("via", "server", "cwd") if entry.get(k)}
    return dict(event="tool_result", name=entry.get("name"), tool_use_id=entry.get("tool_call_id"), chars=len(text),
                text=text, ok=None if "error" not in entry else not entry["error"], duration_ms=entry.get("duration_ms"),
                detail=detail, inputs={"params": entry["params"], **detail} if "params" in entry else None)


def args_key(args) -> str:
    """Arguments of a tool call (a JSON string, as the model writes them) or of a run (an object), as one key: a run
    is joined to its call by it (clients/llama_webui/wire.py)."""
    if isinstance(args, str):
        args = _json(args) if args.strip().startswith("{") else args
    return hashlib.sha1(json.dumps(args, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _target(args: dict) -> str | None:
    for key in TARGET_KEYS:
        if isinstance(args.get(key), str) and args[key]:
            return args[key]
    return None


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", f"<{p.get('type')}>") for p in content if isinstance(p, dict))
    return "" if content is None else json.dumps(content, ensure_ascii=False)


def _json(raw) -> dict:
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
