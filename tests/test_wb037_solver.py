"""WB-037 tests (spec R-5): flank span registration, surplus spreading,
and the post-solve wall distribution invariant. No LLM is contacted."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine.catalog import CATALOG  # noqa: E402
from engine.solver import (  # noqa: E402
    SolverError, TANGENT_GAP, _enforce_distribution, _wall_spans,
    _wall_violation_ids, solve_intent,
)
from models.intent import IntentOutput  # noqa: E402


def _intent(items, pairs=None) -> IntentOutput:
    return IntentOutput.model_validate({
        "archetype": "wizard_study",
        "room": {"x": 12.0, "y": 4.0, "z": 9.0},
        "items": items, "pairs": pairs or [], "style": [],
    })


DOOR_N = {"type": "door", "count": 1, "place": "wall_north", "note": None}
TORCH_N = {"type": "torch", "place": "wall_north", "note": None}
FLANK_TORCH_DOOR = [{"kind": "flank", "a": "torch", "b": "door"}]


def _torch_offsets(res) -> list[float]:
    return [o["mount"]["offset_along"]
            for o in res.scene_dict["rooms"][0]["objects"]
            if o["type"] == "torch"]


class FlankDistributionTests(unittest.TestCase):
    """R-5.1/R-5.2: the Wizard's Study repro, offline."""

    def test_three_single_torch_items_spread_distinct(self):
        """R-5.1: door + window + sconce + mirror + 3x count-1 torch + a
        flank torch->door pair => three DISTINCT offsets (was: all at 1.2)."""
        res = solve_intent(_intent(
            [DOOR_N,
             {"type": "window", "count": 1, "place": "wall_north", "note": None},
             {"type": "sconce", "count": 1, "place": "wall_north", "note": None},
             {"type": "mirror", "count": 1, "place": "wall_north", "note": None},
             dict(TORCH_N, count=1), dict(TORCH_N, count=1),
             dict(TORCH_N, count=1)],
            FLANK_TORCH_DOOR))
        offs = _torch_offsets(res)
        self.assertEqual(len(offs), 3)
        self.assertEqual(len(set(offs)), 3, f"stacked torch offsets: {offs}")
        self.assertEqual(res.needs_placement, [])

    def test_count3_with_flank_pair_loses_nothing(self):
        """R-2.1/R-2.2: the pair fixes ONE unit; the rest spread or defer -
        never silently vanish (was: 1 placed, 2 gone, no warning)."""
        res = solve_intent(_intent(
            [DOOR_N, dict(TORCH_N, count=3)], FLANK_TORCH_DOOR))
        offs = _torch_offsets(res)
        self.assertEqual(len(offs), 3, "count-3 torch lost units")
        self.assertEqual(len(set(offs)), 3)
        # exactly one unit sits at a flank offset of the door
        door = next(o for o in res.scene_dict["rooms"][0]["objects"]
                    if o["type"] == "door")
        flank = (CATALOG["door"].default_scale[0] / 2
                 + CATALOG["torch"].default_scale[0] / 2 + TANGENT_GAP)
        flanked = [o for o in offs
                   if abs(abs(o - door["mount"]["offset_along"]) - flank) < 1e-6]
        self.assertEqual(len(flanked), 1)
        self.assertEqual(res.needs_placement, [])

    def test_solve_is_deterministic(self):
        """R-4.1: same intent + catalog => identical scene."""
        a = solve_intent(_intent([DOOR_N, dict(TORCH_N, count=3)],
                                 FLANK_TORCH_DOOR))
        b = solve_intent(_intent([DOOR_N, dict(TORCH_N, count=3)],
                                 FLANK_TORCH_DOOR))
        self.assertEqual(a.scene_dict, b.scene_dict)


def _wall_obj(oid, otype, off, wall="wall_north") -> dict:
    return {"id": oid, "type": otype,
            "position": {"x": off, "y": 0.0, "z": -4.5},
            "mount": {"anchor": wall, "relation": "adjacent",
                      "offset_along": off, "height": 1.9}}


class InvariantTests(unittest.TestCase):
    """R-5.3: the invariant check + fix-up, unit level."""

    def test_wall_spans_are_raw(self):
        """Spans derive from placed objects, uninflated (callers apply the
        TANGENT_GAP separation / apron margins themselves)."""
        objs = [_wall_obj("torch_01", "torch", 1.0)]
        lo, hi, oid = _wall_spans(objs)["wall_north"][0]
        half = CATALOG["torch"].default_scale[0] / 2
        self.assertAlmostEqual(lo, 1.0 - half)
        self.assertAlmostEqual(hi, 1.0 + half)
        self.assertEqual(oid, "torch_01")

    def test_overlapping_fixtures_trigger_fixup(self):
        objs = [_wall_obj("torch_01", "torch", 1.0),
                _wall_obj("torch_02", "torch", 1.0)]
        # deterministic victim: the lexicographically larger id
        self.assertEqual(_wall_violation_ids(objs),
                         {"wall_north": ["torch_02"]})
        warnings: list[str] = []
        _enforce_distribution(objs, [], (12.0, 4.0, 9.0), warnings)
        self.assertEqual(_wall_violation_ids(objs), {})
        offs = {o["id"]: o["mount"]["offset_along"] for o in objs}
        self.assertNotEqual(offs["torch_01"], offs["torch_02"])
        self.assertTrue(any("fix-up" in w for w in warnings))

    def test_apron_intrusion_detected(self):
        """A fixture whose RAW span enters the door apron (off +/- w/2 + 0.3)
        is a violation; a proper flank placement (raw gap = TANGENT_GAP) is
        not - the apron inflation must not double-count."""
        door_w = CATALOG["door"].default_scale[0]
        torch_w = CATALOG["torch"].default_scale[0]
        clean = [_wall_obj("door_01", "door", 0.0),
                 _wall_obj("torch_01", "torch",
                           door_w / 2 + torch_w / 2 + TANGENT_GAP)]
        self.assertEqual(_wall_violation_ids(clean), {})
        intruder = [_wall_obj("door_01", "door", 0.0),
                    _wall_obj("torch_01", "torch",
                              door_w / 2 + torch_w / 2 + TANGENT_GAP - 0.1)]
        self.assertEqual(_wall_violation_ids(intruder),
                         {"wall_north": ["torch_01"]})

    def test_unsatisfiable_raises_solver_error(self):
        """R-3.3: when no free span can hold the violator anywhere on its
        wall, the solve fails loudly instead of shipping a stacked scene."""
        # six doors inflate to cover wall_north's usable range except 0.1 m
        # slivers; a torch stacked into a door span has nowhere to go
        objs = [_wall_obj(f"door_{i:02d}", "door", off)
                for i, off in enumerate((-4.5, -2.7, -0.9, 0.9, 2.7, 4.5),
                                        start=1)]
        objs.append(_wall_obj("torch_01", "torch", 0.0))
        with self.assertRaises(SolverError):
            _enforce_distribution(objs, [], (12.0, 4.0, 9.0), [])


if __name__ == "__main__":
    unittest.main()

