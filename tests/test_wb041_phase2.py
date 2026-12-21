"""WB-041 phase 2 — folder deletion and History-row chaining (R-P2.1, R-P2.2).

Offline: a fixture user root and a fixture history index in tmp dirs
(`JOTUNHEIM_USER_ROOT` / `SCENE_GENERATED`); the BFF class is driven the way
the page drives it, and `scenestate.delete_generated_and_folder` is exercised
directly — it is what the History-row DELETE runs.
"""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "appcode"))

from bff.files import Files  # noqa: E402
import scenestate  # noqa: E402


class Phase2DeleteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_root = os.environ.get("JOTUNHEIM_USER_ROOT")
        self._old_gen = os.environ.get("SCENE_GENERATED")
        os.environ["JOTUNHEIM_USER_ROOT"] = self._tmp.name
        os.environ["SCENE_GENERATED"] = str(
            Path(self._tmp.name) / "scenes_generated")
        root = Path(self._tmp.name) / "world-builder"

        # orphan: files on disk, no history row (the live-run leftovers)
        orphan = root / "orphan"
        (orphan / "drawio").mkdir(parents=True)
        (orphan / "drawio" / "map.drawio").write_text("<mxfile/>")
        (orphan / "drawio" / "map.png").write_bytes(b"PNG")
        build = orphan / "godot" / "scenes" / "b1"
        build.mkdir(parents=True)
        (build / "scene_001.tscn").write_text("[node]")

        # shared: two history rows reference it
        shared = root / "shared"
        (shared / "drawio").mkdir(parents=True)
        (shared / "drawio" / "map.drawio").write_text("<mxfile/>")
        for name in ("Scene One", "Scene Two"):
            scenestate.record_generated({
                "scene": {"name": name}, "prompt": "x",
                "project_dir": "shared", "project_title": name})

        # live: a live interview lives there but no history row — the
        # interview refusal is what protects in-progress work
        live = root / "live"
        live.mkdir(parents=True)
        (live / "interview.json").write_text(json.dumps({"status": "asking"}))

        # lone: exactly one row references it, no live interview
        lone = root / "lone-proj"
        (lone / "drawio").mkdir(parents=True)
        (lone / "drawio" / "map.drawio").write_text("<mxfile/>")
        (lone / "godot" / "scenes" / "b1").mkdir(parents=True)
        (lone / "godot" / "scenes" / "b1" / "scene_001.tscn").write_text("[n]")
        self.lone_hid = scenestate.record_generated({
            "scene": {"name": "Lone Scene"}, "prompt": "x",
            "project_dir": "lone-proj", "project_title": "Lone"})

        self.files = Files()

    def tearDown(self) -> None:
        if self._old_root is None:
            os.environ.pop("JOTUNHEIM_USER_ROOT", None)
        else:
            os.environ["JOTUNHEIM_USER_ROOT"] = self._old_root
        if self._old_gen is None:
            os.environ.pop("SCENE_GENERATED", None)
        else:
            os.environ["SCENE_GENERATED"] = self._old_gen
        self._tmp.cleanup()

    def root(self) -> Path:
        return Path(self._tmp.name) / "world-builder"

    # ---- R-P2.1: the explorer's project-folder delete -----------------------------
    def test_orphan_folder_deletes(self):
        out = asyncio.run(self.files.delete("orphan"))
        self.assertTrue(out["ok"], out)
        self.assertFalse((self.root() / "orphan").exists())

    def test_referenced_folder_cascades_its_rows(self):
        """608d8bd (owner live pass 2026-12-13): the caller asked to delete
        the folder, so the History rows that reference it go with it — the
        plain refusal left the orphans undeletable forever."""
        out = asyncio.run(self.files.delete("shared"))
        self.assertTrue(out["ok"], out)
        self.assertFalse((self.root() / "shared").exists())
        self.assertEqual([r for r in scenestate.list_generated()
                          if (r.get("project_dir") or "") == "shared"], [])

    def test_live_interview_refuses_the_folder(self):
        out = asyncio.run(self.files.delete("live"))
        self.assertFalse(out["ok"])
        self.assertIn("live interview", out["error"])
        self.assertTrue((self.root() / "live").exists())

    def test_intermediate_folders_still_refuse(self):
        out = asyncio.run(self.files.delete("orphan/drawio"))
        self.assertFalse(out["ok"])
        self.assertIn("only whole projects", out["error"])
        self.assertTrue((self.root() / "orphan" / "drawio").exists())

    def test_traversal_still_refuses(self):
        for bad in ("..", "a..b"):
            out = asyncio.run(self.files.delete(bad))
            self.assertFalse(out["ok"], bad)

    def test_godot_build_folder_still_deletes(self):
        out = asyncio.run(self.files.delete("orphan/godot/scenes/b1"))
        self.assertTrue(out["ok"], out)
        self.assertFalse(
            (self.root() / "orphan" / "godot" / "scenes" / "b1").exists())

    # ---- R-P2.2: the History-row delete chains the folder -------------------------
    def test_lone_row_chains_the_folder(self):
        out = scenestate.delete_generated_and_folder(self.lone_hid)
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["folder_removed"])
        self.assertGreaterEqual(out["files"], 2)
        self.assertFalse((self.root() / "lone-proj").exists())
        self.assertIsNone(scenestate.load_generated(self.lone_hid))

    def test_shared_row_keeps_the_folder(self):
        rows = [r["id"] for r in scenestate.list_generated()
                if r.get("project_dir") == "shared"]
        self.assertEqual(len(rows), 2)
        out = scenestate.delete_generated_and_folder(rows[0])
        self.assertTrue(out["ok"])
        self.assertFalse(out["folder_removed"])
        self.assertTrue((self.root() / "shared").exists())
        remaining = [r for r in scenestate.list_generated()
                     if r.get("project_dir") == "shared"]
        self.assertEqual(len(remaining), 1)          # the other row survived
        self.assertTrue(all(r["id"] != rows[0]
                            for r in scenestate.list_generated()))

    def test_live_row_keeps_the_folder_with_a_note(self):
        hid = scenestate.record_generated({
            "scene": {"name": "Live Scene"}, "prompt": "x",
            "project_dir": "live", "project_title": "Live"})
        out = scenestate.delete_generated_and_folder(hid)
        self.assertTrue(out["ok"])
        self.assertFalse(out["folder_removed"])
        self.assertIn("live interview", out.get("note", ""))
        self.assertTrue((self.root() / "live").exists())

    def test_saved_interview_chains_the_folder(self):
        """A finalized (saved) interview is the scene's own history: the
        History-row delete takes the folder with it — the same rule the file
        explorer's door has had since 608d8bd. Without this, a cross-app
        delete (Mythwarden's, 2026-12-16) left a definition-only orphan."""
        proj = self.root() / "saved-proj"
        (proj / "definitions").mkdir(parents=True)
        (proj / "definitions" / "s.json").write_text("{}")
        (proj / "interview.json").write_text(json.dumps({"status": "saved"}))
        hid = scenestate.record_generated({
            "scene": {"name": "Saved Scene"}, "prompt": "x",
            "project_dir": "saved-proj", "project_title": "Saved"})
        out = scenestate.delete_generated_and_folder(hid)
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["folder_removed"])
        self.assertFalse(proj.exists())
        self.assertIsNone(scenestate.load_generated(hid))

    def test_row_without_project_dir_is_index_only(self):
        hid = scenestate.record_generated({"scene": {"name": "Bare"}})
        out = scenestate.delete_generated_and_folder(hid)
        self.assertTrue(out["ok"])
        self.assertFalse(out["folder_removed"])

    def test_unknown_id_refuses(self):
        out = scenestate.delete_generated_and_folder("no-such-row")
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"], "history entry not found")


class Phase2ImagePreviewTests(unittest.TestCase):
    """R-P2.3: image kinds preview through /api/scene/files/raw — the
    preview contract, the tree thumbnails, and the raw route's guards."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_root = os.environ.get("JOTUNHEIM_USER_ROOT")
        os.environ["JOTUNHEIM_USER_ROOT"] = self._tmp.name
        root = Path(self._tmp.name) / "world-builder" / "proj"
        (root / "drawio").mkdir(parents=True)
        (root / "drawio" / "map-1.drawio").write_text("<mxfile/>")
        self._png = root / "drawio" / "map-1.png"
        self._png.write_bytes(b"\x89PNG\r\n\x1a\n-fake-bytes")
        (root / "godot").mkdir()
        (root / "godot" / "scene_001.tscn").write_text("[node]")
        self.files = Files()

    def tearDown(self) -> None:
        if self._old_root is None:
            os.environ.pop("JOTUNHEIM_USER_ROOT", None)
        else:
            os.environ["JOTUNHEIM_USER_ROOT"] = self._old_root
        self._tmp.cleanup()

    def test_preview_png_is_an_image_with_a_raw_url(self):
        out = asyncio.run(self.files.preview("proj/drawio/map-1.png"))
        self.assertTrue(out["ok"])
        self.assertTrue(out["previewable"])
        self.assertTrue(out["image"])
        self.assertEqual(out["content_type"], "image/png")
        self.assertIn("/api/scene/files/raw?path=", out["raw_url"])

    def test_preview_tscn_stays_not_previewable(self):
        out = asyncio.run(self.files.preview("proj/godot/scene_001.tscn"))
        self.assertTrue(out["ok"])
        self.assertFalse(out["previewable"])

    def test_tree_map_twin_carries_its_png(self):
        tree = asyncio.run(self.files.tree())
        proj = next(p for p in tree["projects"] if p["id"] == "proj")
        maps = next(g for g in proj["items"]
                    if g.get("kind") == "group" and g["id"].endswith("/map"))
        item = maps["items"][0]
        self.assertTrue(item["id"].endswith(".drawio"))
        # phase 2 (owner feedback): the row carries the png twin so the
        # overlay shows the picture; the row itself is an icon, not a thumb
        self.assertEqual(item["png"], "proj/drawio/map-1.png")
        self.assertNotIn("thumb", item)

    def _client(self):
        from fastapi.testclient import TestClient

        import service
        return TestClient(service.app)

    def test_raw_route_serves_the_bytes(self):
        from urllib.parse import quote

        with self._client() as client:
            r = client.get("/api/scene/files/raw",
                           params={"path": "proj/drawio/map-1.png"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.headers["content-type"], "image/png")
            self.assertEqual(r.headers["cache-control"], "no-store")
            self.assertEqual(r.content, self._png.read_bytes())

    def test_raw_route_refuses_traversal(self):
        with self._client() as client:
            r = client.get("/api/scene/files/raw", params={"path": "../x"})
            self.assertEqual(r.status_code, 400)

    def test_raw_route_refuses_non_images(self):
        with self._client() as client:
            r = client.get("/api/scene/files/raw",
                           params={"path": "proj/godot/scene_001.tscn"})
            self.assertEqual(r.status_code, 415)

    def test_raw_route_caps_the_size(self):
        big = Path(self._tmp.name) / "world-builder" / "proj" / "drawio" \
            / "big.png"
        big.write_bytes(b"\x89PNG" + b"\0" * (8 * 1024 * 1024))
        with self._client() as client:
            r = client.get("/api/scene/files/raw",
                           params={"path": "proj/drawio/big.png"})
            self.assertEqual(r.status_code, 413)


class Phase2ReimportTests(unittest.TestCase):
    """R-P2.4/R-P2.5: unclaimed outbox builds import into their scene;
    orphan project folders adopt a History row."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = [(k, os.environ.get(k)) for k in
                     ("JOTUNHEIM_USER_ROOT", "SCENE_GENERATED",
                      "SCENE_OUTBOX")]
        os.environ["JOTUNHEIM_USER_ROOT"] = self._tmp.name
        os.environ["SCENE_GENERATED"] = str(
            Path(self._tmp.name) / "scenes_generated")
        os.environ["SCENE_OUTBOX"] = str(Path(self._tmp.name) / "outbox")
        root = Path(self._tmp.name) / "world-builder"

        # a scene whose build the watcher missed: outbox build + row
        build = Path(self._tmp.name) / "outbox" \
            / "stormy-sea-watchtower-20261210-030430"
        build.mkdir(parents=True)
        (build / "scene_001.tscn").write_text("[node]")
        (build / "scene.json").write_text(
            json.dumps({"name": "Stormy Sea Watchtower", "rooms": []}))
        mystery = Path(self._tmp.name) / "outbox" \
            / "mystery-tower-20261210-030431"
        mystery.mkdir(parents=True)
        (mystery / "scene_001.tscn").write_text("[node]")
        proj = root / "stormy-proj"
        (proj / "drawio").mkdir(parents=True)
        (proj / "drawio" / "map.drawio").write_text("<mxfile/>")
        self.stormy_hid = scenestate.record_generated({
            "scene": {"name": "Stormy Sea Watchtower", "rooms": []},
            "prompt": "x", "project_dir": "stormy-proj",
            "project_title": "Stormy Sea Watchtower"})

        # an orphan folder: definition + applied scene, no History row
        orphan = root / "adopt-me"
        (orphan / "definitions").mkdir(parents=True)
        (orphan / "definitions" / "def-1.json").write_text(json.dumps(
            {"title": "Adopted Tower", "prompt": "A tower on a cliff"}))
        (orphan / "godot" / "scenes" / "b1").mkdir(parents=True)
        (orphan / "godot" / "scenes" / "b1" / "scene.json").write_text(
            json.dumps({"name": "Adopted Tower", "rooms": []}))
        (orphan / "godot" / "scenes" / "b1" / "scene_001.tscn").write_text(
            "[node]")
        self.files = Files()

    def tearDown(self) -> None:
        for k, old in self._old:
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old
        self._tmp.cleanup()

    def root(self) -> Path:
        return Path(self._tmp.name) / "world-builder"

    def test_unclaimed_groups_builds_by_scene(self):
        """R-P2.4 (owner redesign): a build whose slug matches a scene is
        offered INSIDE that scene (by_project); only connection-less
        builds are orphaned."""
        out = asyncio.run(self.files.unclaimed())
        self.assertTrue(out["ok"])
        self.assertEqual([b["id"] for b in out["by_project"]["stormy-proj"]],
                         ["stormy-sea-watchtower-20261210-030430"])
        self.assertEqual([b["id"] for b in out["orphan_builds"]],
                         ["mystery-tower-20261210-030431"])
        self.assertEqual([f["id"] for f in out["orphan_folders"]],
                         ["adopt-me"])

    def test_import_build_auto_matches_and_marks_built(self):
        out = asyncio.run(self.files.import_build(
            "stormy-sea-watchtower-20261210-030430"))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["project"], "stormy-proj")
        dest = (self.root() / "stormy-proj" / "godot" / "scenes"
                / "stormy-sea-watchtower-20261210-030430" / "scene_001.tscn")
        self.assertTrue(dest.exists())
        row = scenestate.load_generated(self.stormy_hid)
        self.assertEqual(row.get("built"),
                         "stormy-sea-watchtower-20261210-030430.json")
        # once claimed, the build leaves the Unclaimed list
        out2 = asyncio.run(self.files.unclaimed())
        self.assertEqual([b["id"] for b in out2["orphan_builds"]],
                         ["mystery-tower-20261210-030431"])

    def test_import_build_without_a_match_refuses(self):
        out = asyncio.run(self.files.import_build(
            "mystery-tower-20261210-030431"))
        self.assertFalse(out["ok"])
        self.assertIn("no scene in History matches", out["error"])

    def test_discard_builds_keeps_scene_matchable_builds(self):
        out = asyncio.run(self.files.discard_builds())
        self.assertTrue(out["ok"], out)
        # the stormy build belongs to stormy-proj's scene: kept for import
        self.assertTrue((Path(self._tmp.name) / "outbox"
                         / "stormy-sea-watchtower-20261210-030430").exists())
        self.assertEqual(out["discarded"], 1)   # the mystery build only
        self.assertFalse((Path(self._tmp.name) / "outbox"
                          / "mystery-tower-20261210-030431").exists())

    def test_import_build_unknown_refuses(self):
        out = asyncio.run(self.files.import_build("no-such-build"))
        self.assertFalse(out["ok"])

    def test_adopt_mints_a_row_from_definition_and_build(self):
        out = asyncio.run(self.files.adopt("adopt-me"))
        self.assertTrue(out["ok"], out)
        rec = scenestate.load_generated(out["id"])
        self.assertEqual((rec.get("scene") or {}).get("name"),
                         "Adopted Tower")
        self.assertEqual(rec.get("prompt"), "A tower on a cliff")
        self.assertEqual(rec.get("project_dir"), "adopt-me")
        self.assertTrue(rec.get("adopted"))
        # a second adoption is refused: the project is owned now
        out2 = asyncio.run(self.files.adopt("adopt-me"))
        self.assertFalse(out2["ok"])
        self.assertIn("already has a scene", out2["error"])

    def test_adopt_without_a_build_mints_a_minimal_scene(self):
        import shutil

        shutil.rmtree(self.root() / "adopt-me" / "godot")
        out = asyncio.run(self.files.adopt("adopt-me"))
        self.assertTrue(out["ok"], out)
        rec = scenestate.load_generated(out["id"])
        self.assertEqual((rec.get("scene") or {}).get("name"),
                         "Adopted Tower")

    def test_legacy_row_is_matched_and_healed_not_orphaned(self):
        """The Saucy Wench finding: a row from before the project_dir field
        matches its folder by title - the folder is NOT unclaimed, and the
        row is healed with its project_dir."""
        scenestate.record_generated({
            "scene": {"name": "Adopt Me", "rooms": []},
            "prompt": "x"})                     # no project_dir: a legacy row
        # (named so its title normalizes to the folder's tree title - the
        # exact The Saucy Wench situation)
        legacy = next(r for r in scenestate.list_generated()
                      if not r.get("project_dir"))
        out = asyncio.run(self.files.unclaimed())
        # the folder is matched by the legacy row: NOT unclaimed, and the
        # row is healed with its project_dir
        self.assertEqual(out["orphan_folders"], [])
        healed = scenestate.load_generated(legacy["id"])
        self.assertEqual(healed.get("project_dir"), "adopt-me")
        # and the folder is no longer offered: a second render is clean
        out2 = asyncio.run(self.files.unclaimed())
        self.assertEqual(out2["orphan_folders"], [])

    def test_adopt_traversal_refuses(self):
        out = asyncio.run(self.files.adopt("../escape"))
        self.assertFalse(out["ok"])


class Phase2SnapshotTests(unittest.TestCase):
    """The map snapshot: read_map_xml feeds the renderer, save_map_png
    writes the twin, discard_builds clears the outbox spool."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = [(k, os.environ.get(k)) for k in
                     ("JOTUNHEIM_USER_ROOT", "SCENE_OUTBOX")]
        os.environ["JOTUNHEIM_USER_ROOT"] = self._tmp.name
        os.environ["SCENE_OUTBOX"] = str(Path(self._tmp.name) / "outbox")
        root = Path(self._tmp.name) / "world-builder" / "proj"
        (root / "drawio").mkdir(parents=True)
        self._xml = "<mxfile>" + "<cell/>" * 2000 + "</mxfile>"
        self._drawio = root / "drawio" / "map-1.drawio"
        self._drawio.write_text(self._xml)
        self.png_b64 = ("data:image/png;base64,"
                        + __import__("base64").b64encode(
                            b"\x89PNG\r\n\x1a\nfake").decode())
        self.files = Files()

    def tearDown(self) -> None:
        for k, old in self._old:
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old
        self._tmp.cleanup()

    def test_read_map_xml_returns_the_full_text(self):
        out = asyncio.run(self.files.read_map_xml("proj/drawio/map-1.drawio"))
        self.assertTrue(out["ok"])
        self.assertEqual(out["text"], self._xml)   # beyond preview's 4 KB cap

    def test_read_map_xml_refuses_non_maps(self):
        out = asyncio.run(self.files.read_map_xml("proj/drawio"))
        self.assertFalse(out["ok"])

    def test_save_map_png_writes_the_twin(self):
        out = asyncio.run(self.files.save_map_png(
            "proj/drawio/map-1.drawio", self.png_b64))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["path"], "proj/drawio/map-1.png")
        twin = (Path(self._tmp.name) / "world-builder" / "proj" / "drawio"
                / "map-1.png")
        self.assertTrue(twin.read_bytes().startswith(b"\x89PNG"))

    def test_save_map_png_overwrites_the_derived_twin(self):
        twin = (Path(self._tmp.name) / "world-builder" / "proj" / "drawio"
                / "map-1.png")
        twin.write_bytes(b"old")
        out = asyncio.run(self.files.save_map_png(
            "proj/drawio/map-1.drawio", self.png_b64))
        self.assertTrue(out["ok"])
        self.assertTrue(twin.read_bytes().startswith(b"\x89PNG"))

    def test_save_map_png_refuses_non_png_payloads(self):
        out = asyncio.run(self.files.save_map_png(
            "proj/drawio/map-1.drawio", "data:image/jpeg;base64,xxx"))
        self.assertFalse(out["ok"])
        out = asyncio.run(self.files.save_map_png(
            "proj/drawio/map-1.drawio", "data:image/png;base64,not-base64!"))
        self.assertFalse(out["ok"])

    def test_discard_build_single(self):
        lone = Path(self._tmp.name) / "outbox" / "lone-tower-20261210-030432"
        lone.mkdir(parents=True, exist_ok=True)
        (lone / "scene_001.tscn").write_text("[node]")
        out = asyncio.run(self.files.discard_build(
            "lone-tower-20261210-030432"))
        self.assertTrue(out["ok"], out)
        self.assertFalse(lone.exists())
        # a build a scene would import is refused (covered with the real
        # fixture in Phase2ReimportTests below)

    def test_discard_builds_clears_only_unclaimed(self):
        build = Path(self._tmp.name) / "outbox" / "spool-1"
        build.mkdir(parents=True)
        (build / "scene_001.tscn").write_text("[node]")
        claimed = (Path(self._tmp.name) / "world-builder" / "proj" / "godot"
                   / "scenes" / "kept-1")
        claimed.mkdir(parents=True)
        (claimed / "scene_001.tscn").write_text("[node]")
        out = asyncio.run(self.files.discard_builds())
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["discarded"], 1)
        self.assertFalse(build.exists())
        self.assertTrue(claimed.exists())          # the claimed copy survives

    def test_discard_builds_with_an_empty_outbox(self):
        out = asyncio.run(self.files.discard_builds())
        self.assertTrue(out["ok"])
        self.assertEqual(out["discarded"], 0)


class Fix45Tests(unittest.TestCase):
    """WB-047 #45 — the file-explorer delete fixes (Brian's review)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_root = os.environ.get("JOTUNHEIM_USER_ROOT")
        self._old_gen = os.environ.get("SCENE_GENERATED")
        os.environ["JOTUNHEIM_USER_ROOT"] = self._tmp.name
        os.environ["SCENE_GENERATED"] = str(
            Path(self._tmp.name) / "scenes_generated")
        self.root = Path(self._tmp.name) / "world-builder"
        self.files = Files()

    def tearDown(self) -> None:
        if self._old_root is None:
            os.environ.pop("JOTUNHEIM_USER_ROOT", None)
        else:
            os.environ["JOTUNHEIM_USER_ROOT"] = self._old_root
        if self._old_gen is None:
            os.environ.pop("SCENE_GENERATED", None)
        else:
            os.environ["SCENE_GENERATED"] = self._old_gen
        self._tmp.cleanup()

    def test_refused_delete_keeps_the_rows(self):
        """#45.1: the live-interview refusal used to come AFTER the row
        cascade — the rows were deleted, then the delete was refused, and
        the folder was left orphaned with no History rows at all."""
        project = self.root / "guarded"
        (project / "drawio").mkdir(parents=True)
        (project / "drawio" / "map.drawio").write_text("<mxfile/>")
        (project / "interview.json").write_text(
            json.dumps({"status": "asking"}))
        hid = scenestate.record_generated({
            "scene": {"name": "Guarded Scene"}, "prompt": "x",
            "project_dir": "guarded", "project_title": "Guarded"})
        out = asyncio.run(self.files.delete("guarded"))
        self.assertFalse(out["ok"])
        self.assertIn("live interview", out["error"])
        # the refusal must not have eaten the rows
        self.assertTrue(any(r["id"] == hid
                            for r in scenestate.list_generated()))
        self.assertTrue((project / "drawio" / "map.drawio").exists())

    def test_drafts_folder_is_reserved(self):
        drafts = self.root / "drafts"
        (drafts / "i-abc123def456").mkdir(parents=True)
        (drafts / "i-abc123def456" / "interview.json").write_text("{}")
        out = asyncio.run(self.files.delete("drafts"))
        self.assertFalse(out["ok"])
        self.assertTrue(drafts.exists())
        out = asyncio.run(self.files.adopt("drafts"))
        self.assertFalse(out["ok"])

    def test_map_folder_is_visible_and_counted(self):
        """#45.2: the WB-039 map/ folder and the plan-sketch png were
        invisible in the explorer (and uncounted in the delete confirm)
        while the folder delete removed them all the same."""
        project = self.root / "mapped"
        (project / "map").mkdir(parents=True)
        (project / "map" / "tavern-20261220-120000.png").write_bytes(b"PNG")
        (project / "map" / "tavern-20261220-120000.json").write_text("{}")
        (project / "drawio").mkdir()
        (project / "drawio" / "plan-sketch.png").write_bytes(b"PNG")
        tree = asyncio.run(self.files.tree())
        proj = next(p for p in tree["projects"] if p["id"] == "mapped")
        maps = next(c for c in proj["items"]
                    if c.get("id") == "mapped/map")
        labels = [i["label"] for i in maps["items"]]
        self.assertIn("tavern-20261220-120000.png", labels)
        self.assertIn("plan-sketch.png", labels)
        self.assertGreaterEqual(proj["count"], 2)

    def test_row_delete_clears_the_staged_lineage(self):
        """#45.6: the staged lineage (LAST) kept pointing at the deleted
        row/project — plan_save then recreated the folder as an orphan."""
        hid = scenestate.record_generated({
            "scene": {"name": "Staged Scene"}, "prompt": "x",
            "project_dir": "staged-proj", "project_title": "Staged"})
        scenestate.record_last({"history_id": hid,
                                "project_dir": "staged-proj"})
        self.assertIsNotNone(scenestate.LAST)
        out = scenestate.delete_generated_and_folder(hid)
        self.assertTrue(out["ok"])
        self.assertIsNone(scenestate.LAST,
                          "the staged lineage must not outlive its row")

    def test_exact_dir_beats_the_title_heuristic(self):
        """#45.5: a legacy row (no project_dir) whose normalized title
        matches two similar projects must not steal the folder another
        row claims by exact project_dir."""
        a = self.root / "alpha-20261201"
        (a / "drawio").mkdir(parents=True)
        (a / "drawio" / "map.drawio").write_text("<mxfile/>")
        b = self.root / "alpha-20261220"
        (b / "drawio").mkdir(parents=True)
        (b / "drawio" / "map.drawio").write_text("<mxfile/>")
        scenestate.record_generated({
            "scene": {"name": "Alpha One"}, "prompt": "x",
            "project_dir": "alpha-20261201", "project_title": "Alpha One"})
        scenestate.record_generated({          # legacy: no project_dir
            "scene": {"name": "Alpha Two"}, "prompt": "x",
            "project_title": "Alpha Two"})
        out = asyncio.run(self.files.unclaimed())
        ids = [o["id"] for o in out["orphan_folders"]]
        # alpha-20261201 is claimed by its exact row — never orphaned
        self.assertNotIn("alpha-20261201", ids)

    def test_symlinked_root_previews(self):
        """#45.3: _safe() resolved the root but the callers compared against
        the unresolved one — a symlinked user root broke previews."""
        real = Path(tempfile.mkdtemp())
        (real / "world-builder" / "mapped").mkdir(parents=True)
        (real / "world-builder" / "mapped" / "tavern.png").write_bytes(b"PNG")
        link = Path(self._tmp.name) / "linked-root"
        link.symlink_to(real, target_is_directory=True)
        os.environ["JOTUNHEIM_USER_ROOT"] = str(link)
        out = asyncio.run(self.files.preview("mapped/tavern.png"))
        self.assertTrue(out.get("ok"), out)
        self.assertTrue(out.get("previewable"))


if __name__ == "__main__":
    unittest.main()
if __name__ == "__main__":
    unittest.main()

