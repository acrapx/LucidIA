# Stack scan: the AI stack of this machine read from its files, binaries and local services, on demand only
# (`lucidia stack scan`, or the scan button of the stack page). Never during capture.
import socket
import time
from dataclasses import asdict
from datetime import datetime, timezone

from . import detected, gateways, local_models, system

GROUP_TITLES = {**detected.TITLES, **local_models.TITLES, **gateways.TITLES}  # titles of the products found without a client of their own
META_KEY = "stack.scan"  # the last scan, as JSON, in the meta table: a clear of the captured data keeps it


#### [scanners] ####
def scanners() -> dict:
    """What the scan runs: the machine, each harness and layer LucidIA reads (its own `scan`), then the harnesses it
    only detects, the gateways and the local model servers."""
    from ...clients import CLIENTS  # the clients read the helpers of this package: imported on call
    from ...parsers.harness import LAYER_SOURCES

    return {"system": system.scan,
            **{c.id: c.scan for c in CLIENTS.values() if c.scan},
            **{layer.id: layer.scan for layer in LAYER_SOURCES if getattr(layer, "scan", None)},
            "detected": detected.scan, "gateways": gateways.scan, "local_models": local_models.scan}


#### [scan] ####
def scan() -> dict:
    """Run every scanner. One that fails is reported in `errors` and the others still run."""
    started = time.monotonic()
    items, errors = [], {}
    for name, scanner in scanners().items():
        try:
            items += scanner()
        except Exception as e:  # noqa: BLE001 - a broken config file must not hide the rest of the machine
            errors[name] = f"{type(e).__name__}: {e}"
    return {"at": datetime.now(timezone.utc).isoformat(), "host": socket.gethostname(),
            "seconds": round(time.monotonic() - started, 2), "errors": errors, "items": [asdict(i) for i in items]}
