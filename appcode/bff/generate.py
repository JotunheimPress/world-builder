"""Generation BFF (WB-029 slice 4, spec R-16) — the streamed scene pipeline.

``Generate.run`` is a ``@bff_stream()`` async generator: the page gets REAL
pass progress (intent call, solver, catalog) instead of a fake ticker, plus a
heartbeat ``tick`` every 10 s — pytincture kills a stream idle for 30 s
(``bff_stream_idle_timeout_seconds``), and a 30-60 s silent LLM call would
otherwise trip it. The final ``result`` event carries exactly the
``/api/generate`` payload shape (assembled by ``scenestate.build_payload``),
so the page's post-processing is unchanged.

Holds nothing between calls (pytincture re-executes this module per call).
The heavy work runs in an executor — the stream must never block the event
loop that serves every other BFF call. The engine's ``on_progress`` callback
is guarded: a progress failure must never fail generation (spec R-14).
"""
from __future__ import annotations

import asyncio
import logging
import os
import time

from pytincture.dataclass import backend_for_frontend, bff_stream

_TICK_SECONDS = 10.0  # well under the 30 s idle cap


@backend_for_frontend
class Generate:

    @bff_stream()
    async def run(self, prompt: str, seed=None, interpretation: str = "loose",
                  project_title: str = ""):
        strict = interpretation == "strict"  # WB-036 R-7 (default Loose)
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        t0 = time.monotonic()
        intent_mode = os.environ.get("WB_INTENT_MODE", "1") != "0"

        def progress(message: str) -> None:
            # Runs on the executor thread; never let a UI hiccup fail the run.
            try:
                loop.call_soon_threadsafe(
                    queue.put_nowait, {"type": "progress", "message": message}
                )
            except Exception:  # noqa: BLE001 — observational only
                pass

        box: dict = {}

        def work() -> None:
            try:
                from engine.scene_pipeline import generate_scene

                box["payload"] = None
                result = generate_scene(
                    prompt, seed=seed, intent_mode=intent_mode,
                    strict=strict, on_progress=progress,
                )
                from scenestate import build_payload

                box["payload"] = build_payload(result, prompt,
                                               project_title=project_title)
            except Exception as e:  # noqa: BLE001 — surfaced as the error event
                logging.getLogger(__name__).warning(
                    "generate stream failed: %r", e)
                box["error"] = e
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, {"type": "done"})

        yield {"type": "start", "intent_mode": intent_mode}
        loop.run_in_executor(None, work)
        while True:
            try:
                ev = await asyncio.wait_for(queue.get(), timeout=_TICK_SECONDS)
            except asyncio.TimeoutError:
                yield {"type": "tick",
                       "elapsed": round(time.monotonic() - t0, 1)}
                continue
            if ev["type"] == "done":
                break
            yield ev
        elapsed = round(time.monotonic() - t0, 1)
        if "error" in box:
            yield {"type": "error", "error": str(box["error"]), "elapsed": elapsed}
        else:
            yield {"type": "result", "elapsed": elapsed, **(box["payload"] or {})}
