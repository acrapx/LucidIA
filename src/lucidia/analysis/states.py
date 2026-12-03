# The four states every page tells apart, decided here once from the words of the scanners: the pages show them.
#   active     present and turned on
#   inactive   present, but not running, not turned on, or not observed
#   disabled   turned off on purpose in its own configuration
#   problem    something is missing, out of date or odd; the reason says what
import re

from ..contract.profile_contract import ProfileItem

STATES = ("problem", "active", "inactive", "disabled")

# The words of the scanners (clients/*/scan.py, capture/stack) and of the services, by state. A word in none of them,
# or no word at all, is active: it is there.
WORDS = {
    "disabled": {"disabled", "paused", "skipped by hermes", "off"},
    "inactive": {"not enabled", "stopped", "on disk", "downloaded", "present", "known", "not installed", "not observed", "unknown"},
    "problem": {"missing", "unhealthy", "dead", "elsewhere", "error", "unreadable"},
}
_PROBLEM = re.compile(r"fatal|error|fail|dead|unhealthy")
_INACTIVE = re.compile(r"disconnect|stopp|exited|offline|idle|not ")


def of_status(status: str | None) -> str:
    """The state a status word stands for."""
    if not status:
        return "active"
    word = str(status).lower()
    for state, words in WORDS.items():
        if word in words:
            return state
    if _PROBLEM.search(word):
        return "problem"
    if _INACTIVE.search(word):
        return "inactive"
    return "active"


def of_item(item: ProfileItem) -> tuple[str, str | None]:
    """The state of an item of the stack and, for a problem, its reason: its status word, then the flags that make it
    odd. Turned off wins over a flag."""
    state = of_status(item.status)
    if state == "disabled":
        return state, None
    d = item.detail or {}
    seen = d.get("seen") if "scan" in item.sources else d
    reasons = [("missing", item.status == "missing"), ("declared twice", d.get("declared_more_than_once")),
               ("not through the proxy", d.get("not_captured")), ("another version on the wire", d.get("version_seen")),
               ("fails", item.kind == "hook" and isinstance(seen, dict) and seen.get("failed"))]
    reason = next((why for why, flag in reasons if flag), None)
    if reason:
        return "problem", reason
    return state, (str(item.status) if state == "problem" else None)
