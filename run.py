#!/usr/bin/env python3
"""Launch the World Builder service in dev mode (reload on save)."""
import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "service:app",
        host=os.environ.get("WB_HOST", "127.0.0.1"),
        port=int(os.environ.get("WB_PORT", "5015")),
        reload=True,
        reload_dirs=["appcode", "engine", "models", "godot_builder"],
    )
