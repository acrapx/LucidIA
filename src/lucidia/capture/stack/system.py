# The machine itself (OS, CPU, RAM, GPU: what bounds a local model) and the environment variables that steer AI
# clients (provider keys, base URLs, proxies, CA bundles). Variable values are shown only when they are not credentials.
import os
import platform
import re
import socket
from pathlib import Path

from ...contract.profile_contract import ProfileItem
from .base import HOME, env_value, home, run, which

# Variables an AI client reads: provider keys and endpoints, local runtimes, proxies and CA bundles.
AI_VARIABLE = re.compile(
    r"^(ANTHROPIC|CLAUDE|OPENAI|AZURE_OPENAI|MISTRAL|GEMINI|GOOGLE_API|GOOGLE_GENAI|VERTEX|GROQ|DEEPSEEK|XAI|OPENROUTER"
    r"|PERPLEXITY|COHERE|TOGETHER|FIREWORKS|OLLAMA|LLAMA|LMSTUDIO|HF|HUGGING|VLLM|CUDA_VISIBLE|ELEVENLABS|LIFEOS|MCP)"
    r"|^(HTTPS?_PROXY|ALL_PROXY|NO_PROXY|NODE_EXTRA_CA_CERTS|SSL_CERT_FILE|REQUESTS_CA_BUNDLE)$", re.IGNORECASE)
DOTENV_FILES = (HOME / ".claude" / ".env",)  # names only: values are never kept


#### [scan] ####
def scan() -> list[ProfileItem]:
    return [*_machine(), *_variables()]


#### [machine] ####
def _machine() -> list[ProfileItem]:
    try:
        os_name = platform.freedesktop_os_release().get("PRETTY_NAME")
    except OSError:
        os_name = None
    items = [ProfileItem("machine", "machine", "host", socket.gethostname(), ["scan"],
                         summary=f"{os_name or platform.system()} · kernel {platform.release()} · {platform.machine()}",
                         detail={"os": os_name, "kernel": platform.release(), "arch": platform.machine(),
                                 "python": platform.python_version()})]
    cpu = _cpuinfo()
    items.append(ProfileItem("machine", "machine", "cpu", cpu or platform.processor() or "CPU", ["scan"],
                             summary=f"{os.cpu_count()} threads", detail={"threads": os.cpu_count()}))
    total = _meminfo("MemTotal")
    if total:
        available = _meminfo("MemAvailable")
        items.append(ProfileItem("machine", "machine", "memory", "RAM", ["scan"],
                                 summary=f"{total / 2**30:.0f} GiB" + (f" · {available / 2**30:.0f} GiB available" if available else ""),
                                 detail={"total_bytes": total, "available_bytes": available}))
    items += _gpus()
    return items


def _cpuinfo() -> str | None:
    try:
        text = Path("/proc/cpuinfo").read_text()
    except OSError:
        return None
    match = re.search(r"^model name\s*:\s*(.+)$", text, re.MULTILINE)
    return match.group(1).strip() if match else None


def _meminfo(field: str) -> int | None:
    try:
        match = re.search(rf"^{field}:\s+(\d+) kB", Path("/proc/meminfo").read_text(), re.MULTILINE)
    except OSError:
        return None
    return int(match.group(1)) * 1024 if match else None


def _gpus() -> list[ProfileItem]:
    smi = which("nvidia-smi")
    if smi is None:
        return []
    out = run(str(smi), "--query-gpu=name,memory.total,memory.used,driver_version", "--format=csv,noheader,nounits")
    items = []
    for line in (out or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 4:
            continue
        name, total, used, driver = parts
        items.append(ProfileItem("machine", "machine", "gpu", name, ["scan"], paths=[home(smi)],
                                 summary=f"{int(total) / 1024:.0f} GiB VRAM · {int(used) / 1024:.1f} GiB in use · driver {driver}",
                                 detail={"vram_mib": int(total), "vram_used_mib": int(used), "driver": driver}))
    return items


#### [variables] ####
def _variables() -> list[ProfileItem]:
    items = [ProfileItem("environment", "variables", "variable", name, ["scan"], section="environment of the scan",
                         summary=env_value(name, value)) for name, value in sorted(os.environ.items()) if AI_VARIABLE.search(name)]
    for path in DOTENV_FILES:
        for name in _dotenv_names(path):
            items.append(ProfileItem("environment", "variables", "variable", name, ["scan"], section=f"{home(path)}",
                                     paths=[home(path)], summary="defined in the file (value not read)"))
    return items


def _dotenv_names(path: Path) -> list[str]:
    """Variable names of a .env file. Each line is cut at '=' before anything is kept: values stay in the file."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    names = []
    for line in lines:
        match = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        if match:
            names.append(match.group(1))
    return names
