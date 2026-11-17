"""CLI for the WB-010 godot_builder package (spec §2).

Usage (from the repo root, so the relative data/ defaults resolve)::

    python -m godot_builder build <file.json>   # one-shot build (R-1)
    python -m godot_builder watch [--poll-seconds N]   # inbox loop (R-6)
    python -m godot_builder sync                # backfill scene-check harness (WB-021)

Environment (spec §3 + WB-021):
    SCENE_INBOX      inbox directory  (default ``data/scenes_inbox/``)
    SCENE_OUTBOX     output root      (default ``data/scenes_outbox/``)
    SCENE_CHECK_DIR  walkthrough harness root (default ``~/scene_check``)
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from godot_builder.build import BuildError, build_json
from godot_builder.scene_check import scene_check_dir, sync_outbox
from godot_builder.watch import FAILED_DIR, POLL_SECONDS, watch_inbox

logger = logging.getLogger(__name__)


def _inbox() -> Path:
    return Path(os.environ.get("SCENE_INBOX", "data/scenes_inbox"))


def _outbox() -> Path:
    return Path(os.environ.get("SCENE_OUTBOX", "data/scenes_outbox"))


def _run_build(json_file: Path) -> int:
    """One-shot build; non-zero exit + message on any failure (R-1)."""
    try:
        json_text = json_file.read_text(encoding="utf-8")
        scene_dir = build_json(json_text, datetime.now(timezone.utc), _outbox())
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: cannot read {json_file}: {exc}", file=sys.stderr)
        return 1
    print(scene_dir)
    return 0


def _run_watch(poll_seconds: float) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    try:
        watch_inbox(
            _inbox(), _outbox(), FAILED_DIR, poll_seconds,
            sync_dir=scene_check_dir(),  # WB-021: every build lands in the harness
        )
    except KeyboardInterrupt:
        logger.info("watch stopped")
    return 0


def _run_sync() -> int:
    """One-shot backfill of the scene-check harness from the outbox (WB-021)."""
    results = sync_outbox(_outbox(), scene_check_dir())
    if not results:
        print("outbox is empty — nothing to sync")
        return 0
    for scene_id, status in sorted(results.items()):
        print(f"{scene_id}: {status}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="godot_builder",
        description="Build schema-v1 scene JSON into Godot 4 .tscn files (WB-010).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser("build", help="build a single scene JSON file")
    p_build.add_argument("json_file", type=Path, help="path to the scene JSON")

    p_watch = sub.add_parser("watch", help="poll the inbox and build drops")
    p_watch.add_argument(
        "--poll-seconds",
        type=float,
        default=POLL_SECONDS,
        help=f"poll interval (default {POLL_SECONDS})",
    )

    sub.add_parser(
        "sync",
        help="backfill the scene-check harness (~/scene_check) from the outbox",
    )

    args = parser.parse_args(argv)
    if args.command == "build":
        return _run_build(args.json_file)
    if args.command == "sync":
        return _run_sync()
    return _run_watch(args.poll_seconds)


if __name__ == "__main__":
    sys.exit(main())
