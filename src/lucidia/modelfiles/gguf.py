# GGUF model files (ggml format, served by llama.cpp and the tools built on it): the metadata of the header only,
# never the weights, and the memory each layer keeps during inference, worked out the way llama.cpp does it.
#
# Header (ggml docs/gguf.md): "GGUF", version u32, tensor count u64, metadata count u64, then each metadata entry:
# key (string), value type u32, value. A string is a u64 length and UTF-8 bytes. An array is an item type u32, a
# count u64, the items. Read in llama.cpp's gguf-py (gguf/constants.py: GGUFValueType).
#
# Layers, as llama.cpp reads the keys (src/llama-hparams.cpp, src/models/*.cpp, sources of 2026-09-18):
#   attention layer       keeps a key and a value per token: head_count_kv x (key_length + value_length) values,
#                         stored as the server is told (--cache-type-k/-v, f16 by default)
#   sliding-window layer  the same, for the last `sliding_window` tokens only. Which layers: the array
#                         attention.sliding_window_pattern, or a pattern of n (n - 1 window layers then a full one),
#                         from that key or the architecture's default
#   recurrent layer       a state of fixed size, f32: a convolution state R and a recurrent state S (n_embd_r,
#                         n_embd_s). Which layers: attention.recurrent_layers, else full_attention_interval (one
#                         attention layer every n), else the layers whose head_count_kv is 0
import struct
from dataclasses import dataclass
from pathlib import Path

MAGIC = b"GGUF"
# value type -> struct format, for the fixed-size ones (8: string, 9: array)
SCALARS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
STRING, ARRAY = 8, 9
BYTES = {"f32": 4, "f16": 2, "bf16": 2, "q8_0": 34 / 32, "q4_0": 18 / 32, "q4_1": 20 / 32, "iq4_nl": 18 / 32,
         "q5_0": 22 / 32, "q5_1": 24 / 32}  # bytes per value of a KV cache type (quantized: a block of 32 values)
KV_DEFAULT = "f16"  # llama.cpp's default KV cache type (common/common.h: cache_type_k, cache_type_v)

# Architectures whose every layer is recurrent (src/llama-arch.cpp: llm_arch_is_recurrent).
RECURRENT = {"mamba", "mamba2", "rwkv6", "rwkv6qwen2", "rwkv7", "arwkv7"}
# Architectures whose every layer holds both an attention and a recurrent part (src/models/falcon-h1.cpp).
PARALLEL_HYBRID = {"falcon-h1"}
# Hybrids with one attention layer every n: n when the file does not say it (src/models/qwen3next.cpp, qwen35.cpp...).
INTERVAL_DEFAULT = {"qwen3next": 4, "qwen35": 4, "qwen35moe": 4}
# Sliding-window pattern when the file does not say it (load_swa_pattern calls in src/models/*.cpp).
SWA_PATTERN_DEFAULT = {"gemma3": 6, "gpt-oss": 2, "cohere2": 4}

_cache: dict[tuple, "Structure | None"] = {}


#### [Structure] ####
@dataclass(frozen=True)
class Structure:
    architecture: str
    layers: int
    attention: int                     # full attention layers (KV cache over the whole context)
    window: int                        # sliding-window layers
    window_tokens: int | None          # tokens a window layer keeps
    recurrent: int                     # layers keeping a recurrent state
    kv_values_per_token: int           # keys + values per token, all full attention layers together
    window_values_per_token: int       # the same, all window layers together
    state_bytes: int | None            # recurrent state of one sequence, all recurrent layers together (f32)
    unknown: tuple[str, ...] = ()      # what could not be worked out from the file


#### [read] ####
def metadata(path: Path) -> dict:
    """The header metadata of a GGUF file: key -> value. Arrays of numbers are kept, arrays of strings (the
    vocabulary) are skipped and given as their length. ValueError: not a GGUF file."""
    with open(path, "rb") as f:
        if f.read(4) != MAGIC:
            raise ValueError(f"{path}: not a GGUF file")
        version, _tensors, count = struct.unpack("<IQQ", f.read(20))
        if version < 2:
            raise ValueError(f"{path}: GGUF version {version} not read")
        return {_string(f): _value(f, struct.unpack("<I", f.read(4))[0]) for _ in range(count)}


def _string(f) -> str:
    (n,) = struct.unpack("<Q", f.read(8))
    return f.read(n).decode("utf-8", errors="replace")


def _value(f, kind: int):
    if kind in SCALARS:
        fmt = SCALARS[kind]
        return struct.unpack(fmt, f.read(struct.calcsize(fmt)))[0]
    if kind == STRING:
        return _string(f)
    if kind == ARRAY:
        item, n = struct.unpack("<IQ", f.read(12))
        if item in SCALARS:
            fmt = SCALARS[item]
            size = struct.calcsize(fmt)
            return list(struct.unpack(f"<{n}{fmt[1]}", f.read(size * n)))
        values = [_value(f, item) for _ in range(n)]  # strings or nested arrays: read to move on
        return values if item != STRING else len(values)
    raise ValueError(f"unknown GGUF value type {kind}")


#### [structure] ####
def structure(path: Path | str) -> Structure | None:
    """The layers of the model in this file and what they keep, kept per file (path, size, date). None when the
    file cannot be read."""
    path = Path(path)
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key not in _cache:
        try:
            _cache[key] = from_metadata(metadata(path))
        except (OSError, ValueError, struct.error):
            _cache[key] = None
    return _cache[key]


def from_metadata(meta: dict) -> Structure:
    arch = meta.get("general.architecture") or "?"
    get = lambda name, default=None: meta.get(f"{arch}.{name}", default)  # noqa: E731
    n = int(get("block_count", 0))
    unknown = []
    heads = get("attention.head_count", 0)
    kv_heads = _per_layer(get("attention.head_count_kv", heads), n)
    head_max = max(_per_layer(heads, n) or [0])
    embd = get("embedding_length", 0)
    k_len = get("attention.key_length") or (embd // head_max if head_max else 0)
    v_len = get("attention.value_length") or k_len
    recurrent = _recurrent_layers(arch, meta, get, n, kv_heads)
    window_tokens = get("attention.sliding_window")
    window = _window_layers(arch, get, n) if window_tokens else [False] * n
    if window_tokens and window is None:
        unknown.append("which layers use the sliding window")
        window = [False] * n
    if get("attention.kv_lora_rank"):
        unknown.append("KV cache size: latent attention, keys and values kept compressed")
    full = [i for i in range(n) if kv_heads[i] and not window[i] and (arch in PARALLEL_HYBRID or not recurrent[i])]
    win = [i for i in range(n) if kv_heads[i] and window[i] and not recurrent[i]]
    rec = [i for i in range(n) if recurrent[i]]
    state = _state_values(arch, get, embd, head_max, k_len) if rec else 0
    if rec and state is None:
        unknown.append("recurrent state size for this architecture")
    return Structure(
        architecture=arch, layers=n, attention=len(full), window=len(win),
        window_tokens=window_tokens if win else None, recurrent=len(rec),
        kv_values_per_token=sum(kv_heads[i] * (k_len + v_len) for i in full),
        window_values_per_token=sum(kv_heads[i] * (k_len + v_len) for i in win),
        state_bytes=state * 4 * len(rec) if state is not None else None, unknown=tuple(unknown))


def _per_layer(value, n: int) -> list[int]:
    """A key given once for all layers, or per layer (an array)."""
    if isinstance(value, list):
        return [int(v) for v in value[:n]] + [0] * (n - len(value))
    return [int(value or 0)] * n


def _recurrent_layers(arch: str, meta: dict, get, n: int, kv_heads: list[int]) -> list[bool]:
    if arch in RECURRENT or arch in PARALLEL_HYBRID:
        return [True] * n
    flags = get("attention.recurrent_layers")
    if isinstance(flags, list):
        return [bool(v) for v in flags[:n]] + [False] * (n - len(flags))
    interval = get("full_attention_interval") or INTERVAL_DEFAULT.get(arch)
    if interval:
        return [(i + 1) % int(interval) != 0 for i in range(n)]
    if f"{arch}.ssm.state_size" in meta or f"{arch}.shortconv.l_cache" in meta:
        return [h == 0 for h in kv_heads]  # hybrids that mark their recurrent layers with no KV head
    return [False] * n


def _window_layers(arch: str, get, n: int) -> list[bool] | None:
    pattern = get("attention.sliding_window_pattern")
    if isinstance(pattern, list):
        return [bool(v) for v in pattern[:n]] + [False] * (n - len(pattern))
    pattern = pattern if isinstance(pattern, int) else SWA_PATTERN_DEFAULT.get(arch)
    if pattern is None:
        return None
    return [pattern == 0 or i % pattern < pattern - 1 for i in range(n)]


def _state_values(arch: str, get, embd: int, heads: int, k_len: int) -> int | None:
    """Values of the recurrent state of one layer for one sequence: a convolution state R plus a recurrent state S,
    in the order llama.cpp tells the kinds apart (src/llama-hparams.cpp: n_embd_r, n_embd_s). None for a recurrent
    kind not worked out here."""
    d_state, d_inner = get("ssm.state_size", 0), get("ssm.inner_size", 0)
    d_conv, groups = get("ssm.conv_kernel", 0), get("ssm.group_count", 0)
    mamba_s = d_state * d_inner
    if get("wkv.head_size"):  # RWKV: token shift, then the wkv state
        return get("token_shift_count", 2) * embd + embd * get("wkv.head_size")
    if get("shortconv.l_cache"):  # LFM2: a short convolution
        return embd * (get("shortconv.l_cache") - 1) + mamba_s
    if get("kda.head_dim"):  # Kimi delta attention: convolutions of Q, K, V, then a head_dim x head_dim state per head
        kda = get("kda.head_dim")
        return 3 * (d_conv - 1 if d_conv > 0 else 3) * heads * kda + kda * kda * heads
    if arch == "minimax-01":  # linear attention: a head_dim x head_dim state per head
        return k_len * k_len * heads
    if d_state and d_inner:  # Mamba and the hybrids built like it (Jamba, Granite H, Nemotron-H, Qwen3-Next, Qwen3.5...)
        return max(d_conv - 1, 0) * (d_inner + 2 * groups * d_state) + mamba_s
    return None


def kv_bytes(values: int, dtype: str = KV_DEFAULT) -> float:
    """Bytes of `values` keys and values stored as `dtype` (KV_DEFAULT when not known)."""
    return values * BYTES.get(dtype, 2)
