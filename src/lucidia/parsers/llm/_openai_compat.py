# Shared helpers for OpenAI-compatible chat APIs (Mistral, llama-server): usage only present when stream_options.include_usage=true.
# Request: {"messages": [{"role", "content": str | [parts], "tool_calls", "tool_call_id", "reasoning_content"}], "tools"}.
# Reasoning: `reasoning_content` (llama-server, Mistral) or `reasoning` (Ollama), read the same.
# Response: a chat.completion (choices[0].message), or chat.completion.chunk SSE events (choices[0].delta) to rebuild.
import hashlib
import json

from ...contract.context_contract import ContextBlock, ContextPart, ContextSnapshot

SYSTEM_ROLES = ("system", "developer")


#### [read_response] ####
def read_response(text: str | None, streamed: bool) -> tuple[dict, list[dict]]:
    """Response body -> (the completion as one JSON object, its tool calls as {name, id}). A stream is folded into the
    same shape as a non-streamed response: model, id, usage and any extra top-level field (llama-server: timings)
    from the chunks that carry them, choices[0].message rebuilt from the deltas."""
    if not streamed:
        data = load_json(text)
        return data, [_tool(c) for c in _message_of(data).get("tool_calls") or [] if isinstance(c, dict)]
    data, message, calls = {}, {}, {}
    for line in (text or "").splitlines():
        if not line.startswith("data:"):
            continue
        chunk = load_json(line[5:])  # "[DONE]" and anything else that is not an object: skipped
        data.update({k: v for k, v in chunk.items() if k != "choices" and v is not None})
        delta = _dict(_dict((chunk.get("choices") or [None])[0]).get("delta"))
        for key, into in (("content", "content"), ("reasoning_content", "reasoning_content"), ("reasoning", "reasoning_content")):
            if isinstance(delta.get(key), str):
                message[into] = message.get(into, "") + delta[key]
        if isinstance(delta.get("content"), list):  # Mistral: chunks, a "thinking" one until the answer starts
            for c in delta["content"]:
                text = _chunk_text(c)
                into = "reasoning_content" if _dict(c).get("type") == "thinking" else "content"
                if text:
                    message[into] = message.get(into, "") + text
        for c in delta.get("tool_calls") or []:
            if not isinstance(c, dict):
                continue
            call = calls.setdefault(c.get("index", len(calls)), {"id": None, "type": "function", "function": {"name": "", "arguments": ""}})
            call["id"] = c.get("id") or call["id"]
            fn = _dict(c.get("function"))
            call["function"]["name"] += fn.get("name") or ""
            call["function"]["arguments"] += fn.get("arguments") or ""
    if calls:
        message["tool_calls"] = [calls[i] for i in sorted(calls)]
    data["choices"] = [{"message": {"role": "assistant", **message}}]
    return data, [_tool(c) for c in message.get("tool_calls") or []]


def _tool(call: dict) -> dict:
    return {"name": _dict(call.get("function")).get("name"), "id": call.get("id")}


def _message_of(data: dict) -> dict:
    choices = data.get("choices")
    return _dict(choices[0]).get("message") or {} if isinstance(choices, list) and choices else {}


#### [new_tool_results] ####
def new_tool_results(messages: list) -> list[str]:
    """tool_call ids answered by this request: the tool messages after the last assistant turn (older ones were
    answered by earlier calls, the request resends the whole history)."""
    last_assistant = max((i for i, m in enumerate(messages) if isinstance(m, dict) and m.get("role") == "assistant"),
                         default=-1)
    return [m["tool_call_id"] for m in messages[last_assistant + 1:]
            if isinstance(m, dict) and m.get("role") == "tool" and m.get("tool_call_id")]


#### [context_snapshot] ####
def context_snapshot(body: dict) -> ContextSnapshot | None:
    """Chat completions request body -> normalized context. The system prompt is a message here: the system messages
    before the first other one go to the system section, as the Messages API keeps them apart."""
    if not isinstance(body.get("messages"), list):
        return None
    messages = [m for m in body["messages"] if isinstance(m, dict)]
    lead = next((i for i, m in enumerate(messages) if m.get("role") not in SYSTEM_ROLES), len(messages))
    return ContextSnapshot(
        system=[_block("system", i, m, "system") for i, m in enumerate(messages[:lead])],
        tools=[_tool_block(i, t) for i, t in enumerate(body.get("tools") or []) if isinstance(t, dict)],
        messages=[_block("messages", i, m, m.get("role") or "?") for i, m in enumerate(messages[lead:])],
    )


#### [parts] ####
def _parts(m: dict) -> list[ContextPart]:
    """One chat message -> readable parts, in the order the model wrote them (reasoning first)."""
    parts = []
    reasoning = m.get("reasoning_content") or m.get("reasoning")
    if isinstance(reasoning, str) and reasoning:
        parts.append(ContextPart("thinking", reasoning))
    content = m.get("content")
    if m.get("role") == "tool":
        parts.append(ContextPart("tool_result", _text(content), m.get("name")))
    elif isinstance(content, str):
        if content:
            parts.append(ContextPart("text", content))
    elif isinstance(content, list):
        for p in content:
            if isinstance(p, dict) and p.get("type") == "text":
                parts.append(ContextPart("text", p.get("text") or ""))
            elif isinstance(p, dict) and p.get("type") == "thinking":  # Mistral: the reasoning, a list of text chunks
                parts.append(ContextPart("thinking", _chunk_text(p)))
            elif isinstance(p, dict):
                parts.append(ContextPart("other", json.dumps(p, ensure_ascii=False, indent=2), p.get("type")))
    for c in m.get("tool_calls") or []:
        if isinstance(c, dict):
            fn = _dict(c.get("function"))
            args = fn.get("arguments")
            args = load_json(args) or args if isinstance(args, str) else args
            parts.append(ContextPart("tool_call", json.dumps(args, ensure_ascii=False, indent=2), fn.get("name")))
    return parts


def _text(content) -> str:
    """Content as plain text: a string, or the text parts of a list (other parts as <type>)."""
    if isinstance(content, str):
        return content
    return "\n".join(p.get("text", f"<{p.get('type')}>") for p in content or [] if isinstance(p, dict))


def _block(section: str, index: int, m: dict, label: str) -> ContextBlock:
    # String content and a one-text-part list are the same message: a client may switch between both forms.
    content = m.get("content")
    normalized = json.dumps({**m, "content": [{"type": "text", "text": content}] if isinstance(content, str) else content},
                            sort_keys=True, ensure_ascii=False)
    parts = _parts(m)
    preview = next((f"(thinking) {p.text}" if p.kind == "thinking" else f"{p.name}({p.text})" if p.kind == "tool_call"
                    else f"→ {p.text}" if p.kind == "tool_result" else p.text for p in parts if p.text), "")
    return ContextBlock(
        section=section, index=index, label=label,
        fingerprint=hashlib.sha1(normalized.encode()).hexdigest()[:16],
        chars=len(normalized),
        kinds=[p.kind for p in parts] if section == "messages" else [],
        preview=" ".join(preview.split())[:160],
        parts=parts,
    )


def _tool_block(index: int, t: dict) -> ContextBlock:
    fn = _dict(t.get("function"))
    normalized = json.dumps(t, sort_keys=True, ensure_ascii=False)
    schema = fn.get("parameters")
    text = (fn.get("description") or "") + ("\n\n" + json.dumps(schema, ensure_ascii=False, indent=2) if schema else "")
    name = fn.get("name") or t.get("type") or "?"
    return ContextBlock(
        section="tools", index=index, label=name,
        fingerprint=hashlib.sha1(normalized.encode()).hexdigest()[:16],
        chars=len(normalized),
        preview=(fn.get("description") or "")[:120],
        parts=[ContextPart("tool_definition", text, name)],
        description=fn.get("description") or "",
    )


#### [helpers] ####
def _chunk_text(chunk) -> str:
    """The text of a content chunk: a text chunk's `text`, a thinking chunk's text chunks joined (Mistral)."""
    chunk = _dict(chunk)
    if chunk.get("type") == "thinking":
        return "".join(_dict(t).get("text") or "" for t in chunk.get("thinking") or [])
    return chunk.get("text") or "" if chunk.get("type") == "text" else ""


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def load_json(raw) -> dict:
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
