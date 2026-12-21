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

    return userdata.user_root().resolve()   # resolved: matches _safe()


def _outbox_dir() -> Path:
    """The Godot builder's outbox (same env contract as service.py's
    /api/scene/outbox and the watcher)."""
    import os
    from pathlib import Path

    return Path(os.environ.get("SCENE_OUTBOX") or "data/scenes_outbox")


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
    if sub == "map" and name.endswith(".png"):
        return "map", name   # WB-039: the composed/diffusion battlemap png
    if sub == "godot" and len(parts) >= 4 and parts[2] == "scenes":
        return "build", parts[3]
    if sub == "interview_sources":
        return "source", name
    return "other", rel


def _entry(rel: str, f) -> dict:
    return {"id": rel, "kind": _kind_and_label(rel)[0],
            "size": f.stat().st_size if f.is_file() else 0,
            "mtime": f.stat().st_mtime if f.exists() else 0}


def _norm_title(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _build_target(build_name: str, projects: list, rows: list):
    """Which project an unclaimed outbox build belongs to (R-P2.4): the
    slug in the build id against the rows' names/titles (they know their
    folder) and the project folders' own slugs. None when nothing matches
    or the match is ambiguous."""
    import userdata

    slug = re.sub(r"-\d{8}-\d{6}$", "", build_name or "")
    by_row = {r.get("project_dir") or "" for r in rows
              if userdata.slugify(r.get("name") or "") == slug
              or userdata.slugify(r.get("project_title") or "") == slug}
    by_row.discard("")
    if len(by_row) == 1:
        return by_row.pop()
    if len(by_row) > 1:
        return None
    by_folder = [pr.get("id") for pr in projects
                 if re.sub(r"-\d{8}$", "", pr.get("id") or "") == slug]
    if len(by_folder) == 1:
        pid = by_folder[0]
        if any((r.get("project_dir") or "") == pid for r in rows):
            return pid
    return None


def _row_matches_project(row: dict, project: dict) -> bool:
    """Does a History row reference this project folder? The same rules the
    fused tree uses, in order: the record's project_dir (exact), the built
    name against the project's build dirs, then the normalized title. Old
    rows carry none of the new fields - the title rule is why they still
    attach."""
    if (row.get("project_dir") or "") == (project.get("id") or ""):
        return True
    built = (row.get("built") or "").rsplit("/", 1)[-1].split(".")[0]
    for child in project.get("items") or []:
        if child.get("kind") == "group" and child["id"].endswith("/build"):
            for item in child.get("items") or []:
                if built and item.get("label") == built:
                    return True
    title = row.get("project_title") or row.get("name") or ""
    return bool(title) and _norm_title(title) == _norm_title(
        project.get("title") or "")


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
                    if kind == "map" and rel.endswith(".png") \
                            and f.with_suffix(".drawio").is_file():
                        continue                     # twins merge (R-1.1)
                    item = {"id": rel, "label": label, "kind": kind,
                            "size": f.stat().st_size,
                            "mtime": f.stat().st_mtime}
                    if kind == "map" and rel.endswith(".drawio"):
                        # WB-041 phase 2 (R-P2.3): the png twin exists —
                        # the row carries it, so the overlay can show the
                        # picture (the icon marks it as a map)
                        twin = f.with_suffix(".png")
                        if twin.is_file():
                            item["png"] = twin.relative_to(root).as_posix()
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

    async def unclaimed(self) -> dict:
        """WB-041 phase 2 (R-P2.4/R-P2.5): what the History page's
        Unclaimed block offers - outbox builds the watcher never exported,
        and project folders with artifacts but no History row."""
        import scenestate
        import userdata

        root = _root()
        claimed = set()
        if root.is_dir():
            for d in root.glob("*/godot/scenes/*"):
                if (d / "scene_001.tscn").is_file():
                    claimed.add(d.name)
        outbox = _outbox_dir()
        unclaimed_dirs = self._unclaimed_build_dirs()
        projects = []
        tree = await self.tree()
        for proj in tree.get("projects") or []:
            if proj.get("id"):
                projects.append(proj)
        rows = scenestate.list_generated()
        referenced = set()
        # WB-047 #45.5: pass 1 — the exact project_dir match against ALL
        # projects, before any heuristic can steal a folder (a legacy row's
        # title match used to claim whichever similar-named folder the
        # newest-first walk reached first, and the heal made it permanent)
        by_id = {p.get("id"): p for p in projects}
        for row in rows:
            exact = by_id.get(row.get("project_dir") or "")
            if exact is not None:
                referenced.add(exact["id"])
        # pass 2 — heuristics only for rows without an exact dir, and only
        # into projects no exact row claimed
        for row in rows:
            if by_id.get(row.get("project_dir") or "") is not None:
                continue
            match = next((proj for proj in projects
                          if proj["id"] not in referenced
                          and _row_matches_project(row, proj)), None)
            if match is not None:
                referenced.add(match["id"])
                if not (row.get("project_dir") or ""):
                    # WB-041 phase 2 (owner finding: The Saucy Wench showed
                    # under Unclaimed AND Scenes): rows from before the
                    # project_dir field existed are matched by title/built
                    # and then HEALED - the record gains its project_dir, so
                    # the heuristic gap closes permanently.
                    scenestate.update_generated(row["id"],
                                                project_dir=match["id"])
        # builds with a scene go INTO that scene's section (the page renders
        # them at the bottom of the scene's own tree); the rest are orphaned
        by_project: dict = {}
        orphan_builds = []
        for d in unclaimed_dirs:
            build = {"id": d.name, "label": d.name,
                     "files": sum(1 for x in d.rglob("*") if x.is_file()),
                     "mtime": d.stat().st_mtime}
            target = _build_target(d.name, projects, rows)
            if target is None:
                orphan_builds.append(build)
            else:
                by_project.setdefault(target, []).append(build)
        orphan_folders = [{"id": proj["id"],
                           "label": proj.get("title") or proj["id"],
                           "count": proj.get("count") or 0}
                          for proj in projects if proj["id"] not in referenced]
        return {"ok": True, "orphan_folders": orphan_folders,
                "orphan_builds": orphan_builds, "by_project": by_project}

    async def import_build(self, build_id: str,
                           project_dir: str = "") -> dict:
        """WB-041 phase 2 (R-P2.4): export an unclaimed outbox build into
        its project's godot/scenes/ and mark the project's newest History
        row built - the catch-up for builds the watcher missed."""
        import userdata

        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,119}", build_id or ""):
            return {"ok": False, "error": "bad build id"}
        outbox = _outbox_dir() / build_id
        if not (outbox / "scene_001.tscn").is_file():
            return {"ok": False, "error": "no such build in the outbox"}
        root = _root()
        if any((d / "scene_001.tscn").is_file()
               for d in root.glob(f"*/godot/scenes/{build_id}")):
            return {"ok": False, "error":
                    "that build is already in a project"}
        import scenestate

        rows = scenestate.list_generated()
        if project_dir:
            if not userdata.project_path(project_dir).is_dir():
                return {"ok": False, "error": "no such project"}
            project = project_dir
        else:
            # the same matcher the page's grouping uses (R-P2.4)
            root = _root()
            projects = [{"id": d.name} for d in root.iterdir()
                        if d.is_dir()] if root.is_dir() else []
            project = _build_target(build_id, projects, rows)
            if project is None:
                return {"ok": False, "error":
                        "no scene in History matches this build - "
                        "adopt the folder instead"}
        row = next((r for r in rows
                    if r.get("project_dir") == project), None)
        if row is None:
            return {"ok": False, "error":
                    "the project has no scene to mark built"}
        title = row.get("project_title") or row.get("name") or project
        try:
            dest = userdata.export_build(project, outbox, title)
        except (ValueError, OSError) as e:
            return {"ok": False, "error": f"export failed: {e}"}
        scenestate.mark_built(row["id"], build_id + ".json")
        try:
            rel = dest.relative_to(userdata.user_root()).as_posix()
        except ValueError:
            rel = str(dest)
        return {"ok": True, "project": project, "path": rel,
                "row": row["id"]}

    def _unclaimed_build_dirs(self) -> list:
        """Outbox build dirs with a scene_001.tscn no project holds."""
        root = _root()
        claimed = set()
        if root.is_dir():
            for d in root.glob("*/godot/scenes/*"):
                if (d / "scene_001.tscn").is_file():
                    claimed.add(d.name)
        outbox = _outbox_dir()
        if not outbox.is_dir():
            return []
        return [d for d in sorted(outbox.iterdir(), key=lambda x: x.name)
                if d.is_dir() and (d / "scene_001.tscn").is_file()
                and d.name not in claimed]

    async def discard_builds(self) -> dict:
        """WB-041 phase 2: discard the ORPHANED outbox builds - ones no
        scene on the page can claim. Builds a scene would import are kept
        (they are that scene's catch-up work). Never touches claimed
        builds or anything outside the outbox."""
        import shutil
        import scenestate
        import userdata

        root = _root()
        projects = [{"id": d.name} for d in root.iterdir() if d.is_dir()] \
            if root.is_dir() else []
        rows = scenestate.list_generated()
        n = 0
        for d in self._unclaimed_build_dirs():
            if _build_target(d.name, projects, rows) is not None:
                continue          # a scene wants this one
            try:
                shutil.rmtree(d)
                n += 1
            except OSError as e:
                return {"ok": False,
                        "error": f"discard failed at {d.name}: {e}",
                        "discarded": n}
        return {"ok": True, "discarded": n}

    async def discard_build(self, build_id: str) -> dict:
        """WB-041 phase 2: discard ONE orphaned outbox build (a scene would
        import it, so the orphan check is the same as discard_builds)."""
        import shutil
        import scenestate
        import userdata

        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,119}", build_id or ""):
            return {"ok": False, "error": "bad build id"}
        outbox = _outbox_dir() / build_id
        if not (outbox / "scene_001.tscn").is_file():
            return {"ok": False, "error": "no such build in the outbox"}
        root = _root()
        projects = [{"id": d.name} for d in root.iterdir()
                    if d.is_dir()] if root.is_dir() else []
        if _build_target(build_id, projects,
                         scenestate.list_generated()) is not None:
            return {"ok": False, "error":
                    "that build belongs to a scene - import it instead"}
        try:
            shutil.rmtree(outbox)
        except OSError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "discarded": build_id}

    async def read_map_xml(self, path: str) -> dict:
        """The FULL drawio XML for the snapshot renderer - preview() caps at
        4 KB (R-1.3) and the embed needs everything."""
        try:
            target = _safe(path)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if target.suffix != ".drawio" or not target.is_file():
            return {"ok": False, "error": "not a drawio map"}
        data = target.read_bytes()
        if len(data) > 4 * 1024 * 1024:
            return {"ok": False, "error": "that map is too large to snapshot"}
        return {"ok": True, "path": path,
                "text": data.decode("utf-8", errors="replace")}

    async def save_map_png(self, path: str, png: str) -> dict:
        """WB-041 phase 2: write the png twin of a drawio map - the snapshot
        the browser renderer produced (API-generated maps have none, the
        pane's export only runs for page scenes). The twin is derived data
        from this drawio: overwritten, never versioned."""
        import base64

        try:
            target = _safe(path)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if target.suffix != ".drawio" or not target.is_file():
            return {"ok": False, "error": "not a drawio map"}
        uri = png or ""
        if not uri.startswith("data:image/png;base64,"):
            return {"ok": False, "error": "the snapshot is not a png"}
        try:
            raw = base64.b64decode(uri.split(",", 1)[1])
        except Exception:  # noqa: BLE001 - bad base64 from the embed
            return {"ok": False, "error": "the snapshot could not be decoded"}
        if not raw.startswith(b"\x89PNG"):
            return {"ok": False, "error": "the snapshot is not a png"}
        twin = target.with_suffix(".png")
        twin.write_bytes(raw)
        return {"ok": True,
                "path": twin.relative_to(_root()).as_posix()}

    async def adopt(self, folder: str) -> dict:
        """WB-041 phase 2 (R-P2.5): an orphan project folder gains a
        History row - minted from its newest definition snapshot (the
        prompt) and its newest build's scene.json (the applied scene), so
        Restore works like any other row."""
        import json as _json
        import scenestate
        import userdata

        try:
            target = _safe(folder)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if target.relative_to(_root()).as_posix().count("/") != 0 \
                or not target.is_dir():
            return {"ok": False, "error": "not a project folder"}
        if folder == "drafts":
            return {"ok": False, "error":
                    "the drafts folder holds the live interviews — it is "
                    "never adoptable"}
        if any((r.get("project_dir") or "") == folder
               for r in scenestate.list_generated()):
            return {"ok": False, "error":
                    "that project already has a scene"}
        defs = sorted(target.glob("definitions/*.json"),
                      key=lambda f: f.stat().st_mtime, reverse=True)
        doc = {}
        if defs:
            try:
                doc = _json.loads(defs[0].read_text(encoding="utf-8"))
            except ValueError:
                doc = {}
        title = (doc.get("title") or "").strip()
        prompt = (doc.get("prompt") or "").strip()
        scene = None
        builds = sorted(target.glob("godot/scenes/*/scene.json"),
                        key=lambda f: f.stat().st_mtime, reverse=True)
        if builds:
            try:
                scene = _json.loads(builds[0].read_text(encoding="utf-8"))
            except ValueError:
                scene = None
        if not title:
            title = ((scene or {}).get("name")
                     or re.sub(r"-\d{8}$", "", folder)
                     .replace("-", " ").title())
        if scene is None:
            scene = {"name": title}
        hid = scenestate.record_generated({
            "scene": scene, "prompt": prompt, "project_dir": folder,
            "project_title": title, "adopted": True})
        if not hid:
            return {"ok": False, "error":
                    "the history index refused the adoption"}
        return {"ok": True, "id": hid, "folder": folder}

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
                    from engine import creator as _creator_mod
                    import scenestate

                    if parts[0] == "drafts":
                        return {"ok": False, "error":
                                "the drafts folder holds the live interviews "
                                "— it is never deletable"}
                    if (target / "interview.json").exists():
                        try:
                            st = _creator_mod.load_state(parts[0])
                        except Exception:  # noqa: BLE001 — unreadable = deletable
                            st = None
                        if st is not None and st.status != "saved":
                            return {"ok": False, "error":
                                    "this project has a live interview — "
                                    "start over or delete it first"}
                    rows = [r for r in scenestate.list_generated()
                            if (r.get("project_dir") or "") == parts[0]]
                    if rows:
                        # the orphan-cleanup door CASCADES: the caller asked
                        # to delete the folder, so the rows that reference it
                        # go with it (owner live pass 2026-12-13 — the plain
                        # refusal left the orphans undeletable)
                        for r in rows:
                            scenestate.delete_generated(r.get("id") or "")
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
