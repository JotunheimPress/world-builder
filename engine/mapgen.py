"""WB-039 R-2/R-3 — battlemap prompt assembly and the 5-foot grid overlay.

`build_map_prompt` is a pure function: user prompt (verbatim seed), object
sentences derived from the RESOLVED scene (never a prompt diff), light-source
atmosphere phrases, the fixed style suffix, and the user's Map notes verbatim
last (R-2.1). `draw_grid` overlays the 5-foot grid programmatically after the
image returns — model-drawn grids are unreliable at exact scale (R-3).
"""
from __future__ import annotations

FT_PER_M = 3.28084

_LIGHT_PHRASES = (
    ("fireplace", "has a cheery fire burning on the hearth"),
    ("torch", "is lit by wall torches"),
    ("sconce", "is lit by wall torches"),
    ("chandelier", "sits under a glowing chandelier"),
)


def _feet(meters: float) -> int:
    return max(1, round(meters * FT_PER_M))


def _wall_word(anchor: str) -> str:
    return {"wall_north": "north", "wall_south": "south",
            "wall_east": "east", "wall_west": "west"}[anchor]


def _along_phrase(anchor: str, offset_along: float, wall_len: float) -> str:
    """R-2.3: relative position along the wall, in thirds. `offset_along` is
    meters from the wall's center (prompt_builder contract), so the fraction
    along the wall is 0.5 + offset/wall_len. North/south walls run
    west–east; east/west walls run north–south."""
    span = max(wall_len, 0.001)
    t = min(max(0.5 + offset_along / span, 0.0), 1.0)
    if anchor in ("wall_north", "wall_south"):
        ends = ("toward the west end", "centered", "toward the east end")
    else:
        ends = ("toward the north end", "centered", "toward the south end")
    return ends[0 if t < 1 / 3 else 1 if t < 2 / 3 else 2]


def _floor_phrase(x: float, z: float, size_x: float, size_z: float) -> str:
    """R-2.3 floor placement prose: center, named corners. x grows east,
    z grows south (north = smaller z) — the builder's axes."""
    fx, fz = x / max(size_x, 0.001), z / max(size_z, 0.001)
    if 1 / 3 <= fx <= 2 / 3 and 1 / 3 <= fz <= 2 / 3:
        return "in the middle of the room"
    ns = "north" if fz < 0.5 else "south"
    ew = "west" if fx < 0.5 else "east"
    return f"in the {ns}{ew} corner of the room"


def _object_sentence(obj: dict, room: dict, by_id: dict) -> str:
    name = obj.get("name") or obj.get("id") or "an object"
    mount = obj.get("mount")
    if mount and str(mount.get("anchor", "")).startswith("wall_"):
        size = room["size"]
        wall_len = size["x"] if mount["anchor"] in ("wall_north", "wall_south") \
            else size["z"]
        along = _along_phrase(mount["anchor"], float(mount.get("offset_along", 0.0)),
                              float(wall_len))
        return f"a {name} on the {_wall_word(mount['anchor'])} wall, {along}"
    parent = by_id.get(obj.get("parent_id"))
    if parent:
        return f"a {name} beside the {parent.get('name') or parent.get('id')}"
    pos = obj.get("position") or {}
    return f"a {name} {_floor_phrase(float(pos.get('x', 0.0)), float(pos.get('z', 0.0)), room['size']['x'], room['size']['z'])}"


def _light_phrase(room: dict) -> str:
    """R-2.4: typed light fixtures set the atmosphere; with none, daylight
    when a window is present, dim lamplight otherwise."""
    types = {(o.get("type") or "").lower() for o in room.get("objects") or []}
    for kind, phrase in _LIGHT_PHRASES:
        if any(kind in t for t in types if t):
            return f"The room {phrase}"
    if any("window" in t for t in types if t):
        return "The room is in daylight"
    return "The room is in dim lamplight"


def style_suffix(room: dict) -> str:
    """R-2.5 + the 2026-12-12 map-vocabulary rework: lead with the strict
    top-down orthographic framing a battlemap needs — the model's training
    data otherwise pulls every render toward a perspective room interior.
    Room meters convert to feet (battlemap convention), rounded."""
    fx, fz = _feet(room["size"]["x"]), _feet(room["size"]["z"])
    return (f"Top-down view from directly above, orthographic: a 2D battle "
            f"map of a {fx} by {fz} foot room in the style of a D&D battlemap "
            "for a table-top gaming session, drawn as fantasy cartography in "
            "color. The floor fills the whole frame as seen from above; "
            "furniture and objects are viewed from directly overhead; walls "
            "appear only as the room's outer boundary. Exactly one room — a "
            "single enclosed area; nothing outside the walls; no additional "
            "rooms or buildings. No first-person view, no ceiling, no horizon.")


def build_map_prompt(prompt: str, scene: dict, map_notes: str = "",
                     objects: bool = True) -> str:
    """R-2.1/R-2.7 — the assembled battlemap prompt. `scene` is the resolved
    scene JSON (schema v1, one room); `prompt` is the generation prompt,
    verbatim; `map_notes` is appended verbatim last (empty means omitted).
    `objects=False` (R-10.3) drops the object sentences — under ControlNet
    the sketch carries placement, and the prose fights it."""
    room = scene["rooms"][0]
    by_id = {o.get("id"): o for o in room.get("objects") or []}
    parts = [prompt.strip()]
    sentences = [_object_sentence(o, room, by_id)
                 for o in room.get("objects") or []] if objects else []
    if sentences:
        parts.append("The room contains " + "; ".join(sentences) + ".")
    parts.append(_light_phrase(room))
    parts.append(style_suffix(room))
    notes = (map_notes or "").strip()
    if notes:
        parts.append(notes)
    return " ".join(p for p in parts if p)


def label_map(png: bytes, scene: dict) -> bytes:
    """The labeled review twin (owner request, 2026-12-12): the finished
    battlemap with each object's name drawn at its resolved plan position —
    x across (east), z down (south), scaled to the image, matching
    `draw_grid`'s frame convention. The clean PNG stays untouched; this is
    saved beside it so the owner can see what the model placed where."""
    import io

    from PIL import Image, ImageDraw, ImageFont

    room = scene["rooms"][0]
    size_x, size_z = float(room["size"]["x"]), float(room["size"]["z"])
    img = Image.open(io.BytesIO(png)).convert("RGBA")
    w, h = img.size
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    font = ImageFont.load_default(size=18)
    placed = []                            # boxes already drawn (nudge order)
    for obj in room.get("objects") or []:
        pos = obj.get("position") or {}
        x = (float(pos.get("x", 0.0)) / size_x) * w
        y = (float(pos.get("z", 0.0)) / size_z) * h
        text = obj.get("name") or obj.get("id") or "object"
        l, t, r, b = d.textbbox((x, y), text, font=font, anchor="mm")
        # clamp inside the frame — wall/edge objects would hang off the map
        if l < 2:
            x += 2 - l
        elif r > w - 2:
            x += (w - 2) - r
        if t < 2:
            y += 2 - t
        elif b > h - 2:
            y += (h - 2) - b
        l, t, r, b = d.textbbox((x, y), text, font=font, anchor="mm")
        pad = 3
        box = [l - pad, t - pad, r + pad, b + pad]
        # nudge down past already-placed labels so nothing hides another
        def _hits(bx):
            return any(not (bx[2] < p[0] or bx[0] > p[2]
                            or bx[3] < p[1] or bx[1] > p[3]) for p in placed)
        while _hits(box) and b < h - 2:
            y += 20
            l, t, r, b = d.textbbox((x, y), text, font=font, anchor="mm")
            box = [l - pad, t - pad, r + pad, b + pad]
        placed.append(box)
        d.rectangle(box, fill=(255, 255, 255, 200))
        d.text((x, y), text, font=font, fill=(20, 20, 20, 255), anchor="mm")
    out = Image.alpha_composite(img, overlay).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()


def draw_grid(png: bytes, size_x_m: float, size_z_m: float) -> bytes:
    """R-3.1/R-3.2 — the programmatic 5-foot grid: `round(room_feet / 5)`
    cells across (x) and down (z), thin low-opacity lines. Deterministic:
    the same PNG and room size answer byte-identical output."""
    import io

    from PIL import Image, ImageDraw

    img = Image.open(io.BytesIO(png)).convert("RGBA")
    w, h = img.size
    cols = max(1, round(_feet(size_x_m) / 5))
    rows = max(1, round(_feet(size_z_m) / 5))
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    line = (30, 30, 30, 64)
    for i in range(1, cols):
        x = round(w * i / cols)
        d.line([(x, 0), (x, h)], fill=line, width=1)
    for j in range(1, rows):
        y = round(h * j / rows)
        d.line([(0, y), (w, y)], fill=line, width=1)
    out = Image.alpha_composite(img, overlay).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()
