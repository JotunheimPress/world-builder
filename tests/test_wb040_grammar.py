"""WB-040 grammar tests — trap guard + mechanical binding (spec R-4.4).

The grammars are hand-written static text (engine/creator_grammar.py);
these tests enforce that they stay bound to the aspect data and the
question/record shapes. No runtime generation exists to test — that is
the point.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from engine import creator, creator_grammar  # noqa: E402

SET_MEMBER = re.compile(r'q "([a-z_]+)" q ":" (stringArray|string)\b')


class QuestionGrammarTests(unittest.TestCase):
    def test_proven_and_cached(self) -> None:
        g1 = creator_grammar.get_question_grammar()
        g2 = creator_grammar.get_question_grammar()
        self.assertEqual(g1, g2)
        self.assertIn('"question"', g1)
        self.assertIn('"options"', g1)

    def test_options_two_or_three(self) -> None:
        g = creator_grammar.get_question_grammar()
        self.assertIn('optionsArray ::= "[" string ("," string){1,2} "]"', g)


class RecordGrammarBindingTests(unittest.TestCase):
    """The record grammar's keys are exactly SCENE_KIND's keys, with the
    right value shape per aspect (string vs array)."""

    def setUp(self) -> None:
        self.grammar = creator_grammar.get_record_grammar()
        line = next(ln for ln in self.grammar.splitlines()
                    if ln.startswith("setMember"))
        self.members = dict(SET_MEMBER.findall(line))

    def test_keys_match_scene_kind_exactly(self) -> None:
        self.assertEqual(set(self.members),
                         {a.key for a in creator.SCENE_KIND})

    def test_value_shapes_match_aspect_shapes(self) -> None:
        for a in creator.SCENE_KIND:
            expected = "stringArray" if a.shape == "list" else "string"
            self.assertEqual(self.members[a.key], expected,
                             f"aspect {a.key}: grammar says "
                             f"{self.members[a.key]}, kind says {a.shape}")

    def test_array_cap_matches_max_items(self) -> None:
        g = self.grammar
        self.assertIn('stringArray ::= "[" string ("," string){0,7} "]"', g)
        for a in creator.SCENE_KIND:
            self.assertEqual(a.max_items, 8)

    def test_set_body_bounded_to_eight_members(self) -> None:
        self.assertIn('setBody ::= setMember ("," setMember){0,7}',
                      self.grammar)


class StructureTests(unittest.TestCase):
    """The live e2e caught this class (2026-12-06): the record root lacked
    the nested braces around the members, so the grammar legally forced
    {"set":"purpose":...} — grammar-legal, invalid JSON."""

    def test_record_root_nests_the_set_object(self) -> None:
        g = creator_grammar.get_record_grammar()
        root = next(ln for ln in g.splitlines() if ln.startswith("root"))
        self.assertIn('":" "{" setBody "}" "}"', root)

    def test_question_root_is_flat(self) -> None:
        g = creator_grammar.get_question_grammar()
        root = next(ln for ln in g.splitlines() if ln.startswith("root"))
        self.assertEqual(
            root,
            'root ::= "{" q "question" q ":" string "," q "options" q ":"'
            ' optionsArray "}"')


class NoRuntimeGenerationTests(unittest.TestCase):
    """The WB-008 directive: the grammar text is static — no schema
    introspection builds it."""

    def test_grammar_module_does_not_import_schema_or_introspect(self) -> None:
        text = Path(creator_grammar.__file__).read_text(encoding="utf-8")
        self.assertNotIn("model_json_schema", text)
        self.assertNotIn("import models", text)


if __name__ == "__main__":
    unittest.main()
