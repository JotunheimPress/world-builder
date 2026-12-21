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
    fx, fz = (x / max(size_x, 0.001)) + 0.5, (z / max(size_z, 0.001)) + 0.5
    fx, fz = min(max(fx, 0.0), 1.0), min(max(fz, 0.0), 1.0)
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


SKETCH_MARGIN = 0.06   # the room occupies (1 - 2*margin) of the sketch canvas


def room_rect(size_x_m: float, size_z_m: float, w: int, h: int,
              margin: float = 0.0) -> tuple:
    """The room rectangle inside a w×h canvas, aspect-PRESERVING and
    centered (WB-047 #46.1): the same geometry the control sketch draws,
    the grid overlays and the labels map against — a "5-ft" cell stays
    square for any room shape. margin keeps a border band free."""
    avail_w, avail_h = w * (1 - 2 * margin), h * (1 - 2 * margin)
    scale = min(avail_w / size_x_m, avail_h / size_z_m)
    rw, rh = size_x_m * scale, size_z_m * scale
    return (w - rw) / 2, (h - rh) / 2, rw, rh


def sketch_geometry(scene: dict, px: int = 1024) -> tuple:
    """The control-sketch geometry (R-10.5): the room rectangle inside a
    square canvas, aspect-preserving with a margin. Shared by the sketch
    renderer, the sketch-frame grid and the sketch-frame label mapping, so
    a label's coordinates are the same system the control image was drawn
    in."""
    room = scene["rooms"][0]
    sx, sz = float(room["size"]["x"]), float(room["size"]["z"])
    return room_rect(sx, sz, px, px, SKETCH_MARGIN)


def render_control_sketch(scene: dict, px: int = 1024) -> bytes:
    """R-10.5 — the grid-free control sketch, rendered from the scene JSON:
    the room as a thick-walled rectangle, each object as a footprint at its
    resolved position. Deterministic, and the same geometry maps the
    labeled twin's chips (label_map frame='sketch'). Footprint size is an
    approximation from the object's scale (the schema stores a scale
    multiplier, not world dimensions) — the canny signal needs a visible
    blob of roughly the right size in roughly the right place."""
    import io

    from PIL import Image, ImageDraw

    room = scene["rooms"][0]
    img = Image.new("RGB", (px, px), (255, 255, 255))
    d = ImageDraw.Draw(img)
    l, t, rw, rh = sketch_geometry(scene, px)
    sx, sz = float(room["size"]["x"]), float(room["size"]["z"])
    wall = max(4, round(min(rw, rh) * 0.03))
    d.rectangle([l, t, l + rw, t + rh], outline=(0, 0, 0), width=wall)
    for obj in room.get("objects") or []:
        pos = obj.get("position") or {}
        sc = obj.get("scale") or {}
        # scene positions are ROOM-CENTERED (x in [-sx/2, sx/2]) — the
        # drawio renderer's convention; a corner-origin mapping piled every
        # icon at the room's top-left (owner live check 2026-12-12)
        cx = l + (0.5 + float(pos.get("x", 0.0)) / sx) * rw
        cy = t + (0.5 + float(pos.get("z", 0.0)) / sz) * rh
        px_m = rw / sx
        fw = min(max(0.5, float(sc.get("x", 1.0)) * 0.6) * px_m, rw * 0.4)
        fh = min(max(0.5, float(sc.get("z", 1.0)) * 0.6) * px_m, rh * 0.4)
        d.rectangle([cx - fw / 2, cy - fh / 2, cx + fw / 2, cy + fh / 2],
                    fill=(150, 150, 150), outline=(0, 0, 0), width=3)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def label_map(png: bytes, scene: dict, frame: str = "frame",
              style: str = "names") -> bytes:
    """The labeled review twin: markers at each object's plan position.

    frame — the coordinate system the art was conditioned in: "frame"
    maps scene meters across the whole image (the drawio-control case,
    best effort); "sketch" maps through `sketch_geometry`, the exact
    system the control sketch was drawn in (R-10.5), so chips land where
    the sketch placed the objects.

    style — "names" draws name chips; "numbers" draws numbered circles
    plus a legend panel appended to the right (name list always truthful,
    independent of where the model painted). The clean PNG is never
    touched; this twin is saved beside it."""
    import io

    from PIL import Image, ImageDraw, ImageFont

    room = scene["rooms"][0]
    sx, sz = float(room["size"]["x"]), float(room["size"]["z"])
    img = Image.open(io.BytesIO(png)).convert("RGBA")
    w, h = img.size
    if frame == "sketch":
        l0, t0, rw, rh = sketch_geometry(scene, w)

        def map_xy(xm, zm):
            return l0 + (0.5 + xm / sx) * rw, t0 + (0.5 + zm / sz) * rh
    else:
        # WB-047 #46.1: the same aspect-correct rect draw_grid uses —
        # grid, art framing and labels now agree (full-frame mapping gave
        # non-square "5-ft" cells and labels near the frame edges)
        l0, t0, rw, rh = room_rect(sx, sz, w, h)

        def map_xy(xm, zm):
            return l0 + (0.5 + xm / sx) * rw, t0 + (0.5 + zm / sz) * rh

    font = ImageFont.load_default(size=18)
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    placed = []                            # boxes already drawn (nudge order)
    chips = []
    for idx, obj in enumerate(room.get("objects") or [], start=1):
        pos = obj.get("position") or {}
        x, y = map_xy(float(pos.get("x", 0.0)), float(pos.get("z", 0.0)))
        text = obj.get("name") or obj.get("id") or "object"
        if style == "numbers":
            r = 14
            l, t2, r2, b = x - r, y - r, x + r, y + r
        else:
            l, t2, r2, b = d.textbbox((x, y), text, font=font, anchor="mm")
        # clamp inside the frame — wall/edge objects would hang off the map
        if l < 2:
            x += 2 - l
        elif r2 > w - 2:
            x += (w - 2) - r2
        if t2 < 2:
            y += 2 - t2
        elif b > h - 2:
            y += (h - 2) - b
        l, t2, r2, b = ((x - r, y - r, x + r, y + r) if style == "numbers"
                        else d.textbbox((x, y), text, font=font, anchor="mm"))
        pad = 3

        def _box(px_, py_):
            if style == "numbers":
                return [px_ - r - pad, py_ - r - pad,
                        px_ + r + pad, py_ + r + pad]
            l, t2, r2, b = d.textbbox((px_, py_), text, font=font,
                                       anchor="mm")
            return [l - pad, t2 - pad, r2 + pad, b + pad]

        def _hits(bx):
            return any(not (bx[2] < p[0] or bx[0] > p[2]
                            or bx[3] < p[1] or bx[1] > p[3]) for p in placed)

        box = _box(x, y)
        while _hits(box) and box[3] < h - 2:
            y += 20
            box = _box(x, y)
        # WB-047 #46.4: the nudge never leaves the frame — a chip pushed
        # past the bottom edge is pulled back inside …
        if box[3] > h - 2:
            y -= box[3] - (h - 2)
            box = _box(x, y)
        if box[1] < 2:
            y += 2 - box[1]
            box = _box(x, y)
        # … and a chip already clamped to the bottom (the downward loop
        # never ran for it) tries UPWARD before accepting an overlap
        while _hits(box) and box[1] > 2:
            y -= 20
            box = _box(x, y)
            if box[1] < 2:
                y += 2 - box[1]
                box = _box(x, y)
                break
        placed.append(box)
        chips.append((idx, x, y, text))
        if style == "numbers":
            d.ellipse([x - r, y - r, x + r, y + r],
                      fill=(255, 255, 255, 230), outline=(20, 20, 20, 255),
                      width=2)
            d.text((x, y), str(idx), font=font, fill=(20, 20, 20, 255),
                   anchor="mm")
        else:
            d.rectangle(box, fill=(255, 255, 255, 200))
            d.text((x, y), text, font=font, fill=(20, 20, 20, 255),
                   anchor="mm")
    out = Image.alpha_composite(img, overlay)
    if style == "numbers":
        # the legend panel: appended right, always truthful about intent
        panel_w = 280
        canvas = Image.new("RGBA", (w + panel_w, h), (255, 255, 255, 255))
        canvas.paste(out, (0, 0))
        d2 = ImageDraw.Draw(canvas)
        y = 16
        px0 = w                                   # the panel's left edge
        d2.text((px0 + panel_w / 2, y), "Objects", font=font,
                fill=(0, 0, 0, 255), anchor="ma")
        y += 30
        for idx, _x, _y, text in chips:
            d2.text((px0 + panel_w - 12, y), f"{idx}  {text}", font=font,
                    fill=(20, 20, 20, 255), anchor="ra")
            y += 24
            if y > h - 24:
                break
        out = canvas
    buf = io.BytesIO()
    out.convert("RGB").save(buf, "PNG")
    return buf.getvalue()


def _grid_cells(size_x_m: float, size_z_m: float) -> tuple:
    return (max(1, round(_feet(size_x_m) / 5)),
            max(1, round(_feet(size_z_m) / 5)))


def _draw_grid_rect(d, l: float, t: float, rw: float, rh: float,
                    size_x_m: float, size_z_m: float,
                    line=(30, 30, 30, 64)) -> None:
    """The 5-foot grid inside one rectangle (cells across = room feet/5)."""
    cols, rows = _grid_cells(size_x_m, size_z_m)
    for i in range(1, cols):
        x = l + rw * i / cols
        d.line([(x, t), (x, t + rh)], fill=line, width=1)
    for j in range(1, rows):
        y = t + rh * j / rows
        d.line([(l, y), (l + rw, y)], fill=line, width=1)


def draw_grid(png: bytes, size_x_m: float, size_z_m: float,
              frame: str = "frame", scene: dict | None = None) -> bytes:
    """R-3.1/R-3.2 — the programmatic 5-foot grid, drawn over the ROOM's
    rect, not the bare image box (WB-047 #46.1): frame="sketch" uses the
    sketch geometry the art was conditioned on; frame="frame" uses the
    aspect-correct centered rect, so a non-square room keeps SQUARE cells
    instead of 128×171 px slivers."""
    import io

    from PIL import Image, ImageDraw

    img = Image.open(io.BytesIO(png)).convert("RGBA")
    w, h = img.size
    if frame == "sketch" and scene is not None:
        l0, t0, rw, rh = sketch_geometry(scene, w)
    else:
        l0, t0, rw, rh = room_rect(size_x_m, size_z_m, w, h)
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    _draw_grid_rect(ImageDraw.Draw(overlay), l0, t0, rw, rh,
                    size_x_m, size_z_m)
    out = Image.alpha_composite(img, overlay).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()


def assemble_battlemap(scene: dict, icons: dict, px: int = 1024,
                       floor_tile: bytes | None = None) -> bytes:
    """WB-044 D-4 — the composed battlemap: floor tile, exact 5-ft grid,
    walls with door gaps and window marks, then the library icons pasted
    at their resolved positions and world footprints. Everything here is
    deterministic code — the model's only contributions are the icons and
    the floor tile. Use `label_map(frame='sketch')` for the labeled twin:
    same geometry, so chips sit exactly on the icons."""
    import io

    from PIL import Image, ImageDraw

    room = scene["rooms"][0]
    sx, sz = float(room["size"]["x"]), float(room["size"]["z"])
    img = Image.new("RGB", (px, px), (238, 230, 211))       # parchment margin
    d = ImageDraw.Draw(img)
    l, t, rw, rh = sketch_geometry(scene, px)
    # floor: the tile tiled across the room rect (clipped to it)
    floor = Image.new("RGB", (round(rw), round(rh)), (222, 208, 180))
    if floor_tile:
        tile = Image.open(io.BytesIO(floor_tile)).convert("RGB")
        for ty in range(0, floor.height, tile.height):
            for tx in range(0, floor.width, tile.width):
                floor.paste(tile, (tx, ty))
    img.paste(floor, (round(l), round(t)))
    # walls
    wall = max(4, round(min(rw, rh) * 0.03))
    d.rectangle([l, t, l + rw, t + rh], outline=(56, 40, 30), width=wall)
    d2 = ImageDraw.Draw(img)
    for obj in room.get("objects") or []:
        typ = (obj.get("type") or "")
        mount = obj.get("mount") or {}
        pos = obj.get("position") or {}
        sc = obj.get("scale") or {}
        cx = l + (0.5 + float(pos.get("x", 0.0)) / sx) * rw
        cy = t + (0.5 + float(pos.get("z", 0.0)) / sz) * rh
        px_m = rw / sx                        # uniform px per meter
        # 0.5 m floor: sub-square objects must still be visible
        fw = min(max(0.5, float(sc.get("x", 1.0)) * 0.6) * px_m, rw * 0.4)
        fh = min(max(0.5, float(sc.get("z", 1.0)) * 0.6) * px_m, rh * 0.4)
        if typ in ("door", "window"):
            # a wall feature, by TYPE — never a pasted icon (their library
            # icons carry opaque backgrounds that break the wall/floor)
            color = (146, 104, 58) if typ == "door" else (176, 205, 224)
            d2.rectangle([cx - fw / 2, cy - fh / 2,
                          cx + fw / 2, cy + fh / 2], fill=color,
                         outline=(56, 40, 30), width=2)
            continue
        icon = icons.get(typ)
        if icon is None:
            d2.rectangle([cx - fw / 2, cy - fh / 2,
                          cx + fw / 2, cy + fh / 2],
                         fill=(170, 170, 170), outline=(0, 0, 0), width=2)
            continue
        im = Image.open(io.BytesIO(icon)).convert("RGBA")
        f = min(fw / im.width, fh / im.height, 3.0)   # never over-scale
        im = im.resize((max(1, round(im.width * f)),
                        max(1, round(im.height * f))), Image.LANCZOS)
        img.paste(im, (round(cx - im.width / 2), round(cy - im.height / 2)),
                  im)
    # the exact grid, drawn over the room only
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    _draw_grid_rect(ImageDraw.Draw(overlay), l, t, rw, rh, sx, sz)
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
