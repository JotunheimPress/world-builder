"""WB-036 R-3 tests — deterministic geometry checkers.

Offline. Every checker gets a passing and a failing fixture (R-3.3);
tolerances are pinned (R-3.2); the Wizard's Study findings (missing
tapestry, extra door, oversized room, stacked braziers) are the anchors.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine.claim_checks import (  # noqa: E402
    CORNER_TOL,
    DEFAULT_SIZE_TOL,
    FT_PER_M,
    RELATIVE_TOL,
    WALL_POS_TOL,
    CheckResult,
    check_claim,
    check_claims,
)
from models.claims import Claim  # noqa: E402


def _obj(oid, otype, x, z, sx=0.5, sz=0.5, name=None, mount=None):
    return {"id": oid, "type": otype, "name": name or oid,
            "position": {"x": x, "y": 0.0, "z": z},
            "scale": {"x": sx, "y": 1.0, "z": sz},
            **({"mount": mount} if mount else {})}


def _study_scene():
    """Study-like resolved scene: 10.5 m square (34.5 ft), door+window
    north, fireplace south, rug center with table+chair west of it."""
    return {"rooms": [{
        "size": {"x": 10.5, "y": 3.0, "z": 10.5},
        "objects": [
            _obj("door_01", "door", 0.0, -5.25, sx=0.9,
                 mount={"anchor": "wall_north", "offset_along": 0.0}),
            _obj("window_01", "window", -2.75, -5.25, sx=1.2,
                 mount={"anchor": "wall_north", "offset_along": -2.75}),
            _obj("fireplace_01", "fireplace", 0.0, 5.0, sx=1.6,
                 mount={"anchor": "wall_south", "offset_along": 0.0}),
            _obj("painting_01", "painting", 5.2, 0.0,
                 mount={"anchor": "wall_east", "offset_along": 0.0}),
            _obj("rug_01", "rug", 1.5, 0.25, sx=3.0, sz=2.9),
            _obj("table_01", "table", -2.75, 0.25, sx=1.8, sz=0.9),
            _obj("chair_01", "chair", -1.25, 0.25),
            _obj("torch_01", "torch", 0.0, -5.15,
                 mount={"anchor": "wall_north", "offset_along": 0.0}),
        ],
    }]}


def _claim(**kw):
    base = {"subject": "chair", "fragment": "x"}
    base.update(kw)
    return Claim.model_validate(base)


class WallPlacementTests(unittest.TestCase):
    def test_window_on_north_passes(self):
        r = check_claim(_claim(type="wall_placement", subject="window",
                               wall="wall_north"), _study_scene())
        self.assertTrue(r.passed, r.observed)

    def test_tapestry_on_south_fails_when_absent(self):
        r = check_claim(_claim(type="wall_placement", subject="tapestry",
                               wall="wall_south"), _study_scene())
        self.assertFalse(r.passed)  # no tapestry at all

    def test_wrong_wall_fails(self):
        r = check_claim(_claim(type="wall_placement", subject="window",
                               wall="wall_east"), _study_scene())
        self.assertFalse(r.passed, r.observed)

    def test_position_fallback_without_mount(self):
        scene = _study_scene()
        scene["rooms"][0]["objects"][1].pop("mount")  # window loses mount
        r = check_claim(_claim(type="wall_placement", subject="window",
                               wall="wall_north"), scene)
        self.assertTrue(r.passed, r.observed)  # position still on the face


class AbsenceTests(unittest.TestCase):
    def test_no_door_passes(self):
        scene = _study_scene()
        scene["rooms"][0]["objects"] = [
            o for o in scene["rooms"][0]["objects"] if o["type"] != "door"]
        r = check_claim(_claim(type="absence", subject="door"), scene)
        self.assertTrue(r.passed)

    def test_door_present_fails(self):
        """The Wizard's Study bug: 'no apparent door' but the solver added
        one."""
        r = check_claim(_claim(type="absence", subject="door"),
                        _study_scene())
        self.assertFalse(r.passed, r.observed)


class PresenceCountTests(unittest.TestCase):
    def test_presence_pass_and_fail(self):
        self.assertTrue(check_claim(_claim(type="presence", subject="rug"),
                                    _study_scene()).passed)
        self.assertFalse(check_claim(_claim(type="presence",
                                            subject="tapestry"),
                                     _study_scene()).passed)

    def test_count_shortfall_fails(self):
        r = check_claim(_claim(type="count", subject="torch", count=3),
                        _study_scene())
        self.assertFalse(r.passed, r.observed)  # only one torch

    def test_count_met_passes(self):
        scene = _study_scene()
        objs = scene["rooms"][0]["objects"]
        for i in (2, 3):
            objs.append(_obj(f"torch_{i:02d}", "torch", -4.0 + i, -5.15))
        r = check_claim(_claim(type="count", subject="torch", count=3),
                        scene)
        self.assertTrue(r.passed, r.observed)


class CornerTests(unittest.TestCase):
    def test_corner_braziers_distinct_pass(self):
        scene = _study_scene()
        objs = scene["rooms"][0]["objects"]
        objs[7] = _obj("torch_01", "torch", 4.9, -4.9)   # northeast
        objs += [_obj("torch_02", "torch", -4.9, -4.9),  # northwest
                 _obj("torch_03", "torch", 4.9, 4.9)]    # southeast
        r = check_claim(_claim(type="corner_placement", subject="torch",
                               count=3, corner="any"), scene)
        self.assertTrue(r.passed, r.observed)

    def test_stacked_braziers_fail(self):
        """The Wizard's Study bug: three braziers at ONE point."""
        scene = _study_scene()
        objs = scene["rooms"][0]["objects"]
        objs[7] = _obj("torch_01", "torch", 0.0, -5.15)
        objs += [_obj("torch_02", "torch", 0.1, -5.15),
                 _obj("torch_03", "torch", -0.1, -5.15)]
        r = check_claim(_claim(type="corner_placement", subject="torch",
                               count=3, corner="any"), scene)
        self.assertFalse(r.passed, r.observed)

    def test_named_corner(self):
        scene = _study_scene()
        scene["rooms"][0]["objects"][7] = _obj("torch_01", "torch", 4.9, 4.9)
        r = check_claim(_claim(type="corner_placement", subject="torch",
                               corner="southeast"), scene)
        self.assertTrue(r.passed, r.observed)
        r = check_claim(_claim(type="corner_placement", subject="torch",
                               corner="northwest"), scene)
        self.assertFalse(r.passed, r.observed)


class ContainmentRelativeTests(unittest.TestCase):
    def test_chair_not_on_rug_fails(self):
        """The study run: the chair sat WEST of the rug, not on it."""
        r = check_claim(_claim(type="center_containment", subject="chair",
                               surface="rug"), _study_scene())
        self.assertFalse(r.passed, r.observed)

    def test_chair_on_rug_passes(self):
        scene = _study_scene()
        for o in scene["rooms"][0]["objects"]:
            if o["id"] == "chair_01":
                o["position"] = {"x": 1.5, "y": 0.0, "z": 0.25}
        r = check_claim(_claim(type="center_containment", subject="chair",
                               surface="rug"), scene)
        self.assertTrue(r.passed, r.observed)

    def test_missing_surface_fails(self):
        r = check_claim(_claim(type="center_containment", subject="chair",
                               surface="tarp"), _study_scene())
        self.assertFalse(r.passed)

    def test_relative_to_distance(self):
        r = check_claim(_claim(type="relative_to", subject="table",
                               surface="chair"), _study_scene())
        self.assertTrue(r.passed, r.observed)  # table within 1.5 m of chair
        scene = _study_scene()
        for o in scene["rooms"][0]["objects"]:
            if o["id"] == "table_01":
                o["position"] = {"x": 4.0, "y": 0.0, "z": 4.0}
        r = check_claim(_claim(type="relative_to", subject="table",
                               surface="chair"), scene)
        self.assertFalse(r.passed, r.observed)


class SizeToleranceTests(unittest.TestCase):
    def test_oversized_room_fails(self):
        """The study run: 34.5 ft square vs a prompted 20x20."""
        r = check_claim(_claim(type="size_tolerance", subject="room",
                               tolerance=0.2, size_a_ft=20.0,
                               size_b_ft=20.0), _study_scene())
        self.assertFalse(r.passed, r.observed)

    def test_matching_room_passes(self):
        scene = {"rooms": [{"size": {"x": 6.1, "y": 3.0, "z": 6.1},
                            "objects": []}]}  # ~20 ft
        r = check_claim(_claim(type="size_tolerance", subject="room",
                               tolerance=0.2, size_a_ft=20.0,
                               size_b_ft=20.0), scene)
        self.assertTrue(r.passed, r.observed)

    def test_default_tolerance_constant(self):
        self.assertEqual(DEFAULT_SIZE_TOL, 0.2)


class MatchingTests(unittest.TestCase):
    def test_head_noun_match(self):
        """'reading_chair' matches the chair object (head noun)."""
        r = check_claim(_claim(type="presence", subject="reading_chair"),
                        _study_scene())
        self.assertTrue(r.passed, r.observed)

    def test_records_alias_resolution(self):
        class Rec:
            aliases = ["brazier"]

        scene = _study_scene()
        scene["rooms"][0]["objects"][7] = _obj("torch_01", "torch", 0.0,
                                               -5.15)
        r = check_claim(_claim(type="presence", subject="brazier"),
                        scene, {"torch": Rec()})
        self.assertTrue(r.passed, r.observed)


class BatchTests(unittest.TestCase):
    def test_check_claims_batch(self):
        claims = [_claim(type="presence", subject="rug"),
                  _claim(type="absence", subject="door")]
        results = check_claims(claims, _study_scene())
        self.assertEqual(len(results), 2)
        self.assertTrue(results[0].passed)
        self.assertFalse(results[1].passed)

    def test_tolerances_pinned(self):
        self.assertEqual(WALL_POS_TOL, 0.6)
        self.assertEqual(CORNER_TOL, 1.5)
        self.assertEqual(RELATIVE_TOL, 1.5)
        self.assertAlmostEqual(FT_PER_M, 3.28084)


if __name__ == "__main__":
    unittest.main(verbosity=2)
