"""WB-036 R-1/R-2 tests — claim extraction grammar + models.

Offline, no GPU, no KoboldCPP/Fortuna. Mirrors tests/test_intent_solver.py:
the grammar's KoboldCPP traps are proven, its JSON keys are mechanically
bound to models/claims.py, the taxonomy is frozen, and the extraction
pipeline degrades exactly per the graceful contract (R-1.4).
"""

from __future__ import annotations

import json
import re
import sys
import unittest
import unittest.mock
from pathlib import Path

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine.claims_grammar import get_claims_grammar  # noqa: E402
from engine import claims  # noqa: E402
from engine.llm import Generation, LLMError  # noqa: E402
from models.claims import CLAIM_TYPES, CORNERS, WALLS, Claim, ClaimsOutput  # noqa: E402


def _gen(text: str, truncated: bool = False) -> Generation:
    return Generation(text=text, prompt="p", params={}, latency_ms=1,
                      truncated=truncated)


def _wizard_study_claims() -> list[dict]:
    """Claims the Wizard's Study prompt should yield (spec A-2 anchor)."""
    return [
        {"type": "size_tolerance", "subject": "room", "count": None,
         "wall": None, "corner": None, "surface": None, "tolerance": 0.2,
         "size_a_ft": 20.0, "size_b_ft": 20.0,
         "fragment": "about 20 feet by 20 feet square"},
        {"type": "wall_placement", "subject": "window", "count": None,
         "wall": "wall_north", "corner": None, "surface": None,
         "tolerance": None, "fragment": "a single window in the north wall"},
        {"type": "absence", "subject": "door", "count": None,
         "wall": None, "corner": None, "surface": None, "tolerance": None,
         "fragment": "no apparent door"},
        {"type": "presence", "subject": "tapestry", "count": None,
         "wall": "wall_south", "corner": None, "surface": None,
         "tolerance": None, "fragment": "a large tapestry on the south wall"},
        {"type": "count", "subject": "torch", "count": 3,
         "wall": None, "corner": "any", "surface": None, "tolerance": None,
         "fragment": "3 tall braziers in the corners of the room"},
        {"type": "center_containment", "subject": "chair", "count": None,
         "wall": None, "corner": None, "surface": "rug", "tolerance": None,
         "fragment": "In the middle of the rug is a comfortable reading chair"},
    ]


class GrammarTests(unittest.TestCase):
    """R-1.2: KoboldCPP traps + mechanical binding to models/claims.py."""

    def test_prove_passes(self):
        get_claims_grammar()  # raises AssertionError on any trap

    def test_no_underscores_in_rule_names(self):
        for line in get_claims_grammar().splitlines():
            if "::=" in line:
                name = line.split("::=", 1)[0].strip()
                self.assertRegex(name, r"^[a-z][A-Za-z0-9]*$")

    def test_keys_match_claim_models(self):
        """Every quoted JSON key (followed by ':') is a model field."""
        model_keys = {"claims", "type", "subject", "count", "wall",
                      "corner", "surface", "tolerance", "fragment",
                      "size_a_ft", "size_b_ft"}
        grammar_keys = set(re.findall(r'q "([a-z_]+)" q ":"',
                                      get_claims_grammar()))
        self.assertTrue(grammar_keys <= model_keys,
                        f"grammar keys not in model: {grammar_keys - model_keys}")

    def test_claim_kind_covers_taxonomy_exactly(self):
        """The grammar's claimKind rule enumerates the frozen taxonomy."""
        kinds_line = next(line for line in get_claims_grammar().splitlines()
                          if line.startswith("claimKind"))
        grammar_types = set(re.findall(r'q "([a-z_]+)" q', kinds_line))
        self.assertEqual(grammar_types, set(CLAIM_TYPES))


class TaxonomyTests(unittest.TestCase):
    """R-2.1: the taxonomy is closed — adding a type is a spec change."""

    def test_frozen_taxonomy(self):
        self.assertEqual(CLAIM_TYPES, frozenset({
            "presence", "count", "wall_placement", "corner_placement",
            "center_containment", "relative_to", "size_tolerance", "absence",
        }))

    def test_wall_and_corner_vocabularies(self):
        self.assertEqual(WALLS, frozenset({"wall_north", "wall_south",
                                           "wall_east", "wall_west"}))
        self.assertEqual(CORNERS, frozenset({"northwest", "northeast",
                                             "southeast", "southwest",
                                             "any"}))


class ModelTests(unittest.TestCase):
    """R-2.2: claim shape, validators, forbidden extras."""

    def test_wizard_study_claims_validate(self):
        out = ClaimsOutput.model_validate({"claims": _wizard_study_claims()})
        self.assertEqual(len(out.claims), 6)
        kinds = {c.type for c in out.claims}
        self.assertEqual(kinds, {"size_tolerance", "wall_placement",
                                 "absence", "presence", "count",
                                 "center_containment"})

    def test_unknown_type_rejected(self):
        with self.assertRaises(Exception):
            Claim.model_validate({"type": "mood", "subject": "lamp",
                                  "fragment": "x"})

    def test_fragment_capped(self):
        c = Claim.model_validate({"type": "presence", "subject": "rug",
                                  "fragment": "x" * 500})
        self.assertLessEqual(len(c.fragment), 160)

    def test_count_clamped(self):
        c = Claim.model_validate({"type": "count", "subject": "torch",
                                  "count": 99, "fragment": "x"})
        self.assertEqual(c.count, 12)

    def test_tolerance_bounded(self):
        with self.assertRaises(Exception):
            Claim.model_validate({"type": "size_tolerance", "subject": "room",
                                  "tolerance": 0.9, "fragment": "x"})

    def test_extra_fields_forbidden(self):
        with self.assertRaises(Exception):
            Claim.model_validate({"type": "presence", "subject": "rug",
                                  "fragment": "x", "mood": "cozy"})

    def test_empty_claims_list_valid(self):
        out = ClaimsOutput.model_validate({"claims": []})
        self.assertEqual(out.claims, [])


class ExtractionTests(unittest.TestCase):
    """R-1: two attempts (one repair), graceful failure contract."""

    def test_success_parses_claims(self):
        reply = '{"claims": ' + json.dumps(_wizard_study_claims()) + "}"
        with unittest.mock.patch.object(claims, "complete",
                                        return_value=_gen(reply)):
            result = claims.extract_claims("wizard prompt", "http://x")
        self.assertEqual(len(result.claims.claims), 6)
        self.assertFalse(result.repaired)

    def test_truncated_reply_triggers_repair(self):
        replies = [_gen('{"claims": [{"type": ', truncated=True),
                   _gen('{"claims": ' + json.dumps(_wizard_study_claims()[:1]) + "}")]
        with unittest.mock.patch.object(claims, "complete",
                                        side_effect=replies):
            result = claims.extract_claims("wizard prompt", "http://x")
        self.assertTrue(result.repaired)
        self.assertEqual(len(result.claims.claims), 1)

    def test_both_failures_raise_claims_error(self):
        replies = [_gen("garbage"), _gen("still garbage")]
        with unittest.mock.patch.object(claims, "complete",
                                        side_effect=replies):
            with self.assertRaises(claims.ClaimsError):
                claims.extract_claims("wizard prompt", "http://x")

    def test_malformed_claim_dropped_valid_kept(self):
        """R-1.3: one malformed claim never sinks the whole reply."""
        payload = list(_wizard_study_claims())
        payload.append({"type": "mood", "subject": "lamp", "fragment": "x"})
        reply = '{"claims": ' + json.dumps(payload) + "}"
        with unittest.mock.patch.object(claims, "complete",
                                        return_value=_gen(reply)):
            result = claims.extract_claims("wizard prompt", "http://x")
        self.assertEqual(len(result.claims.claims), 6)

    def test_transport_error_raises_claims_error(self):
        with unittest.mock.patch.object(claims, "complete",
                                        side_effect=LLMError("down")):
            with self.assertRaises(claims.ClaimsError):
                claims.extract_claims("wizard prompt", "http://x")

    def test_grammar_passed_to_backend(self):
        captured = {}

        def fake_complete(prompt, base_url, **kwargs):
            captured["grammar"] = kwargs.get("grammar")
            return _gen('{"claims": []}')

        with unittest.mock.patch.object(claims, "complete",
                                        side_effect=fake_complete):
            claims.extract_claims("wizard prompt", "http://x")
        self.assertEqual(captured["grammar"], get_claims_grammar())


if __name__ == "__main__":
    unittest.main(verbosity=2)
