"""WB-041 — the Files BFF: tree/preview/delete over the user root.

Offline: a fixture user root in a tmp JOTUNHEIM_USER_ROOT; the BFF class
is driven the way the page drives it. Covers spec R-1 (tree shape,
png-twin merge, live-interview marking), R-1.3 (preview caps, binary
refusal), R-1.4 (delete semantics: twin, live refusal, build directory,
project-root refusal), R-1.2 (traversal guard).
"""

from __future__ import annotations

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


class FilesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("JOTUNHEIM_USER_ROOT")
        os.environ["JOTUNHEIM_USER_ROOT"] = self._tmp.name
        root = Path(self._tmp.name) / "world-builder"
        # proj-a: every artifact kind
        (root / "proj-a" / "definitions").mkdir(parents=True)
        (root / "proj-a" / "definitions" / "def-1.json").write_text(
            json.dumps({"prompt": "What happens here: a test."}))
        (root / "proj-a" / "drawio").mkdir()
        (root / "proj-a" / "drawio" / "map-1.drawio").write_text(
            "<mxfile>old map</mxfile>")
        (root / "proj-a" / "drawio" / "map-1.png").write_bytes(b"PNG")
        build = root / "proj-a" / "godot" / "scenes" / "build-1"
        build.mkdir(parents=True)
        (build / "scene_001.tscn").write_bytes(b"[gd_scene]")
        (root / "proj-a" / "interview.json").write_text(json.dumps(
            {"status": "asking",
             "turns": [{"role": "ai", "text": "q"}],
             "title": "Test Scene"}))
        (root / "proj-a" / "interview-20261207.json").write_text(
            json.dumps({"status": "saved", "turns": []}))
        (root / "proj-a" / "interview_sources").mkdir()
        (root / "proj-a" / "interview_sources" / "s1.txt").write_text(
            "module notes")
        # proj-b: empty — skipped by the tree
        (root / "proj-b").mkdir()
        self.files = Files()

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("JOTUNHEIM_USER_ROOT", None)
        else:
            os.environ["JOTUNHEIM_USER_ROOT"] = self._old
        self._tmp.cleanup()

    def tree(self) -> dict:
        return asyncio.run(self.files.tree())

    def projects(self) -> dict:
        return {p["id"]: p for p in self.tree()["projects"]}

    def test_tree_shape(self) -> None:
        out = self.tree()
        self.assertTrue(out["ok"])
        names = {p["id"] for p in out["projects"]}
        self.assertIn("proj-a", names)
        self.assertNotIn("proj-b", names)      # empty folders are skipped
        pa = self.projects()["proj-a"]
        # group nodes carry kind="group" with the artifact kind as the id
        # tail; the live interview is a direct child, first
        live = next(c for c in pa["items"] if c["kind"] == "interview-live")
        self.assertEqual(pa["items"][0]["kind"], "interview-live")
        self.assertEqual(live["status"], "asking")
        self.assertEqual(live["turns"], 1)
        groups = {c["id"].rsplit("/", 1)[-1]: c
                  for c in pa["items"] if c["kind"] == "group"}
        self.assertEqual(groups["definition"]["label"], "Definitions (1)")
        self.assertEqual(groups["map"]["label"], "Maps (1)")  # twin merged
        self.assertEqual(groups["build"]["label"], "Godot builds (1)")
        self.assertEqual(groups["interview-archived"]["label"],
                         "Archived interviews (1)")
        self.assertEqual(sorted(groups),
                         ["build", "definition", "interview-archived",
                          "map", "source"])   # R-2a: no Other group
        self.assertEqual(pa["title"], "Test Scene")   # R-2a: row matching
        builds = groups["build"]["items"][0]
        self.assertGreaterEqual(builds.get("files", 0), 1)  # file counts

        self.assertEqual(groups["source"]["label"], "Sources (1)")


    def test_preview_text_and_binary(self) -> None:
        out = asyncio.run(self.files.preview(
            "proj-a/definitions/def-1.json"))
        self.assertTrue(out["previewable"])
        self.assertIn("What happens here", out["text"])
        out = asyncio.run(self.files.preview("proj-a/drawio/map-1.png"))
        # phase 2 (R-P2.3): the png previews as an image through the raw route
        self.assertTrue(out["previewable"])
        self.assertTrue(out["image"])
        self.assertEqual(out["content_type"], "image/png")
        self.assertEqual(out["size"], 3)

    def test_preview_refuses_traversal(self) -> None:
        bad_paths = ("../escape.txt", "proj-a/../../etc/passwd",
                     "", ".", "..")
        for bad in bad_paths:
            out = asyncio.run(self.files.preview(bad))
            self.assertFalse(out["ok"], bad)

    def test_delete_takes_the_png_twin(self) -> None:
        out = asyncio.run(self.files.delete("proj-a/drawio/map-1.drawio"))
        self.assertTrue(out["ok"])
        root = Path(self._tmp.name) / "world-builder" / "proj-a" / "drawio"
        self.assertEqual(list(root.glob("*")), [])           # both gone
        self.assertEqual(sorted(out["removed"]),
                         ["proj-a/drawio/map-1.drawio",
                          "proj-a/drawio/map-1.png"])

    def test_delete_refuses_the_live_interview(self) -> None:
        out = asyncio.run(self.files.delete("proj-a/interview.json"))
        self.assertFalse(out["ok"])
        self.assertIn("not deletable", out["error"])

    def test_delete_godot_build_directory(self) -> None:
        out = asyncio.run(
            self.files.delete("proj-a/godot/scenes/build-1"))
        self.assertTrue(out["ok"])
        gone = (Path(self._tmp.name) / "world-builder" / "proj-a"
                / "godot" / "scenes" / "build-1")
        self.assertFalse(gone.exists())

    def test_delete_refuses_project_folder_and_traversal(self) -> None:
        out = asyncio.run(self.files.delete("proj-a"))
        self.assertFalse(out["ok"])
        # phase 2: proj-a has a live interview — the refusal now names it
        # (a folder with no rows and no interview deletes)
        self.assertIn("live interview", out["error"])
        out = asyncio.run(self.files.delete("../proj-a"))
        self.assertFalse(out["ok"])

    def test_delete_an_archived_interview(self) -> None:
        out = asyncio.run(
            self.files.delete("proj-a/interview-20261207.json"))
        self.assertTrue(out["ok"])
        gone = (Path(self._tmp.name) / "world-builder" / "proj-a"
                / "interview-20261207.json")
        self.assertFalse(gone.exists())

# placeholder-part-2
