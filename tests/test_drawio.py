"""WB-035 R-1 tests: scene JSON ⇄ drawio XML round-trip.

Covers: round-trip identity (R-1.2), determinism, the mapping table's
completeness over the catalog (R-1.3), grid layer generation for both map
kinds at the fixed 5-ft pitch (R-1.4, A-5), layer order (R-1.5), scale
truth, and import merge semantics (R-3.1: transform updates, new catalog
objects, unknown-shape warnings).
"""

from __future__ import annotations

import json
import math
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine import drawio as dw  # noqa: E402
from engine.catalog import CATALOG  # noqa: E402
from models.schema import SceneDescription  # noqa: E402

_FIXTURE = Path(__file__).resolve().parent / "wb008_scene_out.json"


def _fixture_scene() -> SceneDescription:
    return SceneDescription(**json.loads(_FIXTURE.read_text()))


def _root(xml: str) -> ET.Element:
    return ET.fromstring(xml).find("diagram/mxGraphModel/root")  # type: ignore[return-value]


def _cells(root: ET.Element, parent: str | None = None,
           vertex: bool | None = True) -> list[ET.Element]:
    out = []
    for c in root.findall("mxCell"):
        if vertex is not None and (c.get("vertex") == "1") != vertex:
            continue
        if parent is not None and c.get("parent") != parent:
            continue
        out.append(c)
    return out


def _close(a, b, p=3):
    """Recursive almost-equality for scene dumps (px rounding tolerance)."""
    if isinstance(a, dict):
        return set(a) == set(b) and all(_close(a[k], b[k], p) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_close(x, y, p) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and not isinstance(a, bool):
        return abs(float(a) - float(b)) < 10 ** -p
    return a == b


class RoundTripTests(unittest.TestCase):
    """R-1.2: identity, determinism, base-merge semantics."""

    def setUp(self):
        self.scene = _fixture_scene()
        self.xml = dw.to_drawio(self.scene)

    def test_round_trip_identity(self) -> None:
        back, warns = dw.from_drawio(self.xml, base=self.scene)
        self.assertEqual(warns, [])
        self.assertTrue(_close(self.scene.model_dump(), back.model_dump()),
                        "round-trip must preserve the scene")

    def test_deterministic_output(self) -> None:
        self.assertEqual(dw.to_drawio(self.scene), dw.to_drawio(self.scene))

    def test_from_drawio_does_not_mutate_base(self) -> None:
        before = self.scene.model_dump()
        dw.from_drawio(self.xml, base=self.scene)
        self.assertEqual(before, self.scene.model_dump())

    def test_bad_document_rejected(self) -> None:
        with self.assertRaises(ValueError):
            dw.from_drawio("<html/>", base=self.scene)


class MappingTableTests(unittest.TestCase):
    """R-1.3: the shape table covers every catalog kind."""

    def test_every_catalog_kind_has_a_shape(self) -> None:
        missing = [k for k in CATALOG if k not in dw.SHAPE_TABLE]
        self.assertEqual(missing, [],
                         "catalog kinds missing from SHAPE_TABLE")

    def test_data_kind_on_every_object_cell(self) -> None:
        root = _root(dw.to_drawio(_fixture_scene()))
        floor = next(l for l in root.findall("mxCell")
                     if l.get("value") == dw.LAYER_FLOOR)
        for cell in _cells(root, parent=floor.get("id")):
            self.assertIsNotNone(dw._style_key(cell.get("style") or "",
                                               "data-kind"))


class GridTests(unittest.TestCase):
    """R-1.4 / A-5: grid layer generation and scale truth."""

    def setUp(self):
        self.scene = _fixture_scene()
        room = self.scene.rooms[0]
        room.size.x = 15.24  # 50 ft — exactly 10 grid cells across
        room.size.z = 15.24
        self.xml = dw.to_drawio(self.scene)
        self.root = _root(self.xml)

    def _grid_layer_id(self) -> str:
        return next(l.get("id") for l in self.root.findall("mxCell")
                    if l.get("value") == dw.LAYER_GRID)

    def test_layer_order_grid_last(self) -> None:
        ids = [c.get("id") for c in self.root.findall("mxCell")
               if c.get("parent") == "1"]
        self.assertEqual(
            ids[-4:], [dw.LAYER_IDS[dw.LAYER_FLOOR],
                       dw.LAYER_IDS[dw.LAYER_FURNITURE],
                       dw.LAYER_IDS[dw.LAYER_WALLMOUNT],
                       dw.LAYER_IDS[dw.LAYER_GRID]])

    def test_indoor_squares(self) -> None:
        gid = self._grid_layer_id()
        edges = [c for c in self.root.findall("mxCell")
                 if c.get("parent") == gid and c.get("edge") == "1"]
        self.assertTrue(edges, "indoor grid is line edges")
        # 50 ft room = 10 cells: 11 vertical + 11 horizontal lines
        self.assertEqual(len(edges), 22)

    def test_outdoor_hexes(self) -> None:
        self.scene.map_kind = "outdoor"
        root = _root(dw.to_drawio(self.scene))
        gid = next(l.get("id") for l in root.findall("mxCell")
                   if l.get("value") == dw.LAYER_GRID)
        hexes = [c for c in root.findall("mxCell")
                 if c.get("parent") == gid and c.get("vertex") == "1"]
        self.assertTrue(hexes, "outdoor grid is hex tiles")
        g = hexes[0].find("mxGeometry")
        assert g is not None
        self.assertAlmostEqual(float(g.get("width")),
                               dw.GRID_PX_PER_CELL * 2 / math.sqrt(3),
                               places=2)
        self.assertAlmostEqual(float(g.get("height")),
                               dw.GRID_PX_PER_CELL, places=2)

    def test_map_kind_survives_round_trip(self) -> None:
        for kind in ("indoor", "outdoor"):
            self.scene.map_kind = kind  # type: ignore[assignment]
            xml = dw.to_drawio(self.scene)
            back, _ = dw.from_drawio(xml, base=self.scene)
            self.assertEqual(back.map_kind, kind)

    def test_five_foot_table_is_one_cell(self) -> None:
        """A-5 scale truth: a 5-ft (1.524 m) footprint renders one cell."""
        obj = self.scene.rooms[0].objects[0]
        obj.scale.x = 1.524
        obj.scale.z = 1.524
        root = _root(dw.to_drawio(self.scene))
        cell = next(c for c in root.findall("mxCell") if c.get("id") == obj.id)
        g = cell.find("mxGeometry")
        assert g is not None
        self.assertAlmostEqual(float(g.get("width")),
                               dw.GRID_PX_PER_CELL, places=0)
        self.assertAlmostEqual(float(g.get("height")),
                               dw.GRID_PX_PER_CELL, places=0)


class ImportMergeTests(unittest.TestCase):
    """R-3.1: transform updates, new catalog objects, unknown shapes."""

    def setUp(self):
        self.scene = _fixture_scene()
        self.xml = dw.to_drawio(self.scene)
        self.doc = ET.fromstring(self.xml)  # full <mxfile> document

    @staticmethod
    def _r(doc: ET.Element) -> ET.Element:
        return doc.find("diagram/mxGraphModel/root")  # type: ignore[return-value]

    def test_drag_updates_transform(self) -> None:
        """Simulate a pane drag: move + rotate + resize a cell, merge back."""
        obj = self.scene.rooms[0].objects[0]
        cell = next(c for c in self._r(self.doc).findall("mxCell")
                    if c.get("id") == obj.id)
        g = cell.find("mxGeometry")
        assert g is not None
        g.set("width", "160.0")
        g.set("height", "80.0")
        cell.set("style", (cell.get("style") or "") + "rotation=45;")
        edited = ET.tostring(self.doc, encoding="unicode")
        back, warns = dw.from_drawio(edited, base=self.scene)
        self.assertEqual(warns, [])
        moved = next(o for o in back.rooms[0].objects if o.id == obj.id)
        self.assertAlmostEqual(moved.scale.x, 160.0 / dw.PX_PER_METER,
                               places=2)
        self.assertAlmostEqual(moved.scale.z, 80.0 / dw.PX_PER_METER,
                               places=2)
        self.assertAlmostEqual(moved.rotation_deg.y, 45.0, places=1)

    def test_new_catalog_shape_becomes_object(self) -> None:
        r = self._r(self.doc)
        furn = next(l for l in r.findall("mxCell")
                    if l.get("value") == dw.LAYER_FURNITURE)
        ET.SubElement(r, "mxCell", {
            "id": "barrel_01", "value": "Barrel", "vertex": "1",
            "parent": furn.get("id") or "",
            "style": dw.SHAPE_TABLE["barrel"] + "data-kind=barrel;",
        }).append(ET.Element("mxGeometry", {
            "x": "150.0", "y": "150.0", "width": "65.6", "height": "65.6",
            "as": "geometry"}))
        edited = ET.tostring(self.doc, encoding="unicode")
        back, warns = dw.from_drawio(edited, base=self.scene)
        self.assertEqual([w.code for w in warns], [])
        new = [o for o in back.rooms[0].objects if o.id == "barrel_01"]
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0].type, "barrel")
        entry = CATALOG["barrel"]
        self.assertAlmostEqual(new[0].scale.x, entry.default_scale[0],
                               places=3)

    def test_unknown_shape_warns_and_skips(self) -> None:
        r = self._r(self.doc)
        furn = next(l for l in r.findall("mxCell")
                    if l.get("value") == dw.LAYER_FURNITURE)
        ET.SubElement(r, "mxCell", {
            "id": "scribble_1", "value": "mystery", "vertex": "1",
            "parent": furn.get("id") or "",
            "style": "shape=cloud;data-kind=freehand_thing;",
        }).append(ET.Element("mxGeometry", {
            "x": "100.0", "y": "100.0", "width": "50.0", "height": "50.0",
            "as": "geometry"}))
        edited = ET.tostring(self.doc, encoding="unicode")
        n_before = len(self.scene.rooms[0].objects)
        back, warns = dw.from_drawio(edited, base=self.scene)
        self.assertEqual([w.code for w in warns], ["unknown_shape"])
        self.assertEqual(len(back.rooms[0].objects), n_before)

    def test_room_size_edit_round_trips(self) -> None:
        floor = next(c for c in self._r(self.doc).findall("mxCell")
                     if c.get("id") == "room_floor")
        g = floor.find("mxGeometry")
        assert g is not None
        g.set("width", str(dw._px(12.0)))
        g.set("height", str(dw._px(9.0)))
        edited = ET.tostring(self.doc, encoding="unicode")
        back, _ = dw.from_drawio(edited, base=self.scene)
        self.assertAlmostEqual(back.rooms[0].size.x, 12.0, places=2)
        self.assertAlmostEqual(back.rooms[0].size.z, 9.0, places=2)


if __name__ == "__main__":
    unittest.main()


