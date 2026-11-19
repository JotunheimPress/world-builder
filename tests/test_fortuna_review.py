"""WB-029 slice 5 — Fortuna second-opinion spike (spec R-18..R-20).

All tests stub the transport (no live Fortuna required); the graceful-absence
contract is the point: every failure mode degrades to a skip, never an error.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine.fortuna_review import (  # noqa: E402
    FortunaClient,
    review_scene,
    scene_questions,
    scene_state,
)


def _scene(*, fireplace_wall="wall_west", door_wall="wall_east",
           tables=4, windows=2, description="a cozy tavern common room"):
    objects = []
    if fireplace_wall:
        objects.append({"type": "fireplace", "mount": {"anchor": fireplace_wall}})
    if door_wall:
        objects.append({"type": "door", "mount": {"anchor": door_wall}})
    for _ in range(windows):
        objects.append({"type": "window", "mount": {"anchor": "wall_west"}})
    for _ in range(tables):
        objects.append({"type": "table", "mount": {"anchor": "floor"}})
    return {
        "name": "Test Tavern",
        "description": description,
        "rooms": [{"id": "tavern", "size": {"x": 12.0, "y": 4.5, "z": 7.5},
                   "objects": objects, "lights": [{"id": "l1"}]}],
    }


class _StubClient:
    def __init__(self, healthy=True, answers=None):
        self._healthy = healthy
        self._answers = answers

    def health(self):
        return self._healthy

    def ask(self, state, questions):
        if self._answers is None:
            return None
        return dict(self._answers)


class StateAndQuestionsTest(unittest.TestCase):
    def test_state_renders_wall_facts(self):
        state = scene_state(_scene())
        self.assertIn("12.0m x 7.5m", state)
        self.assertIn("fireplace: 1 object (1 on the west wall)", state)
        self.assertIn("door: 1 object (1 on the east wall)", state)
        self.assertIn("1 light source(s)", state)

    def test_wall_conflict_question_gated_on_subjects(self):
        qs = scene_questions(_scene(fireplace_wall="wall_west", door_wall="wall_west"))
        self.assertIn("fireplace_door_same_wall", qs)
        # the gate re-states the fact so the small model answers THIS room
        self.assertIn("a door IS on the fireplace wall",
                      qs["fireplace_door_same_wall"]["instructions"])
        qs = scene_questions(_scene(door_wall=None))
        self.assertNotIn("fireplace_door_same_wall", qs)
        qs = scene_questions(_scene(fireplace_wall=None))
        self.assertNotIn("fireplace_door_same_wall", qs)

    def test_crowding_and_window_questions_gated(self):
        qs = scene_questions(_scene(tables=4, windows=2))
        self.assertIn("tables_crowding", qs)
        self.assertNotIn("no_windows", qs)
        qs = scene_questions(_scene(tables=4, windows=0))
        self.assertIn("no_windows", qs)
        qs = scene_questions(_scene(tables=0, windows=2))
        self.assertNotIn("tables_crowding", qs)
        self.assertIn("plausibility", qs)  # always offered when a description exists


class ReviewSceneTest(unittest.TestCase):
    def test_unavailable_degrades_to_skip(self):
        out = review_scene(_scene(), client=_StubClient(healthy=False))
        self.assertFalse(out["ok"])
        self.assertFalse(out["available"])
        self.assertIn("skipped", out["reason"])

    def test_ask_failure_degrades_to_skip(self):
        out = review_scene(_scene(), client=_StubClient(healthy=True, answers=None))
        self.assertFalse(out["ok"])
        self.assertIn("did not answer", out["reason"])

    def test_answers_assembled_into_opinions(self):
        answers = {
            "fireplace_door_same_wall": {"answer": "false", "p_true": 0.12},
            "tables_crowding": {"answer": "false", "p_true": 0.30},
            "no_windows": {"answer": "false", "p_true": 0.05},
            "plausibility": {"answer": "plausible", "p": 0.9},
        }
        out = review_scene(_scene(), client=_StubClient(healthy=True, answers=answers))
        self.assertTrue(out["ok"])
        by_id = {o["id"]: o for o in out["opinions"]}
        self.assertEqual(by_id["fireplace_door_same_wall"]["answer"], "false")
        self.assertEqual(by_id["plausibility"]["answer"], "plausible")
        self.assertNotIn("answer", by_id["plausibility"]["detail"])


class ThresholdTest(unittest.TestCase):
    """R-2.2/R-2.3/R-5.2: actionable flag at the threshold; defensive p."""

    def _opinions(self, detail, env=""):
        client = _StubClient(healthy=True, answers={
            "fireplace_door_same_wall": {"answer": "true", **detail},
        })
        import os
        old = os.environ.get("FORTUNA_ACTION_THRESHOLD")
        os.environ["FORTUNA_ACTION_THRESHOLD"] = env
        try:
            return review_scene(_scene(), client=client)
        finally:
            if old is None:
                os.environ.pop("FORTUNA_ACTION_THRESHOLD", None)
            else:
                os.environ["FORTUNA_ACTION_THRESHOLD"] = old

    def test_above_threshold_is_actionable(self):
        ops = {o["id"]: o for o in
               self._opinions({"p_true": 0.9}, env="0.75")["opinions"]}
        self.assertTrue(ops["fireplace_door_same_wall"]["actionable"])
        self.assertEqual(ops["fireplace_door_same_wall"]["p"], 0.9)

    def test_below_threshold_is_informational(self):
        ops = {o["id"]: o for o in
               self._opinions({"p_true": 0.5}, env="0.75")["opinions"]}
        self.assertFalse(ops["fireplace_door_same_wall"]["actionable"])
        self.assertEqual(ops["fireplace_door_same_wall"]["p"], 0.5)

    def test_missing_probability_never_actionable(self):
        ops = {o["id"]: o for o in
               self._opinions({}, env="0.75")["opinions"]}
        self.assertFalse(ops["fireplace_door_same_wall"]["actionable"])
        self.assertIsNone(ops["fireplace_door_same_wall"]["p"])

    def test_invalid_env_falls_back_to_default(self):
        from engine.fortuna_review import action_threshold
        import os
        old = os.environ.get("FORTUNA_ACTION_THRESHOLD")
        os.environ["FORTUNA_ACTION_THRESHOLD"] = "banana"
        try:
            self.assertEqual(action_threshold(), 0.75)
        finally:
            if old is None:
                os.environ.pop("FORTUNA_ACTION_THRESHOLD", None)
            else:
                os.environ["FORTUNA_ACTION_THRESHOLD"] = old


class LiveShapeTest(unittest.TestCase):
    """R-2: extraction per the REAL /v1/systemone shape (live 2026-11-19):
    noul carries {"noul": p_true}; score carries probabilities keyed by
    criteria INDEX ("0"/"1")."""

    def _run(self, answers):
        return {o["id"]: o for o in
                review_scene(_scene(), client=_StubClient(True, answers))["opinions"]}

    def test_noul_keyed_answer(self):
        ops = self._run({"fireplace_door_same_wall": {
            "type": "noul", "confidence": 0.93, "noul": 0.93}})
        self.assertEqual(ops["fireplace_door_same_wall"]["answer"], "true")
        self.assertEqual(ops["fireplace_door_same_wall"]["p"], 0.93)
        self.assertTrue(ops["fireplace_door_same_wall"]["actionable"])

    def test_score_index_maps_to_criteria_label(self):
        ops = self._run({"plausibility": {
            "type": "score", "confidence": 0.886, "score": 0.886,
            "probabilities": {"0": 0.114, "1": 0.886}}})
        self.assertEqual(ops["plausibility"]["answer"], "plausible")
        self.assertEqual(ops["plausibility"]["p"], 0.886)


class TransportTest(unittest.TestCase):
    def test_unreachable_fortuna_returns_none_and_false(self):
        client = FortunaClient(base_url="http://127.0.0.1:1", ask_timeout=0.5,
                               health_timeout=0.5)
        self.assertFalse(client.health())
        self.assertIsNone(client.ask("state", {"q": {"type": "noul",
                                                     "instructions": "x"}}))


if __name__ == "__main__":
    unittest.main(verbosity=1)
