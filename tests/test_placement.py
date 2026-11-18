#!/usr/bin/env python3
"""Unit tests for godot_builder/placement.py — the WB-023 Amendment-3
pure placement passes (R-A1 zones, R-A2 wall-tangent, R-A3 light clamp,
R-A4 spawn clearance).

Direct function-level tests; the integration path (passes wired into
build_scene_text) is covered in test_godot_builder.py.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from godot_builder.placement import (  # noqa: E402
    ANGLE_SAMPLES,
    ASSOCIATION_DEFAULT_CAPS,
    SPAWN_CLEARANCE_RADIUS,
    clear_spawn,
    clamp_light_position,
    push_out_xz,
    rotated_half_extents,
    tangent_push_out,
    wall_tangent_place,
    zone_place_child,
    _snap,
)

# room_size tuples are (x, y, z); only [0] and [2] are consulted.


class TestZonePlaceChild(unittest.TestCase):
    """R-A1: donut sampling keeps children near the parent AND legal."""

    PARENT_C = (0.0, 0.0)
    PARENT_H = (1.0, 1.0)  # round table, ~1 m half-diagonal
    CHILD_H = (0.3, 0.3)
    ROOM = (4.0, 2.5, 3.0)  # shell walls at x=+-2, z=+-1.5

    def _place(self, desired, blockers=(), claimed=(), spawn=(99.0, 99.0),
               min_radius=0.05, max_radius=1.5, room=None):
        return zone_place_child(
            desired, self.PARENT_C, self.PARENT_H, self.CHILD_H,
            min_radius, max_radius, room or self.ROOM,
            list(blockers), list(claimed), spawn,
        )

    def test_wall_blocked_candidate_rotates_around_parent(self):
        # Desired slot is inside the north wall (z=-1.4): the wall face
        # forbids it, so the chair must land elsewhere on the donut —
        # still within max_radius of the parent, not overlapping it,
        # and fully inside the shell.
        spot = self._place((0.0, -1.4))
        self.assertIsNotNone(spot)
        x, z = spot
        self.assertLessEqual(math.hypot(x, z), 1.5 + 1e-6)
        # inside shell with child half-extent margin
        self.assertLessEqual(abs(z) + self.CHILD_H[1], 1.5 + 1e-6)
        self.assertLessEqual(abs(x) + self.CHILD_H[0], 2.0 + 1e-6)
        # no parent AABB overlap
        if abs(x) - self.CHILD_H[0] < self.PARENT_H[0] and \
           abs(z) - self.CHILD_H[1] < self.PARENT_H[1]:
            self.fail("candidate overlaps the parent")

    def test_prefers_nearest_feasible_to_desired(self):
        # Desired exactly on a generated candidate (inner edge, +x axis):
        # distance 0 -> must be returned unchanged (intent preserved).
        parent_r = math.hypot(*self.PARENT_H)
        desired = (parent_r + 0.05, 0.0)
        self.assertEqual(self._place(desired), desired)

    def test_claimed_spots_are_respected(self):
        # Occupy the desired slot with an already-placed sibling chair:
        # the new chair must land somewhere else feasible.
        desired = (0.0, 1.25)
        claimed = [((0.0, 1.25), 0.3, 0.3)]
        spot = self._place(desired, claimed=claimed)
        self.assertIsNotNone(spot)
        self.assertNotEqual(spot, desired)

    def test_spawn_footprint_is_excluded(self):
        # A candidate that would cover the player spawn is infeasible.
        spawn = (0.0, 1.45)
        blockers = [((0.0, 1.25), 0.05, 0.05)]  # tiny table prop
        spot = self._place((0.0, 1.25), blockers=blockers, spawn=spawn)
        self.assertIsNotNone(spot)
        self.assertGreater(math.hypot(spot[0] - spawn[0], spot[1] - spawn[1]),
                           SPAWN_CLEARANCE_RADIUS)

    def test_total_infeasibility_returns_none(self):
        # Room too small for any donut candidate outside the parent:
        # escalation exhausts and the caller falls back to push-out.
        tiny = (1.0, 2.5, 1.0)
        none_spot = self._place((0.0, 0.9), room=tiny)
        self.assertIsNone(none_spot)

    def test_sampling_is_deterministic_and_bounded(self):
        # Same inputs -> same output (no RNG), and the candidate count
        # stays inside the WB-024 budget guard.
        self.assertEqual(self._place((0.9, 0.9)), self._place((0.9, 0.9)))
        self.assertLessEqual(ANGLE_SAMPLES, 32)

class TestWallTangentPlace(unittest.TestCase):
    """R-A2: same-wall mounted objects never share a tangent slot."""

    def test_clear_slot_keeps_desired(self):
        self.assertEqual(wall_tangent_place(1.5, 0.5, 4.0, []), (1.5, 0.0))

    def test_same_slot_collision_pushes_along_tangent(self):
        # Fireplace occupies [-1, 1]; the door (half 0.5) wants 0.0 too.
        center, shift = wall_tangent_place(0.0, 0.5, 4.0, [(0.0, 1.0)])
        self.assertNotEqual(center, 0.0)
        self.assertGreater(abs(shift), 0.0)
        # no interval overlap after the move, still inside the span
        self.assertGreaterEqual(abs(center), 1.0 + 0.5 - 1e-6)
        self.assertLessEqual(abs(center) + 0.5, 4.0 + 1e-6)

    def test_object_wider_than_wall_returns_none(self):
        self.assertIsNone(wall_tangent_place(0.0, 5.0, 4.0, []))

    def test_tangent_push_out_fallback(self):
        moved = tangent_push_out(0.0, 0.5, [(0.0, 1.0)], 4.0)
        self.assertGreaterEqual(abs(moved), 1.5 - 1e-6)


class TestLightClamp(unittest.TestCase):
    """R-A3: no light may be emitted outside the room shell."""

    ROOM = (12.0, 6.0, 8.0)

    def test_outside_light_is_clamped_inside(self):
        pos, moved = clamp_light_position((-4.5, 1.9, 7.0), self.ROOM)
        self.assertTrue(moved)
        self.assertLessEqual(abs(pos[0]), 6.0)
        self.assertLess(pos[2], 4.0)  # was 7.0 — outside the shell

    def test_inside_light_untouched(self):
        pos, moved = clamp_light_position((0.0, 5.5, 0.0), self.ROOM)
        self.assertFalse(moved)
        self.assertEqual(pos, (0.0, 5.5, 0.0))


class TestClearSpawn(unittest.TestCase):
    """R-A4: the player never materializes inside a solid."""

    ROOM = (8.5, 4.2, 7.0)

    def test_clear_spawn_stays_put(self):
        pt, moved = clear_spawn((0.0, 0.0), self.ROOM, [])
        self.assertFalse(moved)
        self.assertEqual(pt, (0.0, 0.0))

    def test_blocked_spawn_relocates_one_ring_step(self):
        # The wb008 fixture case: bookshelf clamped to x=2.25, footprint
        # (2.05, 0.35) after clearance — the spawn capsule (r=0.4) at the
        # origin overlaps, so the first legal ring candidate is (-0.25, 0).
        blockers = [((2.25, 0.0), 2.05, 0.35)]
        pt, moved = clear_spawn((0.0, 0.0), self.ROOM, blockers)
        self.assertTrue(moved)
        self.assertEqual(pt, (-0.25, 0.0))
        bx, bz = blockers[0][0]
        self.assertGreaterEqual(
            math.hypot(pt[0] - bx, pt[1] - bz),
            math.hypot(*blockers[0][1:]) + SPAWN_CLEARANCE_RADIUS - 1e-6,
        )

    def test_ring_candidates_are_snapped(self):
        # Float noise (3.06e-17) must never reach the emitted transform.
        pt, _ = clear_spawn((0.0, 0.0), self.ROOM,
                            [((2.25, 0.0), 2.05, 0.35)])
        self.assertEqual(pt, tuple(_snap(v) for v in pt))


class TestHelpers(unittest.TestCase):
    def test_push_out_xz_minimal_axis(self):
        # Penetration 0.3 on x, 1.0 on z -> pushes on x (the smaller).
        moved = push_out_xz((0.0, 0.0), (0.2, 0.2), (0.5, 0.0), (0.6, 1.0))
        self.assertNotEqual(moved[0], 0.0)
        self.assertEqual(moved[1], 0.0)

    def test_push_out_no_penetration_is_noop(self):
        self.assertEqual(
            push_out_xz((5.0, 5.0), (0.2, 0.2), (0.0, 0.0), (0.5, 0.5)),
            (5.0, 5.0),
        )

    def test_rotated_half_extents_yaw_90_swaps(self):
        hx, hz = rotated_half_extents((0.4, 0.5, 1.25), math.pi / 2)
        self.assertAlmostEqual(hx, 1.25, places=9)
        self.assertAlmostEqual(hz, 0.4, places=9)

    def test_default_caps_match_spec(self):
        self.assertEqual(ASSOCIATION_DEFAULT_CAPS,
                         {"furniture_set": 1.5, "decor_group": 2.5})


if __name__ == "__main__":
    unittest.main(verbosity=2)
