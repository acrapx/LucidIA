# What Claude Code says about itself in its requests: the session they belong to, the role of the call, the tools run
# since the previous call. Read from any request the proxy captures, whatever the provider's parser.
import re

REMOTE_SESSION = re.compile(r"cse_\w+")


#### [wire_fields] ####
def wire_fields(path: str, headers: dict[str, str], request: dict, response: dict) -> dict:
    """Contract fields of a Claude Code request (headers: lowercase names), only where they are certain. Session:
    - inference calls: the X-Claude-Code-Session-Id header;
    - telemetry batch: the session_id of its events, when they all name the same session;
    - feature flags: attributes.sessionId;
    - Remote Control (/v1/code/sessions...): the remote session cse_... only. The storage resolves it to a local
      session through the request_id of the API calls its worker events mirror (linked_request_ids).
    Anything else (account, config, MCP registry) carries no session: left unlinked."""
    path = path.split("?")[0]
    found = {"request_class": headers.get("x-claude-code-request-class"),
             "prev_tool_durations_ms": _tool_durations(headers.get("x-claude-code-prev-tool-durations"))}
    if headers.get("x-claude-code-session-id"):
        found.update(session_id=headers["x-claude-code-session-id"], session_source="header")
    elif path.startswith("/api/event_logging/"):
        events = request.get("events") if isinstance(request.get("events"), list) else []
        sessions = {_dict(_dict(e).get("event_data")).get("session_id") for e in events} - {None}
        if len(sessions) == 1 and isinstance(only := next(iter(sessions)), str):
            found.update(session_id=only, session_source="body")
    elif path.startswith("/api/eval/"):
        if isinstance(sid := _dict(request.get("attributes")).get("sessionId"), str):
            found.update(session_id=sid, session_source="body")
    elif path.startswith("/v1/code/sessions"):
        in_path = REMOTE_SESSION.search(path)
        found["remote_session_id"] = in_path.group(0) if in_path else _dict(response.get("session")).get("id")
        events = request.get("events") if isinstance(request.get("events"), list) else []
        quoted = [_dict(_dict(e).get("payload")).get("request_id") for e in events]
        found["linked_request_ids"] = list(dict.fromkeys(r for r in quoted if isinstance(r, str)))
    return found


def _tool_durations(value: str | None) -> list[tuple[str, int]]:
    """x-claude-code-prev-tool-durations: "Bash=43" (ms, checked against the gap between calls). Several tools:
    separator not seen yet, so commas, semicolons and spaces are all accepted."""
    return [(name, int(ms)) for name, ms in re.findall(r"([^\s,;=]+)=(\d+)", value or "")]


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}
