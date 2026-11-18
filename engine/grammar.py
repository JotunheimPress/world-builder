r"""Hand-written GBNF grammar for WB-008 scene JSON (spec G-1..G-8).

CANONICAL APPROACH (clinerules 'Grammar Files' directive): this grammar is
hand-written and reviewed by eye — no runtime schema introspection. Binding
to models/schema.py is enforced by tests/test_grammar_binding.py, which
mechanically compares this static text against the Pydantic models.

ROOT CAUSE (proven via backend log loop, 2026-11-11): KoboldCPP 1.111.2's
GBNF parser rejects UNDERSCORES IN RULE NAMES — `player_spawn` parses as
rule `player` then fails at `_spawn` (`parse: error parsing grammar:
expecting newline or end at _spawn "}"`). Both the \-escaped and q-style
grammars died at the identical position for this reason; quote style was a
red herring. Rule names are therefore camelCase while JSON keys inside
quoted literals stay snake_case to match models/schema.py exactly (Brian's
Rhapsode grammar works because its rule names are underscore-free).

KoboldCPP 1.111.2 traps baked in (from narrative_engine's proven Rhapsode
grammar plus our findings):
  * one rule per line
  * NO underscores in rule names (definition or reference position)
  * all JSON structural characters are QUOTED literals — a bare '{' is
    GBNF's repetition operator and silently corrupts the rule
  * no '/' inside character classes (underscores in classes are fine)
  * enums are dedicated rules (never inline '|' inside a comma sequence,
    where '|' has lowest precedence)
  * bounded repetition everywhere; rooms exactly-1 structurally (D-3)
"""

from __future__ import annotations

import re

ESCAPES = chr(34) + chr(92) + "bfnrt"  # "\\ then b f n r t

_GBNF = r'''
q ::= ["]
root ::= "{" q "schema_version" q ":" q "1" q "," q "name" q ":" string "," q "description" q ":" string "," q "rooms" q ":" "[" room "]" "," q "player_spawn" q ":" playerSpawn "}"
room ::= "{" q "id" q ":" id "," q "name" q ":" string "," q "size" q ":" vec3 "," q "objects" q ":" objectsArray "," q "lights" q ":" lightsArray "," q "navmesh_hint" q ":" navmeshHint "}"
objectsArray ::= "[" sceneObject ("," sceneObject){0,23} "]"
lightsArray ::= "[" (light ("," light){0,23})? "]"
sceneObject ::= "{" q "id" q ":" id "," q "name" q ":" string "," q "kind" q ":" q "primitive" q "," q "primitive" q ":" primitiveKind "," q "meshy_prompt" q ":" null "," q "position" q ":" vec3 "," q "rotation_deg" q ":" vec3 "," q "scale" q ":" vec3 "," q "collision" q ":" collisionKind ( "," q "parent_id" q ":" id )? ( "," q "association" q ":" assocKind )? ( "," q "max_distance" q ":" number )? ( "," q "mount" q ":" mount )? ( "," q "clearance" q ":" number )? ( "," q "type" q ":" id )? "}" | "{" q "id" q ":" id "," q "name" q ":" string "," q "kind" q ":" q "custom_model" q "," q "primitive" q ":" null "," q "meshy_prompt" q ":" string "," q "position" q ":" vec3 "," q "rotation_deg" q ":" vec3 "," q "scale" q ":" vec3 "," q "collision" q ":" collisionKind ( "," q "parent_id" q ":" id )? ( "," q "association" q ":" assocKind )? ( "," q "max_distance" q ":" number )? ( "," q "mount" q ":" mount )? ( "," q "clearance" q ":" number )? ( "," q "type" q ":" id )? "}"
light ::= "{" q "id" q ":" id "," q "kind" q ":" lightKind "," q "position" q ":" vec3 "," q "energy" q ":" number "," q "color" q ":" color ( "," q "parent_id" q ":" id )? ( "," q "mount" q ":" mount )? "}"
playerSpawn ::= "{" q "position" q ":" vec3 "," q "facing_deg" q ":" number "}"
navmeshHint ::= "{" q "floor_y" q ":" number "," q "walkable_area" q ":" walkable "}"
vec3 ::= "{" q "x" q ":" number "," q "y" q ":" number "," q "z" q ":" number "}"
number ::= "-"? ("0" | [1-9] [0-9]*) ("." [0-9]+)?
string ::= q ( [^"\\] | "\\" ( ["\\bfnrt] | "u" [0-9a-fA-F]{4} ) )* q
id ::= q [a-z0-9_]{1,64} q
color ::= q "#" [0-9a-fA-F]{6} q
null ::= "null"
primitiveKind ::= q "CubeMesh" q | q "CylinderMesh" q | q "SphereMesh" q | q "PlaneMesh" q | q "PrismMesh" q | q "TorusMesh" q
lightKind ::= q "omni" q | q "spot" q | q "directional" q
collisionKind ::= q "box" q | q "cylinder" q | q "sphere" q | q "mesh" q | q "none" q
mount ::= "{" q "anchor" q ":" anchorKind "," q "relation" q ":" relationKind "," q "offset_along" q ":" number "," q "height" q ":" number "}"
anchorKind ::= q "wall_north" q | q "wall_south" q | q "wall_east" q | q "wall_west" q | q "floor" q | q "ceiling" q
relationKind ::= q "embedded" q | q "adjacent" q | q "on" q | q "hanging" q
assocKind ::= q "furniture_set" q | q "decor_group" q
walkable ::= q "full_floor" q | q "center_only" q
'''

_CACHE: str | None = None


def _prove(grammar: str) -> None:
    """Mechanical regression guard over the static grammar text.

    Raises AssertionError on any of the KoboldCPP trap patterns. Not a
    parser — just the checks that caught the runtime-generator defects.
    """
    rules = [ln for ln in grammar.splitlines() if "::=" in ln]
    assert rules, "grammar has no rules"
    for line in rules:
        assert line.count("::=") == 1, f"double '::=' in rule: {line[:60]}"
        assert len(line.splitlines()) == 1, "rule spans multiple lines"
        rule_name = line.split("::=", 1)[0].strip()
        assert re.fullmatch(r"[a-z][A-Za-z0-9]*", rule_name), (
            f"rule name '{rule_name}' violates [a-z][A-Za-z0-9]* — "
            "KoboldCPP 1.111.2 rejects underscores in rule names"
        )
        # single-pass scanner: skip string literals and [...] classes, then
        # bare structural braces are illegal (repetition ops {n}/{n,m} are)
        i, n = 0, len(line)
        while i < n:
            c = line[i]
            if c == '"':
                i += 1
                while i < n and line[i] != '"':
                    i += 2 if line[i] == chr(92) else 1
                i += 1
            elif c == "[":
                i += 1
                while i < n and line[i] != "]":
                    i += 2 if line[i] == chr(92) else 1
                i += 1
            elif c == "{":
                m = re.match(r"\{\d+(,\d+)?\}", line[i:])
                assert m, f"bare brace (JSON structure?) in rule: {line[:60]}"
                i += m.end()
            else:
                i += 1
        assert "\u200b" not in line, "zero-width character in rule"


def get_grammar() -> str:
    """Return the scene grammar, proven once and cached."""
    global _CACHE
    if _CACHE is None:
        _prove(_GBNF)
        _CACHE = _GBNF
    return _CACHE


# Compatibility export used by tests and callers that want the raw text.
SCENE_GBNF: str = _GBNF
