"""WB-027 Phase 1 tests (spec R-7): rule records as data.

Covers: the seed layer loads and matches the pre-Phase-1 constants (golden
placement), the loader's layering/fallback/warning contract, the prompt's
generated vocabulary and removed prose, and the R-6 miss path.
"""

from __future__ import annotations

import json
import logging
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine import rules as rules_mod  # noqa: E402
from engine.catalog import CATALOG, EMBEDDED_THICKNESS_MAX, apply_catalog  # noqa: E402
from engine.prompt_builder import _FIELD_NOTES, _PROMPT_VERSION  # noqa: E402
from engine.rules import (  # noqa: E402
    GlobalRules,
    RuleRecord,
    SizeSpec,
    load_rules,
)
from godot_builder.build import (  # noqa: E402
    ASSOCIATION_DEFAULT_CAPS,
    DOOR_APRON,
    HANGING_MIN_BOTTOM,
    WALL_MOUNT_FLOOR_SNAP,
    WALL_THICKNESS,
    _placement_passes,
)
from models.schema import SceneDescription  # noqa: E402

# The pre-Phase-1 hardcoded constants (spec R-4 fallback contract).
_OLD_CONSTANTS = {
    "door_apron": 1.0,
    "wall_mount_floor_snap": 0.25,
    "embedded_thickness_max": 0.5,
    "hanging_min_bottom": 2.0,
    "association_default_caps": {"furniture_set": 1.5, "decor_group": 2.5},
    "wall_thickness": 0.1,
}

_GOLDEN = Path(__file__).parent / "golden_placement.json"


class SeedLayerTests(unittest.TestCase):
    """R-1/R-3: the seed loads and reproduces the pre-Phase-1 catalog."""

    def test_seed_loads_17_records(self):
        rules = load_rules()
        self.assertEqual(len(rules.records), 17)
        self.assertEqual(rules.warnings, [])
        self.assertEqual(
            list(rules.records),
            ["door", "window", "sconce", "torch", "painting", "mirror",
             "chandelier", "fireplace", "table", "round_table", "chair",
             "bench", "shelf", "rug", "barrel", "crate", "plant"],
        )

    def test_global_matches_pre_phase1_constants(self):
        g = load_rules().global_
        self.assertEqual(g.door_apron, _OLD_CONSTANTS["door_apron"])
        self.assertEqual(g.wall_mount_floor_snap, _OLD_CONSTANTS["wall_mount_floor_snap"])
        self.assertEqual(g.embedded_thickness_max, _OLD_CONSTANTS["embedded_thickness_max"])
        self.assertEqual(g.hanging_min_bottom, _OLD_CONSTANTS["hanging_min_bottom"])
        self.assertEqual(g.association_default_caps, _OLD_CONSTANTS["association_default_caps"])
        self.assertEqual(g.wall_thickness, _OLD_CONSTANTS["wall_thickness"])

    def test_catalog_built_from_records(self):
        self.assertEqual(set(CATALOG), set(load_rules().records))
        door = CATALOG["door"]
        self.assertEqual(door.default_scale, (1.2, 2.4, 0.2))
        self.assertEqual(door.default_mount, ("wall_north", "embedded", 0.0))
        self.assertTrue(door.apron)
        chair = CATALOG["chair"]
        self.assertEqual(chair.default_mount, ("floor", "on", 0.0))
        self.assertEqual(chair.clearance, 0.05)
        self.assertEqual(CATALOG["fireplace"].clearance, 0.2)
        self.assertEqual(CATALOG["barrel"].collision, "cylinder")

    def test_builder_constants_sourced_from_records(self):
        g = load_rules().global_
        self.assertEqual(DOOR_APRON, g.door_apron)
        self.assertEqual(WALL_MOUNT_FLOOR_SNAP, g.wall_mount_floor_snap)
        self.assertEqual(EMBEDDED_THICKNESS_MAX, g.embedded_thickness_max)
        self.assertEqual(HANGING_MIN_BOTTOM, g.hanging_min_bottom)
        self.assertEqual(WALL_THICKNESS, g.wall_thickness)
        self.assertEqual(ASSOCIATION_DEFAULT_CAPS, g.association_default_caps)

    def test_aliases_preserved(self):
        self.assertEqual(load_rules().records["chair"].aliases, ["stool", "seat"])
        self.assertEqual(load_rules().records["fireplace"].aliases, ["hearth"])


class LayeringTests(unittest.TestCase):
    """R-2: seed -> bill -> learned precedence, per-field patches."""

    def test_bill_layer_patches_seed_per_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            bill = Path(tmp) / "bill"
            bill.mkdir()
            (bill / "rules.yaml").write_text(
                "records:\n"
                "  - type: chair\n"
                "    size: {w: 0.6, h: 1.0, d: 0.6}\n"
                "    provenance: {source: bill, version: 2}\n"
                "global:\n"
                "  door_apron: 1.4\n"
            )
            rules = load_rules(bill_dir=bill)
            chair = rules.records["chair"]
            self.assertEqual((chair.size.w, chair.size.h, chair.size.d), (0.6, 1.0, 0.6))
            self.assertEqual(chair.provenance.source, "bill")
            self.assertEqual(chair.provenance.version, 2)
            # untouched fields survive the patch
            self.assertEqual(chair.aliases, ["stool", "seat"])
            self.assertEqual(chair.collision, "box")
            self.assertEqual(rules.global_.door_apron, 1.4)
            # other globals untouched
            self.assertEqual(rules.global_.hanging_min_bottom, 2.0)

    def test_learned_layer_patches_bill(self):
        with tempfile.TemporaryDirectory() as tmp:
            bill = Path(tmp) / "bill"
            learned = Path(tmp) / "learned"
            for d, apron in ((bill, 1.3), (learned, 1.6)):
                d.mkdir()
                (d / "rules.yaml").write_text(
                    f"global:\n  door_apron: {apron}\n"
                    "records:\n"
                    "  - type: stool\n"
                    "    size: {w: 0.5, h: 0.9, d: 0.5}\n"
                )
            rules = load_rules(bill_dir=bill, learned_dir=learned)
            self.assertEqual(rules.global_.door_apron, 1.6)
            self.assertIn("stool", rules.records)
            # bill's chair patch still present under the learned layer
            self.assertIn("chair", rules.records)

    def test_missing_layer_dir_warns_not_raises(self):
        rules = load_rules(bill_dir=Path("/nonexistent/rules"))
        self.assertEqual(len(rules.records), 17)
        self.assertTrue(any("missing" in w for w in rules.warnings))

    def test_missing_seed_falls_back_to_defaults(self):
        rules = load_rules(seed_dir=Path("/nonexistent/seed"))
        self.assertEqual(rules.records, {})
        self.assertEqual(rules.global_.model_dump(), _OLD_CONSTANTS)
        self.assertTrue(any("missing" in w for w in rules.warnings))

    def test_malformed_record_skipped_others_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            seed = Path(tmp)
            (seed / "broken.yaml").write_text(
                "records:\n"
                "  - type: badone\n"
                "    size: {w: not_a_number, h: 1.0, d: 1.0}\n"
                "  - type: badtwo\n"
                "  - type: goodone\n"
                "    size: {w: 1.0, h: 1.0, d: 1.0}\n"
                "    mount: {anchor: floor, relation: \"on\", height: 0.0}\n"
            )
            rules = load_rules(seed_dir=seed)
            self.assertNotIn("badone", rules.records)
            self.assertNotIn("badtwo", rules.records)
            self.assertIn("goodone", rules.records)
            self.assertEqual(len([w for w in rules.warnings if "invalid" in w]), 2)


class PromptTests(unittest.TestCase):
    """R-5: vocabulary generated from records; placement prose removed."""

    def _notes(self) -> str:
        return "\n".join(_FIELD_NOTES)

    def test_moved_prose_absent(self):
        notes = self._notes()
        for gone in (
            "heights (bottom edge): windows 0.8-1.5",
            "the builder pushes overlapping furniture apart",
            "(the builder also enforces this)",
            "scale.y <= 1.8",
            "scale.z 0.1-0.2",
            "EXACTLY 0",
        ):
            self.assertNotIn(gone, notes)

    def test_format_lines_still_present(self):
        notes = self._notes()
        for kept in (
            "object.collision: box | cylinder",
            'add "mount": {anchor, relation, offset_along,',
            '"association": "furniture_set"',
            "the drop length lives ONLY in scale.y",
            "fixture lights (sconce, fireplace, chandelier)",
        ):
            self.assertIn(kept, notes)

    def test_vocabulary_generated_from_records(self):
        notes = self._notes()
        vocab = " | ".join(load_rules().type_vocabulary())
        self.assertIn(f"object.type: {vocab}", notes)

    def test_version_bumped(self):
        self.assertEqual(_PROMPT_VERSION, "wb027-rules-11")


class RetrievalMissTests(unittest.TestCase):
    """R-6: a typed object with no rule record warns and falls back."""

    def test_unknown_type_warns_and_leaves_object_untouched(self):
        from engine.catalog import _WARNED_TYPES

        obj = {
            "id": "settle_1", "name": "Settle", "type": "settle",
            "position": {"x": 1.0, "y": 0.0, "z": 1.0},
            "rotation_deg": {"x": 0, "y": 0, "z": 0},
            "scale": {"x": 1.0, "y": 1.0, "z": 1.0},
            "collision": "box", "kind": "primitive", "primitive": "CubeMesh",
        }
        scene = {"rooms": [{"objects": [dict(obj)]}]}
        out, _ = apply_catalog(scene)
        # untouched
        self.assertEqual(out["rooms"][0]["objects"][0], obj)
        self.assertIn("settle", _WARNED_TYPES)


class GoldenPlacementTests(unittest.TestCase):
    """R-7 / A-1: placement output verified against a captured fixture.

    ``tests/golden_placement.json``: a 24-object tavern scene (all 17
    types, associations, wall mounts, ceiling hanging) through
    apply_catalog + _placement_passes.

    History: the Phase-1 capture (commit e0762a1) was byte-identical to
    the pre-refactor tree. Regenerated for Phase 1.1 — the intentional
    deltas are the door's axis orientation (the old width=max reorder
    produced a 2.4-wide × 1.2-tall door; ``wall_axis_order: hwd`` restores
    height-first) and, as a consequence, the spawn no longer needs
    relocation. Fixture values are all in the record ranges, so a second
    application is a no-op (spec D-3 / A-4).
    """

    @classmethod
    def setUpClass(cls):
        data = json.loads(_GOLDEN.read_text())
        cls.golden = data
        cls.scene = SceneDescription.model_validate(data["scene"])

    def test_derived_transforms_identical(self):
        derived, _ = _placement_passes(self.scene)
        self.assertEqual(set(derived), set(self.golden["derived"]))
        for oid, exp in self.golden["derived"].items():
            pos, yaw, warnings = derived[oid]
            # WB-034: compare at 10 decimals — float noise past that point is
            # not placement drift (pi-derived yaws, push arithmetic).
            self.assertEqual([round(v, 10) for v in pos], exp["position"],
                             f"{oid} position")
            self.assertEqual([round(v, 10) for v in yaw], exp["yaw"], f"{oid} yaw")
            self.assertEqual(warnings, exp["warnings"], f"{oid} warnings")

    def test_spawn_override_identical(self):
        _, spawn = _placement_passes(self.scene)
        exp = self.golden["spawn_override"]
        self.assertEqual([spawn[0][0], spawn[0][1]], exp["pos"])
        self.assertEqual(spawn[1], exp["facing"])

    def test_catalog_reapplication_is_noop(self):
        """The golden scene was already catalog-applied pre-refactor; a
        second application must change nothing (idempotency, spec D-3)."""
        scene_dict = json.loads(json.dumps(self.golden["scene"]))
        out, notes = apply_catalog(scene_dict)
        self.assertEqual(notes, [])
        self.assertEqual(out, self.golden["scene"])


class Phase11InvariantTests(unittest.TestCase):
    """R-8/R-9: enforced per-type invariants, driven by the rule records.

    The 2026-11-19 19:22 live run (v11 prompt) emitted a door with
    mount.height 1.2 and scale (2.5, 1.0, 0.1) — the removed prose had
    been the only enforcement. These tests pin the code replacement.
    """

    @staticmethod
    def _obj(oid, otype, scale, height=None):
        o = {
            "id": oid, "name": oid, "type": otype,
            "position": {"x": 0.0, "y": 0.0, "z": 3.0},
            "rotation_deg": {"x": 0, "y": 0, "z": 0},
            "scale": dict(scale),
            "collision": "box", "kind": "primitive", "primitive": "CubeMesh",
            "mount": {"anchor": "wall_south", "relation": "embedded",
                      "offset_along": 0.0,
                      "height": 0.0 if height is None else height},
        }
        return o

    def _run(self, obj):
        out, notes = apply_catalog({"rooms": [{"objects": [obj]}]})
        return out["rooms"][0]["objects"][0], notes

    def test_live_door_regression_fixed(self):
        """The exact emitted values from the 19:22 live run."""
        obj, notes = self._run(self._obj(
            "door_main_001", "door",
            {"x": 2.5, "y": 1.0, "z": 0.1}, height=1.2))
        self.assertEqual(obj["mount"]["height"], 0.0)
        self.assertTrue(any("floor-reaching height forced to 0" in n for n in notes))
        # hwd order: height gets the largest axis -> 2.5 tall, 1.0 wide
        self.assertEqual(obj["scale"]["y"], 2.5)
        self.assertEqual(obj["scale"]["x"], 1.0)
        self.assertEqual(obj["scale"]["z"], 0.1)

    def test_sconce_height_and_pancake_clamped(self):
        obj, notes = self._run(self._obj(
            "sconce_1", "sconce", {"x": 1.2, "y": 0.2, "z": 0.2}, height=1.6))
        self.assertEqual(obj["mount"]["height"], 1.8)
        # hwd order: the 1.2 pancake axis becomes the HEIGHT and clamps
        # into the record's h range — the sconce is tall, not wide
        self.assertEqual(obj["scale"]["y"], 1.0)
        self.assertEqual(obj["scale"]["x"], 0.2)
        self.assertTrue(any("mount height clamped 1.6 -> 1.8" in n for n in notes))
        self.assertTrue(any("scale.y clamped 1.20 -> 1.00" in n for n in notes))

    def test_window_thickness_vs_embedded_clamp(self):
        """The rules' depth ceiling must not fight the embedded clamp."""
        obj, notes = self._run(self._obj(
            "big_window", "window", {"x": 1.8, "y": 1.5, "z": 0.8}, height=1.2))
        self.assertEqual(obj["scale"]["z"], EMBEDDED_THICKNESS_MAX)
        self.assertTrue(any("thickness clamped" in n for n in notes))

    def test_in_range_values_untouched(self):
        out, notes = apply_catalog(
            {"rooms": [{"objects": [
                self._obj("ok_door", "door",
                          {"x": 1.2, "y": 2.4, "z": 0.15}, height=0.0),
                self._obj("ok_sconce", "sconce",
                          {"x": 0.3, "y": 0.6, "z": 0.1}, height=1.9),
            ]}]})
        self.assertEqual(notes, [])
        door = out["rooms"][0]["objects"][0]
        self.assertEqual(door["scale"], {"x": 1.2, "y": 2.4, "z": 0.15})
        self.assertEqual(door["mount"]["height"], 0.0)

    def test_offset_along_clamped_to_wall_bounds(self):
        """The 20:36 v1 run: window at offset 4.0 on a 7.5 m wall — 1.25 m
        outside the boundary. apply_catalog now clamps into the wall."""
        scene = {"rooms": [{
            "size": {"x": 15.0, "y": 4.5, "z": 7.5},
            "objects": [self._obj("window_north_right", "window",
                                  {"x": 2.0, "y": 0.8, "z": 0.1}, height=1.2)],
        }]}
        scene["rooms"][0]["objects"][0]["mount"]["anchor"] = "wall_west"
        scene["rooms"][0]["objects"][0]["mount"]["offset_along"] = 4.0
        out, notes = apply_catalog(scene)
        obj = out["rooms"][0]["objects"][0]
        # west wall is 7.5 m: limit = 3.75 - 1.0 - 0.05 = 2.7
        self.assertEqual(obj["mount"]["offset_along"], 2.7)
        self.assertTrue(any("offset_along clamped" in n for n in notes))

    def test_clamps_are_idempotent(self):
        obj, _ = self._run(self._obj(
            "door_main_001", "door",
            {"x": 2.5, "y": 1.0, "z": 0.1}, height=1.2))
        again, notes = self._run(obj)
        self.assertEqual(notes, [])
        self.assertEqual(again, obj)


if __name__ == "__main__":
    unittest.main()



