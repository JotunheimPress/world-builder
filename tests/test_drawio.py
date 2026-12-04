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
                     if l.get("value") == dw.LAYER_ROOM)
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

    def test_layer_order_background_first_grid_last(self) -> None:
        ids = [c.get("id") for c in self.root.findall("mxCell")
               if c.get("parent") == "0"]
        # cell "1" IS the Background (the default layer, renamed); the rest
        # of the stack follows in emission order, Grid last.
        self.assertEqual(
            ids, ["1"] + [dw.LAYER_IDS[n] for n in dw.LAYER_ORDER
                          if n != dw.LAYER_BACKGROUND])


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


class LayerClassificationTests(unittest.TestCase):
    """R-1.5 (revised): kinds land on their rule-class layer."""

    def _scene(self) -> SceneDescription:
        base = json.loads(_FIXTURE.read_text())
        room = base["rooms"][0]
        room["objects"] = [
            {"id": "door_oak", "name": "Oak Door", "kind": "primitive",
             "primitive": "CubeMesh", "position": {"x": 0.0, "y": 0.0, "z": -3.4},
             "rotation_deg": {"x": 0, "y": 0, "z": 0},
             "scale": {"x": 1.0, "y": 2.0, "z": 0.2}, "collision": "box",
             "type": "door"},
            {"id": "rug_worn", "name": "Worn Rug", "kind": "primitive",
             "primitive": "PlaneMesh", "position": {"x": 0.0, "y": 0.0, "z": 0.0},
             "rotation_deg": {"x": 0, "y": 0, "z": 0},
             "scale": {"x": 2.0, "y": 0.05, "z": 2.0}, "collision": "none",
             "type": "rug"},
            {"id": "sconce_a", "name": "Sconce", "kind": "primitive",
             "primitive": "CubeMesh", "position": {"x": -3.4, "y": 1.5, "z": 0.0},
             "rotation_deg": {"x": 0, "y": 90, "z": 0},
             "scale": {"x": 0.3, "y": 0.3, "z": 0.3}, "collision": "none",
             "type": "sconce"},
            {"id": "chandelier_1", "name": "Chandelier", "kind": "primitive",
             "primitive": "CylinderMesh", "position": {"x": 0.0, "y": 2.5, "z": 0.0},
             "rotation_deg": {"x": 0, "y": 0, "z": 0},
             "scale": {"x": 0.8, "y": 0.4, "z": 0.8}, "collision": "none",
             "type": "chandelier"},
        ]
        room["lights"] = [
            {"id": "lamp_1", "kind": "omni", "position": {"x": 0.0, "y": 2.0, "z": 0.0},
             "energy": 2.0, "color": "#ffddaa"},
        ]
        return SceneDescription(**base)

    def _layer_id(self, xml: str, name: str) -> str:
        root = _root(xml)
        return next(l.get("id") for l in root.findall("mxCell")
                    if l.get("value") == name)

    def test_kinds_land_on_their_layers(self) -> None:
        scene = self._scene()
        xml = dw.to_drawio(scene)
        expect = {
            "door_oak": dw.LAYER_STRUCTURAL,
            "rug_worn": dw.LAYER_FLOORDECOR,
            "sconce_a": dw.LAYER_WALLDECOR,
            "chandelier_1": dw.LAYER_CEILING,
            "lamp_1": dw.LAYER_3D,
        }
        for oid, layer_name in expect.items():
            cell = next(c for c in _root(xml).findall("mxCell")
                        if c.get("id") == oid)
            self.assertEqual(cell.get("parent"), self._layer_id(xml, layer_name),
                             f"{oid} should be on {layer_name}")

    def test_spawn_is_a_3d_game_object(self) -> None:
        xml = dw.to_drawio(self._scene())
        cell = next(c for c in _root(xml).findall("mxCell")
                    if c.get("id") == "player_spawn")
        self.assertEqual(cell.get("parent"), self._layer_id(xml, dw.LAYER_3D))

    def test_room_boundary_layer_emits_locked(self) -> None:
        xml = dw.to_drawio(self._scene())
        layer = next(c for c in _root(xml).findall("mxCell")
                     if c.get("value") == dw.LAYER_ROOM)
        # drawio persists layer lock as a STYLE key (setCellStyles), not an
        # XML attribute — the attribute variant was ignored live.
        self.assertEqual(dw._style_key(layer.get("style") or "", "locked"),
                         "1")
        # Room Boundary, Background and Grid lock on start (owner,
        # 2026-12-04); everything else stays unlocked.
        grid_layer = next(c for c in _root(xml).findall("mxCell")
                          if c.get("value") == dw.LAYER_GRID)
        self.assertEqual(dw._style_key(grid_layer.get("style") or "", "locked"),
                         "1")
        for c in _root(xml).findall("mxCell"):
            if (c.get("parent") == "0"
                    and c.get("id") not in (layer.get("id"), "1",
                                            dw.LAYER_IDS[dw.LAYER_GRID])):
                self.assertIsNone(dw._style_key(c.get("style") or "", "locked"),
                                  c.get("value"))

    def test_wall_mounted_cell_carries_data_wall(self) -> None:
        scene = self._scene()
        obj = scene.rooms[0].objects[2]  # the sconce
        from models.schema import MountSpec
        obj.mount = MountSpec(anchor="wall_west", relation="adjacent")
        cell = next(c for c in _root(dw.to_drawio(scene)).findall("mxCell")
                    if c.get("id") == "sconce_a")
        self.assertEqual(dw._style_key(cell.get("style") or "", "data-wall"),
                         "wall_west")

    def test_untyped_objects_marked_unassigned(self) -> None:
        """R-1.5 addendum: no catalog type → Furniture + data-class marker."""
        scene = _fixture_scene()  # all objects untyped
        xml = dw.to_drawio(scene)
        root = _root(xml)
        furn = next(l for l in root.findall("mxCell")
                    if l.get("value") == dw.LAYER_FURNITURE)
        untyped = _cells(root, parent=furn.get("id"))
        self.assertTrue(untyped, "fixture objects are untyped → Furniture")
        for cell in untyped:
            self.assertEqual(
                dw._style_key(cell.get("style") or "", "data-class"),
                "unassigned", cell.get("id"))
        # typed objects never carry the marker (LayerClassificationTests
        # scene has typed objects on non-Furniture layers; a typed object
        # on Furniture must still be clean):
        scene.rooms[0].objects[0].type = "table"
        cell = next(c for c in _root(dw.to_drawio(scene)).findall("mxCell")
                    if c.get("id") == scene.rooms[0].objects[0].id)
        self.assertIsNone(dw._style_key(cell.get("style") or "", "data-class"))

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


class AssociationTests(unittest.TestCase):
    """R-1.7: same-layer assemblies as groups, cross-layer as edges."""

    def _scene(self) -> SceneDescription:
        base = json.loads(_FIXTURE.read_text())
        room = base["rooms"][0]
        room["objects"] = [
            {"id": "table_01", "name": "Round Table", "kind": "primitive",
             "primitive": "CylinderMesh",
             "position": {"x": -1.0, "y": 0.0, "z": 1.0},
             "rotation_deg": {"x": 0, "y": 0, "z": 0},
             "scale": {"x": 1.5, "y": 0.75, "z": 1.5}, "collision": "cylinder",
             "type": "round_table"},
            {"id": "chair_01", "name": "Chair A", "kind": "primitive",
             "primitive": "CubeMesh",
             "position": {"x": -1.9, "y": 0.0, "z": 1.0},
             "rotation_deg": {"x": 0, "y": 90, "z": 0},
             "scale": {"x": 0.5, "y": 0.9, "z": 0.5}, "collision": "box",
             "parent_id": "table_01", "association": "furniture_set",
             "type": "chair"},
            {"id": "chair_02", "name": "Chair B", "kind": "primitive",
             "primitive": "CubeMesh",
             "position": {"x": -0.1, "y": 0.0, "z": 1.0},
             "rotation_deg": {"x": 0, "y": 270, "z": 0},
             "scale": {"x": 0.5, "y": 0.9, "z": 0.5}, "collision": "box",
             "parent_id": "table_01", "association": "furniture_set",
             "type": "chair"},
            {"id": "sconce_01", "name": "Sconce", "kind": "primitive",
             "primitive": "CubeMesh",
             "position": {"x": -4.0, "y": 1.8, "z": 0.0},
             "rotation_deg": {"x": 0, "y": 90, "z": 0},
             "scale": {"x": 0.3, "y": 0.3, "z": 0.3}, "collision": "none",
             "type": "sconce"},
        ]
        room["lights"] = [
            {"id": "lamp_sconce", "kind": "spot",
             "position": {"x": -3.8, "y": 1.8, "z": 0.0},
             "energy": 3.0, "color": "#ffcc88",
             "parent_id": "sconce_01"},
        ]
        return SceneDescription(**base)

    def test_group_emitted_for_same_layer_family(self) -> None:
        root = _root(dw.to_drawio(self._scene()))
        grp = next(c for c in root.findall("mxCell")
                   if c.get("id") == "grp_table_01")
        self.assertEqual(dw._style_key(grp.get("style") or "", "data-parent"),
                         "table_01")
        members = {c.get("id") for c in root.findall("mxCell")
                   if c.get("parent") == "grp_table_01"}
        self.assertEqual(members, {"table_01", "chair_01", "chair_02"})

    def test_light_assoc_edge_emitted(self) -> None:
        root = _root(dw.to_drawio(self._scene()))
        edge = next(c for c in root.findall("mxCell")
                    if c.get("id") == "assoc_lamp_sconce")
        self.assertEqual(edge.get("source"), "lamp_sconce")
        self.assertEqual(edge.get("target"), "sconce_01")
        self.assertEqual(dw._style_key(edge.get("style") or "", "data-assoc"),
                         "light_of")

    def test_round_trip_preserves_associations(self) -> None:
        scene = self._scene()
        back, warns = dw.from_drawio(dw.to_drawio(scene), base=scene)
        self.assertEqual(warns, [])
        for oid, pid, assoc in (("chair_01", "table_01", "furniture_set"),
                                ("chair_02", "table_01", "furniture_set")):
            o = next(o for o in back.rooms[0].objects if o.id == oid)
            self.assertEqual((o.parent_id, o.association), (pid, assoc))
        light = next(l for l in back.rooms[0].lights
                     if l.id == "lamp_sconce")
        self.assertEqual(light.parent_id, "sconce_01")

    def test_dragging_the_group_moves_the_members(self) -> None:
        """The owner's scenario: move the table — the chairs follow."""
        scene = self._scene()
        doc = ET.fromstring(dw.to_drawio(scene))
        grp = next(c for c in doc.find("diagram/mxGraphModel/root")  # type: ignore[arg-type]
                   .findall("mxCell") if c.get("id") == "grp_table_01")
        g = grp.find("mxGeometry")
        assert g is not None
        dx_m = 130.0 / dw.PX_PER_METER   # two grid cells right
        g.set("x", str(float(g.get("x")) + 130.0))
        edited = ET.tostring(doc, encoding="unicode")
        back, warns = dw.from_drawio(edited, base=scene)
        self.assertEqual(warns, [])
        table = next(o for o in back.rooms[0].objects if o.id == "table_01")
        chair = next(o for o in back.rooms[0].objects if o.id == "chair_01")
        self.assertAlmostEqual(table.position.x - (-1.0), dx_m, places=2)
        self.assertAlmostEqual(chair.position.x - (-1.9), dx_m, places=2)

    def test_ungrouping_clears_the_association_with_a_warning(self) -> None:
        scene = self._scene()
        doc = ET.fromstring(dw.to_drawio(scene))
        root = doc.find("diagram/mxGraphModel/root")  # type: ignore[arg-type]
        grp = next(c for c in root.findall("mxCell")
                   if c.get("id") == "grp_table_01")
        # ungroup: members re-parented to the layer, group geometry folded in
        layer_id = grp.get("parent")
        gx = float(grp.find("mxGeometry").get("x"))   # type: ignore[union-attr]
        gy = float(grp.find("mxGeometry").get("y"))   # type: ignore[union-attr]
        for c in root.findall("mxCell"):
            if c.get("parent") == "grp_table_01":
                c.set("parent", layer_id)
                g = c.find("mxGeometry")
                assert g is not None
                g.set("x", str(float(g.get("x")) + gx))
                g.set("y", str(float(g.get("y")) + gy))
        root.remove(grp)
        edited = ET.tostring(doc, encoding="unicode")
        back, warns = dw.from_drawio(edited, base=scene)
        self.assertEqual([w.code for w in warns],
                         ["association_removed", "association_removed"])
        for o in back.rooms[0].objects:
            if o.id in ("chair_01", "chair_02"):
                self.assertIsNone(o.parent_id)
                self.assertIsNone(o.association)


if __name__ == "__main__":
    unittest.main()


