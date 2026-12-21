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


def _newest_drawio_png(project_dir: str):
    """The newest hand-drawn map png in the project's drawio folder — the
    ControlNet control image (R-10.4). `plan-sketch.png` is skipped: it is
    the plan page's AUTO-saved snapshot (margined, labeled with the wrong
    frame), not a drawing the user made for control (WB-047 #46.7)."""
    import userdata

    d = userdata.project_path(project_dir) / "drawio"
    pngs = sorted((p for p in d.glob("*.png")
                   if p.name != "plan-sketch.png"),
                  key=lambda p: p.stat().st_mtime,
                  reverse=True) if d.is_dir() else []
    return pngs[0] if pngs else None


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
        profile = graphs.map_profile()
        proj0 = project_dir or userdata.mint_project_dir(title)
        control_png = None
        control_sketch = None
        if profile["controlnet"]:
            if profile["control_source"] == "sketch":
                control_sketch = mapgen.render_control_sketch(scene)
            else:
                control_png = _newest_drawio_png(proj0)
        use_control = profile["controlnet"] and (control_sketch is not None
                                                 or control_png is not None)
        text = mapgen.build_map_prompt(prompt, scene, notes or "",
                                       objects=not use_control)
        yield {"type": "start", "kind": "map"}
        _DRAWING = True
        t0 = time.monotonic()
        try:
            draw_seed = (int(seed) % 2 ** 32 if seed is not None
                         else random.randrange(2 ** 32))
            client = ComfyClient(timeout=30.0)
            reqs = graphs.needs(profile) if use_control else {
                k: v for k, v in graphs.needs(profile).items()
                if k != "controlnet"}

            async def draw() -> str:
                async with gpu.turn():
                    installed = await client.check(reqs)
                    if use_control:
                        if control_sketch is not None:
                            data, ref_name = control_sketch, \
                                f"{proj0}-sketch-control.png"
                        else:
                            data, ref_name = control_png.read_bytes(), \
                                f"{proj0}-map-control.png"
                        ref = await client.upload_image(data, ref_name)
                        graph = graphs.build_control(
                            profile, text, profile["negative"], draw_seed,
                            ref, installed)
                    else:
                        graph = graphs.build(profile, text,
                                             profile["negative"],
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
                    try:
                        await client.forget(pid)      # history hygiene
                    except Exception:  # noqa: BLE001 — best effort
                        pass
                    png = mapgen.draw_grid(
                        pics[0], room.size.x, room.size.z,
                        frame="sketch" if control_sketch is not None
                        else "frame", scene=scene)
                    prov = {"seed": draw_seed, "prompt": text,
                            "model": {"family": profile["family"],
                                      "checkpoint": profile["checkpoint"]},
                            "workflow": "comfyui-direct", "prompt_id": pid,
                            "created_at": datetime.now(timezone.utc).isoformat()}
                    if use_control:
                        prov["controlnet"] = {
                            "model": profile["controlnet"],
                            "strength": profile["control_strength"],
                            "source": profile["control_source"],
                            "control_image":
                                str(control_png.relative_to(
                                    userdata.user_root()))
                                if control_png is not None else "sketch"}
                    path = userdata.save_map(proj0, title or model.name,
                                             png, prov)
                    lpath = path.with_name(path.stem + "-labeled.png")
                    lpath.write_bytes(mapgen.label_map(
                        png, scene,
                        frame="sketch" if control_sketch is not None
                        else "frame",
                        style=profile["labels"]))
                    root = userdata.user_root()
                    return (str(path.relative_to(root)),
                            str(lpath.relative_to(root)))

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
                   "path": rel[0],
                   "url": "/api/scene/files/raw?path=" + rel[0],
                   "labeled_path": rel[1],
                   "labeled_url": "/api/scene/files/raw?path=" + rel[1]}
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
