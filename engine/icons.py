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


def normalize_icon(png: bytes, max_side: int = ICON_MAX_SIDE,
                   thresh: int = 110) -> bytes:
    """Remove the chroma background, trim to the object's bounding box,
    downscale to `max_side`. Deterministic.

    Background removal is a FLOOD FILL from the image borders (owner live
    check 2026-12-12): only background connected to the edge is removed,
    so object pixels that happen to match the background color survive —
    a plain color-distance wipe left holes and see-through icons."""
    import io
    from collections import deque

    from PIL import Image

    img = Image.open(io.BytesIO(png)).convert("RGBA")
    w, h = img.size
    px = img.load()
    corners = [px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1]]
    bg = tuple(sorted(c[i] for c in corners)[1] for i in range(3))

    def close(p) -> bool:
        return (abs(p[0] - bg[0]) + abs(p[1] - bg[1])
                + abs(p[2] - bg[2])) < thresh

    visited = [[False] * w for _ in range(h)]
    q = deque()
    for x in range(w):
        for y in (0, h - 1):
            if close(px[x, y]) and not visited[y][x]:
                visited[y][x] = True
                q.append((x, y))
    for y in range(h):
        for x in (0, w - 1):
            if close(px[x, y]) and not visited[y][x]:
                visited[y][x] = True
                q.append((x, y))
    while q:
        x, y = q.popleft()
        px[x, y] = (px[x, y][0], px[x, y][1], px[x, y][2], 0)
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < w and 0 <= ny < h and not visited[ny][nx] \
                    and close(px[nx, ny]):
                visited[ny][nx] = True
                q.append((nx, ny))
    minx, miny, maxx, maxy = w, h, -1, -1
    for y in range(h):
        for x in range(w):
            if px[x, y][3]:
                minx, miny = min(minx, x), min(miny, y)
                maxx, maxy = max(maxx, x), max(maxy, y)
    if maxx < 0:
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
