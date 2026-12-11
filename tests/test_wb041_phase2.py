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

    def test_referenced_folder_is_refused_with_the_row_count(self):
        out = asyncio.run(self.files.delete("shared"))
        self.assertFalse(out["ok"])
        self.assertIn("2 history scene(s)", out["error"])
        self.assertTrue((self.root() / "shared").exists())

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


if __name__ == "__main__":
    unittest.main()

