import json
import re
from datetime import datetime
from pathlib import Path

from ...contract.harness_contract import HarnessContract

CLIENT = "claude_code"
HOME = str(Path.home())

# "Base directory for this skill: <folder>": how Claude Code opens a skill's text (2.1.318).
SKILL_DIR = re.compile(r"Base directory for this skill: (\S+)")

# `turnOrigin` of a user line (2.1.318 to 2.1.322; the request says the same in `cc_turn_origin` of its billing header),
# as started_by() words it. human: typed by a person; sdk: sent by a program through the SDK or `claude --print`, whatever
# interface it inherits (`entrypoint` says claude-vscode when a hook runs inside VS Code). Others seen: task_notification,
# and origin.kind coordinator: not listed, so they say nothing.
TURN_ORIGINS = {"human": "person", "sdk": "program"}


#### [ClaudeCodeParser] ####
class ClaudeCodeParser:
    """One entry of a Claude Code transcript (~/.claude/projects/<project>/<session_id>.jsonl, and the subagents'
    <session_id>/subagents/agent-*.jsonl) -> events. The transcript is the client's own record: what it put into the
    context (prompts, injections, tool results), what the model returned, which tools and hooks ran, and (since
    2.1.301) each request it sends (api-request, api-request-shape). Entries without an id (ai-title, last-prompt,
    queue-operation, file-history, api-request-blob...) are bookkeeping: ignored."""

    client = CLIENT

    def parse(self, entry: dict, source: str) -> list[HarnessContract]:
        key = entry_key(entry)
        if not key or not entry.get("timestamp"):
            return []
        events = _events(entry)
        for fields in events:
            fields.pop("text", None)  # read on demand only (texts): the stored entry already holds it
            fields.pop("target", None)  # same (targets)
            fields.pop("inputs", None)  # same (inputs)
        common = dict(
            client=CLIENT,
            started_at=datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")),
            session_id=entry.get("sessionId"),
            event_id=key,
            parent_id=entry.get("parentUuid"),
            subagent=bool(entry.get("isSidechain")),
        )
        return [HarnessContract(raw_ref=f"{raw_ref(entry)}#{i}", **common, **fields) for i, fields in enumerate(events)]

    def texts(self, entry: dict) -> list[str | None]:
        """Readable text of each event parse() returns for this entry, same order (event #n -> texts[n]):
        what it put into the context, or what ran (hook command and output)."""
        return [fields.get("text") for fields in _events(entry)] if entry_key(entry) else []

    def targets(self, entry: dict) -> list[str | None]:
        """What each event parse() returns for this entry acts on, same order: for a tool call, the file it reads or
        writes, the command it runs, the skill it loads (see _target). None for the other events."""
        return [fields.get("target") for fields in _events(entry)] if entry_key(entry) else []

    def inputs(self, entry: dict) -> list[dict | None]:
        """What Claude Code built each event from, same order: the fields of an attachment, the parameters of a
        request (see _inputs, _request). None for the other events: a message or a tool result is its own text."""
        return [fields.get("inputs") for fields in _events(entry)] if entry_key(entry) else []

    def interface(self, entry: dict) -> str | None:
        """Where the session was reached from: `entrypoint`, on every message line of its log (cli, claude-vscode, sdk-cli...)."""
        return entry.get("entrypoint")

    def started_by(self, entry: dict) -> str | None:
        """Who started the turn a user line opens: "person" (typed: `turnOrigin` human, also `origin.kind`) or "program"
        (a hook or a script driving Claude Code: `turnOrigin` sdk). None for any other line, and for another origin
        (task_notification: Claude Code restarting itself after a background task; coordinator) or none written (older
        releases): the line then says nothing about it."""
        if entry.get("type") != "user":
            return None
        origin = entry.get("turnOrigin")
        if origin is None and isinstance(entry.get("origin"), dict):
            origin = entry["origin"].get("kind")
        return TURN_ORIGINS.get(origin)

    def facts(self, entry: dict) -> dict:
        """Facts of the session this entry says, on every message line of its log: the folder it runs in (`cwd`,
        where it started on the first line) and the release of Claude Code (`version`)."""
        found = {"workdir": _home(entry["cwd"]) if entry.get("cwd") else None, "version": entry.get("version")}
        return {k: v for k, v in found.items() if v}


def _events(entry: dict) -> list[dict]:
    kind = entry.get("type")
    if kind == "user":
        return _user(entry)
    if kind == "assistant":
        return _assistant(entry)
    if kind == "attachment":
        return _attachment(entry.get("attachment") or {}, entry)
    if kind == "system":
        return _system(entry)
    if kind == "api-request":
        return _request(entry)
    if kind == "api-request-shape":
        return _request_shape(entry)
    return [dict(event="other", name=kind, text=_text(entry))]


def entry_key(entry: dict) -> str | None:
    """The id of an entry: its uuid; an api-request has its own id, an api-request-shape its hash (written once per
    shape). None: a bookkeeping entry."""
    if entry.get("uuid"):
        return entry["uuid"]
    if entry.get("type") == "api-request":
        return entry.get("id")
    if entry.get("type") == "api-request-shape" and entry.get("shapeHash"):
        return f"shape:{entry['shapeHash']}"
    return None


def raw_ref(entry: dict) -> str:
    """Id of the source entry; each of its events adds #<n>."""
    return f"{CLIENT}:{entry_key(entry)}"


#### [user] ####
# A user entry is what goes back to the model as the user turn: the human's message, or tool results.
def _user(entry: dict) -> list[dict]:
    content = (entry.get("message") or {}).get("content")
    # isMeta: text Claude Code writes itself into the user turn (e.g. after a slash command), not typed.
    text_kind = "injection" if entry.get("isMeta") else "prompt"
    if isinstance(content, str):
        return [dict(event=text_kind, name="text", chars=len(content), text=content)]
    events = []
    for block in content or []:
        if block.get("type") == "tool_result":
            events.append(dict(event="tool_result", tool_use_id=block.get("tool_use_id"),
                               chars=_size(block.get("content")), ok=not block.get("is_error", False),
                               text=_text(block.get("content"))))
        elif block.get("type") == "text":
            events.append(dict(event=text_kind, name="text", chars=len(block.get("text", "")), text=block.get("text")))
        else:  # image, document...
            events.append(dict(event=text_kind, name=block.get("type"), chars=_size(block), text=f"[{block.get('type')}]"))
    return events


#### [assistant] ####
# One API response can be split over several assistant entries (one per content block), all with the same requestId.
# requestRef: the id of the api-request entry that asked for it (the link from that entry to its LLM call).
def _assistant(entry: dict) -> list[dict]:
    message = entry.get("message") or {}
    common = dict(request_id=entry.get("requestId"), detail={"model": message.get("model"), "request_ref": entry.get("requestRef")})
    events = []
    for block in message.get("content") or []:
        kind = block.get("type")
        if kind == "tool_use":
            events.append(dict(event="tool_call", name=block.get("name"), tool_use_id=block.get("id"),
                               chars=_size(block.get("input")), text=_text(block.get("input")),
                               target=_target(block.get("input")), **common))
        else:  # text, thinking, redacted_thinking
            value = block.get(kind) if kind in block else block
            events.append(dict(event="model_turn", name=kind, chars=_size(value), text=_text(value), **common))
    return events


# Input field naming what a tool call acts on, first match wins: a file (Read, Write, Edit...), a command (Bash),
# a skill (Skill), a page, a search, a subagent.
TARGET_KEYS = ("file_path", "notebook_path", "path", "command", "skill", "url", "pattern", "query", "subagent_type")


def _target(tool_input) -> str | None:
    """What a tool call acts on, for a reader ($HOME -> ~ in file paths). None when its input names nothing of the kind."""
    if not isinstance(tool_input, dict):
        return None
    for key in TARGET_KEYS:
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            return _home(value) if key.endswith("path") else value
    return None


#### [attachment] ####
# Attachments are what Claude Code adds around a turn. Those with a renderedRole are rendered into the context
# (CLAUDE.md, reminders, hook output, skill listing...): injections. The others are records only (hook runs, snapshots).
HOOK_RUNS = {"hook_success", "hook_error", "hook_blocking_error", "hook_non_blocking_error", "async_hook_response"}
# Runs that failed, whatever their exit code: the hook could not do its job and the action went on (an http hook
# that got no answer is logged as a non-blocking error with exit code 0). A blocking error is a decision, not a failure.
HOOK_FAILED = {"hook_error", "hook_non_blocking_error"}


def _attachment(att: dict, entry: dict) -> list[dict]:
    return [{**fields, "inputs": _inputs(att)} for fields in _attachment_events(att, entry)]


INPUT_TEXT = 240  # a longer string is the text itself, or a copy of it: said by its size


def _inputs(att: dict) -> dict:
    """The fields of an attachment but its type: what Claude Code built it from. Long strings are said by their
    size, the text shows them."""
    def short(value):
        if isinstance(value, str):
            return value if len(value) <= INPUT_TEXT else f"({len(value):,} chars of text)"
        if isinstance(value, list):
            return [short(v) for v in value]
        if isinstance(value, dict):
            return {k: short(v) for k, v in value.items()}
        return value
    return {k: short(v) for k, v in att.items() if k != "type"}


def _attachment_events(att: dict, entry: dict) -> list[dict]:
    kind = att.get("type")
    detail = {}
    if att.get("hookName") or att.get("hookEvent"):
        detail["trigger"] = att.get("hookName") or att.get("hookEvent")  # e.g. PostToolUse:Bash, SessionStart:startup
    paths = [att["command"]] if att.get("command") else []
    if isinstance(att.get("files"), list):  # instructions: CLAUDE.md files and their @-imports
        paths += [f.get("path") for f in att["files"] if isinstance(f, dict) and f.get("path")]
    if kind == "file" and att.get("filename"):  # a file put into the turn (named with @, or given back after a compaction)
        paths.append(att["filename"])
    if kind == "invoked_skills":  # skills used earlier, given back after a compaction: their folder, from their text
        for skill in att.get("skills") or []:
            found = SKILL_DIR.search(str((skill or {}).get("content") or "")) if isinstance(skill, dict) else None
            if found:
                paths.append(found.group(1))
    paths = [_home(p) for p in paths]
    # The tool call a PostToolUse / PreToolUse hook ran for (other hooks carry an entry uuid here, not a tool id).
    tool = att.get("toolUseID") if str(att.get("toolUseID") or "").startswith("toolu_") else None
    if kind in HOOK_RUNS:
        exit_code = att.get("exitCode")
        name = hook_name(att.get("command")) or f"{'async ' if kind == 'async_hook_response' else ''}{detail.get('trigger')}"
        output = "\n".join(f"{k}:\n{att[k]}" for k in ("stdout", "stderr", "content") if att.get(k))
        return [dict(event="hook", name=name, duration_ms=att.get("durationMs"), tool_use_id=tool,
                     ok=False if kind in HOOK_FAILED else None if exit_code is None else exit_code == 0, paths=paths,
                     detail={**detail, "kind": kind, "exit_code": exit_code},
                     text="\n".join(filter(None, (att.get("command"), output or "(no output)"))))]
    if entry.get("renderedRole"):
        return [dict(event="injection", name=kind, chars=_size(entry.get("rendered")), paths=paths, detail=detail,
                     tool_use_id=tool, text=_text(entry.get("rendered")))]
    return [dict(event="session", name=kind, paths=paths, detail=detail, text=_text(att))]


#### [request] ####
# Claude Code's own record of each request it sends, written just before it leaves (since 2.1.301):
#   api-request        its parameters (model, max_tokens, thinking, context_management, output_config, betas), where
#                      the cache marks go, and its messages: `keep` of the request it continues (`base`), then the
#                      hashes of the others (`tail`: sha256 of each message, keys sorted, cache_control left out)
#   api-request-shape  its system prompt and tool definitions, written once per shape (`shapeHash`)
# Neither names its LLM call: the assistant entries of the reply carry the api-request id (requestRef) next to the
# call's request id; analysis/harness.py joins them. Nothing of it enters the context: it records what does.
def _request(entry: dict) -> list[dict]:
    params = entry.get("params") if isinstance(entry.get("params"), dict) else {}
    tail = entry.get("tail") if isinstance(entry.get("tail"), list) else []
    return [dict(event="request", name="api-request",
                 detail={"base": entry.get("base"), "shape": entry.get("shapeHash"), "keep": entry.get("keep"), "tail": tail,
                         "fields": sorted(params), "query_source": entry.get("querySource")},
                 text=_text({k: entry[k] for k in ("params", "cacheControl", "keep", "tail", "base", "shapeHash") if k in entry}),
                 inputs=_inputs({**params, "cache marks": [{"at": ".".join(map(str, c.get("path") or [])), **(c.get("value") or {})}
                                                           for c in entry.get("cacheControl") or [] if isinstance(c, dict)],
                                 "messages kept from the previous request": entry.get("keep"),
                                 "new messages": len(tail)}))]


def _request_shape(entry: dict) -> list[dict]:
    shape = entry.get("shape") if isinstance(entry.get("shape"), dict) else {}
    system = [b for b in shape.get("system") or [] if isinstance(b, dict)]
    tools = [t for t in shape.get("tools") or [] if isinstance(t, dict)]
    return [dict(event="request", name="api-request-shape",
                 detail={"shape": entry.get("shapeHash"), "system": len(system), "tools": len(tools)},
                 text="\n\n".join(filter(None, [*(b.get("text") for b in system),
                                               "tools: " + ", ".join(t.get("name") or t.get("type") or "?" for t in tools)])),
                 inputs={"system blocks": len(system), "tools": [t.get("name") or t.get("type") or "?" for t in tools]})]


#### [system] ####
def _system(entry: dict) -> list[dict]:
    if entry.get("subtype") == "stop_hook_summary":  # one line for every Stop hook that ran
        return [dict(event="hook", name=hook_name(info.get("command")) or "Stop", duration_ms=info.get("durationMs"),
                     paths=[_home(info["command"])] if info.get("command") else [], detail={"trigger": "Stop"},
                     text=info.get("command"))
                for info in entry.get("hookInfos") or []]
    return [dict(event="session", name=entry.get("subtype"), detail={"level": entry.get("level")},
                 text=_text(entry.get("content") or entry))]


SCRIPT_SUFFIXES = (".hook.ts", ".hook.js", ".hook.sh", ".hook.py", ".ts", ".js", ".py", ".sh")  # longest first: .hook.ts before .ts


def hook_name(command: str | None) -> str | None:
    """What a hook is, for a reader: its script name ($HOME/.claude/hooks/VoiceCompletion.hook.ts -> VoiceCompletion).
    The event that fired it is kept apart (detail.trigger). None without a command: an async response only names its
    trigger, so the caller names it "async <trigger>", never just the trigger (it would read like a duplicate)."""
    if not command:
        return None
    tokens = command.split()  # "$HOME/.claude/hooks/X.hook.ts", or "bun run .../X.ts --flag"
    script = next((t for t in tokens if t.endswith(SCRIPT_SUFFIXES)), tokens[0]).rsplit("/", 1)[-1]
    for suffix in SCRIPT_SUFFIXES:
        if script.endswith(suffix):
            return script[: -len(suffix)]
    return script


def _home(path: str) -> str:
    """$HOME/... and /home/<user>/... -> ~/..., so layer rules read the same on every machine."""
    for prefix in ("$HOME", "${HOME}", HOME):
        if path.startswith(prefix + "/"):
            return "~" + path[len(prefix):]
    return path


def _text(value) -> str:
    """Readable form of a value: strings as is, rendered blocks by their text, anything else as indented JSON."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list) and all(isinstance(v, dict) and isinstance(v.get("content", v.get("text")), str) for v in value):
        return "\n\n".join(v.get("content", v.get("text")) for v in value)
    return json.dumps(value, ensure_ascii=False, indent=2)


def _size(value) -> int:
    """Characters of the text a value puts into the context: strings as is, rendered blocks by their content,
    anything else (tool input, images) as JSON."""
    if value is None:
        return 0
    if isinstance(value, str):
        return len(value)
    if isinstance(value, list) and all(isinstance(v, dict) and isinstance(v.get("content", v.get("text")), str) for v in value):
        return sum(len(v.get("content", v.get("text"))) for v in value)
    return len(json.dumps(value, ensure_ascii=False))
