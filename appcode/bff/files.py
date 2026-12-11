"""Files BFF (WB-041 spec R-1) — the History-page File Explorer's server.

`tree()` lists the app's user-root folder
(`~/jotunheimPress/world-builder/`) as the nested structure the UI's
wapyt.Tree renders; `preview()` returns the head of a text artifact;
`delete()` removes one artifact — never the live `interview.json`, never
the generation index (`data/`), never anything outside the root. The
store distinction is structural: the explorer cannot see `data/` at all
(R-3.2).

Holds nothing between calls (pytincture re-executes this module per
call). Every path argument is user-root-relative and traversal-guarded
(resolve + is_relative_to): the tree the UI shows is the only space this
BFF can touch.
"""
from __future__ import annotations

import json
import logging
import re
import shutil

from pytincture.dataclass import backend_for_frontend

log = logging.getLogger(__name__)

_PREVIEW_BYTES = 4096
# WB-041 phase 2 (R-P2.3): image kinds preview through /api/scene/files/raw
_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg", ".webp": "image/webp",
                ".gif": "image/gif"}


def _root():
    import userdata

    return userdata.user_root()


def _safe(rel: str):
    """A user-root-relative path, traversal-guarded (spec R-1.2)."""
    import userdata

    rel = (rel or "").strip().strip("/")
    if not rel or rel in (".", ".."):
        raise ValueError("bad path")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError("bad path")
    root = userdata.user_root().resolve()
    target = (root / rel).resolve()
    if not target.is_relative_to(root):
        raise ValueError("bad path")
    return target


def _kind_and_label(rel: str) -> tuple:
    """The artifact kind from the path's shape (spec R-1.1). Paths are
    user-root-relative: parts[0] is the PROJECT, the artifact-type
    segment is parts[1]."""
    parts = rel.split("/")
    name = parts[-1]
    sub = parts[1] if len(parts) >= 2 else ""
    if len(parts) == 2 and name == "interview.json":
        return "interview-live", "Live interview"
    if len(parts) == 2 and name.startswith("interview-") \
            and name.endswith(".json"):
        return "interview-archived", "Archived interview"
    if sub == "definitions" and name.endswith(".json"):
        return "definition", name
    if sub == "drawio":
        return "map", name
    if sub == "godot" and len(parts) >= 4 and parts[2] == "scenes":
        return "build", parts[3]
    if sub == "interview_sources":
        return "source", name
    return "other", rel


def _entry(rel: str, f) -> dict:
    return {"id": rel, "kind": _kind_and_label(rel)[0],
            "size": f.stat().st_size if f.is_file() else 0,
            "mtime": f.stat().st_mtime if f.exists() else 0}


@backend_for_frontend
class Files:

    async def tree(self) -> dict:
        """The whole world-builder user root as nested items (spec R-1.1)."""
        root = _root()
        projects = []
        if root.is_dir():
            for d in sorted(root.iterdir(), key=lambda x: x.name):
                if not d.is_dir():
                    continue
                groups = {}
                live = None
                # godot/scenes/<build-id>/ collapses into ONE row per
                # build (spec R-1.1) — the whole directory is the artifact
                build_dirs = sorted(
                    (p for p in d.glob("godot/scenes/*") if p.is_dir()),
                    key=lambda x: x.name)
                for f in sorted(d.rglob("*"), key=lambda x: x.name):
                    if not f.is_file() or f.name.startswith("."):
                        continue
                    rel = f.relative_to(root).as_posix()
                    parts = rel.split("/")
                    if len(parts) >= 4 and parts[1] == "godot" \
                            and parts[2] == "scenes":
                        continue          # folded into its build row below
                    kind, label = _kind_and_label(rel)
                    if kind == "other":
                        continue          # machinery, not artifacts (R-2a)
                    if kind == "interview-live":
                        status, turns = "", 0
                        title = ""
                        try:
                            doc = json.loads(
                                f.read_text(encoding="utf-8"))
                            status = doc.get("status") or ""
                            turns = len(doc.get("turns") or [])
                            title = doc.get("title") or ""
                        except Exception:  # noqa: BLE001 — shown, not fatal
                            status = "unreadable"
                        live = {"id": rel, "label": label, "kind": kind,
                                "status": status, "turns": turns,
                                "title": title,
                                "size": f.stat().st_size,
                                "mtime": f.stat().st_mtime}
                        continue
                    if kind == "map" and rel.endswith(".png"):
                        continue                     # twins merge (R-1.1)
                    item = {"id": rel, "label": label, "kind": kind,
                            "size": f.stat().st_size,
                            "mtime": f.stat().st_mtime}
                    if kind == "map" and rel.endswith(".drawio"):
                        # WB-041 phase 2 (R-P2.3): the png twin exists —
                        # the tree row carries its thumbnail URL
                        twin = f.with_suffix(".png")
                        if twin.is_file():
                            from urllib.parse import quote

                            item["thumb"] = ("/api/scene/files/raw?path="
                                             + quote(twin.relative_to(
                                                 root).as_posix(), safe=""))
                    groups.setdefault(kind, []).append(item)
                for bd in build_dirs:
                    brel = bd.relative_to(root).as_posix()
                    files = sum(1 for x in bd.rglob("*") if x.is_file())
                    groups.setdefault("build", []).append(
                        {"id": brel, "label": bd.name, "kind": "build",
                         "files": files, "size": 0,
                         "mtime": bd.stat().st_mtime})
                if live is None and not any(groups.values()):
                    continue          # an empty project folder: skip
                title = (live or {}).get("title") \
                    or re.sub(r"-\d{8}$", "", d.name).replace("-", " ")
                children = []
                for kind, label in (("definition", "Definitions"),
                                    ("map", "Maps"),
                                    ("build", "Godot builds"),
                                    ("interview-archived",
                                     "Archived interviews"),
                                    ("source", "Sources")):
                    items = groups.get(kind) or []
                    if not items:
                        continue
                    items.sort(key=lambda x: x.get("mtime") or 0,
                               reverse=True)
                    children.append({"id": f"{d.name}/{kind}",
                                     "label": f"{label} ({len(items)})",
                                     "kind": "group", "items": items})
                if live is not None:
                    children.insert(0, live)
                count = (sum(len(g) for g in groups.values())
                         + (1 if live else 0))
                projects.append({"id": d.name, "label": d.name,
                                 "title": title.strip(),
                                 "kind": "project", "count": count,
                                 "mtime": d.stat().st_mtime,
                                 "items": children})
        projects.sort(key=lambda x: x.get("mtime") or 0, reverse=True)
        return {"ok": True, "projects": projects, "root": str(_root())}

    async def preview(self, path: str) -> dict:
        """The head of a text artifact; binaries report not-previewable
        (spec R-1.3)."""
        try:
            target = _safe(path)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if not target.exists():
            return {"ok": False, "error": "no such file"}
        kind, _ = _kind_and_label(
            target.relative_to(_root()).as_posix())
        size = target.stat().st_size
        content_type = _IMAGE_TYPES.get(target.suffix.lower())
        if content_type is not None:
            from urllib.parse import quote

            return {"ok": True, "previewable": True, "kind": kind,
                    "size": size, "path": path, "image": True,
                    "content_type": content_type,
                    "raw_url": "/api/scene/files/raw?path="
                               + quote(path, safe="")}
        if target.suffix in (".tscn",) or not target.is_file():
            return {"ok": True, "previewable": False, "kind": kind,
                    "size": size, "path": path}
        raw = target.read_bytes()[:_PREVIEW_BYTES]
        return {"ok": True, "previewable": True, "kind": kind,
                "size": size, "path": path,
                "text": raw.decode("utf-8", errors="replace"),
                "truncated": size > _PREVIEW_BYTES}

    async def definition_prompt(self, path: str) -> dict:
        """One definition file's prompt — the explorer's row action feeds
        it straight into the existing pipeline (spec R-2.3, R-7d reuse)."""
        import json as _json

        try:
            target = _safe(path)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if not target.is_file():
            return {"ok": False, "error": "no such definition"}
        try:
            doc = _json.loads(target.read_text(encoding="utf-8"))
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}
        prompt = doc.get("prompt") or ""
        if not prompt:
            return {"ok": False, "error": "the definition has no prompt"}
        return {"ok": True, "prompt": prompt,
                "title": doc.get("title") or "", "path": path}

    async def delete(self, path: str) -> dict:
        """Remove one artifact — with the R-1.4 refusals and the png-twin
        rule; godot build directories are the one directory form."""
        import userdata

        try:
            target = _safe(path)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        root = userdata.user_root().resolve()
        rel = target.relative_to(root).as_posix()
        parts = rel.split("/")
        if len(parts) == 2 and parts[1] == "interview.json":
            return {"ok": False, "error":
                    "the live interview is not deletable — Start over "
                    "archives it instead."}
        if target == root or not target.exists():
            return {"ok": False, "error": "no such file"}
        removed = []
        try:
            if target.is_dir():
                if len(parts) == 1:
                    # WB-041 phase 2 (R-P2.1): a project folder goes only
                    # when no History row references it and no live
                    # interview lives there — the orphan-cleanup door.
                    import scenestate

                    rows = [r for r in scenestate.list_generated()
                            if (r.get("project_dir") or "") == parts[0]]
                    if rows:
                        return {"ok": False, "error":
                                f"{len(rows)} history scene(s) still use "
                                "this project — delete those rows first"}
                    if (target / "interview.json").exists():
                        return {"ok": False, "error":
                                "this project has a live interview — "
                                "start over or delete it first"}
                    shutil.rmtree(target)
                elif not (len(parts) == 4 and parts[1] == "godot"
                          and parts[2] == "scenes"):
                    return {"ok": False, "error":
                            "only whole projects and godot build folders "
                            "delete as folders"}
                else:
                    shutil.rmtree(target)
                removed.append(rel)
            else:
                target.unlink()
                removed.append(rel)
                if rel.endswith(".drawio"):
                    twin = target.with_suffix(".png")
                    if twin.exists():
                        twin.unlink()
                        removed.append(twin.relative_to(root).as_posix())
        except OSError as e:
            return {"ok": False, "error": str(e)}
        log.warning("files explorer deleted: %s", removed)   # R-1.5
        return {"ok": True, "removed": removed}
