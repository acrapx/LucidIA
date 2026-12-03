# Stored HTTP bodies -> readable values: JSON parsed, SSE streams split into events, anything else as text.
import hashlib
import json


def body_text(body: bytes | None) -> str | None:
    return None if body is None else body.decode("utf-8", errors="replace")


def decode_body(body: bytes | None):
    """JSON -> object, SSE stream -> list of {event, id, data}, anything else -> text."""
    if body is None:
        return None
    text = body_text(body)
    try:
        return json.loads(text)
    except ValueError:
        pass
    if not text.lstrip().startswith(("event:", "data:", "id:", ":")):
        return text
    events, current, data = [], {}, []
    for line in text.splitlines() + [""]:
        if line == "":  # blank line closes an SSE event
            if data:
                joined = "\n".join(data)
                try:
                    current["data"] = json.loads(joined)
                except ValueError:
                    current["data"] = joined
            if current:
                events.append(current)
            current, data = {}, []
            continue
        field, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "data":
            data.append(value)
        elif field in ("event", "id"):
            current[field] = value
    return events


#### [message_hash] ####
def message_hash(message) -> str:
    """The hash a harness's record of a request gives one of its messages: sha256 of its JSON, keys sorted, no spaces,
    cache_control left out (where the cache marks go changes from one request to the next). Claude Code's api-request
    lines and LucidIA's Hermes plugin (clients/hermes/hermes_plugin/, its own copy) compute the same."""
    text = json.dumps(_without_cache_control(message), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _without_cache_control(value):
    if isinstance(value, dict):
        return {k: _without_cache_control(v) for k, v in value.items() if k != "cache_control"}
    if isinstance(value, list):
        return [_without_cache_control(v) for v in value]
    return value
