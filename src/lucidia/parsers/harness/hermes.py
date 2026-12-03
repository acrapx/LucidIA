# Hermes's log entries -> client-side events. Two logs (clients/hermes/log.py):
#
# 1. The lines LucidIA's plugin writes from Hermes's hooks (clients/hermes/hermes_plugin/), one per hook, when it fires
#    (key "hook"; payloads read in Hermes's sources and its hooks reference on 2026-11-05, v0.22.7):
#      on_session_start      the session starts: model, platform (the interface), folder, Hermes's release
#      pre_llm_call          the turn starts: what the human typed
#      request_shape         the system prompt and tool definitions of the requests that follow, once per shape
#      pre_api_request       a request about to leave: its parameters, the hash of its last message (to find its call)
#      post_api_request      its reply: reasoning, text, one tool call per call asked, usage, first chunk time
#      api_request_error     a request that failed
#      post_tool_call        a tool's result, its run time and status
#      pre/post_auxiliary_call  a side request (title, compression, vision...) and what it returned
#      on_session_end        the turn ends (completed, interrupted, failed, why)
#      on_session_finalize/reset, subagent_start/stop, on_skill_lifecycle, pre_approval_request,
#      post_approval_response  facts about the session
#    A reply names its request (detail.request_ref = the api_request_id of the request record); the record finds its
#    call by the hash of its last message (analysis/harness.py, link_requests), the reply takes the record's call.
#
# 2. Its state database, session by session (sessions without a hook file, and what came before it):
#      session  where it was started from (cli, oneshot, a messaging platform...), the model, the folder: once
#      title    the title Hermes gave the session
#      message  user: what the human typed; assistant: its reasoning, its text, one tool call per call it asked for;
#               tool: a tool's result; system: a message Hermes added itself
#    Tool calls are stored in the OpenAI shape (id, function.name, function.arguments), a tool result carries
#    tool_call_id and tool_name (read in its sources on 2026-11-04, v0.22.7).
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from ...contract.harness_contract import HarnessContract

CLIENT = "hermes"
DB_KINDS = ("session", "title", "message")
INPUT_TEXT = 200  # an input string longer than this is said by its size: the text shows it


class HermesParser:
    client = CLIENT

    def parse(self, entry: dict, source: str) -> list[HarnessContract]:
        if not entry.get("session"):
            return []
        if _is_hook(entry):
            events, at = _hook_events(entry), entry.get("at")
        elif entry.get("kind") in DB_KINDS:
            events = _events(entry)
            at = entry.get("timestamp") if entry["kind"] == "message" else entry.get("at")
        else:
            return []
        common = dict(client=CLIENT, started_at=datetime.fromtimestamp(float(at or 0), timezone.utc),
                      session_id=entry["session"])
        out = []
        for i, fields in enumerate(events):
            for k in ("text", "target", "inputs"):
                fields.pop(k, None)  # read on demand (texts, targets, inputs): the stored entry holds them
            fields.setdefault("event_id", _key(entry))
            out.append(HarnessContract(raw_ref=f"{raw_ref(entry)}#{i}", **common, **fields))
        return out

    def texts(self, entry: dict) -> list[str | None]:
        return [f.get("text") for f in _all(entry)]

    def targets(self, entry: dict) -> list[str | None]:
        return [f.get("target") for f in _all(entry)]

    def inputs(self, entry: dict) -> list[dict | None]:
        return [f.get("inputs") for f in _all(entry)]

    def interface(self, entry: dict) -> str | None:
        """Where the session was reached from: the platform of its start hook (cli, desktop, telegram...), else
        created_source of its session row, else its source."""
        if _is_hook(entry):
            return entry.get("platform") if entry.get("hook") == "on_session_start" else None
        if entry.get("kind") != "session":
            return None
        return entry.get("created_source") or entry.get("source")

    def facts(self, entry: dict) -> dict:
        """Facts of the session: the folder it runs in and Hermes's release, from its start hook or its session row."""
        if _is_hook(entry):
            if entry.get("hook") != "on_session_start":
                return {}
        elif entry.get("kind") != "session":
            return {}
        cwd = entry.get("cwd")
        home = str(Path.home())
        workdir = "~" + cwd[len(home):] if cwd and cwd.startswith(home + "/") else cwd
        return {k: v for k, v in {"workdir": workdir, "version": entry.get("version")}.items() if v}


def _is_hook(entry: dict) -> bool:
    return "lucidia" in entry and isinstance(entry.get("hook"), str)


def _all(entry: dict) -> list[dict]:
    if _is_hook(entry):
        return _hook_events(entry)
    return _events(entry) if entry.get("kind") in DB_KINDS else []


def _key(entry: dict) -> str:
    """The entry's own id: its hook line's, its message's, or one per title (a new title is a new entry)."""
    if _is_hook(entry):
        return f"hook:{entry.get('id')}"
    if entry["kind"] == "message":
        return entry.get("message_uid") or f"message:{entry.get('id')}"
    if entry["kind"] == "title":
        return "title:" + hashlib.sha1((entry.get("title") or "").encode()).hexdigest()[:12]
    return "session"


def raw_ref(entry: dict) -> str:
    """Id of the source entry; each of its events adds #<n>."""
    return f"{CLIENT}:{entry['session']}:{_key(entry)}"


#### [hook lines] ####
def _hook_events(entry: dict) -> list[dict]:
    hook = entry["hook"]
    build = HOOK_EVENTS.get(hook)
    return build(entry) if build else [dict(event="other", name=hook, text=_text(entry))]


def _session_start(e: dict) -> list[dict]:
    detail = {k: e.get(k) for k in ("platform", "model", "cwd", "version")}
    parts = [f"started from {e.get('platform')}", f"model {e.get('model')}", f"in {e.get('cwd')}"]
    return [dict(event="session", name="start", text=", ".join(p for p in parts if not p.endswith("None")), detail=detail)]


def _prompt(e: dict) -> list[dict]:
    text = e.get("user_message") or ""
    text = text if isinstance(text, str) else _text(text)
    detail = {"turn_id": e.get("turn_id"), "first_turn": e.get("is_first_turn")}
    if e.get("parent_session_id"):
        detail["parent_session_id"] = e["parent_session_id"]
    return [dict(event="prompt", name="user", text=text, chars=len(text), detail=detail)]


def _shape(e: dict) -> list[dict]:
    system = _system_blocks(e.get("system"))
    tools = [t for t in e.get("tools") or [] if isinstance(t, dict)]
    names = [_tool_name(t) for t in tools]
    return [dict(event="request", name="api-request-shape",
                 detail={"shape": e.get("shape"), "system": len(system), "tools": len(tools), "tool_names": names},
                 text="\n\n".join(filter(None, [*system, "tools: " + ", ".join(names)])),
                 inputs={"system blocks": len(system), "tools": names})]


def _request(e: dict) -> list[dict]:
    params = e.get("params") if isinstance(e.get("params"), dict) else {}
    aux = e["hook"] == "pre_auxiliary_call"
    detail = {"shape": e.get("shape"), "tail": e.get("tail") or [], "fields": sorted(params), "turn_id": e.get("turn_id"),
              "api_call_count": e.get("api_call_count"), "retry_count": e.get("retry_count"), "model": e.get("model"),
              "provider": e.get("provider"), "message_count": e.get("message_count"), "tool_count": e.get("tool_count")}
    if aux:
        detail["aux_task"] = e.get("aux_task")
    counts = {k: e.get(k) for k in ("model", "provider", "api_mode", "message_count", "tool_count", "approx_input_tokens",
                                    "max_tokens", "retry_count", "aux_task") if e.get(k) is not None}
    return [dict(event="request", name="api-request", event_id=e.get("api_request_id") or _key(e), detail=detail,
                 text=_text({**counts, **({"params": params} if params else {}), "last message hash": (e.get("tail") or [None])[-1]}),
                 inputs=_inputs({**counts, **params}))]


def _reply(e: dict) -> list[dict]:
    a = e.get("assistant") if isinstance(e.get("assistant"), dict) else {}
    ref = {"request_ref": e.get("api_request_id"), "finish_reason": e.get("finish_reason")}
    measures = {"usage": e.get("usage"), "response_model": e.get("response_model"),
                "api_ms": _ms(e.get("api_duration")), "first_chunk_ms": _ms(_minus(e.get("first_chunk_at"), e.get("started_at")))}
    out = []
    if a.get("reasoning"):
        out.append(dict(event="model_turn", name="thinking", text=a["reasoning"], chars=len(a["reasoning"])))
    content = a.get("content") if isinstance(a.get("content"), str) else _text(a.get("content")) if a.get("content") else ""
    if content:
        out.append(dict(event="model_turn", name="text", text=content, chars=len(content)))
    for call in a.get("tool_calls") or []:
        args = (call or {}).get("arguments")
        text = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
        out.append(dict(event="tool_call", name=(call or {}).get("name"), text=text, target=_target(args),
                        tool_use_id=(call or {}).get("id"), chars=len(text or "")))
    out = out or [dict(event="model_turn", name="empty", text="", chars=0)]
    for i, fields in enumerate(out):
        fields["detail"] = {**ref, **(measures if i == 0 else {})}
    return out


def _request_error(e: dict) -> list[dict]:
    return [dict(event="request", name="api-error", ok=False, text=_text(e.get("error")),
                 detail={"request_ref": e.get("api_request_id"), **{k: e.get(k) for k in (
                     "status_code", "reason", "retryable", "retry_count", "max_retries")}})]


def _tool_result(e: dict) -> list[dict]:
    text = e.get("result") if isinstance(e.get("result"), str) else _text(e.get("result"))
    status = e.get("status")
    return [dict(event="tool_result", name=e.get("tool_name"), text=text, chars=len(text or ""),
                 tool_use_id=e.get("tool_call_id"), duration_ms=e.get("duration_ms"),
                 ok=None if status is None else status not in ("error", "blocked", "denied"),
                 detail={"request_ref": e.get("api_request_id"), "status": status, "error_type": e.get("error_type")})]


def _aux_reply(e: dict) -> list[dict]:
    text = e.get("content") if isinstance(e.get("content"), str) else _text(e.get("error"))
    return [dict(event="session", name="auxiliary", text=text, ok=None if not e.get("error") else False,
                 detail={k: e.get(k) for k in ("aux_task", "api_request_id", "finish_reason", "response_model", "usage",
                                              "error_type")} | {"api_ms": _ms(e.get("api_duration"))})]


def _fact(name: str, keys: tuple, text_key: str | None = None):
    def build(e: dict) -> list[dict]:
        text = e.get(text_key) if text_key else None
        return [dict(event="session", name=name, text=text if isinstance(text, str) else _text(text) if text else None,
                     duration_ms=e.get("duration_ms"), detail={k: e.get(k) for k in keys if e.get(k) is not None})]
    return build


def _turn_end(e: dict) -> list[dict]:
    detail = {k: e.get(k) for k in ("turn_id", "completed", "interrupted", "failed", "turn_exit_reason", "reason")
              if e.get(k) is not None}
    return [dict(event="session", name="turn-end", text=e.get("turn_exit_reason") or e.get("reason"),
                 ok=False if e.get("failed") else None, detail=detail)]


HOOK_EVENTS = {
    "on_session_start": _session_start,
    "pre_llm_call": _prompt,
    "request_shape": _shape,
    "pre_api_request": _request,
    "pre_auxiliary_call": _request,
    "post_api_request": _reply,
    "api_request_error": _request_error,
    "post_tool_call": _tool_result,
    "post_auxiliary_call": _aux_reply,
    "on_session_end": _turn_end,
    "on_session_finalize": _fact("end", ("reason", "new_session_id")),
    "on_session_reset": _fact("reset", ("reason", "new_session_id")),
    "subagent_start": _fact("subagent-start", ("child_session_id", "child_subagent_id", "child_role", "turn_id"), "child_goal"),
    "subagent_stop": _fact("subagent-stop", ("child_session_id", "child_role", "child_status", "turn_id"), "child_summary"),
    "on_skill_lifecycle": _fact("skill", ("action", "skill_name", "provenance", "use_count", "turn_id"), "skill_name"),
    "pre_approval_request": _fact("approval-request", ("pattern_keys", "surface"), "command"),
    "post_approval_response": _fact("approval", ("choice", "decided_by", "surface"), "command"),
}


def _system_blocks(system) -> list[str]:
    """The texts of a system prompt: Anthropic's blocks, or one string (OpenAI-shaped requests)."""
    if isinstance(system, str):
        return [system] if system else []
    return [b.get("text") or "" for b in system or [] if isinstance(b, dict)] + [b for b in system or [] if isinstance(b, str)]


def _tool_name(tool: dict) -> str:
    """A tool's name, in the shape the request has it: Anthropic (name) or OpenAI (function.name)."""
    return tool.get("name") or (tool.get("function") or {}).get("name") or tool.get("type") or "?"


def _ms(seconds) -> int | None:
    return round(float(seconds) * 1000) if isinstance(seconds, (int, float)) else None


def _minus(a, b):
    return a - b if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None


def _inputs(values: dict) -> dict:
    def short(value):
        if isinstance(value, str):
            return value if len(value) <= INPUT_TEXT else f"({len(value):,} chars of text)"
        if isinstance(value, list):
            return [short(v) for v in value]
        if isinstance(value, dict):
            return {k: short(v) for k, v in value.items()}
        return value
    return {k: short(v) for k, v in values.items()}


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


#### [state database entries] ####
def _events(entry: dict) -> list[dict]:
    kind = entry.get("kind")
    if kind == "session":
        return [dict(event="session", name="start", text=_describe(entry),
                     detail={k: entry.get(k) for k in ("source", "created_source", "model", "cwd", "git_branch",
                                                       "parent_session_id", "profile_name", "version")})]
    if kind == "title":
        return [dict(event="session", name="title", text=entry.get("title"),
                     detail={"title": entry.get("title"), "title_source": entry.get("title_source")})]
    role, content = entry.get("role"), entry.get("content") or ""
    if role == "user":
        return [dict(event="prompt", name="user", text=content, chars=len(content))]
    if role == "assistant":
        out = []
        if entry.get("reasoning"):
            out.append(dict(event="model_turn", name="thinking", text=entry["reasoning"], chars=len(entry["reasoning"])))
        if content:
            out.append(dict(event="model_turn", name="text", text=content, chars=len(content),
                            detail={"finish_reason": entry.get("finish_reason")}))
        for call in entry.get("tool_calls") or []:
            fn = (call or {}).get("function") or {}
            args = fn.get("arguments")
            text = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
            out.append(dict(event="tool_call", name=fn.get("name") or (call or {}).get("name"), text=text,
                            target=_target(args), tool_use_id=(call or {}).get("id"), chars=len(text or "")))
        return out or [dict(event="model_turn", name="empty", text="", chars=0)]
    if role == "tool":
        return [dict(event="tool_result", name=entry.get("tool_name"), text=content, chars=len(content),
                     tool_use_id=entry.get("tool_call_id"))]
    if role == "system":
        return [dict(event="injection", name="system", text=content, chars=len(content))]
    return [dict(event="other", name=role, text=content)]


def _target(args) -> str | None:
    """What a tool call acts on: the command it runs, the file or URL it reads or writes, the skill it loads."""
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return None
    if not isinstance(args, dict):
        return None
    for key in ("command", "cmd", "path", "file_path", "filename", "url", "name", "query", "pattern"):
        if isinstance(args.get(key), str) and args[key]:
            return args[key]
    return None


def _describe(entry: dict) -> str:
    parts = [f"started from {entry.get('source')}", f"model {entry.get('model')}", f"in {entry.get('cwd')}"]
    if entry.get("git_branch"):
        parts.append(f"branch {entry['git_branch']}")
    if entry.get("parent_session_id"):
        parts.append(f"child of {entry['parent_session_id']}")
    return ", ".join(p for p in parts if not p.endswith("None"))
