"""LucidIA observer: a Hermes plugin that writes what Hermes does into one JSON-lines file per session.

Hermes loads it from $HERMES_HOME/plugins/lucidia/ (installed there by `lucidia harness plugin install hermes`) and
calls register(ctx). Each hook it subscribes to appends one line to $HERMES_HOME/lucidia/sessions/<session id>.jsonl,
at the moment Hermes fires it: LucidIA reads these files like a log (src/lucidia/clients/hermes/, in LucidIA).

Observer only. Every callback returns None (nothing is injected, nothing is blocked) and swallows its own errors: a
failure here never reaches the agent loop. pre_tool_call is not subscribed: Hermes treats it as a policy hook and
blocks the tool when a callback is slow; the tool calls are in the reply (post_api_request) anyway.

One setting is touched: HERMES_PLUGIN_PAYLOAD_MAX_CHARS, the size above which Hermes cuts the `request` it hands to
the hooks (50 000 characters by default, less than one request with its tool definitions). It is raised, only when
not set already, so the tool definitions arrive whole. It changes what the plugins receive, nothing Hermes sends.

Standard library only: it runs inside Hermes's Python, not LucidIA's. The hash of a message must stay identical to
LucidIA's (analysis/harness.py, _last_message_hash): sha256 of its JSON, keys sorted, no spaces, cache_control left out.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

FORMAT = 1  # of the lines; read by LucidIA's parser (parsers/harness/hermes.py)
PAYLOAD_CAP = "20000000"

_lock = threading.Lock()
_shapes: dict[str, str] = {}  # session id -> hash of the last system prompt + tools written for it


def _home() -> Path:
    try:
        from hermes_constants import get_hermes_home  # the active profile's home
        return Path(get_hermes_home())
    except Exception:
        return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()


def _folder() -> Path:
    folder = _home() / "lucidia" / "sessions"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder


def _version() -> str | None:
    try:
        from hermes_cli import __release_date__
        return __release_date__
    except Exception:
        return None


#### [plain] ####
def _plain(value: Any, depth: int = 0) -> Any:
    """A JSON-able copy: SDK objects and dataclasses become dicts, anything else its text."""
    if depth > 30:
        return str(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(k): _plain(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(v, depth + 1) for v in value]
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name), depth + 1) for f in dataclasses.fields(value)}
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            return _plain(dump(), depth + 1)
        except Exception:
            pass
    if hasattr(value, "__dict__"):
        return {k: _plain(v, depth + 1) for k, v in vars(value).items() if not k.startswith("_")}
    return str(value)


def _without_cache_control(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_cache_control(v) for k, v in value.items() if k != "cache_control"}
    if isinstance(value, list):
        return [_without_cache_control(v) for v in value]
    return value


def _message_hash(message: Any) -> str:
    text = json.dumps(_without_cache_control(_plain(message)), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _tail(messages: Any) -> list[str]:
    return [_message_hash(messages[-1])] if isinstance(messages, list) and messages else []


#### [write] ####
def _write(hook: str, session: Any, **fields: Any) -> None:
    session = str(session or "").strip()
    if not session or "/" in session or session.startswith("."):
        return  # no session to file it under (or a name that is not a file name)
    line = {"lucidia": FORMAT, "id": uuid.uuid4().hex, "hook": hook, "at": time.time(), "session": session,
            **{k: _plain(v) for k, v in fields.items() if v is not None}}
    data = (json.dumps(line, ensure_ascii=False, default=str) + "\n").encode()
    with _lock:
        path = _folder() / f"{session}.jsonl"
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)


def _safe(fn):
    def run(**kw):
        try:
            fn(**kw)
        except Exception:
            pass  # never the agent's problem
        return None
    run.__name__ = fn.__name__
    return run


def _ids(kw: dict) -> dict:
    return {k: kw.get(k) for k in ("turn_id", "task_id", "api_request_id") if kw.get(k)}


def _session_of(kw: dict) -> str | None:
    """The session of an approval hook: its kwargs name the gateway's session key (agent:main:<platform>:...:<id>)."""
    if kw.get("session_id"):
        return kw["session_id"]
    key = kw.get("session_key") or ""
    return key.rsplit(":", 1)[-1] if key else None


#### [hooks] ####
@_safe
def on_session_start(**kw):
    _write("on_session_start", kw.get("session_id"), model=kw.get("model"), platform=kw.get("platform"),
           cwd=os.getcwd(), version=_version())


@_safe
def pre_llm_call(**kw):
    _write("pre_llm_call", kw.get("session_id"), **_ids(kw), user_message=kw.get("user_message"),
           is_first_turn=kw.get("is_first_turn"), model=kw.get("model"), platform=kw.get("platform"),
           parent_session_id=kw.get("parent_session_id") or None)


def _body(kw: dict) -> dict:
    request = kw.get("request") if isinstance(kw.get("request"), dict) else {}
    return request.get("body") if isinstance(request.get("body"), dict) else {}


@_safe
def pre_api_request(**kw):
    session, body = kw.get("session_id"), _body(kw)
    system = kw.get("system_prompt")  # raw: what goes in `system` (Anthropic) or the first message
    tools = body.get("tools")         # as Hermes hands it to the hooks (sanitized: very long strings cut)
    shape = hashlib.sha256(json.dumps(_plain({"system": system, "tools": tools}), sort_keys=True,
                                      ensure_ascii=False, default=str).encode()).hexdigest()
    if session and _shapes.get(session) != shape:
        _write("request_shape", session, shape=shape, system=system, tools=tools, api_mode=kw.get("api_mode"))
        _shapes[session] = shape
    params = {k: v for k, v in body.items() if k not in ("messages", "system", "tools", "input", "instructions")}
    _write("pre_api_request", session, **_ids(kw), shape=shape, tail=_tail(kw.get("request_messages")),
           api_call_count=kw.get("api_call_count"), retry_count=kw.get("retry_count"), model=kw.get("model"),
           provider=kw.get("provider"), api_mode=kw.get("api_mode"), message_count=kw.get("message_count"),
           tool_count=kw.get("tool_count"), approx_input_tokens=kw.get("approx_input_tokens"),
           max_tokens=kw.get("max_tokens"), started_at=kw.get("started_at"), params=params)


def _assistant(message: Any) -> dict:
    calls = []
    for call in getattr(message, "tool_calls", None) or (message.get("tool_calls") if isinstance(message, dict) else None) or []:
        fn = getattr(call, "function", None) or (call.get("function") if isinstance(call, dict) else None) or call
        get = (lambda o, k: o.get(k)) if isinstance(fn, dict) else getattr
        calls.append({"id": (call.get("id") if isinstance(call, dict) else getattr(call, "id", None)),
                      "name": get(fn, "name"), "arguments": get(fn, "arguments")})
    pick = (lambda k: message.get(k)) if isinstance(message, dict) else (lambda k: getattr(message, k, None))
    return {"content": pick("content"), "reasoning": pick("reasoning"), "tool_calls": calls}


@_safe
def post_api_request(**kw):
    _write("post_api_request", kw.get("session_id"), **_ids(kw), api_call_count=kw.get("api_call_count"),
           started_at=kw.get("started_at"), ended_at=kw.get("ended_at"), api_duration=kw.get("api_duration"),
           first_chunk_at=kw.get("first_chunk_at"), finish_reason=kw.get("finish_reason"),
           response_model=kw.get("response_model"), usage=kw.get("usage"), context_length=kw.get("context_length"),
           assistant=_assistant(kw.get("assistant_message")))


@_safe
def api_request_error(**kw):
    _write("api_request_error", kw.get("session_id"), **_ids(kw), api_call_count=kw.get("api_call_count"),
           api_duration=kw.get("api_duration"), status_code=kw.get("status_code"), retry_count=kw.get("retry_count"),
           max_retries=kw.get("max_retries"), retryable=kw.get("retryable"), reason=kw.get("reason"),
           error=kw.get("error"))


@_safe
def post_tool_call(**kw):
    result = kw.get("result")
    _write("post_tool_call", kw.get("session_id"), **_ids(kw), tool_call_id=kw.get("tool_call_id"),
           tool_name=kw.get("tool_name"), args=kw.get("args"),
           result=result if isinstance(result, str) or result is None else json.dumps(_plain(result), ensure_ascii=False),
           duration_ms=kw.get("duration_ms"), status=kw.get("status"), error_type=kw.get("error_type"),
           error_message=kw.get("error_message"))


@_safe
def pre_auxiliary_call(**kw):
    _write("pre_auxiliary_call", kw.get("session_id"), **_ids(kw), aux_task=kw.get("aux_task"),
           tail=_tail(kw.get("request_messages")), model=kw.get("model"), provider=kw.get("provider"),
           api_mode=kw.get("api_mode"), message_count=kw.get("message_count"), streaming=kw.get("streaming"),
           started_at=kw.get("started_at"))


@_safe
def post_auxiliary_call(**kw):
    response = kw.get("response") if isinstance(kw.get("response"), dict) else {}
    content = (response.get("assistant_message") or {}).get("content") if isinstance(response.get("assistant_message"), dict) else None
    _write("post_auxiliary_call", kw.get("session_id"), **_ids(kw), aux_task=kw.get("aux_task"),
           api_duration=kw.get("api_duration"), finish_reason=kw.get("finish_reason"),
           response_model=kw.get("response_model"), usage=kw.get("usage"), content=content,
           error=kw.get("error"), error_type=kw.get("error_type"))


@_safe
def on_session_end(**kw):
    _write("on_session_end", kw.get("session_id"), **_ids(kw), completed=kw.get("completed"), failed=kw.get("failed"),
           interrupted=kw.get("interrupted"), turn_exit_reason=kw.get("turn_exit_reason"), reason=kw.get("reason"))


@_safe
def on_session_finalize(**kw):
    _write("on_session_finalize", kw.get("session_id") or kw.get("old_session_id"), reason=kw.get("reason"),
           new_session_id=kw.get("new_session_id"))


@_safe
def on_session_reset(**kw):
    _write("on_session_reset", kw.get("old_session_id") or kw.get("session_id"), reason=kw.get("reason"),
           new_session_id=kw.get("new_session_id"))


@_safe
def subagent_start(**kw):
    _write("subagent_start", kw.get("parent_session_id"), turn_id=kw.get("parent_turn_id"),
           child_session_id=kw.get("child_session_id"), child_subagent_id=kw.get("child_subagent_id"),
           child_role=kw.get("child_role"), child_goal=kw.get("child_goal"))


@_safe
def subagent_stop(**kw):
    _write("subagent_stop", kw.get("parent_session_id"), turn_id=kw.get("parent_turn_id"),
           child_session_id=kw.get("child_session_id"), child_role=kw.get("child_role"),
           child_status=kw.get("child_status"), child_summary=kw.get("child_summary"), duration_ms=kw.get("duration_ms"))


@_safe
def on_skill_lifecycle(**kw):
    _write("on_skill_lifecycle", kw.get("session_id"), **_ids(kw), action=kw.get("action"),
           skill_name=kw.get("skill_name"), provenance=kw.get("provenance"), use_count=kw.get("use_count"))


@_safe
def pre_approval_request(**kw):
    _write("pre_approval_request", _session_of(kw), command=kw.get("command"), description=kw.get("description"),
           pattern_keys=kw.get("pattern_keys") or kw.get("pattern_key"), surface=kw.get("surface"))


@_safe
def post_approval_response(**kw):
    _write("post_approval_response", _session_of(kw), command=kw.get("command"), choice=kw.get("choice"),
           decided_by=kw.get("decided_by"), surface=kw.get("surface"))


HOOKS = (on_session_start, pre_llm_call, pre_api_request, post_api_request, api_request_error, post_tool_call,
         pre_auxiliary_call, post_auxiliary_call, on_session_end, on_session_finalize, on_session_reset,
         subagent_start, subagent_stop, on_skill_lifecycle, pre_approval_request, post_approval_response)


def register(ctx) -> None:
    os.environ.setdefault("HERMES_PLUGIN_PAYLOAD_MAX_CHARS", PAYLOAD_CAP)
    for hook in HOOKS:
        ctx.register_hook(hook.__name__, hook)
