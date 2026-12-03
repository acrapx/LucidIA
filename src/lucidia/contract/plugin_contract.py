# A plugin LucidIA installs into a harness so that the harness writes its own log for LucidIA, at the moment things
# happen, from its hooks (clients/<harness>/plugin.py). The harness keeps running as it does: the plugin observes, it
# never changes what the harness sends or does. Driven by `lucidia harness plugin install|remove|status <harness>`.
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


#### [HarnessPlugin] ####
@dataclass(frozen=True)
class HarnessPlugin:
    id: str                               # the harness's id (clients/), also used on the command line
    name: str                             # the plugin's name inside the harness
    installed: Callable[[], bool]         # the harness is on this machine
    # Each returns what it did or found, one line per fact, for the command line.
    install: Callable[[], list[str]]      # copy it into the harness and enable it there (again: updates it)
    remove: Callable[[], list[str]]       # disable it and delete its files; the log it wrote is kept
    status: Callable[[], list[str]]       # installed, enabled, up to date, what it wrote
    folder: Callable[[], Path] | None = None  # where its files go inside the harness (System › Data lists it)
