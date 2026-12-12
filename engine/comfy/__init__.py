"""ComfyUI over HTTP for World Builder (WB-039 R-4/R-8; npc_maker port).

`client` — the transport (list installed files, queue a graph, wait for its
pictures, stop it). `graphs` — the API-format graphs the map job draws with.
The port keeps npc_maker's node ids and wiring so a test can compare the two
on the same input; the WB deltas are the env name (`COMFYUI_BASE_URL`, the
container-reachability default per R-9.5) and the image filename prefix.
"""
from engine.comfy.client import (  # noqa: F401
    ComfyCancelled,
    ComfyClient,
    ComfyError,
    ComfyUnreachable,
    NotInstalled,
)
from engine.comfy.graphs import GraphError, build, map_profile, needs  # noqa: F401
