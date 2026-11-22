"""WB-009 §9 unit tests — route handlers, offline, no GPU, no KoboldCPP.

Run:  .venv/bin/python tests/test_wb009_service.py  (stdlib unittest,
matching the repo's no-pytest convention; pytest also collects these).

Covers:
- /api/generate with a mocked pipeline: happy path (A-4 structural
  invariant — the returned scene re-validates through the schema) and
  both failure paths (empty prompt, SceneGenError)
- /api/health against a real local stub (up) and a closed port (down)
  — A-1 truthfulness, offline
- /api/scene/to-builder: no-scene error, write + collision-safe rename,
  payload being a bare SceneDescription the WB-010 builder accepts
- A-5: /api/health answers after pytincture's catch-all is mounted
  (the TestClient exercises the fully-built app, so this assertion is
  structural: a shadowed route would 404/HTML instead of JSON)
"""

from __future__ import annotations

import json
import socket
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)  # `import service` lives at the repo root

from fastapi.testclient import TestClient

import service
import scenestate  # noqa: E402  (appcode path set up by importing service)
from models.schema import SceneDescription

FIXTURE = Path(__file__).resolve().parent / "wb008_scene_out.json"


def _fake_result(scene: SceneDescription, repaired: bool = False):
    gen = SimpleNamespace(
        stage="done",
        attempt=1,
        seed=1234,
        latency_ms=42100,
        truncated=False,
        grammar_hash="abc123def4567890",
    )
    return SimpleNamespace(scene=scene, repaired=repaired, generations=[gen])


class _StubKobold(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 — http.server API
        body = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # silence per-request stderr
        pass


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class WB009ServiceTest(unittest.TestCase):
    def setUp(self):
        self.scene = SceneDescription.model_validate_json(
            FIXTURE.read_text(encoding="utf-8")
        )
        self.client = TestClient(service.build_app())
        service._LAST = None

    def tearDown(self):
        scenestate.LAST = None

    # --- /api/generate (mocked pipeline) ---------------------------------
    def test_generate_happy_path_and_a4_invariant(self):
        fake = _fake_result(self.scene)
        with patch.object(service, "generate_scene", return_value=fake):
            resp = self.client.post(
                "/api/generate", json={"prompt": "a tavern", "seed": 7}
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["scene"]["name"], self.scene.name)
        self.assertEqual(data["generations"][0]["seed"], 1234)
        # A-4: whatever the route returns must re-validate through the schema.
        SceneDescription.model_validate(data["scene"])

    def test_generate_progress_and_payload_share_scenestate(self):
        """R-15: /api/generate and the bff.generate stream return identical
        shapes via scenestate.build_payload; LAST is recorded for the handoff."""
        fake = _fake_result(self.scene)
        payload = scenestate.build_payload(fake, "a tavern")
        self.assertTrue(payload["ok"])
        SceneDescription.model_validate(payload["scene"])
        self.assertIn("resolved", payload)
        self.assertIn("catalog_notes", payload)
        self.assertEqual(payload["generations"][0]["seed"], 1234)
        self.assertEqual(scenestate.LAST, payload)

    def test_pipeline_progress_events(self):
        """R-14: on_progress fires at pass boundaries on the v1 path, and a
        throwing callback can never break generation."""
        import engine.scene_pipeline as sp

        events: list[str] = []
        fake_gen = SimpleNamespace(
            stage="scene", attempt=0, seed=1234, latency_ms=42100,
            truncated=False, grammar_hash="abc123def4567890",
            text=self.scene.model_dump_json(), prompt="p", params={},
        )
        with patch.object(sp, "complete", return_value=fake_gen), \
                patch.object(sp, "get_grammar", return_value="<grammar>"):
            sp.generate_scene("a tavern", on_progress=events.append)
        self.assertIn("one-shot LLM call 1/2", events)
        self.assertIn("scene validated", events)

        def boom(_msg):
            raise RuntimeError("progress consumer is broken")

        with patch.object(sp, "complete", return_value=fake_gen), \
                patch.object(sp, "get_grammar", return_value="<grammar>"):
            result = sp.generate_scene("a tavern", on_progress=boom)
        self.assertEqual(result.scene.name, self.scene.name)

    # --- R-1.1: second opinions run concurrently with generation ---------
    def test_second_opinion_not_blocked_by_in_flight_generation(self):
        """WB-030 R-1.1: a second-opinion call completes while a generation
        is in flight — the two paths share no lock/executor/event-loop time."""
        import threading
        import time as _time

        release = threading.Event()

        def slow_generate(*_a, **_k):
            release.wait(timeout=15)
            return _fake_result(self.scene)

        def fast_opinion(_scene):
            return {"ok": True, "available": True, "opinions": [
                {"id": "plausibility", "question": "q", "answer": "plausible",
                 "p": 0.9, "actionable": True, "detail": {}},
            ]}

        started = threading.Event()
        result_box: dict = {}

        def generate_thread():
            with patch.object(service, "generate_scene", side_effect=slow_generate):
                started.set()
                result_box["generate"] = self.client.post(
                    "/api/generate", json={"prompt": "slow room"}
                ).json()

        with patch.object(service.fortuna_review, "review_scene",
                          side_effect=fast_opinion):
            worker = threading.Thread(target=generate_thread, daemon=True)
            worker.start()
            self.assertTrue(started.wait(timeout=5))
            t0 = _time.monotonic()
            resp = self.client.post("/api/scene/second-opinion", json={"scene": {}})
            elapsed = _time.monotonic() - t0
            self.assertEqual(resp.json()["ok"], True)
            self.assertLess(elapsed, 3.0,
                            f"second opinion waited on generation ({elapsed:.1f}s)")
            release.set()
            worker.join(timeout=15)
            self.assertEqual(result_box["generate"]["ok"], True)

    # --- WB-031 R-3: scene history --------------------------------------
    def test_history_record_list_load(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                "os.environ", {"SCENE_GENERATED": tmp}):
            fake = _fake_result(self.scene)
            with patch.object(service, "generate_scene", return_value=fake):
                resp = self.client.post("/api/generate", json={"prompt": "a tavern"})
            self.assertTrue(resp.json()["ok"])
            listing = self.client.get("/api/scene/history").json()
            self.assertEqual(len(listing["items"]), 1)
            item = listing["items"][0]
            self.assertEqual(item["name"], self.scene.name)
            hid = item["id"]
            payload = self.client.get(f"/api/scene/history/{hid}").json()
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["scene"]["name"], self.scene.name)
            self.assertIn("needs_placement", payload)

    def test_history_bad_id_rejected(self):
        # traversal-style ids never reach the loader as a valid entry: either
        # FastAPI 404s (decoded slash) or the loader refuses the id.
        for bad in ("..%2Fevil", "does-not-exist", "UpCase"):
            resp = self.client.get(f"/api/scene/history/{bad}").json()
            self.assertFalse(resp.get("ok", False), msg=bad)

    def test_history_delete_and_clear(self):
        """WB-031 R-3 (user feedback): per-row delete and delete-all."""
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                "os.environ", {"SCENE_GENERATED": tmp}):
            fake = _fake_result(self.scene)
            with patch.object(service, "generate_scene", return_value=fake):
                self.client.post("/api/generate", json={"prompt": "a tavern"})
                self.client.post("/api/generate", json={"prompt": "another"})
            ids = [i["id"] for i in
                   self.client.get("/api/scene/history").json()["items"]]
            self.assertEqual(len(ids), 2)
            self.assertTrue(
                self.client.delete(f"/api/scene/history/{ids[0]}").json()["ok"])
            # deleting the same id twice: second is a miss
            self.assertFalse(
                self.client.delete(f"/api/scene/history/{ids[0]}").json()["ok"])
            remaining = self.client.get("/api/scene/history").json()["items"]
            self.assertEqual([i["id"] for i in remaining], [ids[1]])
            self.assertEqual(
                self.client.delete("/api/scene/history").json()["deleted"], 1)
            self.assertEqual(
                self.client.get("/api/scene/history").json()["items"], [])

    def test_to_builder_marks_history_row_built(self):
        """WB-031 R-3: a to-builder handoff carrying history_id records the
        built filename on that history row (the History screen shows it)."""
        with tempfile.TemporaryDirectory() as gtmp, patch.dict(
                "os.environ", {"SCENE_GENERATED": gtmp}), \
                tempfile.TemporaryDirectory() as itmp, patch.dict(
                "os.environ", {"SCENE_INBOX": itmp}):
            fake = _fake_result(self.scene)
            with patch.object(service, "generate_scene", return_value=fake):
                self.client.post("/api/generate", json={"prompt": "a tavern"})
            hid = self.client.get("/api/scene/history").json()["items"][0]["id"]
            data = self.client.post(
                "/api/scene/to-builder",
                json={"scene": self.scene.model_dump(), "history_id": hid},
            ).json()
            self.assertTrue(data["ok"])
            payload = self.client.get(f"/api/scene/history/{hid}").json()
            self.assertEqual(payload["built"], data["file"])

    def test_generate_empty_prompt_rejected(self):
        resp = self.client.post("/api/generate", json={"prompt": "   "})
        self.assertEqual(resp.json()["ok"], False)

    def test_generate_scene_error_surfaced(self):
        with patch.object(
            service,
            "generate_scene",
            side_effect=service.SceneGenError("backend down"),
        ):
            resp = self.client.post("/api/generate", json={"prompt": "x"})
        data = resp.json()
        self.assertFalse(data["ok"])
        self.assertIn("backend down", data["error"])

    # --- /api/health (A-1, offline) ---------------------------------------

    def test_health_up_against_stub(self):
        stub = HTTPServer(("127.0.0.1", 0), _StubKobold)
        threading.Thread(target=stub.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{stub.server_address[1]}"
            with patch.object(service, "KOBOLD_URL", url):
                data = self.client.get("/api/health").json()
        finally:
            stub.shutdown()
        self.assertTrue(data["kobold_ok"])
        self.assertEqual(data["kobold_url"], url)

    def test_health_down_closed_port(self):
        with patch.object(service, "KOBOLD_URL", f"http://127.0.0.1:{_closed_port()}"):
            data = self.client.get("/api/health").json()
        self.assertFalse(data["kobold_ok"])  # truthful, not faked ok

    # --- A-5: catch-all shadowing regression ------------------------------

    def test_health_not_shadowed_by_catch_all(self):
        # build_app() mounts pytincture's catch-all; a shadowed route would
        # return HTML (the wapyt page) instead of this JSON contract.
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers["content-type"], "application/json")
        self.assertIn("kobold_ok", resp.json())

    # --- /api/scene/to-builder (WB-010 handoff) ---------------------------

    def test_to_builder_without_scene(self):
        data = self.client.post("/api/scene/to-builder").json()
        self.assertFalse(data["ok"])
        self.assertIn("no generated scene", data["error"])

    def test_to_builder_writes_bare_scene_json(self):
        with patch.object(
            service, "generate_scene", return_value=_fake_result(self.scene)
        ):
            self.client.post("/api/generate", json={"prompt": "a tavern"})
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            "os.environ", {"SCENE_INBOX": tmp}
        ):
            data = self.client.post("/api/scene/to-builder").json()
            self.assertTrue(data["ok"])
            self.assertEqual(data["file"], "wizard-s-study.json")
            written = json.loads((Path(tmp) / data["file"]).read_text())
        # Payload must be the bare SceneDescription (what build_json
        # validates), not the UI envelope — WB-010's watcher reads it raw.
        SceneDescription.model_validate(written)

    def test_to_builder_collision_safe(self):
        with patch.object(
            service, "generate_scene", return_value=_fake_result(self.scene)
        ):
            self.client.post("/api/generate", json={"prompt": "a tavern"})
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            "os.environ", {"SCENE_INBOX": tmp}
        ):
            first = self.client.post("/api/scene/to-builder").json()
            self.assertTrue(first["ok"])
            scenestate.LAST["scene"]["name"] = "Wizard's Study"  # same slug
            second = self.client.post("/api/scene/to-builder").json()
            self.assertTrue(second["ok"])
            self.assertNotEqual(first["file"], second["file"])
            self.assertEqual(len(list(Path(tmp).glob("*.json"))), 2)

    # --- /api/catalog + /api/scene/review (WB-025 R-4) --------------------

    def test_catalog_endpoint(self):
        data = self.client.get("/api/catalog").json()
        self.assertTrue(data["ok"])
        self.assertIn("door", data["types"])
        self.assertEqual(
            data["types"]["window"]["default_scale"], [1.8, 1.5, 0.15]
        )
        self.assertEqual(
            data["types"]["window"]["default_mount"],
            ["wall_north", "embedded", 1.0],
        )

    def test_review_valid_scene_applies_catalog(self):
        scene = self.scene.model_dump()
        obj = scene["rooms"][0]["objects"][0]
        obj["type"] = "table"  # tag the first fixture object
        obj.pop("mount", None)
        obj.pop("clearance", None)
        data = self.client.post("/api/scene/review", json={"scene": scene}).json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["issues"], [])
        out = data["scene"]["rooms"][0]["objects"][0]
        self.assertEqual(out["mount"]["anchor"], "floor")
        self.assertEqual(out["clearance"], 0.1)
        self.assertTrue(any("mount filled" in n for n in data["notes"]))

    def test_review_invalid_scene_reports_issues(self):
        scene = self.scene.model_dump()
        scene["rooms"][0]["objects"][0]["scale"] = {
            "x": 999.0, "y": 0.0, "z": 0.0  # out of Vec3 bounds
        }
        data = self.client.post("/api/scene/review", json={"scene": scene}).json()
        self.assertFalse(data["ok"])
        self.assertTrue(data["issues"])

    def test_review_missing_scene_payload(self):
        data = self.client.post("/api/scene/review", json={}).json()
        self.assertFalse(data["ok"])
        self.assertIn("missing scene", data["error"])

    def test_to_builder_with_body_uses_edited_scene(self):
        scene = self.scene.model_dump()
        scene["name"] = "Edited Study"
        scene["rooms"][0]["objects"][0]["type"] = "table"
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            "os.environ", {"SCENE_INBOX": tmp}
        ):
            data = self.client.post(
                "/api/scene/to-builder", json={"scene": scene}
            ).json()
            self.assertTrue(data["ok"])
            self.assertEqual(data["file"], "edited-study.json")
            written = json.loads((Path(tmp) / data["file"]).read_text())
        SceneDescription.model_validate(written)
        # _LAST adopted the edited scene (outbox naming stays consistent)
        self.assertEqual(scenestate.LAST["scene"]["name"], "Edited Study")

    def test_to_builder_invalid_body_scene_rejected(self):
        scene = self.scene.model_dump()
        scene["rooms"][0]["objects"][0]["scale"] = {"x": 999.0, "y": 0.0, "z": 0.0}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            "os.environ", {"SCENE_INBOX": tmp}
        ):
            data = self.client.post(
                "/api/scene/to-builder", json={"scene": scene}
            ).json()
        self.assertFalse(data["ok"])
        self.assertTrue(data["issues"])
        self.assertEqual(list(Path(tmp).glob("*.json")), [])  # nothing written

    def test_review_resolved_map_matches_placement_passes(self):
        """WB-026 R-6: the plan view's resolved transforms are computed by
        the SAME pipeline the builder runs — equality here is the contract."""
        from godot_builder.build import _placement_passes

        scene = self.scene.model_dump()
        data = self.client.post("/api/scene/review", json={"scene": scene}).json()
        self.assertTrue(data["ok"])
        resolved = data["resolved"]
        derived, _spawn = _placement_passes(
            SceneDescription.model_validate(data["scene"])
        )
        self.assertEqual(set(resolved), set(derived))
        for oid, (origin, euler, _warns) in derived.items():
            self.assertAlmostEqual(
                resolved[oid]["position"]["x"], origin[0], places=3
            )
            self.assertAlmostEqual(
                resolved[oid]["position"]["z"], origin[2], places=3
            )
            self.assertAlmostEqual(resolved[oid]["yaw"], euler[1], places=5)
            self.assertIsInstance(resolved[oid]["warnings"], list)

    def test_review_resolved_survives_catalog_corrections(self):
        """An unmounted catalog object gets a mount fill; the resolved map
        must reflect the mount math (e.g. a table rests on the floor)."""
        scene = self.scene.model_dump()
        obj = scene["rooms"][0]["objects"][0]
        obj["type"] = "table"
        obj.pop("mount", None)
        data = self.client.post("/api/scene/review", json={"scene": scene}).json()
        self.assertTrue(data["ok"])
        out = data["resolved"][obj["id"]]
        # floor mount math rests the table's bottom at floor level
        self.assertAlmostEqual(
            out["position"]["y"], (obj["scale"]["y"] / 2.0), places=3
        )

    # --- /api/scene/outbox (sent->built poll) -----------------------------

    def test_outbox_empty(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            "os.environ", {"SCENE_OUTBOX": tmp}
        ):
            data = self.client.get("/api/scene/outbox").json()
        self.assertTrue(data["ok"])
        self.assertIsNone(data["scene_id"])
        self.assertFalse(data["tscn"])

    def test_outbox_newest_dir_and_tscn_flag(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            "os.environ", {"SCENE_OUTBOX": tmp}
        ):
            old = Path(tmp, "old-scene-20261117-000001")
            old.mkdir()
            (old / "scene.json").write_text("{}")
            new = Path(tmp, "new-scene-20261117-010203")
            new.mkdir()
            (new / "scene_001.tscn").write_text("[gd_scene format=3]")
            data = self.client.get("/api/scene/outbox").json()
        self.assertEqual(data["scene_id"], "new-scene-20261117-010203")
        self.assertTrue(data["tscn"])
        self.assertTrue(data["dir"].endswith("new-scene-20261117-010203"))


if __name__ == "__main__":
    unittest.main()
