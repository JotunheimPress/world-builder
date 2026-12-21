"""WB-035: the user data root — ``~/jotunheimPress/world-builder/<project>/``.

Design note: jp-parent ``docs/design-user-data-root.md`` (cross-app
convention, ref jp-parent issue #47). Apps resolve the root lazily and
create folders on first save — never at startup. Nothing here ever deletes
user data.
"""

from __future__ import annotations

import os
import re
import shutil
import logging
from datetime import datetime
from pathlib import Path

APP = "world-builder"

log = logging.getLogger(__name__)

#: Built-scene marker inside an outbox dir (godot_builder convention).
SCENE_TSCN = "scene_001.tscn"


def user_root() -> Path:
    """The app's user data root — ``$JOTUNHEIM_USER_ROOT/<app>`` or
    ``~/jotunheimPress/<app>`` (matching the existing directory's casing)."""
    base = os.environ.get("JOTUNHEIM_USER_ROOT") \
        or str(Path.home() / "jotunheimPress")
    return Path(base) / APP


def project_path(project_dir: str) -> Path:
    return user_root() / project_dir


def safe_rel_path(rel: str) -> Path:
    """A user-root-relative path, traversal-guarded - the R-1.2 rule the
    Files BFF applies, shared with the API's raw file route (WB-041
    phase 2, R-P2.3). Raises ValueError on empty/escaping paths."""
    rel = (rel or "").strip().strip("/")
    if not rel or rel in (".", ".."):
        raise ValueError("bad path")
    if any(p in ("", ".", "..") for p in rel.split("/")):
        raise ValueError("bad path")
    root = user_root().resolve()
    target = (root / rel).resolve()
    if not target.is_relative_to(root) or target == root:
        raise ValueError("bad path")
    return target


def slugify(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-") \
        or "scene"


def mint_project_dir(title: str, fallback: str = "") -> str:
    """Reuse-or-mint the project folder name. Same title slug = the same
    project — the datestamp disambiguates same-titled projects at first
    mint, it does not version (iterations version inside via artifact
    names). Reusing by slug keeps identity stable even when the history
    index is cleared: the user root is the durable store."""
    slug = slugify(title or fallback or "scene")
    root = user_root()
    if root.is_dir():
        # WB-047 #44.3: the match is the EXACT slug + 8-digit datestamp — a
        # plain prefix glob adopted "tavern-brawl-at-dawn-<date>" when an
        # interview titled "Tavern" was finalized, overwriting that live
        # interview's state (found in Brian's review of v0.4.3).
        import re

        candidates = sorted(
            (d for d in root.glob(f"{slug}-*")
             if re.fullmatch(re.escape(slug) + r"-\d{8}", d.name)),
            key=lambda p: p.stat().st_mtime, reverse=True)
        if candidates:
            return candidates[0].name
    return f"{slug}-{datetime.now().strftime('%Y%m%d')}"


def ensure_godot_scaffold(project_dir: str, title: str = "") -> Path:
    """The project's ``godot/`` folder as a complete Godot project root:
    the WB-010 template (main.gd auto-discovers ``scenes/<build-id>/``)
    copied in on first use, then the scenes dir. The template's generic
    project name is rewritten to the user's Title so the Godot editor and
    window title show the project, not "World Builder Scene Viewer"."""
    dest = project_path(project_dir) / "godot"
    dest.mkdir(parents=True, exist_ok=True)
    template = Path(__file__).resolve().parent / "templates" / "godot_project"
    if not template.is_dir():
        # without the template the project root is not openable in Godot —
        # loud, not silent (this exact gap shipped once: templates/ missing
        # from the container image)
        log.warning("godot template missing at %s — scaffolding skipped",
                    template)
    if template.is_dir():
        for item in template.iterdir():
            if item.name == ".godot":
                continue  # editor cache is regenerated per checkout
            target = dest / item.name
            if target.exists():
                continue  # scaffolding is first-use only — never overwrite
            if item.is_dir():
                shutil.copytree(item, target)
            else:
                shutil.copy(item, target)
        project_godot = dest / "project.godot"
        if title and project_godot.is_file():
            text = project_godot.read_text(encoding="utf-8")
            named = 'config/name="World Builder Scene Viewer"'
            if named in text:
                project_godot.write_text(
                    text.replace(named, f'config/name="{title}"'),
                    encoding="utf-8")
    (dest / "scenes").mkdir(exist_ok=True)
    return dest


def export_build(project_dir: str, outbox_scene_dir: Path,
                 title: str = "") -> Path:
    """Copy one built scene (outbox dir with ``scene_001.tscn``) into the
    project's godot root. Idempotent — existing builds are never
    overwritten. Returns the destination dir."""
    if not (outbox_scene_dir / SCENE_TSCN).is_file():
        raise ValueError(f"{outbox_scene_dir.name} has no {SCENE_TSCN}")
    godot = ensure_godot_scaffold(project_dir, title)
    dest = godot / "scenes" / outbox_scene_dir.name
    if not dest.exists():
        shutil.copytree(outbox_scene_dir, dest)
    return dest


def save_drawio(project_dir: str, stem: str, xml: str,
                png_bytes: bytes | None) -> Path:
    """Timestamped snapshot of the map as last applied — never overwritten
    (an externally decorated map must survive later saves)."""
    d = project_path(project_dir) / "drawio"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{stem}.drawio"
    path.write_text(xml, encoding="utf-8")
    if png_bytes:
        (d / f"{stem}.png").write_bytes(png_bytes)
    return path


def newest_png(project_dir: str) -> bytes | None:
    """The newest exported PNG in the project's drawio folder, if any."""
    d = project_path(project_dir) / "drawio"
    if not d.is_dir():
        return None
    pngs = sorted(d.glob("*.png"), key=lambda p: p.stat().st_mtime,
                  reverse=True)
    return pngs[0].read_bytes() if pngs else None


def save_plan_sketch(project_dir: str, png: bytes) -> Path:
    """WB-044: the deterministic plan snapshot (``drawio/plan-sketch.png``)
    — derived data, overwritten by each generation; the raw file route
    serves it to cross-app callers."""
    d = project_path(project_dir) / "drawio"
    d.mkdir(parents=True, exist_ok=True)
    path = d / "plan-sketch.png"
    path.write_bytes(png)
    return path


def save_map(project_dir: str, title: str, png_bytes: bytes,
             provenance: dict | None = None) -> Path:
    """WB-039 R-6.1/R-8.5 — the generated battlemap lands in the project's
    ``map/`` folder, timestamped, never overwritten, with the provenance
    JSON (seed, prompt, model family/checkpoint, workflow id, created_at)
    beside it. Returns the PNG path."""
    d = project_path(project_dir) / "map"
    d.mkdir(parents=True, exist_ok=True)
    slug = slugify(title or "map")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = d / f"{slug}-{stamp}.png"
    n = 0
    while path.exists() and n < 20:
        n += 1
        path = d / f"{slug}-{stamp}-{n}.png"
    path.write_bytes(png_bytes)
    if provenance is not None:
        import json

        (d / (path.stem + ".json")).write_text(
            json.dumps(provenance, indent=1, sort_keys=True) + "\n",
            encoding="utf-8")
    return path

