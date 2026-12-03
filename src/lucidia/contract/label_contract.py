from dataclasses import dataclass

ANY_METHOD = "*"


#### [LabelRule] ####
@dataclass
class LabelRule:
    """What one type of request is for, written by the user. Matched on vendor + method + path pattern
    (see storage/labels.py): one rule labels every past and future call of that type."""

    vendor: str                    # LLMContract.vendor: each provider has its own endpoints
    method: str                    # HTTP method, or ANY_METHOD
    path: str                      # path pattern, query string excluded: * = any text inside one segment, ** = any text
    label: str                     # short name shown in the table (e.g. "telemetry")
    description: str = ""          # what this request is for, shown on hover
    id: int | None = None          # set by the labels database
    updated_at: str | None = None  # ISO 8601, UTC, set by the labels database
