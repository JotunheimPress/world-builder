"""WB-008 prompt builder (spec §4, P-1..P-4).

Builds the KoboldCPP chat messages for text -> scene-JSON generation.
Field descriptions are derived from models.schema so prompt and schema can
never drift apart (P-2). The system prompt states the output contract; the
user message carries the scene request verbatim (P-3). No few-shot examples
in beta (P-4) — the GBNF grammar is the real constraint.
"""

from __future__ import annotations

from typing import Any

from models.schema import SceneDescription

# Field notes for the system prompt — teach the BETA schema exactly as
# models/schema.py defines it (P-2). These notes incorporate the approved
# beta conventions: windows as near-flat CubeMesh primitives, fire as
# cosmetic (collision=none) primitives. Keep terse: every token spent
# describing the schema is a token not spent on the scene (budget rule B-2).
_FIELD_NOTES: list[str] = [
    'schema_version: the literal string "1"',
    "name: the scene's short display name (max 80 chars)",
    "description: one-sentence summary of the scene (max 500 chars)",
    "rooms: a list containing EXACTLY ONE room object",
    "  room.id: snake_case identifier (lowercase letters, digits, underscore)",
    "  room.size: {x, y, z} in meters; every axis 1.0-50.0 (y is height)",
    "  room.objects: up to 24 objects; room.lights: up to 24 lights",
    "  object.kind='primitive' -> set 'primitive' to one of CubeMesh, CylinderMesh,"
    " SphereMesh, PlaneMesh, PrismMesh, TorusMesh and meshy_prompt=null",
    "  object.kind='custom_model' -> set primitive=null and put a short"
    " asset-description prompt in meshy_prompt",
    "  every object: unique snake_case id, short name, position / rotation_deg /"
    " scale as {x, y, z} (meters and degrees; y up, origin at room floor center)",
    "  object.collision: box | cylinder | sphere | mesh | none"
    " (use none for cosmetic-only things like fire or window glass)",
    "  object.type: door | window | sconce | torch | painting | mirror |"
    " chandelier | fireplace | table | round_table | chair | bench | shelf |"
    " rug | barrel | crate | plant — tag EVERY object with its closest type;"
    " the builder then applies type-correct sizing/mounting defaults (omit"
    " the field only when no type fits at all)",
    "  windows: a thin CubeMesh (near-flat scale on one axis); fire: cosmetic"
    " primitives (e.g. CylinderMesh logs + SphereMesh flames) with collision=none",
    "  wall-mounted objects (windows, doors, paintings, sconces, mirrors,"
    " torches, tapestries): add \"mount\": {anchor, relation, offset_along,"
    " height} and the builder positions them flush in the wall for you —"
    "    anchor: wall_north | wall_south | wall_east | wall_west | floor | ceiling",
    "    relation: embedded (sits IN the wall, e.g. a window) | adjacent"
    " (flat against the wall, e.g. a painting) — walls only; floor takes"
    " relation=on; ceiling takes relation=hanging",
    "    offset_along: meters along the wall from its center (-50..50);"
    " height: meters from the floor to the object's BOTTOM edge for walls"
    " (-50..50; a window's sill)",
    "    heights (bottom edge): windows 0.8-1.5; paintings 1.4-1.8;"
    " sconces/torches 1.8-2.2; doors and other floor-reaching openings:"
    " height EXACTLY 0 — the bottom edge rests on the floor",
    "  floor-standing furniture (tables, chairs, beds, shelves, crates,"
    " barrels): add \"mount\": {\"anchor\": \"floor\", \"relation\": \"on\"}"
    " so the builder rests each piece exactly on the floor — never leave"
    " furniture floating",
    "  chairs/stools go BESIDE tables with clearance (~0.5 m from the table"
    " edge, not overlapping it); the builder pushes overlapping furniture"
    " apart deterministically, but place them separated to keep your layout",
    "  associations (keep a table/chair group together): chairs, stools and"
    " other seats around a table get \"parent_id\": <the table's id>,"
    " \"association\": \"furniture_set\"; decorative clusters (vases on a"
    " shelf, candles around an altar) use \"association\": \"decor_group\"",
    "    parent_id must name an object EARLIER in the objects list — emit"
    " the table (or anchor piece) BEFORE its chairs/decor children",
    "    the builder pulls each child within its cap so groups never drift:"
    " furniture_set stays within 1.5 m of its parent, decor_group within"
    " 2.5 m; set \"max_distance\": <meters> to force a tighter radius",
    "    association fields are OPTIONAL — lone furniture omits them",
    "  multi-part fixtures are associated: a fireplace's hearth slab, logs"
    " and fire are parent_id children of the fireplace (furniture_set);"
    " a chandelier's rod/chain is a child of the chandelier fixture",
    "  hanging rods and chains: mount.height = 0 (attach AT the ceiling);"
    " the drop length lives ONLY in scale.y — never set both, the builder"
    " treats height as the distance from the ceiling to the object top",
    "  honor wall assignments exactly: \"the main door is on the OPPOSITE"
    " wall\" means a different wall anchor than the fireplace's wall; do"
    " not stack independent fixtures on one wall when the request spreads"
    " them across walls",
    "  respect stated room proportions: \"twice as long as wide\" means"
    " size.x = 2 x size.z (x is the long axis)",
    "  leave >= 0.5 m of tangent spacing between fixtures mounted on the"
    " same wall (the builder also enforces this)",
    "  doors and gates: relation embedded with a THIN thickness like"
    " windows (scale.z 0.1-0.2) — never adjacent with a thick scale; the"
    " door panel sits IN the wall opening, protruding only slightly",
    "  fixture lights (sconce, fireplace, chandelier): give the light the"
    " SAME mount as its fixture — same anchor, relation, offset_along and"
    " height — or parent_id the light to the fixture object; a fixture's"
    " light is never a free-floating room light",
    "  chandeliers: ceiling drop (scale.y) must keep the fixture bottom"
    " above 2.2 m — in a 4 m room that means scale.y <= 1.8; the builder"
    " clamps drops that hang into head-height space",
    "  objects with mount keep position/rotation_deg but the builder"
    " overrides them from the mount — put the free-placement values you"
    " would use, they are only a fallback",
    "  scale of a mounted object is its real-world size {width, height,"
    " thickness} — thickness is the axis poking through/along the wall",
    "  light: kind omni | spot | directional; energy 0.1-16.0; color hex #rrggbb",
    "  room.navmesh_hint: {floor_y: number, walkable_area: full_floor | center_only}",
    "player_spawn: {position: {x, y, z}, facing_deg: 0.0-360.0} inside the room",
]


def _schema_digest() -> str:
    """P-2: summarize required fields straight from the Pydantic model."""
    required: list[str] = []
    for name, field in SceneDescription.model_fields.items():
        if field.is_required():
            required.append(name)
    return ", ".join(required)


_SYSTEM_TEMPLATE = (
    "You are a scene generator for a VR world builder. "
    "Reply with ONE JSON object and nothing else.\n"
    "Required top-level keys: {required}.\n"
    "Schema notes:\n{notes}\n"
    "Rules: valid JSON only; no markdown; no comments; no trailing commas; "
    "every list field may be empty; obey the stated caps."
)


_PROMPT_VERSION = "wb025-catalog-10"  # v10: catalog type vocabulary line
# (WB-025 R-3) — objects carry `type` so engine/catalog.py can own sizing/
# mounting defaults; supersedes v9


def _to_chatml(messages: list[dict[str, str]]) -> str:
    """Flatten chat messages into the native endpoint's single prompt.

    Native /api/v1/generate takes one string, so the ChatML envelope is
    assembled here (same shape llm.complete would build, plus a system
    turn and the prefilled-empty-think assistant opening).
    """
    parts = [
        f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>" for m in messages
    ]
    parts.append("<|im_start|>assistant\n<think>\n\n</think>\n\n")
    return "\n".join(parts)


def build_flat_prompt(user_prompt: str) -> tuple[str, str]:
    """Return (chatml_prompt, prompt_version) for a scene request."""
    return _to_chatml(build_messages(user_prompt)), _PROMPT_VERSION


def build_repair_flat_prompt(
    user_prompt: str, bad_json: str, error: str
) -> tuple[str, str]:
    """Flat prompt for the single repair round (D-2: exactly one retry)."""
    return (
        _to_chatml(build_repair_messages(user_prompt, bad_json, error)),
        _PROMPT_VERSION + "+repair",
    )


def build_messages(user_prompt: str) -> list[dict[str, str]]:
    """Return [system, user] messages for a scene-generation request (P-1)."""
    system = _SYSTEM_TEMPLATE.format(
        required=_schema_digest(), notes="\n".join(_FIELD_NOTES)
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user_prompt.strip()},
    ]


def build_repair_messages(user_prompt: str, bad_json: str, error: str) -> list[dict[str, str]]:
    """Messages for the single grammar-repair round (spec decision: 1 retry).

    Shows the model its failed output and the parser error so it can correct
    within the same grammar constraint.
    """
    msgs = build_messages(user_prompt)
    msgs.append(
        {
            "role": "assistant",
            "content": bad_json[:4000],
        }
    )
    msgs.append(
        {
            "role": "user",
            "content": (
                "Your reply was rejected: " + error[:500] + "\n"
                "Reply again with the corrected single JSON object."
            ),
        }
    )
    return msgs
