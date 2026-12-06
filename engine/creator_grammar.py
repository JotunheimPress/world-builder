r"""WB-040 — hand-written GBNF for the interview's two small calls (spec R-4).

CANONICAL APPROACH (clinerules 'Grammar Files' directive): hand-written and
reviewed by eye — no runtime schema introspection. Binding to the aspect
list (engine/creator.py SCENE_KIND) is enforced by tests/test_wb040_grammar.py,
which mechanically compares this static text against the data. If an aspect
is added or reshaped, this file is edited by hand and the binding test fails
until it is.

KoboldCPP 1.111.2 traps baked in (engine/grammar.py's proven set):
one rule per line, NO underscores in rule names (camelCase; JSON keys stay
snake_case to match the aspect keys), all structural characters quoted,
bounded repetition everywhere, enums as dedicated rules — never inline '|'
inside a comma sequence.

Two shapes only:
  question  {"question": string, "options": [2-3 strings]}
  record    {"set": {1-8 aspect keys, each string or array of strings}}
"""

from __future__ import annotations

from engine.grammar import _prove  # the shared trap guard (same package)

QUESTION_GBNF = r'''
q ::= ["]
root ::= "{" q "question" q ":" string "," q "options" q ":" optionsArray "}"
optionsArray ::= "[" string ("," string){1,2} "]"
string ::= q ( [^"\\] | "\\" ( ["\\bfnrt] | "u" [0-9a-fA-F]{4} ) )* q
'''

RECORD_GBNF = r'''
q ::= ["]
root ::= "{" q "set" q ":" "{" setBody "}" "}"
setBody ::= setMember ("," setMember){0,7}
setMember ::= q "purpose" q ":" string | q "size" q ":" string | q "mood" q ":" string | q "light" q ":" string | q "materials" q ":" string | q "objects" q ":" stringArray | q "occupants" q ":" stringArray | q "exits" q ":" stringArray
stringArray ::= "[" string ("," string){0,7} "]"
string ::= q ( [^"\\] | "\\" ( ["\\bfnrt] | "u" [0-9a-fA-F]{4} ) )* q
'''

_CACHE: dict[str, str] = {}


def get_question_grammar() -> str:
    """The question grammar, proven once and cached."""
    if "question" not in _CACHE:
        _prove(QUESTION_GBNF)
        _CACHE["question"] = QUESTION_GBNF
    return _CACHE["question"]


def get_record_grammar() -> str:
    """The record grammar, proven once and cached."""
    if "record" not in _CACHE:
        _prove(RECORD_GBNF)
        _CACHE["record"] = RECORD_GBNF
    return _CACHE["record"]
