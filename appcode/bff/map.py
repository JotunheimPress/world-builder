"""Map BFF (WB-039 R-4/R-5/R-9) — the Confirm page's battlemap job transport.

Page-local job (R-9.4): one draw at a time, no /api/v1 resource. The draw
holds the process-wide GPU turn (``engine.gpu``, R-9.2) — it queues behind
an in-flight interview step and vice versa. ComfyUI goes through the
npc_maker port (``engine.comfy``); prompt assembly and the 5-ft grid
overlay are ``engine.mapgen``'s (pure functions, unit-tested separately).

Stream events (the bff.generate pattern): ``start``, ``tick`` (heartbeat
for pytincture's 30 s idle cap — image generation can run minutes),
``result``, ``error``. A failed or timed-out draw interrupts its own
prompt_id only, before returning (R-8.2).
"""
from __future__ import annotations

import asyncio
import time

from pytincture.dataclass import backend_for_frontend, bff_stream

_TICK_SECONDS = 10.0
_DRAWING = False


@backend_for_frontend
class Map:

    @bff_stream()
    async def generate(self, prompt: str, scene: dict, title: str = "",
                       project_dir: str = "", notes: str = "", seed=None):
        global _DRAWING
        import os
        import random
        from datetime import datetime, timezone

        import userdata
        from engine import gpu, mapgen
        from engine.comfy import (ComfyClient, ComfyError, NotInstalled,
                                  GraphError, graphs)
        from models.schema import SceneDescription

        prompt = (prompt or "").strip()
        if not prompt:
            yield {"type": "error", "error": "no prompt to map"}
            return
        if _DRAWING:
            yield {"type": "error", "error": "a map is already rendering"}
            return
        try:
            model = SceneDescription.model_validate(scene or {})
        except Exception as e:  # noqa: BLE001 — surfaced as the error event
            yield {"type": "error", "error": f"the scene isn't valid: {e}"}
            return
        room = model.rooms[0]
        text = mapgen.build_map_prompt(prompt, scene, notes or "")
        yield {"type": "start", "kind": "map"}
        _DRAWING = True
        t0 = time.monotonic()
        try:
            draw_seed = (int(seed) % 2 ** 32 if seed is not None
                         else random.randrange(2 ** 32))
            profile = graphs.map_profile()
            client = ComfyClient(timeout=30.0)

            async def draw() -> str:
                async with gpu.turn():
                    installed = await client.check(graphs.needs(profile))
                    graph = graphs.build(profile, text, profile["negative"],
                                         draw_seed, 1, installed)
                    pid = await client.queue(graph)
                    try:
                        pics = await client.wait(
                            pid,
                            timeout_s=float(os.environ.get(
                                "WB_MAP_TIMEOUT", "900")))
                    except BaseException:
                        await client.interrupt(pid)   # R-8.2, best effort
                        raise
                    png = mapgen.draw_grid(pics[0], room.size.x, room.size.z)
                    prov = {"seed": draw_seed, "prompt": text,
                            "model": {"family": profile["family"],
                                      "checkpoint": profile["checkpoint"]},
                            "workflow": "comfyui-direct", "prompt_id": pid,
                            "created_at": datetime.now(timezone.utc).isoformat()}
                    proj = project_dir or userdata.mint_project_dir(title)
                    path = userdata.save_map(proj, title or model.name,
                                             png, prov)
                    return str(path.relative_to(userdata.user_root()))

            task = asyncio.ensure_future(draw())
            while True:
                try:
                    await asyncio.wait_for(asyncio.shield(task),
                                           timeout=_TICK_SECONDS)
                    break
                except asyncio.TimeoutError:
                    yield {"type": "tick",
                           "elapsed": round(time.monotonic() - t0, 1)}
            rel = task.result()
            yield {"type": "result",
                   "elapsed": round(time.monotonic() - t0, 1),
                   "path": rel,
                   "url": "/api/scene/files/raw?path=" + rel}
        except NotInstalled as e:
            yield {"type": "error",
                   "error": str(e) + " — set WB_MAP_CHECKPOINT to an "
                           "installed model"}
        except (ComfyError, TimeoutError, GraphError) as e:
            yield {"type": "error", "error": str(e)}
        except Exception as e:  # noqa: BLE001 — the job never crashes the page
            yield {"type": "error", "error": f"map draw failed: {e!r}"}
        finally:
            _DRAWING = False
