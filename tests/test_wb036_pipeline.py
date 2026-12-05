"""WB-036 R-4..R-7 tests — verification pipeline + repair feeding.

Offline: extraction, Fortuna, and the intent call are mocked; the solver
and checkers run for real. Covers the graceful contract (R-1.4/R-4.3),
the Fortuna override direction (R-4), Loose vs Strict extras (R-5), and
repair feeding on the live intent path (R-6).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine import claims_pipeline  # noqa: E402
from engine.claims_pipeline import verify_scene  # noqa: E402
from engine.scene_pipeline import generate_scene  # noqa: E402
from models.claims import ClaimsOutput  # noqa: E402
from models.intent import IntentOutput, IntentItem, IntentRoom  # noqa: E402


class _StubClient:
    """Fortuna stand-in: canned answers, health-controlled."""

    def __init__(self, answers=None, healthy=True):
        self._answers = answers or {}
        self._healthy = healthy
        self.asked = []

    def health(self):
        return self._healthy

    def ask(self, state, questions):
        self.asked.append(dict(questions))
        out = {}
        for qid in questions:
            a = dict(self._answers.get(qid, {}))
            a.setdefault("type", questions[qid].get("type", "noul"))
            out[qid] = a
        return out


def _claim(**kw):
    base = {"subject": "chair", "fragment": "x"}
    base.update(kw)
    return base


def _ok_extract(claims):
    r = type("R", (), {})()
    r.claims = claims
    r.repaired = False
    return r


class VerifySceneTests(unittest.TestCase):
    def _scene(self):
        return {"rooms": [{"size": {"x": 6.1, "y": 3.0, "z": 6.1},
                           "objects": [
                               {"id": "rug_01", "type": "rug", "name": "Rug 1",
                                "position": {"x": 0.0, "y": 0.0, "z": 0.0},
                                "scale": {"x": 3.0, "y": 0.1, "z": 2.0}},
                               {"id": "chair_01", "type": "chair", "name": "Chair 1",
                                "position": {"x": 0.0, "y": 0.0, "z": 0.0},
                                "scale": {"x": 0.5, "y": 1.0, "z": 0.5}}]}]}

    def test_extraction_failure_degrades_to_note(self):
        with mock.patch.object(claims_pipeline, "extract_claims",
                               side_effect=claims_pipeline.ClaimsError("down")):
            r = verify_scene("p", self._scene(), "http://x")
        self.assertEqual(r.findings, [])
        self.assertEqual(r.checked, 0)
        self.assertTrue(any("unavailable" in n for n in r.notes))

    def test_geometry_failure_becomes_finding(self):
        claims = ClaimsOutput.model_validate({"claims": [
            _claim(type="wall_placement", subject="tapestry",
                   wall="wall_south", fragment="tapestry on the south wall")]})
        down = _StubClient(healthy=False)
        with mock.patch.object(claims_pipeline, "extract_claims",
                               return_value=_ok_extract(claims)), \
                mock.patch.object(claims_pipeline, "FortunaClient",
                                  return_value=down):
            r = verify_scene("p", self._scene(), "http://x")
        self.assertEqual(len(r.findings), 1)
        self.assertEqual(r.findings[0]["type"], "wall_placement")
        self.assertFalse(r.fortuna_used)

    def test_fortuna_overrides_presence_downward(self):
        claims = ClaimsOutput.model_validate({"claims": [
            _claim(type="presence", subject="chair",
                   fragment="a comfortable reading chair")]})
        # the chair exists structurally; Fortuna judges the semantics: no
        client = _StubClient(answers={"presence_0": {"noul": 0.1}})
        with mock.patch.object(claims_pipeline, "extract_claims",
                               return_value=_ok_extract(claims)), \
                mock.patch.object(claims_pipeline, "FortunaClient",
                                  return_value=client):
            r = verify_scene("p", self._scene(), "http://x")
        self.assertTrue(r.fortuna_used)
        self.assertEqual(len(r.findings), 1)
        self.assertIn("Fortuna", r.findings[0]["observed"])

    def test_fortuna_down_keeps_structural_verdict(self):
        claims = ClaimsOutput.model_validate({"claims": [
            _claim(type="presence", subject="chair",
                   fragment="a comfortable reading chair")
        ]})
        down = _StubClient(healthy=False)
        with mock.patch.object(claims_pipeline, "extract_claims",
                               return_value=_ok_extract(claims)), \
                mock.patch.object(claims_pipeline, "FortunaClient",
                                  return_value=down):
            r = verify_scene("p", self._scene(), "http://x")
        self.assertEqual(r.findings, [])
        self.assertTrue(any("Fortuna unavailable" in n for n in r.notes))

    def test_extras_loose_reports_only(self):
        claims = ClaimsOutput.model_validate({"claims": [
            _claim(type="presence", subject="rug", fragment="thick rug")
        ]})
        scene = self._scene()
        scene["rooms"][0]["objects"].append(
            {"id": "barrel_01", "type": "barrel", "name": "Barrel 1",
             "position": {"x": 2.0, "y": 0.0, "z": 2.0},
             "scale": {"x": 0.5, "y": 0.8, "z": 0.5}})
        # sorted kinds: barrel asked first (not implied), chair, rug implied
        client = _StubClient(answers={"extra_0": {"noul": 0.05},
                                      "extra_1": {"noul": 0.9},
                                      "extra_2": {"noul": 0.9}})
        with mock.patch.object(claims_pipeline, "extract_claims",
                               return_value=_ok_extract(claims)), \
                mock.patch.object(claims_pipeline, "FortunaClient",
                                  return_value=client):
            r = verify_scene("p", scene, "http://x", strict=False)
        self.assertEqual(r.findings, [])
        self.assertEqual(r.extras, ["barrel"])
        self.assertTrue(any("barrel" in n for n in r.notes))

    def test_extras_strict_flags_unimplied_kind(self):
        claims = ClaimsOutput.model_validate({"claims": [
            _claim(type="presence", subject="rug", fragment="thick rug")
        ]})
        scene = self._scene()
        scene["rooms"][0]["objects"].append(
            {"id": "barrel_01", "type": "barrel", "name": "Barrel 1",
             "position": {"x": 2.0, "y": 0.0, "z": 2.0},
             "scale": {"x": 0.5, "y": 0.8, "z": 0.5}})
        client = _StubClient(answers={"extra_0": {"noul": 0.05},
                                      "extra_1": {"noul": 0.9},
                                      "extra_2": {"noul": 0.9}})
        with mock.patch.object(claims_pipeline, "extract_claims",
                               return_value=_ok_extract(claims)), \
                mock.patch.object(claims_pipeline, "FortunaClient",
                                  return_value=client):
            r = verify_scene("p", scene, "http://x", strict=True)
        self.assertEqual(len(r.findings), 1)
        self.assertEqual(r.findings[0]["type"], "extras")
        self.assertIn("barrel", r.findings[0]["subject"])


class RepairFeedingTests(unittest.TestCase):
    """R-6: a claim-driven repair re-runs the intent path once."""

    def _intent(self, with_tapestry):
        items = [
            IntentItem(type="door", count=1, place="wall_north"),
            IntentItem(type="rug", count=1, place="floor"),
            IntentItem(type="chair", count=1, place="floor"),
        ]
        if with_tapestry:
            items.append(IntentItem(type="torch", count=1,
                                    place="wall_north"))
        return IntentOutput(archetype="study",
                            room=IntentRoom(x=6.1, y=3.0, z=6.1),
                            items=items)

    def _intent_result(self, with_tapestry, repaired=False):
        r = type("R", (), {})()
        r.intent = self._intent(with_tapestry)
        r.generations = []
        r.repaired = repaired
        return r

    def _tapestry_claims(self):
        return ClaimsOutput.model_validate({"claims": [
            _claim(type="presence", subject="torch",
                   fragment="tall braziers for light")
        ]})

    def test_claim_failure_triggers_one_repair(self):
        calls = []

        def fake_intent(user_prompt, vocab, base_url, **kw):
            calls.append(user_prompt)
            return self._intent_result(with_tapestry=(len(calls) > 1))

        with mock.patch("engine.intent.generate_intent",
                        side_effect=fake_intent), \
                mock.patch.object(claims_pipeline, "extract_claims",
                                  return_value=_ok_extract(
                                      self._tapestry_claims())), \
                mock.patch.object(claims_pipeline, "FortunaClient",
                                  return_value=_StubClient(healthy=False)):
            result = generate_scene("a study with braziers",
                                    base_url="http://x", intent_mode=True)
        self.assertEqual(len(calls), 2)  # one claim-driven repair
        self.assertIn("verification pass found", calls[1])
        types = [o.type for o in result.scene.rooms[0].objects]
        self.assertIn("torch", types)  # the repaired scene wins
        self.assertNotIn("unresolved", " ".join(result.claim_notes))

    def test_repair_budget_consumed_stays_notes_only(self):
        calls = []

        def fake_intent(user_prompt, vocab, base_url, **kw):
            calls.append(user_prompt)
            return self._intent_result(with_tapestry=False, repaired=True)

        with mock.patch("engine.intent.generate_intent",
                        side_effect=fake_intent), \
                mock.patch.object(claims_pipeline, "extract_claims",
                                  return_value=_ok_extract(
                                      self._tapestry_claims())), \
                mock.patch.object(claims_pipeline, "FortunaClient",
                                  return_value=_StubClient(healthy=False)):
            result = generate_scene("a study", base_url="http://x",
                                    intent_mode=True)
        self.assertEqual(len(calls), 1)  # the repair budget was already spent
        self.assertTrue(any("unresolved" in n for n in result.claim_notes))
        self.assertEqual(result.claim_findings[0]["type"], "presence")

    def test_no_claims_no_repair(self):
        calls = []

        def fake_intent(user_prompt, vocab, base_url, **kw):
            calls.append(user_prompt)
            return self._intent_result(with_tapestry=False)

        empty = ClaimsOutput.model_validate({"claims": []})
        with mock.patch("engine.intent.generate_intent",
                        side_effect=fake_intent), \
                mock.patch.object(claims_pipeline, "extract_claims",
                                  return_value=_ok_extract(empty)):
            result = generate_scene("a study", base_url="http://x",
                                    intent_mode=True)
        self.assertEqual(len(calls), 1)
        self.assertTrue(any("no verifiable claims" in n
                            for n in result.claim_notes))


if __name__ == "__main__":
    unittest.main(verbosity=2)
