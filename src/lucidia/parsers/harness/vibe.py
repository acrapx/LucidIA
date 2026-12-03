# Mistral Vibe's log entries -> client-side events. The entries are built by clients/vibe/log.py from its session
# store (its public history, completed by its journal); read in Vibe 3.1.3's sources and in sessions it wrote on this
# machine on 2026-11-18:
#   session  the session: its folder, its model, its agent, its git branch, its parent session (once)
#   title    the title Vibe gave the session
#   entry    one entry of its public history: your message (type message, role user), a notice (type notice: a
#            warning, a hook run started or done), anything else as is
#   reply    one reply of the model: its parts, in order: reasoning (type reasoning), its tool runs (type effect: the
#            tool's qualified name, its input, then its state: status, output), its text (type message, role
#            assistant); with its call's measures from the journal (usage, finish reason, purpose, iteration) when the
#            journal still held them
#   added    a text a hook added to your turn (a session_start hook's context, marked vibe.hookContext), from the
#            journal: the history keeps your message without it. What Vibe adds to a tool's result (the AGENTS.md of
#            the folder a file was read in, in a <vibe_warning> block) is in the tool run itself.
#   hook     a run of one of your hooks (hooks.toml), from the journal: its point, its names, its duration
# Tool names are qualified (file_system.read_file, process.start, skill.read, agents.spawn, mcp_<server>.<tool>): the
# model knows the short name (read_file, bash, skill), the log the qualified one.
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from ...contract.harness_contract import HarnessContract

CLIENT = "vibe"
KINDS = ("session", "title", "entry", "reply", "added", "hook")
# Its hook points in the journal -> the hook types of hooks.toml (its hooks reference): what the pages show.
HOOK_TYPES = {"pre_agent_turn": "pre_agent", "post_agent_turn": "post_agent", "pre_llm_call": "pre_llm",
              "post_llm_call": "post_llm", "pre_tool_call": "pre_tool", "post_tool_call": "post_tool",
              "session_start": "session_start", "session_end": "session_end", "notification": "notification"}
AGENTS_MD = re.compile(r"Contents of (?P<path>\S+AGENTS\.md)")
QUIET_NOTICES = {"hook_run_started", "hook_run_completed"}  # their runs are read from the journal (entries "hook")
INPUT_TEXT = 200


class VibeParser:
    client = CLIENT

    def parse(self, entry: dict, source: str) -> list[HarnessContract]:
        if not entry.get("session") or entry.get("kind") not in KINDS:
            return []
        common = dict(client=CLIENT, started_at=_time(_at(entry)), session_id=entry["session"])
        out = []
        for i, fields in enumerate(_events(entry)):
            for k in ("text", "target", "inputs"):
                fields.pop(k, None)  # read on demand (texts, targets, inputs): the stored entry holds them
            fields.setdefault("event_id", _key(entry))
            out.append(HarnessContract(raw_ref=f"{raw_ref(entry)}#{i}", **common, **fields))
        return out

    def texts(self, entry: dict) -> list[str | None]:
        return [f.get("text") for f in _events(entry)]

    def targets(self, entry: dict) -> list[str | None]:
        return [f.get("target") for f in _events(entry)]

    def inputs(self, entry: dict) -> list[dict | None]:
        return [f.get("inputs") for f in _events(entry)]

    def facts(self, entry: dict) -> dict:
        """The folder the session runs in and Vibe's release, from its start."""
        if entry.get("kind") != "session":
            return {}
        cwd = entry.get("cwd")
        home = str(Path.home())
        workdir = "~" + cwd[len(home):] if cwd and cwd.startswith(home + "/") else cwd
        return {k: v for k, v in {"workdir": workdir, "version": entry.get("version")}.items() if v}

    def started_by(self, entry: dict) -> str | None:
        """Your message: "program" when Vibe says it was injected (a scheduled loop, another program), "person" when it
        says it was not; None when the journal no longer held its turn."""
        if entry.get("kind") != "entry" or entry.get("type") != "message" or entry.get("role") != "user":
            return None
        if "injected" not in entry:
            return None
        return "program" if entry["injected"] else "person"


def _at(entry: dict):
    """Its time in epoch milliseconds."""
    return entry.get("at") if entry.get("kind") in ("session", "title", "added", "hook") else entry.get("createdAt")


def _time(ms) -> datetime:
    try:
        return datetime.fromtimestamp(float(ms or 0) / 1000, timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return datetime.fromtimestamp(0, timezone.utc)


def _key(entry: dict) -> str:
    kind = entry["kind"]
    if kind == "session":
        return "session"
    if kind == "title":
        return "title:" + re.sub(r"\W", "", str(entry.get("title")))[:24]
    return f"{kind}:{entry.get('id')}"


def raw_ref(entry: dict) -> str:
    """Id of the source entry; each of its events adds #<n>."""
    return f"{CLIENT}:{entry['session']}:{_key(entry)}"


#### [events] ####
def _events(entry: dict) -> list[dict]:
    kind = entry.get("kind")
    if kind == "session":
        return [dict(event="session", name="start", text=_describe(entry),
                     detail={k: entry.get(k) for k in ("cwd", "model", "model_name", "agent", "git_branch", "version",
                                                       "parent_session_id", "identity", "root_session_id")
                             if entry.get(k) is not None})]
    if kind == "title":
        return [dict(event="session", name="title", text=entry.get("title"),
                     detail={"title": entry.get("title"), "title_source": entry.get("title_source")})]
    if kind == "entry":
        return _entry(entry)
    if kind == "reply":
        return _reply(entry)
    if kind == "added":
        return _added(entry)
    if kind == "hook":
        return _hook(entry)
    return []


def _content(blocks) -> str:
    if isinstance(blocks, str):
        return blocks
    return "\n".join(b.get("text") or "" for b in blocks or [] if isinstance(b, dict) and isinstance(b.get("text"), str))


def _entry(e: dict) -> list[dict]:
    kind = e.get("type")
    if kind == "message" and e.get("role") == "user":
        text = _content(e.get("content"))
        detail = {"turn_id": e.get("turnId"), "source": e.get("source")}
        if "injected" in e:
            detail["injected"] = e["injected"]
        return [dict(event="prompt", name="user", text=text, chars=len(text), detail=detail)]
    if kind == "notice":
        what = (e.get("detail") or {}).get("kind")
        if what in QUIET_NOTICES:
            return []
        return [dict(event="session", name="notice", text=e.get("message"),
                     ok=False if e.get("level") in ("error", "warning") else None,
                     detail={"level": e.get("level"), "kind": what})]
    if kind == "message":  # a message of another role, outside a reply
        text = _content(e.get("content"))
        return [dict(event="other", name=f"message:{e.get('role')}", text=text)]
    return [dict(event="other", name=str(kind), text=_text({k: v for k, v in e.items() if k != "session"}))]


def _reply(e: dict) -> list[dict]:
    out = []
    for part in e.get("parts") or []:
        kind = part.get("type")
        if kind == "reasoning":
            text = part.get("text") or _content(part.get("summary"))
            out.append(dict(event="model_turn", name="thinking", text=text, chars=len(text or "")))
        elif kind == "message" and part.get("role") == "assistant":
            text = _content(part.get("content"))
            out.append(dict(event="model_turn", name="text", text=text, chars=len(text)))
        elif kind == "effect":
            out += _effect(part)
        else:
            out.append(dict(event="other", name=str(kind), text=_text(part)))
    out = out or [dict(event="model_turn", name="empty", text="", chars=0)]
    call = e.get("call") or {}
    measures = {k: call.get(k) for k in ("usage", "finish_reason", "purpose", "iteration") if call.get(k) is not None}
    for i, fields in enumerate(out):
        fields["detail"] = {**(fields.get("detail") or {}), "turn_id": e.get("turnId"), "reply": e.get("id"),
                            **(measures if i == 0 else {})}
    return out


def _effect(part: dict) -> list[dict]:
    """A tool run: the call the model asked for, then its result once it ran, then the texts Vibe added to the result
    (a <vibe_warning> block: the AGENTS.md of the folder a file was read in, a warning)."""
    detail = part.get("detail") or {}
    name = detail.get("toolName") or part.get("title") or "?"
    args = detail.get("input")
    args_text = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False) if args is not None else ""
    use = part.get("toolCallId")
    call = dict(event="tool_call", name=name, text=args_text, target=_target(args), tool_use_id=use,
                chars=len(args_text), detail={"kind": detail.get("kind")})
    state = part.get("state") or {}
    output = state.get("output")
    result_text, warnings, structured = _result(output) if output is not None else (state.get("outputText") or "", [], None)
    success = (state.get("display") or {}).get("success")
    status = part.get("generationStatus")
    result = dict(event="tool_result", name=name, text=result_text, chars=len(result_text), tool_use_id=use,
                  ok=success if isinstance(success, bool) else None if status == "completed" else False,
                  detail={k: v for k, v in {"status": state.get("status") or status, "decision": state.get("decision"),
                                            "approval": state.get("approvalSource"),
                                            "structured_sent": structured}.items() if v is not None and v != ""})
    added = []
    for text in warnings:
        found = AGENTS_MD.search(text)
        added.append(dict(event="injection", name="agents_md" if found else "vibe_warning", text=text, chars=len(text),
                          tool_use_id=use, paths=[_home(found.group("path"))] if found else [],
                          detail={"where": "tool_result", "tool": name}))
    return [call, result, *added]


WARNING = re.compile(r"^\s*<vibe_warning>")


def _result(output) -> tuple[str, list[str], bool | None]:
    """What the model gets of a tool's result, as Vibe sends it (checked on the wire, 3.1.3): its text blocks when it
    has any, else its structured content as JSON. -> (the tool's own text, the <vibe_warning> blocks Vibe added,
    whether the structured content was sent)."""
    if isinstance(output, str):
        return output, [], None
    if not isinstance(output, dict):
        return _text(output), [], None
    blocks = [b["text"] for b in output.get("content") or [] if isinstance(b, dict) and isinstance(b.get("text"), str)]
    warnings = [t for t in blocks if WARNING.match(t)]
    own = [t for t in blocks if not WARNING.match(t)]
    structured = output.get("structured_content")
    sent = not blocks and structured is not None
    if sent:
        own.append(json.dumps(structured, ensure_ascii=False, separators=(",", ":")))
    if output.get("error") is not None:
        own.append(_text(output["error"]))
    return "\n".join(own), warnings, sent if structured is not None else None


def _added(e: dict) -> list[dict]:
    text = e.get("text") or ""
    found = AGENTS_MD.search(text)
    if e.get("where") == "turn":
        name = "hook_context"
    elif found:
        name = "agents_md"
    else:
        name = "hook_output"
    paths = [_home(found.group("path"))] if found else []
    return [dict(event="injection", name=name, text=text, chars=len(text), paths=paths, tool_use_id=e.get("tool_call_id"),
                 detail={"hook": HOOK_TYPES.get(e.get("hook"), e.get("hook")), "bindings": e.get("bindings"),
                         "where": e.get("where"), "turn_id": e.get("turn")})]


def _hook(e: dict) -> list[dict]:
    names = [str(b).split(":", 1)[-1] for b in e.get("bindings") or []]
    point = HOOK_TYPES.get(e.get("hook"), e.get("hook"))
    return [dict(event="hook", name=point, text=", ".join(names), duration_ms=e.get("duration_ms"), ok=e.get("ok"),
                 tool_use_id=e.get("tool_call_id"), detail={"hooks": names, "turn_id": e.get("turn")})]


def _target(args) -> str | None:
    """What a tool call acts on: the command it runs, the file or URL it reads or writes, the skill it loads."""
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return None
    if not isinstance(args, dict):
        return None
    for key in ("command", "cmd", "path", "file_path", "filename", "url", "name", "query", "pattern", "config_name"):
        if isinstance(args.get(key), str) and args[key]:
            return args[key]
    return None


def _describe(e: dict) -> str:
    parts = [f"model {e.get('model_name') or e.get('model')}", f"agent {e.get('agent')}", f"in {e.get('cwd')}"]
    if e.get("git_branch"):
        parts.append(f"branch {e['git_branch']}")
    if e.get("parent_session_id"):
        parts.append(f"from session {e['parent_session_id']}")
    return ", ".join(p for p in parts if not p.endswith("None"))


def _home(path: str) -> str:
    home = str(Path.home())
    return "~" + path[len(home):] if path.startswith(home + "/") else path


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)
