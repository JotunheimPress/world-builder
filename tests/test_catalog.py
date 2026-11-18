"""Catalog tests (WB-025 phase 1, spec R-6 / A-1).

Covers registry invariants and the apply_catalog precedence chain:
fill-omitted, override-wins, malformed-type fallback, thickness clamp,
canonical reorder, idempotency, and input non-mutation.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import get_args

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine.catalog import (  # noqa: E402
    CATALOG,
    EMBEDDED_THICKNESS_MAX,
    CatalogEntry,
    apply_catalog,
    catalog_api,
)
from godot_builder.build import EMBEDDED_THICKNESS_MAX as BUILD_EMBED_MAX  # noqa: E402
from models.schema import MountSpec, SceneObject  # noqa: E402

_VALID_RELATIONS = get_args(MountSpec.model_fields["relation"].annotation)
_VALID_COLLISION = get_args(SceneObject.model_fields["collision"].annotation)


def _obj(oid: str, otype: str | None = None, **over) -> dict:
    obj = {
        "id": oid,
        "name": oid.replace("_", " ").title(),
        "kind": "primitive",
        "primitive": "CubeMesh",
        "position": {"x": 0.0, "y": 0.0, "z": 0.0},
        "rotation_deg": {"x": 0.0, "y": 0.0, "z": 0.0},
        "scale": {"x": 1.0, "y": 1.0, "z": 1.0},
        "collision": "box",
    }
    if otype is not None:
        obj["type"] = otype
    obj.update(over)
    return obj


def _scene(objects: list[dict]) -> dict:
    return {
        "schema_version": "1",
        "name": "Catalog Test",
        "description": "test scene",
        "rooms": [{
            "id": "room_test",
            "name": "Test Room",
            "size": {"x": 12.0, "y": 5.0, "z": 6.0},
            "objects": objects,
            "lights": [],
            "navmesh_hint": {"floor_y": 0.0, "walkable_area": "full_floor"},
        }],
        "player_spawn": {
            "position": {"x": 0.0, "y": 0.0, "z": 0.0}, "facing_deg": 0.0
        },
    }


class TestRegistry(unittest.TestCase):
    """Spec R-1: registry shape and invariant sanity."""

    def test_expected_vocabulary_present(self) -> None:
        expected = {
            "door", "window", "sconce", "torch", "painting", "mirror",
            "chandelier", "fireplace", "table", "round_table", "chair",
            "bench", "shelf", "rug", "barrel", "crate", "plant",
        }
        self.assertEqual(set(CATALOG), expected)

    def test_entry_keys_match_type(self) -> None:
        for key, entry in CATALOG.items():
            self.assertEqual(key, entry.type)

    def test_default_mount_pairs_valid(self) -> None:
        # Mirror of MountSpec's anchor/relation pairing rule
        pairs = {
            "wall_north": ("embedded", "adjacent"),
            "wall_south": ("embedded", "adjacent"),
            "wall_east": ("embedded", "adjacent"),
            "wall_west": ("embedded", "adjacent"),
            "floor": ("on",),
            "ceiling": ("hanging",),
        }
        for entry in CATALOG.values():
            if entry.default_mount is None:
                continue
            anchor, relation, height = entry.default_mount
            self.assertIn(anchor, pairs, entry.type)
            self.assertIn(relation, pairs[anchor], entry.type)
            self.assertGreaterEqual(height, 0.0, entry.type)

    def test_collisions_are_schema_valid(self) -> None:
        for entry in CATALOG.values():
            self.assertIn(entry.collision, _VALID_COLLISION, entry.type)

    def test_thickness_constant_matches_builder(self) -> None:
        self.assertEqual(EMBEDDED_THICKNESS_MAX, BUILD_EMBED_MAX)

    def test_catalog_api_json_safe(self) -> None:
        api = catalog_api()
        self.assertEqual(set(api), set(CATALOG))
        win = api["window"]
        self.assertEqual(win["default_scale"], [1.8, 1.5, 0.15])
        self.assertEqual(win["default_mount"], ["wall_north", "embedded", 1.0])
        self.assertTrue(api["door"]["apron"])


class TestApplyCatalog(unittest.TestCase):
    """Spec R-2: fills, overrides, fallbacks, corrections, idempotency."""

    def test_fill_omitted_mount_and_clearance(self) -> None:
        scene = _scene([_obj("main_door", "door")])
        out, notes = apply_catalog(scene)
        obj = out["rooms"][0]["objects"][0]
        self.assertEqual(
            obj["mount"],
            {"anchor": "wall_north", "relation": "embedded",
             "offset_along": 0.0, "height": 0.0},
        )
        self.assertTrue(any("mount filled" in n for n in notes))

    def test_clearance_filled_only_when_non_default(self) -> None:
        out, notes = apply_catalog(_scene([_obj("t1", "table")]))
        self.assertEqual(out["rooms"][0]["objects"][0]["clearance"], 0.1)
        self.assertTrue(any("clearance filled" in n for n in notes))
        # door has default 0.05 — no fill, no note
        out2, notes2 = apply_catalog(_scene([_obj("d1", "door")]))
        self.assertNotIn("clearance", out2["rooms"][0]["objects"][0])
        self.assertFalse(any("clearance" in n for n in notes2))

    def test_present_values_never_overwritten(self) -> None:
        # user/LLM override wins: explicit mount + clearance survive
        own = {"anchor": "wall_east", "relation": "embedded",
               "offset_along": 2.0, "height": 0.0}
        out, notes = apply_catalog(_scene([
            _obj("side_door", "door", mount=own, clearance=0.3),
        ]))
        obj = out["rooms"][0]["objects"][0]
        self.assertEqual(obj["mount"], own)
        self.assertEqual(obj["clearance"], 0.3)
        self.assertFalse(any("filled" in n for n in notes))

    def test_unknown_and_malformed_types_untouched(self) -> None:
        objs = [
            _obj("wizard_hat", "wizard_hat"),      # unknown word
            _obj("bad_case", "Door"),              # malformed (capitalized)
            _obj("no_type"),                       # no type at all
        ]
        out, notes = apply_catalog(_scene(objs))
        for obj in out["rooms"][0]["objects"]:
            self.assertNotIn("mount", obj)
            self.assertNotIn("clearance", obj)
        self.assertEqual(notes, [])

    def test_embedded_thickness_clamped(self) -> None:
        out, notes = apply_catalog(_scene([
            _obj("big_window", "window", scale={"x": 1.8, "y": 1.5, "z": 0.8}),
        ]))
        obj = out["rooms"][0]["objects"][0]
        self.assertEqual(obj["scale"]["z"], EMBEDDED_THICKNESS_MAX)
        self.assertTrue(any("thickness clamped" in n for n in notes))

    def test_canonical_reorder_wall_mounts(self) -> None:
        # LLM emitted sliver orientation: thin axis NOT on z
        out, notes = apply_catalog(_scene([
            _obj("win", "window", scale={"x": 0.15, "y": 1.8, "z": 1.5}),
        ]))
        obj = out["rooms"][0]["objects"][0]
        self.assertEqual(
            (obj["scale"]["x"], obj["scale"]["y"], obj["scale"]["z"]),
            (1.8, 1.5, 0.15),
        )
        self.assertTrue(any("reordered" in n for n in notes))

    def test_floor_mounts_not_reordered(self) -> None:
        # fireplace is floor-mounted: scale orientation is its own business
        scale = {"x": 0.8, "y": 1.6, "z": 2.4}
        out, notes = apply_catalog(_scene([_obj("fp", "fireplace", scale=scale)]))
        self.assertEqual(out["rooms"][0]["objects"][0]["scale"], scale)
        self.assertFalse(any("reordered" in n for n in notes))

    def test_reorder_uses_default_mount_when_absent(self) -> None:
        # unmounted window: the fill provides a wall mount, so the
        # canonical reorder still applies
        out, notes = apply_catalog(_scene([
            _obj("win2", "window", scale={"x": 0.15, "y": 1.8, "z": 1.5}),
        ]))
        obj = out["rooms"][0]["objects"][0]
        self.assertEqual(obj["scale"]["z"], 0.15)

    def test_idempotent_second_apply_is_noop(self) -> None:
        scene = _scene([
            _obj("win", "window", scale={"x": 0.15, "y": 1.8, "z": 1.5}),
            _obj("t1", "table"),
            _obj("hat", "wizard_hat"),
        ])
        once, notes1 = apply_catalog(scene)
        twice, notes2 = apply_catalog(once)
        self.assertEqual(once, twice)
        self.assertEqual(notes2, [])
        self.assertTrue(notes1)  # the first pass actually did something

    def test_input_scene_not_mutated(self) -> None:
        scene = _scene([_obj("win", "window", scale={"x": 0.15, "y": 1.8, "z": 1.5})])
        before = dict(scene["rooms"][0]["objects"][0]["scale"])
        apply_catalog(scene)
        self.assertEqual(scene["rooms"][0]["objects"][0]["scale"], before)

    def test_malformed_scale_ignored(self) -> None:
        out, notes = apply_catalog(_scene([
            _obj("win3", "window", scale={"x": "wide", "y": 1.0, "z": 0.2}),
        ]))
        self.assertEqual(out["rooms"][0]["objects"][0]["scale"]["x"], "wide")
        self.assertFalse(any("reordered" in n for n in notes))

    def test_entries_are_immutable(self) -> None:
        entry = CATALOG["door"]
        with self.assertRaises(Exception):
            entry.clearance = 9.9  # type: ignore[misc]
        self.assertIsInstance(entry, CatalogEntry)


if __name__ == "__main__":
    unittest.main()

