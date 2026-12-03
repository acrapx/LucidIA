from dataclasses import dataclass

ANY = "*"


#### [LayerRule] ####
@dataclass
class LayerRule:
    """Who produced a kind of client-side event: the client itself or a layer configured on top of it (a set of hooks
    and instruction files installed on the client). Written by the user, matched when events are read (see storage/layers.py), like request labels."""

    client: str                    # HarnessContract.client, or ANY
    event: str                     # HarnessContract.event (hook, injection...), or ANY
    name: str                      # pattern on HarnessContract.name (hook_additional_context, Stop...), ANY = any name
    path: str                      # pattern on HarnessContract.paths (~/my-layer/hooks/**), "" = no condition on paths
    layer: str                     # a client id (the client itself) or the name of a layer
    description: str = ""          # why this rule (shown in settings)
    id: int | None = None          # set by the rules database
    updated_at: str | None = None  # ISO 8601, UTC
