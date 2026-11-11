#!/usr/bin/env python3
"""World Builder — ASGI entrypoint (WB-009, spec §3). pytincture + wapyt.

    python service.py            # what dev runs; container later per stack-ui

The page is Python in the browser (``appcode/wb.py``, Pyodide + wapyt). It
talks to the server through BFF modules for request/response (WB-008's
``engine/scene_pipeline`` is the first target) and plain GET streams will
follow for generation progress when WB-018 lands.

Any device on the LAN, no auth — the same posture as stack-ui. pytincture
refuses a BFF write that is not same-origin ``application/json``.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
APPCODE = HERE / "appcode"
# Browser modules import engine.* / models.* through BFF modules loaded from
# appcode; make the repo root importable so BFF and server routes share ONE
# engine package (same invariant as stack-ui's services package).
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(APPCODE))

from pytincture import PytinctureConfig, create_app  # noqa: E402

APPLICATION = "wb"
HOST = os.environ.get("WB_UI_HOST", "0.0.0.0")
PORT = int(os.environ.get("WB_UI_PORT", "7865"))


def build_app():
    application = create_app(
        PytinctureConfig(
            modules_path=str(APPCODE),
            default_application=APPLICATION,
            cookie_namespace="wb",
        )
    )

    @application.get("/api/health")
    def health():
        # Cheap, dependency-free: frontend + scripts probe this.
        return {"ok": True}

    return application


app = build_app()


if __name__ == "__main__":
    import uvicorn

    print(f"World Builder UI on http://{'127.0.0.1' if HOST in ('0.0.0.0', 'localhost') else HOST}:{PORT}/",
          flush=True)
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
