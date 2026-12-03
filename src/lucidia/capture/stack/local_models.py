# Local model runtimes and the model files on this machine: Ollama, llama.cpp (llama-server), LM Studio, and the
# Hugging Face cache. Running services are asked on 127.0.0.1 only.
import os
from pathlib import Path

from ...core import settings
from ...contract.profile_contract import ProfileItem
from ...parsers.local_server import BY_ID
from .base import HOME, existing, home, local_json, version_of, which

# Titles of the groups this scanner fills, for the stack page.
TITLES = {"ollama": "Ollama", "llamacpp": "llama.cpp", "lmstudio": "LM Studio", "huggingface": "Hugging Face cache"}
# Groups that are model files, not a server: no call goes to them, a server loads from them (family "stores").
STORES = {"huggingface"}

OLLAMA_MODEL_DIRS = (HOME / ".ollama" / "models", Path("/usr/share/ollama/.ollama/models"))  # user install, system service
LLAMA_BINARIES = ("llama-server", "llama-cli", "llama-bench", "llama-quantize")
LMSTUDIO_MODEL_DIRS = (HOME / ".lmstudio" / "models", HOME / ".cache" / "lm-studio" / "models")


def server_url(server_id: str) -> str:
    """Where a local server listens, and where its reverse listener sends its calls (parsers/local_server.py): the port
    of the settings, else its default."""
    server = BY_ID[server_id]
    return f"http://127.0.0.1:{settings.saved('proxy').get(server.target_key, server.default_target)}"


#### [scan] ####
def scan() -> list[ProfileItem]:
    return [*_ollama(), *_llama_cpp(), *_lmstudio(), *_huggingface()]


#### [ollama] ####
def _ollama() -> list[ProfileItem]:
    binary, url = which("ollama"), server_url("ollama")
    version = (local_json(f"{url}/api/version") or {}).get("version")
    if binary is None and version is None:
        return []
    tags = (local_json(f"{url}/api/tags") or {}).get("models") or []
    loaded = {m.get("name"): m for m in (local_json(f"{url}/api/ps") or {}).get("models") or []}
    models_dir = Path(os.environ["OLLAMA_MODELS"]) if os.environ.get("OLLAMA_MODELS") else None
    dirs = [d for d in ([models_dir] if models_dir else []) + list(OLLAMA_MODEL_DIRS) if _present(d)]
    service = Path("/etc/systemd/system/ollama.service")
    total = sum(m.get("size") or 0 for m in tags)
    items = [ProfileItem("providers", "ollama", "runtime", "Ollama", ["scan"],
                         version=version or version_of(binary), status="running" if version else "stopped",
                         paths=([home(binary)] if binary else []) + existing(service) + [_readable(d) for d in dirs],
                         summary=(f"serving on {url[7:]} · " if version else f"not answering on {url[7:]} · ")
                         + f"{len(tags)} models, {_gb(total)}" + (f" · {len(loaded)} in memory" if loaded else ""),
                         detail={"url": url, "service_unit": home(service) if service.exists() else None,
                                 "models_dirs": [_readable(d) for d in dirs]})]
    for model in tags:
        details = model.get("details") or {}
        running = loaded.get(model.get("name"))
        items.append(ProfileItem("providers", "ollama", "model", model.get("name"), ["scan"], section="models",
                                 status="in memory" if running else "on disk", paths=_manifest(dirs, model.get("name") or ""),
                                 summary=" · ".join(filter(None, [details.get("parameter_size"), details.get("quantization_level"),
                                                                 details.get("family"), _gb(model.get("size"))])),
                                 detail={"size_bytes": model.get("size"), "digest": model.get("digest"),
                                         "modified_at": model.get("modified_at"), **details,
                                         **({"vram_bytes": running.get("size_vram")} if running else {})}))
    return items


def _manifest(dirs: list[Path], name: str) -> list[str]:
    """Where Ollama keeps a model: its manifest, <models>/manifests/registry.ollama.ai/<namespace>/<model>/<tag>
    (namespace "library" for an official model), in the folder that holds it; the weights are the blobs it names. A
    service's folder is not readable by you: the path is said with that note, not checked."""
    model, _, tag = name.partition(":")
    namespace, _, repo = model.rpartition("/")
    rel = Path("manifests") / "registry.ollama.ai" / (namespace or "library") / repo / (tag or "latest")
    for folder in dirs:
        if os.access(folder, os.R_OK | os.X_OK):
            if (folder / rel).is_file():
                return [home(folder / rel)]
        else:
            return [home(folder / rel) + "  (not readable by you: owned by the service)"]
    return []


def _present(folder: Path) -> bool:
    """Exists, or cannot be checked because a parent folder is closed to this user (a service's own home)."""
    try:
        return folder.exists()
    except PermissionError:
        return folder.parent.parent.exists()


def _readable(folder: Path) -> str:
    return home(folder) + ("" if os.access(folder, os.R_OK | os.X_OK) else "  (not readable by you: owned by the service)")


#### [llama.cpp] ####
def _llama_cpp() -> list[ProfileItem]:
    binaries = {name: path for name in LLAMA_BINARIES if (path := which(name))}
    url = server_url("llamacpp")
    props = local_json(f"{url}/props")
    if not binaries and props is None:
        return []
    server = binaries.get("llama-server")
    items = [ProfileItem("providers", "llamacpp", "runtime", "llama.cpp", ["scan"],
                         version=version_of(server) if server else None,
                         status="running" if props is not None else "stopped" if server else "installed",
                         paths=[home(p) for p in binaries.values()],
                         summary=(f"llama-server on {url[7:]}" if props is not None
                                  else f"no llama-server on {url[7:]}") + f" · {', '.join(binaries) or 'no binary on PATH'}",
                         detail={"url": url, "binaries": {k: home(v) for k, v in binaries.items()}})]
    if props:
        settings = props.get("default_generation_settings") or {}
        model = props.get("model_path") or settings.get("model") or "model"
        items.append(ProfileItem("providers", "llamacpp", "model", Path(model).name, ["scan"], section="models",
                                 status="loaded", paths=[home(model)],
                                 summary=f"n_ctx {settings.get('n_ctx') or props.get('n_ctx')}",
                                 detail={k: props.get(k) for k in ("total_slots", "chat_template", "build_info") if k in props}
                                 | {"n_ctx": settings.get("n_ctx") or props.get("n_ctx")}))
    return items


#### [lm studio] ####
def _lmstudio() -> list[ProfileItem]:
    binary = which("lms")
    dirs = [d for d in LMSTUDIO_MODEL_DIRS if d.is_dir()]
    if binary is None and not dirs:
        return []
    files = [f for d in dirs for f in d.rglob("*.gguf")]
    items = [ProfileItem("providers", "lmstudio", "runtime", "LM Studio", ["scan"], status="installed",
                         paths=([home(binary)] if binary else []) + [home(d) for d in dirs],
                         summary=f"{len(files)} GGUF files")]
    items += [_model_file(f, "lmstudio") for f in files]
    return items


#### [hugging face] ####
def _huggingface() -> list[ProfileItem]:
    hub = Path(os.environ.get("HF_HUB_CACHE") or Path(os.environ.get("HF_HOME") or HOME / ".cache" / "huggingface") / "hub")
    repos = sorted(hub.glob("models--*")) if hub.is_dir() else []
    if not repos:
        return []
    items = []
    total = 0
    for repo in repos:
        name = repo.name[len("models--"):].replace("--", "/")
        # Snapshot files are links into blobs/ (of the repo, or shared by the hub): their size is the target's.
        weights = {f.name: f for f in repo.glob("snapshots/*/*") if f.suffix in (".gguf", ".safetensors", ".bin")}
        size = sum(f.stat().st_size for f in weights.values() if f.exists())
        total += size
        files = sorted(weights)
        items.append(ProfileItem("stores", "huggingface", "model", name, ["scan"], section="models", status="downloaded",
                                 paths=[home(repo)], summary=f"{_gb(size)} · " + (", ".join(files[:3]) + (" …" if len(files) > 3 else "")
                                                                                 if files else "no weight file"),
                                 detail={"size_bytes": size, "weight_files": files}))
    items.insert(0, ProfileItem("stores", "huggingface", "runtime", "Hugging Face cache", ["scan"], status="present",
                                paths=[home(hub)], summary=f"{len(repos)} model repo{'s' if len(repos) > 1 else ''}, {_gb(total)} "
                                                                 "(weights llama.cpp or vLLM can load; Ollama keeps its own copies)"))
    return items


def _model_file(path: Path, group: str) -> ProfileItem:
    return ProfileItem("providers", group, "model", path.name, ["scan"], section="models", status="on disk",
                       paths=[home(path)], summary=_gb(path.stat().st_size), detail={"size_bytes": path.stat().st_size})


def _gb(size: int | None) -> str | None:
    return None if size is None else f"{size / 1e9:.1f} GB"
