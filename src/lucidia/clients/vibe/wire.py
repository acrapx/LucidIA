# What a request says about Mistral Vibe. Read in its sources (vibe/app_server/_completion_attribution.py,
# mistralai_vibe_local_harness/vibe/adapters/) and in its requests on 2026-11-18 (Vibe 3.1.3):
#   - to Mistral's API (its Mistral SDK): User-Agent mistral-client-python/Mistral-Vibe/<version>, a header x-affinity
#     (the session id), and a `metadata` object in the body: session_id, call_type (main_call: the first call after your
#     message; secondary_call: the calls after a tool result, and compaction; title_generation, worktree_title,
#     smart_approve: side calls), agent_entrypoint (cli, acp, desktop, programmatic), client_name, version;
#   - to another provider (OpenAI-compatible, Anthropic...): no metadata, the SDK's own User-Agent, x-affinity only. It
#     is taken as Vibe's when that session is in Vibe's session store.
from pathlib import Path

from . import log

MAIN_CALLS = {"main_call", "secondary_call"}
UA_MARK = "mistral-vibe/"


def _metadata(request: dict) -> dict:
    meta = request.get("metadata") if isinstance(request, dict) else None
    return meta if isinstance(meta, dict) else {}


def _is_vibe(headers: dict[str, str], meta: dict) -> bool:
    return (meta.get("call_source") == "vibe_code" or str(meta.get("client_name") or "").startswith("vibe_")
            or UA_MARK in (headers.get("user-agent") or "").lower())


def _known(session_id: str) -> bool:
    """A session of Vibe's store on this machine."""
    if not session_id or "/" in session_id or session_id.startswith("."):
        return False
    return (log.sessions_root() / log.STORE / session_id / log.META).is_file()


#### [wire_fields] ####
def wire_fields(path: str, headers: dict[str, str], request: dict, response: dict) -> dict:
    meta = _metadata(request)
    mine = _is_vibe(headers, meta)
    affinity = headers.get("x-affinity")
    if mine and isinstance(meta.get("session_id"), str):
        found = {"session_id": meta["session_id"], "session_source": "body"}
    elif affinity and (mine or _known(affinity)):
        found = {"session_id": affinity, "session_source": "header"}
    elif mine:
        found = {}
    else:
        return {}
    call_type = meta.get("call_type")
    if call_type:
        found["request_class"] = "main" if call_type in MAIN_CALLS else "auxiliary"
    elif found and isinstance(request, dict) and isinstance(request.get("messages"), list):
        found["request_class"] = "main" if request.get("tools") else "auxiliary"
    return found


def entrypoint(request: dict) -> str | None:
    """The interface a request of Vibe was sent from (agent_entrypoint of its metadata), None when it does not say."""
    value = _metadata(request).get("agent_entrypoint")
    return value if isinstance(value, str) and value else None


def store() -> Path:
    return log.sessions_root() / log.STORE
