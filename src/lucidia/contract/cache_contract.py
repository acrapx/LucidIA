# How a provider's prompt cache lets a call take back what an earlier one computed. Every provider reports, per call,
# the same counts (tokens read from the cache, written to it, computed without it): LucidIA files them in the same
# three boxes for all. What differs is the rule: where a reuse may stop, and what a call leaves for the next one.
# Each provider declares its rule in its own module (parsers/llm/<vendor>.py: cache_rule, listed in CACHE_RULES), as a
# function of the call so it can tell its models apart; analysis/cache.py applies it to the blocks of a request.
# A new engine (SaaS or local) = a rule in its module, built from the values below. A new way of caching = a new value
# here, and its case in analysis/cache.py.
from dataclasses import dataclass

# Where a reuse may stop, in the prompt the model reads.
STOPS = {
    "marker": "at the end of a block the harness marked",
    "token": "anywhere along the start the prompt shares with what the cache holds",
    "checkpoint": "only at a point the engine saved: the start of a user message, or a few tokens before the end of a prompt",
    "unreported": "not reported: the provider gives how many tokens it took back, not which ones",
}
# What a call leaves in the cache for the next one.
KEEPS = {
    "marked": "the prompt up to its last mark, reported as written; the rest is not kept",
    "all": "everything it read and computed, reported as computed (nothing reported as written)",
    "unreported": "not reported: the provider says nothing of what it keeps for the next call",
}


#### [CacheRule] ####
@dataclass(frozen=True)
class CacheRule:
    id: str              # short id, unique: "markers", "prefix", "checkpoints"...
    name: str            # how the pages name it: a few plain words
    stops: str           # one of STOPS
    keeps: str           # one of KEEPS
    explain: str         # one or two sentences for the pages: how this engine reuses an earlier call
    behind: int = 0      # tokens a reuse may stop short of the end of the previous prompt (checkpoint saved that far back)
    source: str = ""     # how the rule was chosen for this call: the provider, a model family... (set by cache_rule)

    def problems(self) -> list[str]:
        """What is wrong with the declaration ([] when it is fine)."""
        return [f"cache rule {self.id}: {field} {value!r} not in {sorted(known)}"
                for field, value, known in (("stops", self.stops, STOPS), ("keeps", self.keeps, KEEPS)) if value not in known]

    def summary(self) -> dict:
        """What the pages show of it."""
        return {"id": self.id, "name": self.name, "stops": self.stops, "keeps": self.keeps, "explain": self.explain,
                "source": self.source}


# What a provider may tell beyond the counts: the memories its model keeps during inference, layer by layer. Optional:
# a provider that knows its model's layers (a local server and its model file) declares cache_detail(call) in its
# module (parsers/llm: CACHE_DETAILS). Without it, the pages show the counts only. analysis/cache.py turns a detail
# into sizes for one call.
MEMORY_KINDS = {
    "kv": "KV cache of the attention layers: a key and a value per token of the context",
    "window": "KV cache of the sliding-window layers: the same, for the last tokens of a window only",
    "state": "state of the recurrent layers: a fixed size, whatever the length of the context",
}


#### [CacheMemory] ####
@dataclass(frozen=True)
class CacheMemory:
    kind: str                            # one of MEMORY_KINDS
    layers: int                          # layers that keep it
    bytes_per_token: float | None = None # kv, window: bytes per token of context, all its layers together
    window: int | None = None            # window: tokens one of its layers keeps
    bytes_fixed: int | None = None       # state: bytes for one conversation, all its layers together
    dtype: str | None = None             # storage type of its values (f16, q8_0, f32...)
    dtype_source: str = ""               # how that type is known: the server's default (assumed), fixed by the server...


#### [CacheDetail] ####
@dataclass(frozen=True)
class CacheDetail:
    layers: int                          # layers of the model, all kinds
    memories: tuple[CacheMemory, ...]
    source: str                          # where it was read (the model file...)
    architecture: str | None = None
    unknown: tuple[str, ...] = ()        # what could not be worked out, said plainly
