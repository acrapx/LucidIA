# LifeOS, a layer on top of Claude Code. What it adds through the client (hooks, texts, skills) is read in the client's
# log and attributed to it by the layer rules (settings › Layers). What it decides on its own is in its own logs
# (~/.claude/LIFEOS/MEMORY/OBSERVABILITY/*.jsonl, one JSON line per record, written by its hooks): read here as events
# of the Claude Code session they belong to, marked layer "lifeos" (SOURCE, read by the collector like a client's log).
# Read on 2026-11-04 (LifeOS 7.40.4). Not read: tool-activity and tool-failures (the client's own log already has every
# tool call), and the logs that name no session (memory-health, model-rung, verification-gate, permission-decisions...).
import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path

from ...capture.stack.base import HOME, existing, home
from ...contract.harness_contract import HarnessContract
from ...contract.integration_contract import Integration
from ...contract.profile_contract import ProfileItem

LAYER, CLIENT = "lifeos", "claude_code"
LIFEOS_DIR = Path(os.environ.get("LIFEOS_DIR") or HOME / ".claude" / "LIFEOS")
CLAUDE_MD = HOME / ".claude" / "CLAUDE.md"
LOG_DIR = LIFEOS_DIR / "MEMORY" / "OBSERVABILITY"
TRANSCRIPTS = HOME / ".claude" / "projects"
# The logs read, and what each record is, for the pages (labels and origins, merged into the client's knowledge).
RECORDS = {
    "prompt-processing": ("prompt handled", "How LifeOS handled your message before Claude Code sent it: its tab title, the path it took, how long it took."),
    "format-gate": ("format check", "LifeOS checked the reply against its response format (banner, closer, length). A flag is told to the model at your next message."),
    "writing-gate": ("writing check", "LifeOS checked the reply for weak writing patterns."),
    "spend-audit": ("spend audit", "LifeOS judged whether the turn used the right capabilities (skills, agents) for the ask."),
    "subagent-events": ("subagent", "A subagent started or stopped: its type, model, task, duration."),
    "config-changes": ("config change", "A change to Claude Code's settings that LifeOS noticed."),
    "isa-render": ("ISA render", "LifeOS rendered the ISA files touched in the turn."),
    "isa-rework": ("ISA rework", "An ISA went back to an earlier phase."),
    "algo-nudge-routing": ("skill nudge", "LifeOS matched your message against the skills' USE WHEN: the nudge it added to your turn."),
}
BY = "LifeOS, for its own logs (never sent)"
KNOWLEDGE = {"labels": {name: label for name, (label, _) in RECORDS.items()},
             "origins": {name: {"short": label, "by": BY, "why": why} for name, (label, why) in RECORDS.items()}}


def logs(base: Path | None = None, sessions: set[str] | None = None) -> list[Path]:
    folder = base or LOG_DIR
    return [folder / f"{name}.jsonl" for name in RECORDS if (folder / f"{name}.jsonl").is_file()]


#### [scan] ####
def scan() -> list[ProfileItem]:
    """The layer as installed on this machine, for the stack page: its folder, its version (the header of CLAUDE.md,
    which names it), its system prompt and hooks."""
    if not LIFEOS_DIR.is_dir():
        return []
    head = CLAUDE_MD.read_text(encoding="utf-8", errors="replace")[:400] if CLAUDE_MD.is_file() else ""
    version = re.search(r"LifeOS (\d+\.\d+\.\d+)", head)
    system_prompt = LIFEOS_DIR / "LIFEOS_SYSTEM_PROMPT.md"
    user = LIFEOS_DIR / "USER"
    return [ProfileItem("clients", LAYER, "layer", "LifeOS", ["scan"], version=version.group(1) if version else None,
                        status="installed",
                        paths=[home(LIFEOS_DIR), home(CLAUDE_MD)] + existing(system_prompt, HOME / ".claude" / "hooks")
                        + ([home(user) + (f"  → {home(user.resolve())}" if user.is_symlink() else "")] if user.exists() else []),
                        summary="configuration layer on top of Claude Code: CLAUDE.md, system prompt, hooks, skills, agents",
                        detail={"on": CLIENT, "user_dir_is_symlink": user.is_symlink()})]  # the harness it sits on


_FULL: dict[str, str] = {}


def _session(entry: dict) -> str | None:
    """Its Claude Code session; a short one (8 characters, algo-nudge-routing) completed from the transcript names."""
    sid = entry.get("session_id") or entry.get("session")
    if not isinstance(sid, str) or not sid:
        return None
    if len(sid) >= 36:
        return sid
    if sid not in _FULL:
        found = next(iter(sorted(TRANSCRIPTS.glob(f"*/{sid}*.jsonl"))), None) if TRANSCRIPTS.is_dir() else None
        _FULL[sid] = found.stem if found else None
    return _FULL[sid]


def _text(e: dict) -> str:
    """A record as lines "field: value", without its time and session (shown beside it)."""
    return "\n".join(f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}" for k, v in e.items()
                     if k not in ("ts", "timestamp", "session_id", "session"))[:4000]


#### [LifeOSLogParser] ####
class LifeOSLogParser:
    client = CLIENT

    def parse(self, entry: dict, source: str) -> list[HarnessContract]:
        name, at, sid = Path(source).stem, entry.get("timestamp") or entry.get("ts"), _session(entry)
        if name not in RECORDS or not at or not sid:
            return []
        try:
            when = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
        except ValueError:
            return []
        key = hashlib.sha1(json.dumps(entry, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
        ok = False if entry.get("decision") in ("flag", "block", "fail") else None
        detail = {k: v for k, v in entry.items() if k not in ("ts", "timestamp", "session_id", "session")}
        return [HarnessContract(client=CLIENT, raw_ref=f"{LAYER}:{name}:{key}#0", event="session", name=name, layer=LAYER,
                                started_at=when, session_id=sid, event_id=f"{name}:{key}", ok=ok, detail=detail)]

    def texts(self, entry: dict) -> list[str | None]:
        return [_text(entry)]

    def targets(self, entry: dict) -> list[str | None]:
        return [None]

    def inputs(self, entry: dict) -> list[dict | None]:
        return [None]


class _Source:
    """A layer's own logs, read by the collector like a client's (capture/harness/collector.py)."""
    id, client, parser, knowledge = LAYER, CLIENT, LifeOSLogParser(), KNOWLEDGE
    group_titles = {LAYER: "LifeOS"}  # the title of its group on the stack page
    logs = staticmethod(logs)
    scan = staticmethod(scan)


SOURCE = _Source()

INTEGRATION = Integration(
    id="lifeos", name="LifeOS", category="layer", status="partial",
    summary="Layer on top of Claude Code: the harness's log, and its own logs.",
    captures=(
        "Hooks, injected texts, skills",
        "Its own logs",
        "Its version (stack scan)",
    ),
    connect=(
        "Layer rules: settings › Layers",
    ),
    limits=(
        "Logs naming no session",
        "Hook outputs: by layer rules",
    ),
    code=("parsers/harness/lifeos.py", "storage/layers.py"),
    checked={"version": "7.40.4", "on": "2026-11-04", "what": "its logs (MEMORY/OBSERVABILITY)"},
    seen=("layer", "lifeos"), version="lifeos", logo="lifeos.png",  # its version: the stack scan (CLAUDE.md header)
)
