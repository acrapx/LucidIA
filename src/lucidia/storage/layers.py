# Layer rules: who produced a client-side event (the harness itself, a layer installed on top of it...). The table is
# one RuleTable (rules.py), kept with the request labels in labels.sqlite, matched when events are read: a new or
# edited rule applies at once to every event already collected.
from ..contract.layer_contract import ANY, LayerRule
from .rules import RuleTable, literal_length, pattern_regex

SCHEMA = """
CREATE TABLE IF NOT EXISTS layer_rules (
    id           INTEGER PRIMARY KEY,
    client       TEXT NOT NULL,          -- * = any client
    event        TEXT NOT NULL,          -- * = any event kind
    name         TEXT NOT NULL,          -- pattern, * = any name
    path         TEXT NOT NULL,          -- pattern on the event's paths, '' = no condition
    layer        TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    updated_at   TEXT NOT NULL,
    UNIQUE (client, event, name, path)
);
"""
MAX_LAYER = 40


def _checked(rule: LayerRule) -> LayerRule:
    """Same rule with its fields trimmed and its empty conditions turned into ANY, or ValueError."""
    for name in ("client", "event", "name", "path", "layer", "description"):
        setattr(rule, name, getattr(rule, name).strip())
    rule.client, rule.event, rule.name = rule.client or ANY, rule.event or ANY, rule.name or ANY
    if not rule.layer or len(rule.layer) > MAX_LAYER:
        raise ValueError(f"layer: 1 to {MAX_LAYER} characters")
    return rule


store = RuleTable("layer_rules", LayerRule, SCHEMA, "layer, client, event, name, path", _checked,
                  lambda r: "a rule with these conditions already exists")


#### [LayerMatcher] ####
class LayerMatcher:
    """Finds the layer of an event. A rule matches when all its conditions hold: client and event equal (or *), name
    matching its pattern, and, when the rule has a path, at least one of the event's paths matching it. Patterns:
    * = any text without /, ** = any text. The most specific rule wins: longest path, then longest name, then a given
    event over any event, a given client over any client, then the oldest rule. No rule: None (unresolved)."""

    def __init__(self, rules: list[LayerRule]):
        def specificity(r: LayerRule):
            return (-literal_length(r.path), -literal_length(r.name if r.name != ANY else ""), r.event == ANY, r.client == ANY, r.id or 0)
        self._rules = [(r, pattern_regex(r.name), pattern_regex(r.path) if r.path else None)
                       for r in sorted(rules, key=specificity)]

    def match(self, event: dict) -> LayerRule | None:
        """`event`: HarnessContract fields (client, event, name, paths)."""
        for rule, name_re, path_re in self._rules:
            if rule.client not in (ANY, event.get("client")) or rule.event not in (ANY, event.get("event")):
                continue
            if rule.name != ANY and not name_re.fullmatch(event.get("name") or ""):
                continue
            if path_re and not any(path_re.fullmatch(p) for p in event.get("paths") or []):
                continue
            return rule
        return None

    def layer(self, event: dict) -> str | None:
        """The parser's layer when it set one, else the matching rule's."""
        if event.get("layer"):
            return event["layer"]
        rule = self.match(event)
        return rule.layer if rule else None
