# Request type labels: what a type of request is for, written by the user. The table is one RuleTable (rules.py): the
# rules live in labels.sqlite, matched when calls are read, never written into the calls.
import re

from ..contract.label_contract import ANY_METHOD, LabelRule
from .rules import RuleTable, literal_length, pattern_regex

SCHEMA = """
CREATE TABLE IF NOT EXISTS label_rules (
    id           INTEGER PRIMARY KEY,
    vendor       TEXT NOT NULL,
    method       TEXT NOT NULL,          -- HTTP method, or * for any
    path         TEXT NOT NULL,          -- path pattern, see LabelMatcher
    label        TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    updated_at   TEXT NOT NULL,          -- ISO 8601, UTC
    UNIQUE (vendor, method, path)
);
"""
MAX_LABEL = 60
METHOD = re.compile(r"[A-Z]{3,10}")


def _checked(rule: LabelRule) -> LabelRule:
    """Same rule with its fields trimmed, or ValueError."""
    rule.vendor, rule.path = rule.vendor.strip(), rule.path.strip()
    rule.label, rule.description = rule.label.strip(), rule.description.strip()
    rule.method = rule.method.strip().upper() or ANY_METHOD
    if not rule.vendor:
        raise ValueError("vendor is required")
    if not rule.label or len(rule.label) > MAX_LABEL:
        raise ValueError(f"label: 1 to {MAX_LABEL} characters")
    if rule.method != ANY_METHOD and not METHOD.fullmatch(rule.method):
        raise ValueError(f"method: an HTTP method (GET, POST...) or {ANY_METHOD} for any")
    if not rule.path.startswith("/") or "?" in rule.path:
        raise ValueError("path: starts with /, no query string")
    return rule


store = RuleTable("label_rules", LabelRule, SCHEMA, "vendor, path, method", _checked,
                  lambda r: f"{r.method} {r.path} ({r.vendor}) already has a label")


#### [LabelMatcher] ####
class LabelMatcher:
    """Finds the rule of a call. Path pattern: * = any text inside one path segment (no /), ** = any text, anything
    else is literal. The query string is ignored. When several rules match, the most specific one wins: the most
    literal characters, then a given method over any method, then the oldest rule."""

    def __init__(self, rules: list[LabelRule]):
        ordered = sorted(rules, key=lambda r: (-literal_length(r.path), r.method == ANY_METHOD, r.id or 0))
        self._rules = [(rule, pattern_regex(rule.path)) for rule in ordered]

    def match(self, vendor: str | None, method: str | None, endpoint: str | None) -> LabelRule | None:
        path = (endpoint or "").split("?")[0]
        for rule, regex in self._rules:
            if rule.vendor == vendor and rule.method in (ANY_METHOD, method) and regex.fullmatch(path):
                return rule
        return None


#### [suggest_path] ####
# Path segments that are ids, not names: replaced by * so the rule covers every call of that type.
# A random token after a word prefix keeps the prefix: cse_01Hx... -> cse_*, sdk-zAZezf... -> sdk-*.
PREFIXED_TOKEN = re.compile(r"([A-Za-z]+[_-])([A-Za-z0-9]{8,})")
BARE_TOKEN = re.compile(r"[A-Za-z0-9-]{8,}")


def suggest_path(endpoint: str) -> str:
    """Path pattern for a new rule from one call: query string dropped, id-like segments turned into *."""
    return "/".join(_generalize(segment) for segment in endpoint.split("?")[0].split("/"))


def _generalize(segment: str) -> str:
    if segment.isdigit():
        return "*"
    prefixed = PREFIXED_TOKEN.fullmatch(segment)
    if prefixed and _is_random(prefixed.group(2)):
        return prefixed.group(1) + "*"
    return "*" if BARE_TOKEN.fullmatch(segment) and _is_random(segment) else segment


def _is_random(token: str) -> bool:
    """A digit or an uppercase letter inside a long token: generated, not a word (bootstrap, count_tokens...)."""
    return any(c.isdigit() for c in token) or any(c.isupper() for c in token[1:])
