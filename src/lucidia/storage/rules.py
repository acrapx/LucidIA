# Hand-written rules (request type labels, layer rules): one database of their own, labels.sqlite in the data folder, so
# deleting the captured data never touches them. A rule is matched when calls or events are read, never written into
# them: a new or edited rule applies at once to everything already collected. Every kind of rule is one RuleTable (its
# table, its dataclass, its checks); what a kind matches on lives in its own module (labels.py, layers.py).
import re
import sqlite3
from dataclasses import fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ..config import LABELS_DB_FILE

TABLES: list["RuleTable"] = []  # every kind of rule, registered when its module is imported: `connect` creates their tables


class RuleConflict(Exception):
    """Another rule of the same kind already has these conditions."""


#### [RuleTable] ####
class RuleTable:
    """The rules of one kind. `rule_type`: its dataclass (id and updated_at last; the other fields are the columns, in
    order). `schema`: its CREATE TABLE, with a UNIQUE over the conditions. `order`: how the list is sorted. `check`:
    trims and validates a rule (ValueError). `conflict`: the message when another rule has the same conditions."""

    def __init__(self, table: str, rule_type: type, schema: str, order: str,
                 check: Callable, conflict: Callable):
        self.table, self.rule_type, self.schema, self.order, self.check, self.conflict = table, rule_type, schema, order, check, conflict
        self.columns = [f.name for f in fields(rule_type)]
        self.data = [c for c in self.columns if c not in ("id", "updated_at")]
        TABLES.append(self)

    def list(self, conn: sqlite3.Connection) -> list:
        rows = conn.execute(f"SELECT {', '.join(self.columns)} FROM {self.table} ORDER BY {self.order}")
        return [self.rule_type(**dict(zip(self.columns, row))) for row in rows]

    def save(self, conn: sqlite3.Connection, rule):
        """Create the rule (id None) or replace the one with this id. ValueError: invalid rule, RuleConflict: its
        conditions already belong to another rule, LookupError: no rule with this id."""
        rule = self.check(rule)
        rule.updated_at = datetime.now(timezone.utc).isoformat()
        names = [*self.data, "updated_at"]
        values = [getattr(rule, n) for n in names]
        try:
            with conn:
                if rule.id is None:
                    rule.id = conn.execute(f"INSERT INTO {self.table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
                                           values).lastrowid
                elif conn.execute(f"UPDATE {self.table} SET {', '.join(f'{n} = ?' for n in names)} WHERE id = ?",
                                  (*values, rule.id)).rowcount == 0:
                    raise LookupError(rule.id)
        except sqlite3.IntegrityError as e:
            raise RuleConflict(self.conflict(rule)) from e
        return rule

    def delete(self, conn: sqlite3.Connection, rule_id: int) -> bool:
        with conn:
            return conn.execute(f"DELETE FROM {self.table} WHERE id = ?", (rule_id,)).rowcount == 1

    def clear(self, conn: sqlite3.Connection) -> int:
        """Delete every rule of this kind. Return how many there were."""
        with conn:
            return conn.execute(f"DELETE FROM {self.table}").rowcount

    def version(self, conn: sqlite3.Connection) -> tuple:
        """Changes whenever a rule is added, edited or deleted: live readers compare it to know when to match again."""
        return conn.execute(f"SELECT COUNT(*), MAX(updated_at), TOTAL(id) FROM {self.table}").fetchone()


#### [connect] ####
def connect(path: Path = LABELS_DB_FILE) -> sqlite3.Connection:
    """Open the rules database, creating the table of every kind of rule on first use."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    for table in TABLES:
        conn.executescript(table.schema)
    return conn


#### [patterns] ####
def pattern_regex(pattern: str) -> re.Pattern:
    """* = any text inside one path segment (no /), ** = any text, anything else is literal."""
    parts = re.split(r"(\*\*|\*)", pattern)
    return re.compile("".join(".*" if p == "**" else "[^/]*" if p == "*" else re.escape(p) for p in parts))


def literal_length(pattern: str) -> int:
    """How specific a pattern is: its characters that are not a *."""
    return len(pattern.replace("*", ""))
