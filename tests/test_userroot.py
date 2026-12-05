"""WB-035 user data root tests — project identity across a restart.

Offline, no GPU, no KoboldCPP (same harness as test_wb035_plan). Covers
the design-note contract (jp-parent docs/design-user-data-root.md):

- /api/plan/save mints ``slug(title)-YYYYMMDD`` once and writes the
  last-applied pane XML + the Accept-time PNG snapshot;
- a simulated service restart (``scenestate.LAST = None``) must NOT mint
  a duplicate folder — save, /api/plan/png and /api/project/export all
  resolve the lineage's project_dir from the persisted history record;
- restoring a history record hydrates LAST (the identity carrier).
"""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
from datetime import datetime
import unittest
import unittest.mock
from pathlib import Path

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

_TMP = tempfile.mkdtemp(prefix="wb-userroot-test-")
os.environ["JOTUNHEIM_USER_ROOT"] = _TMP
os.environ["SCENE_GENERATED"] = os.path.join(_TMP, "scenes_generated")
os.environ["SCENE_OUTBOX"] = os.path.join(_TMP, "scenes_outbox")

from fastapi.testclient import TestClient  # noqa: E402

import service  # noqa: E402
import scenestate  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "wb008_scene_out.json"
FIXTURE_SCENE = json.loads(FIXTURE.read_text())

client = TestClient(service.build_app())

PNG_URI = ("data:image/png;base64,"
           + base64.b64encode(b"\x89PNG\r\n\x1a\nFAKE").decode())
XML = "<mxfile><diagram name='t'></diagram></mxfile>"
HID = "test-tavern-20261204-185109"

_SAVE = {
    "scene": FIXTURE_SCENE,
    "xml": XML,
    "png": PNG_URI,
    "project_title": "Test Tavern",
}


class UserRootTests(unittest.TestCase):
    def setUp(self) -> None:
        scenestate.LAST = {
            "prompt": "test",
            "scene": FIXTURE_SCENE,
            "history_id": HID,
        }
        # a history record for the lineage (what update_generated patches)
        scenestate.LAST = dict(scenestate.LAST)
        gdir = Path(os.environ["SCENE_GENERATED"])
        gdir.mkdir(parents=True, exist_ok=True)
        (gdir / f"{HID}.json").write_text(
            json.dumps({"prompt": "test", "scene": FIXTURE_SCENE},
                       indent=1) + "\n", encoding="utf-8")

    def test_save_mints_folder_once_and_writes_artifacts(self) -> None:
        r = client.post("/api/plan/save", json=_SAVE)
        self.assertTrue(r.json()["ok"], r.text)
        project_dir = r.json()["project_dir"]
        # the stamp is the mint date - compute it, don't hardcode (the
        # hardcoded 20261204 broke at midnight)
        today = datetime.now().strftime("%Y%m%d")
        self.assertTrue(project_dir.startswith(f"test-tavern-{today}"),
                        project_dir)
        d = Path(_TMP) / "world-builder" / project_dir / "drawio"
        snapshots = list(d.glob("*.drawio"))
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0].read_text(), XML)
        self.assertEqual(len(list(d.glob("*.png"))), 1)
        # the lineage record now carries the identity
        rec = scenestate.load_generated(HID)
        self.assertEqual(rec["project_dir"], project_dir)
        self.assertEqual(rec["project_title"], "Test Tavern")

    def test_restart_does_not_mint_duplicates(self) -> None:
        first = client.post("/api/plan/save", json=_SAVE).json()["project_dir"]
        # simulate a container restart between save and export: LAST is
        # gone, the user restores the lineage (hydration), then Accepts
        scenestate.LAST = None
        client.get(f"/api/scene/history/{HID}")
        again = client.post("/api/plan/save", json=_SAVE).json()["project_dir"]
        self.assertEqual(first, again)
        r = client.get("/api/plan/png")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"\x89PNG"))

    def test_png_not_served_for_unstaged_lineage(self) -> None:
        """The stale-PNG fix: a fresh generation (or a bare refresh) must
        NOT serve the previous project's map on the Confirm page."""
        client.post("/api/plan/save", json=_SAVE)
        # fresh generation: a new staging payload with no project identity
        scenestate.LAST = {"prompt": "fresh", "scene": FIXTURE_SCENE}
        r = client.get("/api/plan/png")
        self.assertEqual(r.status_code, 404)

    def test_fresh_generation_mints_its_own_folder(self) -> None:
        """A new lineage must not inherit another project's folder: the
        cross-lineage fallback misfiled The Wizard's Study into The Jolly
        Courtier (owner-caught). Identity is staged-lineage only."""
        client.post("/api/plan/save", json=_SAVE)  # lineage 1: Test Tavern
        # a brand-new generation with its own Title
        scenestate.LAST = {"prompt": "fresh", "scene": FIXTURE_SCENE,
                           "history_id": "study-20261204-222743"}
        (Path(os.environ["SCENE_GENERATED"])
         / "study-20261204-222743.json").write_text(
            json.dumps({"prompt": "fresh", "scene": FIXTURE_SCENE}),
            encoding="utf-8")
        r = client.post("/api/plan/save", json={
            "scene": FIXTURE_SCENE, "xml": XML, "png": PNG_URI,
            "project_title": "The Wizard's Study",
        })
        data = r.json()
        self.assertTrue(data["ok"], r.text)
        self.assertTrue(
            data["project_dir"].startswith("the-wizard-s-study"),
            data["project_dir"])
        # the staged lineage's identity is in-memory from here on: png serves
        self.assertEqual(client.get("/api/plan/png").status_code, 200)


    def test_export_reuses_project_after_restart(self) -> None:
        project_dir = client.post("/api/plan/save",
                                  json=_SAVE).json()["project_dir"]
        scenestate.LAST = None  # restart simulation
        outbox = Path(os.environ["SCENE_OUTBOX"]) / "tavern-20261204-999999"
        outbox.mkdir(parents=True)
        (outbox / "scene_001.tscn").write_text("[gd_scene format=3]\n")
        r = client.post("/api/project/export",
                        json={"dir": outbox.name,
                              "project_title": "Test Tavern"})
        data = r.json()
        self.assertTrue(data["ok"], r.text)
        self.assertEqual(data["project_dir"], project_dir)  # NO duplicate
        dest = Path(_TMP) / "world-builder" / project_dir / "godot" \
            / "scenes" / outbox.name / "scene_001.tscn"
        self.assertTrue(dest.is_file())
        # the WB-010 template scaffolding landed beside it, named for the
        # project (not the generic "World Builder Scene Viewer")
        pg_text = (Path(_TMP) / "world-builder" / project_dir
                   / "godot" / "project.godot").read_text()
        self.assertIn('config/name="Test Tavern"', pg_text)

    def test_title_reuse_survives_index_loss(self) -> None:
        """Clear-index + recovery loses the recorded identity — the user
        root itself is the durable store: same title slug = same project."""
        first = client.post("/api/plan/save", json=_SAVE).json()["project_dir"]
        (Path(os.environ["SCENE_GENERATED"]) / f"{HID}.json").unlink()
        scenestate.LAST = None  # restart simulation, identity record gone
        again = client.post("/api/plan/save", json=_SAVE).json()["project_dir"]
        self.assertEqual(first, again)
        # the export path reuses it too, via the client's Title
        outbox = Path(os.environ["SCENE_OUTBOX"]) / "tavern-20261204-888888"
        outbox.mkdir(parents=True)
        (outbox / "scene_001.tscn").write_text("[gd_scene format=3]\n")
        r = client.post("/api/project/export",
                        json={"dir": outbox.name,
                              "project_title": "Test Tavern"})
        self.assertEqual(r.json()["project_dir"], first, r.text)

    def test_restore_hydrates_last(self) -> None:
        scenestate.LAST = None
        r = client.get(f"/api/scene/history/{HID}")
        self.assertTrue(r.json()["ok"], r.text)
        self.assertEqual(scenestate.LAST.get("history_id"), HID)
        self.assertEqual(scenestate.LAST.get("scene", {}).get("name"),
                         FIXTURE_SCENE["name"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
