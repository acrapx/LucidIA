# Claude Code: where its logs are (capture/harness/claude_code.py), how to read them (parsers/harness/claude_code.py),
# what its events mean (knowledge.py), what its logs and its traffic show of your stack (observe.py) and what its
# requests say about themselves in their headers (headers.py), and what the stack scan reads of it on this machine
# (scan.py).
from ...capture.harness import claude_code as logs
from ...parsers.harness.claude_code import ClaudeCodeParser
from ..base import Client
from .integration import INTEGRATION
from .knowledge import KNOWLEDGE
from .observe import observe, user_agent, uses, wire
from .headers import wire_fields
from .scan import scan

CLIENT = Client(
    id="claude_code", name="Claude Code", short="claude code",
    parser=ClaudeCodeParser(),
    logs=lambda base, sessions: logs.transcripts(base or logs.PROJECTS_DIR, sessions),
    logs_dir=logs.PROJECTS_DIR,
    knowledge=KNOWLEDGE,
    envelope=("<system-reminder>", "</system-reminder>"),
    observe=observe, uses=uses, user_agent=user_agent, wire=wire, wire_fields=wire_fields, scan=scan,
    group_titles={"claude_code": "Claude Code", "settings": "Claude Code settings files", "claude_ai": "claude.ai account"},
    integration=INTEGRATION,
)
