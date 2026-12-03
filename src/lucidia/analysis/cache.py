# The prompt cache of one call, block by block, the same way for every provider: each block of the request was taken
# back from the cache (read), computed and reported as written for later calls (write), computed and reported as
# computed (uncached), or is not in the prompt at all (absent: tool definitions loaded on demand).
#
# The counts are the provider's own, filed in the same three boxes for all (read, written, computed). Where they fall
# among the blocks is not reported: it follows from the provider's rule (contract/cache_contract.py), declared in its
# module (parsers/llm: CACHE_RULES) and applied here.
#   kept part    keeps "marked": up to the last block the client marked, the rest is not kept (certain).
#                keeps "all": the whole prompt (what it computed is reported as computed, kept all the same).
#   read border  From the call whose cache this one took back (its predecessor): the cache holds what that call sent,
#                so the border sits just before its reply, less `behind` tokens at most (certain: the counts match).
#                Otherwise estimated from the token split, at the nearest place where the rule lets a reuse stop.
# A request that continues a server-side thread (delta) carries none of what the cache holds: every block it sends is
# below the border.
# A provider that does not report where its reuse stops (stops "unreported"): no border is placed. Nothing read:
# every block computed (certain). Something read: the blocks stay unplaced, only the counts are shown.
from ..contract.cache_contract import CacheRule
from ..parsers.llm import CACHE_DETAILS, CACHE_RULES

DEFAULT_RULE = CacheRule(
    id="assumed", name="longest shared start (assumed)", stops="token", keeps="all",
    source="assumed: the provider declares no cache rule",
    explain="The provider declares no cache rule: the common case is assumed, a call takes back the longest start it "
            "shares with an earlier one and computes the rest.")


#### [rule_of] ####
def rule_of(call: dict) -> CacheRule:
    """The cache rule of the provider that answered `call`, for its model."""
    declare = CACHE_RULES.get(call.get("vendor"))
    return declare(call) if declare else DEFAULT_RULE


#### [memory] ####
def memory(call: dict) -> dict | None:
    """What the model of `call` kept in memory for it, by kind, when its provider can tell (CACHE_DETAILS): for each
    kind, its layers, its size per token or fixed, how much it held once the prompt was read, how much of that was
    taken back from the cache and how much computed. None when the provider says nothing beyond its counts."""
    declare = CACHE_DETAILS.get(call.get("vendor"))
    detail = declare(call) if declare else None
    if detail is None:
        return None
    read = call.get("cache_read_tokens") or 0
    new = (call.get("tokens_in") or 0) + (call.get("cache_creation_tokens") or 0)
    rows = []
    for m in detail.memories:
        row = {"kind": m.kind, "layers": m.layers, "dtype": m.dtype, "dtype_source": m.dtype_source}
        if m.kind == "kv":
            row |= {"per_token": m.bytes_per_token, "held": (read + new) * m.bytes_per_token,
                    "reused": read * m.bytes_per_token, "computed": new * m.bytes_per_token}
        elif m.kind == "window":  # each layer keeps the last `window` tokens: older ones are overwritten
            row |= {"per_token": m.bytes_per_token, "window": m.window,
                    "held": min(read + new, m.window or read + new) * m.bytes_per_token}
        else:  # a state of fixed size: taken back as it was at the point the cache resumed, or started from zero
            row |= {"fixed": m.bytes_fixed, "held": m.bytes_fixed, "restored": bool(read)}
        rows.append(row)
    known = [r["held"] for r in rows if r.get("held") is not None]
    return {"architecture": detail.architecture, "layers": detail.layers, "source": detail.source,
            "unknown": list(detail.unknown), "memories": rows, "held": sum(known) if known else None}


def held_after(call: dict, rule: CacheRule) -> int:
    """Tokens the cache holds after `call` for the next one: up to its last mark (read + written), or its whole prompt."""
    held = (call.get("cache_read_tokens") or 0) + (call.get("cache_creation_tokens") or 0)
    return held + (call.get("tokens_in") or 0) if rule.keeps == "all" else held


#### [predecessor] ####
def predecessor(earlier: list[dict], call: dict, rule: CacheRule) -> dict | None:
    """The latest earlier call whose kept prompt is what this call read: the cache then holds what that call sent,
    less `behind` tokens at most (where the engine could resume). None when nothing was read or no call matches (cache
    filled by a call that was not captured, partly expired, or shared with another conversation)."""
    read = call.get("cache_read_tokens")
    if not read or rule.stops == "unreported":
        return None
    for c in reversed(earlier):
        held = held_after(c, rule)
        if held - rule.behind <= read <= held:
            return c
    return None


#### [zones] ####
def zones(blocks: list[dict], call: dict, previous: dict | None, delta: bool, rule: CacheRule) -> dict:
    """Set `cache` (read | write | uncached | absent) and `cache_certainty` on each block, in prefix order. Returns how
    the border was found, with the rule applied."""
    shown = [b for b in blocks if b["in_context"]]
    for b in blocks:
        if not b["in_context"]:
            b["cache"], b["cache_certainty"] = "absent", "certain"
    read, write = call.get("cache_read_tokens") or 0, call.get("cache_creation_tokens") or 0
    result = {"rule": rule.summary(), "read_tokens": read, "write_tokens": write}
    if rule.stops == "unreported":
        for b in shown:
            b["cache"], b["cache_certainty"], b["kept"] = ("unplaced", "unknown", None) if read else ("uncached", "certain", None)
        return result | ({"method": "the provider reports how many tokens it took back, not which ones", "certainty": "unknown"}
                         if read else {"method": "nothing read from the cache", "certainty": "certain"})
    marks = [i for i, b in enumerate(shown) if b["cache_marker"]]
    if rule.keeps == "marked" and not marks:
        _paint(shown, -1, -1, rule, "certain")
        return result | {"method": "no cache mark: nothing kept", "certainty": "certain"}
    last = marks[-1] if rule.keeps == "marked" else len(shown) - 1  # last block kept for later calls
    if last < 0:
        return result | {"method": "nothing in the prompt", "certainty": "certain"}
    offsets, total = [], 0
    for b in shown:
        total += b["chars"]
        offsets.append(total)
    replies = _starts(shown, "assistant")
    border, certainty, method = -1, "certain", "nothing read from the cache"  # border: index of the last block read
    if delta:
        certainty = "certain" if previous or not read else "inferred"
        method = "the request only carries what is new, the API holds the rest" + (f" (what call #{previous['seq']} read)" if previous else "")
    elif previous and replies:
        border = replies[-1] - 1
        method = f"end of what call #{previous['seq']} sent: the cache holds its prompt (token counts match)"
        short = held_after(previous, rule) - read
        if short:
            method += f", less its last {short} tokens, computed again: the engine resumes at the point it saved there"
            result["short_by"] = short
    elif read:
        kept = held_after(call, rule) or 1
        target = read / kept * offsets[last]  # characters read, if every character weighed the same
        border = min(_stops(shown, marks, replies, rule), key=lambda i: abs((offsets[i] if i >= 0 else 0) - target))
        certainty = "inferred"
        method = f"estimated from the token split, at the nearest place where a reuse may stop ({rule.name})"
    border = min(border, last)
    _paint(shown, border, last, rule, certainty)
    result |= {"method": method, "certainty": certainty}
    if certainty == "inferred":  # check: the split the provider reported, against the same split estimated from the sizes
        kept = held_after(call, rule)
        estimated = round((offsets[border] if border >= 0 else 0) / (offsets[last] or 1) * kept)
        result |= {"estimated_read_tokens": estimated, "gap": round(abs(estimated - read) / kept, 4) if kept else None}
    return result


def _paint(shown: list[dict], border: int, last: int, rule: CacheRule, certainty: str) -> None:
    """Up to `border`: read. Up to `last`: written when the provider reports it (marks), computed otherwise. Past
    `last`: computed, not kept (certain: that is what the provider reports as computed). `kept`: still in the cache
    for the next call."""
    kept_new = "write" if rule.keeps == "marked" else "uncached"
    for i, b in enumerate(shown):
        if i > last:
            b["cache"], b["cache_certainty"], b["kept"] = "uncached", "certain", False
        else:
            b["cache"], b["cache_certainty"], b["kept"] = ("read" if i <= border else kept_new), certainty, True


def _stops(shown: list[dict], marks: list[int], replies: list[int], rule: CacheRule) -> list[int]:
    """Where a reuse may stop under the rule, as the index of the last block read (-1: before the first block)."""
    if rule.stops == "marker":  # a marked block, or just before a reply (the end of what an earlier call sent)
        return marks + [i - 1 for i in replies]
    if rule.stops == "checkpoint":  # the start of a user message, or a few tokens before the end of an earlier prompt
        return sorted({i - 1 for i in _starts(shown, "user") + replies})
    return list(range(-1, len(shown)))  # anywhere: block ends are the closest a block-level view can draw


def _starts(shown: list[dict], role: str) -> list[int]:
    """Index, among the blocks in the prompt, of the first block of each message with this role."""
    starts, seen = [], set()
    for i, b in enumerate(shown):
        if b["section"] == "messages" and b.get("role") == role and b["message"] not in seen:
            seen.add(b["message"])
            starts.append(i)
    return starts
