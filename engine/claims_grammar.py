r"""Hand-written GBNF grammar for WB-036 claim extraction (spec R-1.2).

CANONICAL APPROACH (clinerules 'Grammar Files' directive): hand-written,
reviewed by eye, binding enforced by tests/test_wb036_claims.py — never
runtime-generated.

All of engine/grammar.py's KoboldCPP 1.111.2 traps apply unchanged:
camelCase rule names (no underscores), one rule per line, every JSON
structural character quoted, enums as dedicated rules, bounded repetition.
JSON KEYS inside quoted literals stay snake_case to match
models/claims.py exactly.
"""

from __future__ import annotations

from engine.grammar import _prove  # the same mechanical trap checks

_GBNF = r'''
q ::= ["]
root ::= "{" q "claims" q ":" claimsArray "}"
claimsArray ::= "[" (claim ("," claim){0,15})? "]"
claim ::= "{" q "type" q ":" claimKind "," q "subject" q ":" id "," q "count" q ":" countValue "," q "wall" q ":" wallValue "," q "corner" q ":" cornerValue "," q "surface" q ":" surfaceValue "," q "tolerance" q ":" tolValue "," q "size_a_ft" q ":" sizeValue "," q "size_b_ft" q ":" sizeValue "," q "fragment" q ":" fragValue "}"
claimKind ::= q "presence" q | q "count" q | q "wall_placement" q | q "corner_placement" q | q "center_containment" q | q "relative_to" q | q "size_tolerance" q | q "absence" q
countValue ::= number | null
wallValue ::= wallKind | null
wallKind ::= q "wall_north" q | q "wall_south" q | q "wall_east" q | q "wall_west" q
cornerValue ::= cornerKind | null
cornerKind ::= q "northwest" q | q "northeast" q | q "southeast" q | q "southwest" q | q "any" q
surfaceValue ::= id | null
tolValue ::= number | null
sizeValue ::= number | null
fragValue ::= string
number ::= "-"? ("0" | [1-9] [0-9]*) ("." [0-9]+)?
string ::= q ( [^"\] | "\" ( ["\bfnrt] | "u" [0-9a-fA-F]{4} ) )* q
id ::= q [a-z0-9_]{1,64} q
null ::= "null"
'''

_CACHE: str | None = None


def get_claims_grammar() -> str:
    """Return the claims grammar, proven once and cached."""
    global _CACHE
    if _CACHE is None:
        _prove(_GBNF)
        _CACHE = _GBNF
    return _CACHE


CLAIMS_GBNF: str = _GBNF
