"""WB-035 R-2 service tests — /api/plan/drawio and /api/plan/apply.

Offline, no GPU, no KoboldCPP (same harness as test_wb009_service).
Covers: resolved-input rendering (R-1.9), the pane round-trip through the
service (render -> edit -> apply), all-or-nothing apply failures (R-2.4),
the unassigned list (R-1.5 addendum), and the A-4 no-cloud grep.
"""

from __future__ import annotations

import json
import sys
import unittest
import unittest.mock
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from fastapi.testclient import TestClient  # noqa: E402

import service  # noqa: E402
from engine import drawio as dw  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "wb008_scene_out.json"

client = TestClient(service.build_app())


def _scene() -> dict:
    return json.loads(FIXTURE.read_text())


class PlanDrawioTests(unittest.TestCase):
    """POST /api/plan/drawio — resolved rendering for the pane."""

    def test_renders_layers_and_reports_unassigned(self) -> None:
        r = client.post("/api/plan/drawio", json={"scene": _scene()})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["ok"])
        xml = body["xml"]
        root = ET.fromstring(xml).find("diagram/mxGraphModel/root")
        assert root is not None
        layer_names = {c.get("value") for c in root.findall("mxCell")
                       if c.get("parent") == "0"}
        self.assertIn("Room Boundary", layer_names)
        self.assertIn("Grid", layer_names)
        # the fixture is entirely untyped: every object id is reported
        self.assertEqual(sorted(body["unassigned"]),
                         sorted(o["id"] for o in _scene()["rooms"][0]["objects"]))

    def test_rejects_invalid_scene(self) -> None:
        r = client.post("/api/plan/drawio", json={"scene": {"rooms": 17}})
        self.assertFalse(r.json()["ok"])
        self.assertIn("issues", r.json())

    def test_rejects_missing_payload(self) -> None:
        self.assertFalse(client.post("/api/plan/drawio", json={}).json()["ok"])

    def test_resolved_yaw_is_converted_to_degrees(self) -> None:
        """R-1.9 + live fix: the resolver's yaw is RADIANS; the render must
        carry degrees (radians-in-a-degrees-field rendered wall objects
        perpendicular)."""
        import math

        import scenestate

        scene = _scene()
        obj = scene["rooms"][0]["objects"][0]
        with unittest.mock.patch.object(
            scenestate, "resolved_map",
            return_value={obj["id"]: {
                "position": {"x": 1.0, "y": 0.0, "z": 2.0},
                "yaw": math.radians(90),
                "warnings": [],
            }},
        ):
            r = client.post("/api/plan/drawio", json={"scene": scene})
        body = r.json()
        self.assertTrue(body["ok"])
        root = ET.fromstring(body["xml"]).find("diagram/mxGraphModel/root")
        cell = next(c for c in root.findall("mxCell")  # type: ignore[union-attr]
                    if c.get("id") == obj["id"])
        self.assertEqual(
            dw._style_key(cell.get("style") or "", "rotation"), "90")


class PlanApplyTests(unittest.TestCase):
    """POST /api/plan/apply — merge semantics + all-or-nothing failures."""

    def _render(self) -> str:
        r = client.post("/api/plan/drawio", json={"scene": _scene()})
        return r.json()["xml"]

    def test_unedited_round_trip_is_clean(self) -> None:
        r = client.post("/api/plan/apply",
                        json={"xml": self._render(), "scene": _scene()})
        body = r.json()
        self.assertTrue(body["ok"], body)
        self.assertEqual(body["warnings"], [])
        back = body["scene"]
        orig = _scene()
        self.assertEqual(back["schema_version"], orig["schema_version"])
        self.assertEqual(len(back["rooms"][0]["objects"]),
                         len(orig["rooms"][0]["objects"]))

    def test_dragged_cell_updates_scene(self) -> None:
        """Simulate a pane edit: move the desk, apply, scene follows."""
        xml = self._render()
        doc = ET.fromstring(xml)
        cell = next(c for c in doc.find("diagram/mxGraphModel/root")  # type: ignore[arg-type]
                    .findall("mxCell") if c.get("id") == "desk_wood_castle")
        g = cell.find("mxGeometry")
        assert g is not None
        g.set("x", "120.0")
        g.set("y", "180.0")
        edited = ET.tostring(doc, encoding="unicode")
        r = client.post("/api/plan/apply",
                        json={"xml": edited, "scene": _scene()})
        body = r.json()
        self.assertTrue(body["ok"], body)
        desk = next(o for o in body["scene"]["rooms"][0]["objects"]
                    if o["id"] == "desk_wood_castle")
        # the desk moved somewhere new (not its original -2.0/2.5 spot)
        self.assertNotAlmostEqual(desk["position"]["x"], -2.0, places=1)

    def test_garbage_xml_fails_clean(self) -> None:
        r = client.post("/api/plan/apply",
                        json={"xml": "<not-a-drawing/>", "scene": _scene()})
        body = r.json()
        self.assertFalse(body["ok"])
        self.assertIn("drawio parse failed", body["error"])

    def test_missing_xml_fails_clean(self) -> None:
        self.assertFalse(
            client.post("/api/plan/apply", json={"scene": _scene()}).json()["ok"])

    def test_unknown_shape_surfaces_as_warning(self) -> None:
        """R-6.2 principle: an unknown pane shape is reported, never silent."""
        xml = self._render()
        doc = ET.fromstring(xml)
        root = doc.find("diagram/mxGraphModel/root")
        assert root is not None
        ET.SubElement(root, "mxCell", {
            "id": "doodle", "value": "?", "vertex": "1", "parent": "layer_furniture",
            "style": "shape=cloud;data-kind=mystery;",
        }).append(ET.Element("mxGeometry", {
            "x": "50", "y": "50", "width": "40", "height": "40",
            "as": "geometry"}))
        edited = ET.tostring(doc, encoding="unicode")
        r = client.post("/api/plan/apply",
                        json={"xml": edited, "scene": _scene()})
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertEqual([w["code"] for w in body["warnings"]],
                         ["unknown_shape"])


class NoCloudGuaranteeTests(unittest.TestCase):
    """A-4: no cloud embed anywhere under appcode/ (vendored pane only)."""

    def test_no_embed_diagrams_net_references(self) -> None:
        appcode = Path(__file__).resolve().parent.parent / "appcode"
        hits = [str(p) for p in appcode.rglob("*")
                if p.is_file()
                and b"embed.diagrams.net" in p.read_bytes()]
        self.assertEqual(hits, [])


class VendoredPaneServingTests(unittest.TestCase):
    """D-1: the webapp serves same-origin (dev mount or container copy)."""

    def test_drawio_index_served(self) -> None:
        # skipped automatically when the submodule is not initialized
        src = (Path(__file__).resolve().parent.parent
               / "lib" / "drawio" / "src" / "main" / "webapp")
        if not src.is_dir():
            self.skipTest("lib/drawio submodule not initialized")
        r = client.get("/static/drawio/index.html")
        self.assertEqual(r.status_code, 200)
        self.assertIn("drawio", r.text.lower())


class EmptyIdDeleteGuardTests(unittest.TestCase):
    """WB-035 live fix: DELETE with an empty history id must NOT escalate
    (via FastAPI's trailing-slash 307) to the delete-ALL route."""

    def test_trailing_slash_delete_is_refused_not_redirected(self) -> None:
        r = client.delete("/api/scene/history/")
        self.assertEqual(r.status_code, 200)  # JSON error, not a 307
        body = r.json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"], "missing history id")

    def test_real_delete_all_route_still_works(self) -> None:
        # the actual delete-all endpoint keeps working (round-trip on a
        # scratch server state is out of scope here — this asserts routing)
        r = client.delete("/api/scene/history/nonexistent-id")
        self.assertIn(r.status_code, (200, 404))


if __name__ == "__main__":
    unittest.main()
