"""WB-021 Part B — scene-check walkthrough harness sync.

Keeps a persistent Godot project (default ``~/scene_check``, override via
``SCENE_CHECK_DIR``) stocked with built scenes: every outbox scene dir
containing ``scene_001.tscn`` is copied into ``<harness>/scenes/``.
Because the harness ``main.gd`` auto-discovers ``scenes/<scene-id>/``,
copying the directory *is* the wiring — nothing else is needed.

Rules (spec R-1/R-2/R-4):
- copy only, never modify the outbox;
- never overwrite an already-synced scene-id dir (idempotent);
- skip dirs without ``scene_001.tscn`` (invalid/incomplete builds).
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

#: Expected build artifact marking a complete outbox scene dir.
SCENE_TSCN = "scene_001.tscn"


def scene_check_dir() -> Path:
    """Harness project root — ``SCENE_CHECK_DIR`` env or ``~/scene_check``."""
    return Path(os.environ.get("SCENE_CHECK_DIR", str(Path.home() / "scene_check")))


def sync_scene_dir(scene_dir: Path, dest_root: Path) -> str:
    """Sync one outbox scene dir into ``dest_root/scenes/<scene-id>``.

    Returns ``"copied"``, ``"skipped"`` (already synced — R-2), or
    ``"invalid"`` (no ``scene_001.tscn`` — R-4). Never raises on
    already-synced or invalid input; filesystem errors propagate to the
    caller (the watcher logs and continues).
    """
    if not (scene_dir / SCENE_TSCN).is_file():
        return "invalid"
    dest = dest_root / "scenes" / scene_dir.name
    if dest.exists():
        return "skipped"  # R-2: idempotent — never overwrite a synced scene
    shutil.copytree(scene_dir, dest)
    return "copied"


def sync_outbox(outbox: Path, dest_root: Path) -> dict[str, str]:
    """Backfill the harness from every scene dir in ``outbox`` (the ``sync`` CLI)."""
    results: dict[str, str] = {}
    if not outbox.is_dir():
        return results
    for scene_dir in sorted(p for p in outbox.iterdir() if p.is_dir()):
        results[scene_dir.name] = sync_scene_dir(scene_dir, dest_root)
    return results
