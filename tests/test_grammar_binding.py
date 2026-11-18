"""Mechanical binding checks: static GBNF text vs Pydantic models.

The grammar (engine/grammar.py) is hand-written and reviewed by eye
(clinerules 'Grammar Files' directive). This suite is the enforcement
that grammar and schema never drift: enum values, object keys, mount
fields, and cardinality caps in the static text are compared against
models/schema.py. No runtime generation anywhere.

Also carries the WB-022 MountSpec validation tests (anchor/relation
pairing) since they bind the same contract.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path
from typing import get_args

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine.grammar import SCENE_GBNF, get_grammar  # noqa: E402
from models.schema import (  # noqa: E402
    MAX_LIGHTS,
    MAX_OBJECTS,
    Light,
    MountSpec,
    NavmeshHint,
    PrimitiveKind,
    Room,
    SceneObject,
)

_ENUM_RULES = {
    "primitiveKind": get_args(PrimitiveKind),
    "anchorKind": get_args(MountSpec.model_fields["anchor"].annotation),
    "relationKind": get_args(MountSpec.model_fields["relation"].annotation),
    "lightKind": get_args(Light.model_fields["kind"].annotation),
    "collisionKind": get_args(SceneObject.model_fields["collision"].annotation),
    "walkable": get_args(NavmeshHint.model_fields["walkable_area"].annotation),
}

# association is `Literal[...] | None` — unwrap to the Literal member
_assoc_ann = SceneObject.model_fields["association"].annotation
_assoc_lit = next(a for a in get_args(_assoc_ann) if get_args(a))
_ENUM_RULES["assocKind"] = get_args(_assoc_lit)


def _rule(name: str) -> str:
    """Return the single rule line for `name` from the static grammar."""
    hits = [ln for ln in SCENE_GBNF.splitlines() if ln.startswith(f"{name} ::=")]
    assert len(hits) == 1, f"rule {name}: expected exactly 1 line, got {len(hits)}"
    return hits[0]


def _literals(line: str) -> set[str]:
    """All quoted string literals in a rule line."""
    return set(re.findall(r'"([^"]*)"', line))


class TestGrammarProven(unittest.TestCase):
    """The hand-written text still passes grammar.py's own trap guards."""

    def test_get_grammar_proves_clean(self) -> None:
        # raises AssertionError on any KoboldCPP trap pattern
        get_grammar()

    def test_new_rules_underscore_free(self) -> None:
        for name in ("mount", "anchorKind", "relationKind"):
            self.assertIn(f"{name} ::=", SCENE_GBNF)


class TestEnumBinding(unittest.TestCase):
    """Every enum rule's quoted values == the schema's Literal args."""

    def test_enum_rules_match_schema(self) -> None:
        for rule_name, expected in _ENUM_RULES.items():
            values = {v for v in _literals(_rule(rule_name)) if len(v) > 1}
            self.assertEqual(
                values,
                set(expected),
                f"grammar rule {rule_name} does not match schema Literal",
            )


class TestKeyBinding(unittest.TestCase):
    """Object keys required by the schema appear in the grammar rules."""

    def test_scene_object_keys(self) -> None:
        line = _rule("sceneObject")
        for field in SceneObject.model_fields:
            self.assertIn(f'q "{field}" q', line, f"missing key: {field}")

    def test_mount_is_optional_group_on_both_alternatives(self) -> None:
        line = _rule("sceneObject")
        # primitive and custom_model alternatives both end in the optional
        # mount + clearance + type groups (WB-022: custom models can be
        # wall-mounted and solid furniture can declare clearance too;
        # WB-025: both can carry the catalog `type` tag, last)
        tail = ('( "," q "mount" q ":" mount )? ( "," q "clearance" q ":" number )?'
                ' ( "," q "type" q ":" id )? "}"')
        self.assertEqual(line.count('q "mount" q'), 2)
        self.assertEqual(line.count('q "clearance" q'), 2)
        self.assertEqual(line.count('q "type" q'), 2)
        self.assertEqual(line.count(tail), 2)

    def test_scene_object_type_optional_and_ungenerated(self) -> None:
        """WB-025 R-3: `type` is an optional group on both alternatives and
        deliberately NOT an enum — unknown types must reach the catalog
        layer to exercise the fallback path."""
        line = _rule("sceneObject")
        self.assertEqual(line.count('( "," q "type" q ":" id )?'), 2)
        self.assertNotIn("typeKind", SCENE_GBNF)

    def test_mount_rule_keys(self) -> None:
        line = _rule("mount")
        for field in MountSpec.model_fields:
            self.assertIn(f'q "{field}" q', line, f"missing key: {field}")

    def test_light_keys(self) -> None:
        """Amendment 3 (R-A3): Light's fields bind to the light rule."""
        line = _rule("light")
        for field in Light.model_fields:
            self.assertIn(f'q "{field}" q', line, f"missing key: {field}")
        # both optional groups present, parent_id before mount
        self.assertIn('( "," q "parent_id" q ":" id )?', line)
        self.assertIn('( "," q "mount" q ":" mount )?', line)
        self.assertLess(
            line.index("parent_id"), line.index("mount"),
            "grammar field order must match schema declaration order",
        )

    def test_cardinality_caps(self) -> None:
        # objects: at least ONE required (empty scene = degenerate
        # generation, repair-round trigger — schema Room validator agrees)
        self.assertIn('"[" sceneObject ("," sceneObject){0,23} "]"',
                      _rule("objectsArray"))
        self.assertNotIn('objectsArray ::= "[" (', _rule("objectsArray"))
        self.assertIn(f"{{0,{MAX_OBJECTS - 1}}}", _rule("objectsArray"))
        self.assertIn(f"{{0,{MAX_LIGHTS - 1}}}", _rule("lightsArray"))


class TestMountSpecValidation(unittest.TestCase):
    """anchor/relation pairing (WB-022 D-2) enforced by the model."""

    def _mount(self, anchor: str, relation: str) -> MountSpec:
        return MountSpec(anchor=anchor, relation=relation)  # type: ignore[arg-type]

    def test_valid_pairings(self) -> None:
        self._mount("wall_north", "embedded")
        self._mount("wall_south", "adjacent")
        self._mount("wall_east", "embedded")
        self._mount("wall_west", "adjacent")
        self._mount("floor", "on")
        self._mount("ceiling", "hanging")

    def test_invalid_pairings_rejected(self) -> None:
        bad = [
            ("floor", "embedded"),
            ("floor", "hanging"),
            ("ceiling", "on"),
            ("ceiling", "adjacent"),
            ("wall_north", "on"),
            ("wall_west", "hanging"),
        ]
        for anchor, relation in bad:
            with self.assertRaises(ValueError):
                self._mount(anchor, relation)

    def test_defaults_and_bounds(self) -> None:
        m = MountSpec(anchor="wall_east", relation="embedded")  # type: ignore[arg-type]
        self.assertEqual(m.offset_along, 0.0)
        self.assertEqual(m.height, 0.0)
        with self.assertRaises(ValueError):
            MountSpec(
                anchor="wall_east", relation="embedded",  # type: ignore[arg-type]
                offset_along=1000.0,
            )


class TestSceneObjectMount(unittest.TestCase):
    """SceneObject.mount is optional (D-4 back-compat) and validated."""

    def _base(self, **overrides: object) -> dict:
        payload: dict = {
            "id": "window_test",
            "name": "Test Window",
            "kind": "primitive",
            "primitive": "CubeMesh",
            "position": {"x": 0.0, "y": 2.0, "z": 0.0},
            "rotation_deg": {"x": 0.0, "y": 0.0, "z": 0.0},
            "scale": {"x": 2.0, "y": 1.5, "z": 0.2},
            "collision": "none",
        }
        payload.update(overrides)
        return payload

    def test_mount_absent_defaults_none(self) -> None:
        obj = SceneObject.model_validate(self._base())
        self.assertIsNone(obj.mount)

    def test_mount_present_round_trips(self) -> None:
        raw = self._base(
            mount={"anchor": "wall_west", "relation": "embedded",
                   "offset_along": -2.0, "height": 1.0}
        )
        obj = SceneObject.model_validate(raw)
        assert obj.mount is not None
        self.assertEqual(obj.mount.anchor, "wall_west")
        self.assertEqual(obj.mount.relation, "embedded")
        self.assertEqual(obj.mount.offset_along, -2.0)
        self.assertEqual(obj.mount.height, 1.0)

    def test_mount_rejects_unknown_keys(self) -> None:
        raw = self._base(mount={"anchor": "floor", "relation": "on", "bogus": 1})
        with self.assertRaises(ValueError):
            SceneObject.model_validate(raw)

    def test_mount_rejects_bad_pairing(self) -> None:
        raw = self._base(mount={"anchor": "floor", "relation": "embedded"})
        with self.assertRaises(ValueError):
            SceneObject.model_validate(raw)


class TestAssociationValidation(unittest.TestCase):
    """WB-023 R-1/R-2: ref integrity and pairing enforced by the models."""

    def _obj(self, oid: str, **overrides: object) -> dict:
        payload: dict = {
            "id": oid,
            "name": oid.replace("_", " ").title(),
            "kind": "primitive",
            "primitive": "CubeMesh",
            "position": {"x": 0.0, "y": 0.4, "z": 0.0},
            "rotation_deg": {"x": 0.0, "y": 0.0, "z": 0.0},
            "scale": {"x": 1.0, "y": 0.8, "z": 1.0},
            "collision": "box",
        }
        payload.update(overrides)
        return payload

    def _room(self, objects: list[dict]) -> Room:
        return Room.model_validate(
            {
                "id": "room_test",
                "name": "Test Room",
                "size": {"x": 8.0, "y": 3.0, "z": 8.0},
                "objects": objects,
                "lights": [],
                "navmesh_hint": {
                    "floor_y": 0.0,
                    "walkable_area": "full_floor",
                },
            }
        )

    def test_child_of_earlier_parent_ok(self) -> None:
        room = self._room(
            [
                self._obj("round_table"),
                self._obj(
                    "chair_a",
                    parent_id="round_table",
                    association="furniture_set",
                ),
            ]
        )
        self.assertEqual(room.objects[1].parent_id, "round_table")

    def test_forward_ref_rejected(self) -> None:
        # R-1: parent must be EARLIER in the list
        with self.assertRaises(ValueError):
            self._room(
                [
                    self._obj(
                        "chair_a",
                        parent_id="round_table",
                        association="furniture_set",
                    ),
                    self._obj("round_table"),
                ]
            )

    def test_dangling_ref_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self._room(
                [
                    self._obj(
                        "chair_a",
                        parent_id="ghost_table",
                        association="furniture_set",
                    ),
                ]
            )

    def test_pairing_required(self) -> None:
        # R-2: parent_id and association set together or not at all
        with self.assertRaises(ValueError):
            SceneObject.model_validate(self._obj("x", parent_id="t"))
        with self.assertRaises(ValueError):
            SceneObject.model_validate(
                self._obj("x", association="furniture_set")
            )

    def test_max_distance_requires_parent(self) -> None:
        with self.assertRaises(ValueError):
            SceneObject.model_validate(self._obj("x", max_distance=3.0))

    def test_max_distance_bounds_and_override(self) -> None:
        with self.assertRaises(ValueError):
            SceneObject.model_validate(
                self._obj(
                    "x",
                    parent_id="t",
                    association="furniture_set",
                    max_distance=0.1,
                )
            )
        obj = SceneObject.model_validate(
            self._obj(
                "x",
                parent_id="t",
                association="furniture_set",
                max_distance=2.0,
            )
        )
        self.assertEqual(obj.max_distance, 2.0)

    def test_fields_absent_back_compat(self) -> None:
        obj = SceneObject.model_validate(self._obj("plain"))
        self.assertIsNone(obj.parent_id)
        self.assertIsNone(obj.association)
        self.assertIsNone(obj.max_distance)


if __name__ == "__main__":
    unittest.main()
