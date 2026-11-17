"""WB-010 inbox watcher (spec §2, R-6).

Polls ``SCENE_INBOX`` for schema-v1 scene JSON drops, builds each one via
:func:`godot_builder.build.build_json`, and moves files out of the inbox:

  * success  — the JSON now lives at ``<outbox>/<scene-id>/scene.json``
    (written by ``build_json``), so the inbox file is removed;
  * failure  — the JSON is moved to ``data/scenes_failed/`` with a
    collision-safe name; the loop logs the error and keeps going.

The watcher never crashes on a bad file (R-6): every per-file error is
caught, logged, and quarantined into the failed directory.
"""

from __future__ import annotations

import logging
import shutil
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from godot_builder.build import BuildError, build_json
from godot_builder.scene_check import sync_scene_dir

logger = logging.getLogger(__name__)

#: Where files that fail validation/build are quarantined (R-6).
FAILED_DIR = Path("data/scenes_failed")

#: Poll interval in seconds (R-6).
POLL_SECONDS = 2.0


def process_inbox(
    inbox: Path, outbox: Path, failed: Path, sync_dir: Path | None = None
) -> list[tuple[str, str]]:
    """Run one inbox pass; returns ``(filename, status)`` for each JSON file.

    Status is ``"built <scene-id>"`` or ``"failed"``. Files are processed
    in sorted order for deterministic behavior. Anything that is not a
    ``.json`` file is ignored (left in place for its owner).

    ``sync_dir`` (WB-021): when set, each successful build is also copied
    into that scene-check harness; a sync failure is logged but never
    fails the build itself.
    """
    results: list[tuple[str, str]] = []
    for path in sorted(inbox.glob("*.json")):
        try:
            json_text = path.read_text(encoding="utf-8")
            scene_dir = build_json(
                json_text, datetime.now(timezone.utc), outbox
            )
            path.unlink()  # JSON now lives at <scene-id>/scene.json (R-6)
            logger.info("built %s -> %s", path.name, scene_dir)
            if sync_dir is not None:
                try:
                    status = sync_scene_dir(scene_dir, sync_dir)
                    logger.info("scene-check sync: %s (%s)", scene_dir.name, status)
                except Exception as sync_exc:  # noqa: BLE001 — R-6: keep watching
                    logger.error(
                        "scene-check sync failed for %s: %s",
                        scene_dir.name, sync_exc,
                    )
            results.append((path.name, f"built {scene_dir.name}"))
        except Exception as exc:  # noqa: BLE001 — R-6: never crash on a bad file
            quarantine = _quarantine(path, failed)
            logger.error(
                "failed to build %s (moved to %s): %s",
                path.name,
                quarantine,
                exc,
            )
            results.append((path.name, "failed"))
    return results


def _quarantine(path: Path, failed: Path) -> Path:
    """Move a bad file into ``failed`` with a collision-safe name."""
    failed.mkdir(parents=True, exist_ok=True)
    target = failed / path.name
    if target.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S%f")
        target = failed / f"{path.stem}-{stamp}{path.suffix}"
    shutil.move(str(path), str(target))
    return target


def watch_inbox(
    inbox: Path,
    outbox: Path,
    failed: Path,
    poll_seconds: float = POLL_SECONDS,
    stop: Callable[[], bool] | None = None,
    sync_dir: Path | None = None,
) -> None:
    """Poll the inbox until ``stop()`` returns True (or forever).

    Creates all three directories up front. ``stop`` is checked between
    passes (and not mid-pass), so a pass always completes cleanly —
    handy for tests and for KeyboardInterrupt-free shutdowns.
    ``sync_dir`` (WB-021) is forwarded to :func:`process_inbox` — the
    CLI passes the scene-check harness root so every build lands there.
    """
    inbox.mkdir(parents=True, exist_ok=True)
    outbox.mkdir(parents=True, exist_ok=True)
    failed.mkdir(parents=True, exist_ok=True)
    logger.info(
        "watching inbox=%s outbox=%s failed=%s poll=%.1fs sync=%s",
        inbox, outbox, failed, poll_seconds, sync_dir,
    )
    while stop is None or not stop():
        process_inbox(inbox, outbox, failed, sync_dir=sync_dir)
        time.sleep(poll_seconds)
