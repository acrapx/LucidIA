# Exact token counts from the Messages API (POST /v1/messages/count_tokens), on demand only: the same request body as
# a call, its tokens counted by the provider. Free, rate-limited apart from the Messages API (provider docs, checked
# 2026-10-30). What this module knows of the Anthropic API:
#   rebuild      the whole context of a captured call: a request that continues a thread the provider holds
#                (thread.type "continue") carries only what is new; the thread is followed back call by call
#                (thread.previous_message_id = the id of the message a call returned), each reply put back as the
#                assistant turn, until the request that created it, whose system prompt and tools the provider holds
#   payload      what count_tokens accepts of it: model, system, tools, messages, thinking. Server tools are removed
#                (count_tokens refuses them), as are deferred tool definitions never loaded (not in the context)
#   count        one request to count_tokens, outside the proxy, with the credentials of this machine
# Nothing here runs unless a person asks for a count on the dashboard.
import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request

from ..parsers.llm.anthropic import reply_blocks, response_id
from ..storage import repository
from .base import CountError

URL = "https://api.anthropic.com/v1/messages/count_tokens"
VERSION = "2023-06-01"
OAUTH_BETA = "oauth-2025-04-20"
TIMEOUT = 60
# Content blocks of a server tool (run by the provider): count_tokens refuses the tools, so their blocks go too.
SERVER_BLOCKS = {"server_tool_use", "web_search_tool_result", "web_fetch_tool_result", "code_execution_tool_result",
                 "bash_code_execution_tool_result", "text_editor_code_execution_tool_result", "tool_search_tool_result",
                 "mcp_tool_use", "mcp_tool_result"}


#### [credentials] ####
def credentials() -> tuple[dict, str]:
    """Headers that authenticate a count, and where they come from: ANTHROPIC_API_KEY, else ANTHROPIC_AUTH_TOKEN,
    else the active profile of the `ant` CLI (`ant auth login`). Never the tokens seen in the captured traffic."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key:
        return {"x-api-key": key}, "ANTHROPIC_API_KEY"
    token = os.environ.get("ANTHROPIC_AUTH_TOKEN")
    source = "ANTHROPIC_AUTH_TOKEN"
    if not token and shutil.which("ant"):
        try:
            done = subprocess.run(["ant", "auth", "print-credentials", "--access-token"], capture_output=True, text=True, timeout=20)
            token, source = done.stdout.strip() if done.returncode == 0 else "", "the ant CLI profile"
        except (OSError, subprocess.SubprocessError):
            token = ""
    if token:
        return {"authorization": f"Bearer {token}", "_oauth": "1"}, source
    raise CountError("No credentials to ask the provider for a count: set ANTHROPIC_API_KEY in the environment of "
                     "`lucidia dashboard`, or run `ant auth login`.")


#### [rebuild] ####
class Context:
    """The whole context of one call, rebuilt: the request as the model read it."""

    def __init__(self, call: dict, body: dict, system, messages: list, tools: list, betas: list[str], prev_end: int | None,
                 chain: list[int]):
        self.call, self.body, self.system, self.messages, self.tools, self.betas = call, body, system, messages, tools, betas
        self.prev_end = prev_end  # messages[:prev_end]: the input of the call before it in the thread (ends on a user turn)
        self.chain = chain        # seq of the calls followed, oldest first
        self.notes: list[str] = []


def index(conn, session_calls: list[dict]) -> dict[str, dict]:
    """The calls of a session by the id of the message each returned: how a thread is followed back."""
    found = {}
    for c in session_calls:
        if c.get("api_format") != "anthropic_messages":
            continue
        raw = repository.get_raw_contract(conn, c.get("raw_ref") or "")
        rid = response_id(raw.response_body) if raw else None
        if rid:
            found[rid] = c
    return found


def _body(conn, call: dict, cache: dict) -> tuple[dict, dict]:
    if call["seq"] in cache:
        return cache[call["seq"]]
    raw = repository.get_raw_contract(conn, call.get("raw_ref") or "")
    if raw is None:
        raise CountError(f"The raw request of call #{call['seq']} was not stored.")
    try:
        body = json.loads(raw.request_body or b"{}")
    except ValueError as e:
        raise CountError(f"The request of call #{call['seq']} is not JSON.") from e
    headers = {k.lower(): v for k, v in raw.request_headers}
    cache[call["seq"]] = body, {"headers": headers, "response": raw.response_body}
    return cache[call["seq"]]


def rebuild(conn, call: dict, by_id: dict[str, dict], cache: dict | None = None) -> Context:
    """The whole context of `call`. A request that continues a thread is joined to the calls before it in that thread
    (by_id: index()), each one's reply put back between them, up to the request that created the thread. `cache`:
    the requests already read, shared across the rounds of a session."""
    cache = {} if cache is None else cache
    chain = [call]
    bodies = {call["seq"]: _body(conn, call, cache)}
    while True:
        thread = bodies[chain[0]["seq"]][0].get("thread") or {}
        if thread.get("type") != "continue":
            break
        before = by_id.get(thread.get("previous_message_id"))
        if before is None or before["seq"] >= chain[0]["seq"]:
            raise CountError(f"Call #{chain[0]['seq']} continues a thread whose earlier call was not captured: "
                             "its whole context cannot be rebuilt.")
        chain.insert(0, before)
        bodies[before["seq"]] = _body(conn, before, cache)
    messages, prev_end, tools = [], None, []
    for n, c in enumerate(chain):
        body, raw = bodies[c["seq"]]
        if n:
            prev_end = len(messages)  # the call before ended its input here; its reply comes next
            reply = reply_blocks(bodies[chain[n - 1]["seq"]][1]["response"])
            if not reply:
                raise CountError(f"The reply of call #{chain[n - 1]['seq']} was not captured: the thread cannot be rebuilt.")
            messages.append({"role": "assistant", "content": reply})
        messages += body.get("messages") or []
        tools = body.get("tools") or tools
    # The system prompt the provider holds: the one of the request that created the thread (a request that continues it
    # sends only its billing header there). Checked on real traffic: the cache read of a continuing call matches the
    # input of the call before it, that system prompt included.
    system = bodies[chain[0]["seq"]][0].get("system")
    body, raw = bodies[call["seq"]]
    betas = [b.strip() for b in (raw["headers"].get("anthropic-beta") or "").split(",") if b.strip()]
    return Context(call, body, system, messages, tools, betas, prev_end, [c["seq"] for c in chain])


#### [payload] ####
def payload(ctx: Context, messages: list | None = None, setup: bool = True) -> dict:
    """What count_tokens gets: model, system, tools, messages, thinking. Server tools and their blocks removed, deferred
    tools never loaded removed (not in the context), cache markers kept (accepted, ignored)."""
    messages = ctx.messages if messages is None else messages
    loaded = _referenced(messages)
    tools, dropped_server, dropped_deferred = [], [], 0
    for t in ctx.tools if setup else []:
        if not isinstance(t, dict):
            continue
        # a server tool, but the advisor: count_tokens accepts it (its count covers the executor's first call)
        if t.get("type") and t.get("type") != "custom" and "input_schema" not in t and not t["type"].startswith("advisor"):
            dropped_server.append(t.get("name") or t.get("type"))
            continue
        if t.get("defer_loading"):
            if t.get("name") not in loaded:
                dropped_deferred += 1
                continue
            t = {k: v for k, v in t.items() if k != "defer_loading"}  # loaded: its definition is in the context
        tools.append(t)
    cleaned, removed = [], 0
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):
            kept = [b for b in content if not (isinstance(b, dict) and b.get("type") in SERVER_BLOCKS)]
            removed += len(content) - len(kept)
            m = {**m, "content": kept or [{"type": "text", "text": "."}]}
        cleaned.append(m)
    out = {"model": ctx.call.get("model") or ctx.body.get("model"), "messages": cleaned}
    if setup and ctx.system:
        out["system"] = ctx.system
    if tools:
        out["tools"] = tools
    if ctx.body.get("thinking"):
        out["thinking"] = ctx.body["thinking"]
    notes = []
    if dropped_server:
        notes.append(f"server tools removed (count_tokens refuses them): {', '.join(dropped_server)}")
    if dropped_deferred:
        notes.append(f"{dropped_deferred} deferred tool definitions left out: listed by name only, never loaded")
    if removed:
        notes.append(f"{removed} server tool blocks removed from the messages")
    for n in notes:
        if n not in ctx.notes:
            ctx.notes.append(n)
    return out


def _referenced(messages: list) -> set[str]:
    """Deferred tools loaded by a tool search: their tool_reference blocks."""
    found = set()
    for m in messages:
        for part in m.get("content") or [] if isinstance(m, dict) else []:
            inner = part.get("content") if isinstance(part, dict) else None
            for ref in inner if isinstance(inner, list) else []:
                if isinstance(ref, dict) and ref.get("type") == "tool_reference":
                    found.add(ref.get("tool_name"))
    return found


#### [count] ####
def count(body: dict, betas: list[str], auth: dict) -> int:
    """input_tokens of one body, from count_tokens. The proxy is bypassed: a count is not a call of the session."""
    headers = {"content-type": "application/json", "anthropic-version": VERSION,
               **{k: v for k, v in auth.items() if not k.startswith("_")}}
    wanted = [b for b in betas if b != OAUTH_BETA] + ([OAUTH_BETA] if auth.get("_oauth") else [])
    if wanted:
        headers["anthropic-beta"] = ",".join(wanted)
    request = urllib.request.Request(URL, data=json.dumps(body).encode(), headers=headers, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=TIMEOUT) as response:
            return int(json.loads(response.read())["input_tokens"])
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        try:
            detail = json.loads(detail)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            pass
        raise CountError(f"count_tokens answered HTTP {e.code}: {detail}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise CountError(f"count_tokens could not be reached: {e}") from e
