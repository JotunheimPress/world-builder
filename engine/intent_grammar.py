r"""Hand-written GBNF grammar for WB-027 Phase 2 intent JSON (spec R-2).

CANONICAL APPROACH (clinerules 'Grammar Files' directive): hand-written,
reviewed by eye, binding enforced by tests/test_intent_solver.py — never
runtime-generated.

All of engine/grammar.py's KoboldCPP 1.111.2 traps apply unchanged:
camelCase rule names (no underscores), one rule per line, every JSON
structural character quoted, enums as dedicated rules, bounded repetition.
JSON KEYS inside quoted literals stay snake_case to match
models/intent.py exactly.
"""

from __future__ import annotations

from engine.grammar import _prove  # the same mechanical trap checks

_GBNF = r'''
q ::= ["]
root ::= "{" q "archetype" q ":" archValue "," q "room" q ":" roomValue "," q "items" q ":" itemsArray "," q "pairs" q ":" pairsArray "," q "style" q ":" styleArray "}"
archValue ::= id | null
roomValue ::= "{" q "x" q ":" number "," q "y" q ":" number "," q "z" q ":" number "}" | null
itemsArray ::= "[" item ("," item){0,23} "]"
item ::= "{" q "type" q ":" id "," q "count" q ":" countValue "," q "place" q ":" placeValue "," q "note" q ":" noteValue "}"
countValue ::= [1-9] [0-9]{0,1}
placeValue ::= placeKind | null
noteValue ::= string | null
pairsArray ::= "[" (pair ("," pair){0,7})? "]"
pair ::= "{" q "kind" q ":" pairKind "," q "a" q ":" id "," q "b" q ":" id "}"
pairKind ::= q "near" q | q "faces" q | q "flank" q | q "avoid" q
styleArray ::= "[" (string ("," string){0,7})? "]"
placeKind ::= q "wall_north" q | q "wall_south" q | q "wall_east" q | q "wall_west" q | q "floor" q | q "ceiling" q
number ::= "-"? ("0" | [1-9] [0-9]*) ("." [0-9]+)?
string ::= q ( [^"\] | "\" ( ["\bfnrt] | "u" [0-9a-fA-F]{4} ) )* q
id ::= q [a-z0-9_]{1,64} q
null ::= "null"
'''

_CACHE: str | None = None


def get_intent_grammar() -> str:
    """Return the intent grammar, proven once and cached."""
    global _CACHE
    if _CACHE is None:
        _prove(_GBNF)
        _CACHE = _GBNF
    return _CACHE


INTENT_GBNF: str = _GBNF
