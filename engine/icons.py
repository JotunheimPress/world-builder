"""WB-044 phase 1 — the icon pipeline: generate a top-down icon per catalog
type, normalize it (chroma background removal + trim), store it in the
user data root's library. Generation is one-time per type; assembly
(mapgen.assemble_battlemap) composes maps from the library without the
model, so geometry is always ours."""

from __future__ import annotations

ICON_MAX_SIDE = 256

_PROMPT = ("a top-down view of a single {type} for a fantasy tabletop "
           "battlemap game asset, centered on a solid pure green background, "
           "seen from directly above, orthographic, hand-painted fantasy "
           "style, colorful, crisp edges, no shadows on the background")


def icon_prompt(type_name: str) -> str:
    return _PROMPT.format(type=type_name.replace("_", " "))


def normalize_icon(png: bytes, max_side: int = ICON_MAX_SIDE) -> bytes:
    """Remove the chroma background (sampled from the corners), trim to the
    object's bounding box, downscale to `max_side`. Deterministic."""
    import io

    from PIL import Image

    img = Image.open(io.BytesIO(png)).convert("RGBA")
    w, h = img.size
    px = img.load()
    # the background color: the corner median
    corners = [px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1]]
    bg = tuple(sorted(c[i] for c in corners)[1] for i in range(3))
    dist = lambda p: abs(p[0] - bg[0]) + abs(p[1] - bg[1]) + abs(p[2] - bg[2])
    thresh = 150
    minx, miny, maxx, maxy = w, h, -1, -1
    for y in range(h):
        for x in range(w):
            p = px[x, y]
            if dist(p) < thresh:
                px[x, y] = (p[0], p[1], p[2], 0)
            else:
                minx, miny = min(minx, x), min(miny, y)
                maxx, maxy = max(maxx, x), max(maxy, y)
    if maxx < 0:                      # everything looked like background
        raise ValueError("icon normalization found no object")
    cropped = img.crop((minx, miny, maxx + 1, maxy + 1))
    side = max(cropped.size)
    if side > max_side:
        f = max_side / side
        cropped = cropped.resize((max(1, round(cropped.width * f)),
                                  max(1, round(cropped.height * f))),
                                 Image.LANCZOS)
    buf = io.BytesIO()
    cropped.save(buf, "PNG")
    return buf.getvalue()


def library_icon_path(type_name: str):
    """The library entry for `type` (the WB-004 convention): under the
    user data root's library/icons/."""
    import userdata

    return userdata.user_root() / "library" / "icons" / (type_name + ".png")


def store_icon(type_name: str, png: bytes, provenance: dict) -> str:
    """Write the normalized icon + its provenance JSON into the library.
    Returns the library-relative path."""
    import json

    import userdata

    path = library_icon_path(type_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)
    (path.parent / (type_name + ".json")).write_text(
        json.dumps(provenance, indent=1, sort_keys=True) + "\n",
        encoding="utf-8")
    return "library/icons/" + type_name + ".png"


def load_icon(type_name: str):
    """The stored RGBA icon bytes for `type`, or None when not in the
    library."""
    path = library_icon_path(type_name)
    return path.read_bytes() if path.is_file() else None
