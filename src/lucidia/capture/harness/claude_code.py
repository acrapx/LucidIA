# Where Claude Code writes its transcripts: one file per session, named after the session id sent in the
# X-Claude-Code-Session-Id header, plus one file per subagent under <session_id>/subagents/.
from pathlib import Path

PROJECTS_DIR = Path.home() / ".claude" / "projects"


#### [transcripts] ####
def transcripts(projects_dir: Path = PROJECTS_DIR, sessions: set[str] | None = None) -> list[Path]:
    """Transcript files of every project, oldest first; only those of `sessions` when given."""
    found = []
    for path in projects_dir.glob("*/*.jsonl"):
        session = path.stem
        if sessions is None or session in sessions:
            found.append(path)
            found.extend(path.parent.glob(f"{session}/subagents/*.jsonl"))
    return sorted(found, key=lambda p: p.stat().st_mtime)
