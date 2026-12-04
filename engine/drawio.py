"""WB-035 R-1: scene JSON ⇄ drawio (mxGraph) XML round-trip.

`to_drawio(scene)` renders the canonical scene JSON as a `.drawio` file the
embedded plan pane (or the desktop draw.io) displays and edits; 
`from_drawio(xml, base)` merges an edited file back onto the base scene —
drawio XML is an interchange render, never a source of truth (design D-2/D-3).
The LLM never writes this XML; the WB-008 grammar keeps emitting scene JSON.

Conventions (design-wb-035):
  * world coords are room-centered meters (north = -z, screen y = world z),
    matching appcode/ui/plan_view.py;
  * `rotation_deg.y` maps directly to mxGeometry `rotation` (both are
    clockwise in this screen orientation);
  * scale truth is the battle grid: one 5-ft cell = GRID_PX_PER_CELL px, so
    PX_PER_FOOT = 20 and every footprint converts through the same constant;
  * layers bottom→top: Floor, Furniture, Wall-mounted, Grid — the grid is a
    real layer (drawio's background-grid view setting is not portable) and
    regenerates on round-trip (never imported as objects);
  * cell `id` = the scene JSON object/light id, plus a `data-kind` style key,
    so the round-trip is identity-stable.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from xml.sax.saxutils import escape, quoteattr

from engine.catalog import CATALOG
from models.schema import SceneDescription, SceneObject

# ---- scale constants (design D-5) -----------------------------------------

GRID_PX_PER_CELL = 100          # one 5-ft grid cell
PX_PER_FOOT = GRID_PX_PER_CELL / 5.0
FT_PER_METER = 3.28083989501
PX_PER_METER = PX_PER_FOOT * FT_PER_METER

PAGE_MARGIN = 40                # px padding around the room on the page

# Layers, emitted bottom→top (grid last = top of the stack; live order gets
# confirmed against the real drawio UI in R-2's live check). Nine layers per
# R-1.5 (revised 2026-12-03): Background stays empty at drawio defaults; the
# layer a kind lands on IS its rule class (R-3.5 layer-pair checks).
LAYER_BACKGROUND = "Background"
LAYER_ROOM = "Room Boundary"        # locked — the floor cell
LAYER_STRUCTURAL = "Structural"     # part of the wall itself
LAYER_FLOORDECOR = "Floor Decorations"
LAYER_FURNITURE = "Furniture"
LAYER_WALLDECOR = "Wall Decorations"
LAYER_CEILING = "Ceiling Decorations"
LAYER_3D = "3D Game Objects"        # lights + spawn: Godot machinery
LAYER_GRID = "Grid"
LAYER_ORDER = (
    LAYER_BACKGROUND, LAYER_ROOM, LAYER_STRUCTURAL, LAYER_FLOORDECOR,
    LAYER_FURNITURE, LAYER_WALLDECOR, LAYER_CEILING, LAYER_3D, LAYER_GRID,
)
LAYER_IDS = {
    LAYER_BACKGROUND: "1",   # drawio's default layer, renamed
    LAYER_ROOM: "layer_room",
    LAYER_STRUCTURAL: "layer_structural",
    LAYER_FLOORDECOR: "layer_floordecor",
    LAYER_FURNITURE: "layer_furniture",
    LAYER_WALLDECOR: "layer_walldecor",
    LAYER_CEILING: "layer_ceiling",
    LAYER_3D: "layer_3d",
    LAYER_GRID: "layer_grid",
}

GRID_INDOOR = "indoor"
GRID_OUTDOOR = "outdoor"

# ---- catalog kind → shape table (R-1.3; the ONLY place shapes are chosen) --
# style fragment per catalog kind. Objects without a table row (unknown type,
# no type) fall back to _STYLE_BOX with data-kind naming the actual tag.

_STYLE_BOX = "rounded=0;whiteSpace=wrap;html=1;"
_STYLE_ROUNDED = "rounded=1;whiteSpace=wrap;html=1;roundedPerimeter=1;"
_STYLE_ELLIPSE = "ellipse;whiteSpace=wrap;html=1;"
_STYLE_HEX = "shape=hexagon;perimeter=hexagonPerimeter2;whiteSpace=wrap;html=1;"
_STYLE_PROCESS = "shape=process;whiteSpace=wrap;html=1;backgroundOutline=1;"

SHAPE_TABLE: dict[str, str] = {
    "door": _STYLE_ROUNDED,
    "window": _STYLE_PROCESS,
    "sconce": _STYLE_HEX,
    "torch": _STYLE_HEX,
    "mirror": _STYLE_BOX,
    "painting": _STYLE_BOX,
    "fireplace": _STYLE_BOX,
    "round_table": _STYLE_ELLIPSE,
    "chair": _STYLE_ELLIPSE,
    "barrel": _STYLE_ELLIPSE,   # cylinder → top-down circle
    "plant": _STYLE_ELLIPSE,
    "rug": _STYLE_BOX,
    # rect furniture and everything else:
    "table": _STYLE_BOX,
    "bench": _STYLE_BOX,
    "crate": _STYLE_BOX,
    "shelf": _STYLE_BOX,
    "chandelier": _STYLE_BOX,
}

STRUCTURAL_KINDS = {"door", "window", "fireplace"}   # part of the wall itself
WALLDECOR_KINDS = {"sconce", "torch", "mirror", "painting"}
FLOORDECOR_KINDS = {"rug"}
CEILING_KINDS = {"chandelier"}

# R-3.5 layer-pair overlap rules (enforced with the check-only passes):
#  * Wall Decorations × Structural  — always a defect
#  * 3D Game Objects               — overlap-exempt (a light on its fixture
#                                    is correct, not a defect)
#  * Furniture × Room Boundary     — the wall clamp (applied pre-render)
WALL_ANCHORS = ("wall_north", "wall_south", "wall_east", "wall_west")

# ---- import warnings --------------------------------------------------------


@dataclass(frozen=True)
class DrawioWarning:
    code: str        # "unknown_shape" | "room_full" | "no_floor" | ...
    id: str | None
    message: str


# ---- formatting helpers -----------------------------------------------------


def _f(v: float) -> str:
    """Deterministic compact float (3 decimals, no trailing zeros)."""
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def _px(m: float) -> float:
    return m * PX_PER_METER


def _m(px: float) -> float:
    return px / PX_PER_METER


def _cell(cid: str, label: str, style: str, layer_id: str, x: float, y: float,
          w: float, h: float, rotation: float = 0.0) -> str:
    """A vertex mxCell. `style` must already include the data-kind key."""
    rot = f"rotation={_f(rotation)};" if rotation else ""
    return (
        f'      <mxCell id={quoteattr(cid)} value={quoteattr(escape(label))} '
        f'style={quoteattr(style + rot)} vertex="1" parent={quoteattr(layer_id)}>\n'
        f'        <mxGeometry x={quoteattr(_f(x))} y={quoteattr(_f(y))} '
        f'width={quoteattr(_f(w))} height={quoteattr(_f(h))} as="geometry" />\n'
        f'      </mxCell>\n'
    )


def _edge(cid: str, style: str, layer_id: str, x1: float, y1: float,
          x2: float, y2: float) -> str:
    """A standalone edge (grid lines, the spawn facing arrow)."""
    return (
        f'      <mxCell id={quoteattr(cid)} style={quoteattr(style)} '
        f'edge="1" parent={quoteattr(layer_id)}>\n'
        f'        <mxGeometry relative="1" as="geometry">\n'
        f'          <mxPoint x={quoteattr(_f(x1))} y={quoteattr(_f(y1))} as="sourcePoint" />\n'
        f'          <mxPoint x={quoteattr(_f(x2))} y={quoteattr(_f(y2))} as="targetPoint" />\n'
        f'        </mxGeometry>\n'
        f'      </mxCell>\n'
    )


def _shape_for(kind: str | None, obj_kind: str) -> str:
    if kind and kind in SHAPE_TABLE:
        return SHAPE_TABLE[kind]
    if obj_kind == "custom_model":
        return _STYLE_BOX
    return _STYLE_BOX


def _layer_of(kind: str | None, mount_anchor: str | None) -> str:
    """Layer choice (R-1.5): structural kinds win, then mount anchor, then
    kind defaults, then Furniture."""
    if kind in STRUCTURAL_KINDS:
        return LAYER_STRUCTURAL
    if mount_anchor == "ceiling":
        return LAYER_CEILING
    if mount_anchor in WALL_ANCHORS:
        return LAYER_WALLDECOR
    if kind in WALLDECOR_KINDS:
        return LAYER_WALLDECOR
    if kind in CEILING_KINDS:
        return LAYER_CEILING
    if kind in FLOORDECOR_KINDS:
        return LAYER_FLOORDECOR
    return LAYER_FURNITURE


# ---- export -----------------------------------------------------------------


def to_drawio(scene: SceneDescription) -> str:
    """Render the scene as a drawio-editable `.drawio` XML string (R-1)."""
    room = scene.rooms[0]
    sx_m, sz_m = room.size.x, room.size.z
    w_px, h_px = _px(sx_m), _px(sz_m)

    def px(x_m: float) -> float:
        return PAGE_MARGIN + (x_m + sx_m / 2.0) * PX_PER_METER

    def py(z_m: float) -> float:
        return PAGE_MARGIN + (z_m + sz_m / 2.0) * PX_PER_METER

    out: list[str] = []
    out.append(
        f'<mxfile host="world-builder-wb035">\n'
        f'  <diagram id="wb-scene" name={quoteattr(scene.name)}>\n'
        f'    <mxGraphModel dx="1000" dy="800" grid="0" gridSize="10" '
        f'guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" '
        f'pageScale="1" pageWidth={quoteattr(_f(w_px + 2 * PAGE_MARGIN))} '
        f'pageHeight={quoteattr(_f(h_px + 2 * PAGE_MARGIN))} math="0" '
        f'shadow="0">\n'
        f'      <root>\n'
        f'        <mxCell id="0" />\n'
        # drawio layers are the CHILDREN OF THE MODEL ROOT (parent="0"):
        # cell "1" is the default layer (our Background), further layers are
        # its siblings. Layer cells inside "1" are NOT layers — that was the
        # bug the owner caught on the first generated file.
        f'        <mxCell id="1" value={quoteattr(LAYER_BACKGROUND)} '
        f'parent="0" />\n'
    )
    for name in LAYER_ORDER:
        if name == LAYER_BACKGROUND:
            continue
        # drawio persists layer lock as a STYLE key (setCellStyles("locked")),
        # not an XML attribute — the attribute was ignored live.
        style = "locked=1;" if name == LAYER_ROOM else ""
        out.append(
            f'        <mxCell id={quoteattr(LAYER_IDS[name])} '
            f'value={quoteattr(name)} style={quoteattr(style)} '
            f'parent="0" />\n'
        )

    # Room Boundary layer: the room rectangle (locked layer, R-1.5).
    out.append(_cell(
        "room_floor", room.name,
        f"{_STYLE_BOX}data-kind=floor;fillColor=#f5f5f0;",
        LAYER_IDS[LAYER_ROOM], PAGE_MARGIN, PAGE_MARGIN, w_px, h_px,
    ))

    # Objects: Structural / Floor Decorations / Furniture / Wall Decorations
    # / Ceiling Decorations per the kind→layer table (R-1.5). Objects with
    # NO catalog type cannot be classified: they default to Furniture but
    # carry data-class=unassigned (R-6.2 — never silently classified; the
    # pane highlights them and the Accept audit lists them).
    for obj in room.objects:
        kind = obj.type
        anchor = obj.mount.anchor if obj.mount else None
        layer = _layer_of(kind, anchor)
        data_kind = kind or ("custom_model" if obj.kind == "custom_model"
                             else (obj.primitive or "object"))
        style = f"{_shape_for(kind, obj.kind)}data-kind={data_kind};"
        if kind is None:
            style += "data-class=unassigned;"
        if anchor in WALL_ANCHORS + ("ceiling",):
            style += f"data-wall={anchor};"   # R-1.8 wall metadata
        w = _px(obj.scale.x)
        h = _px(obj.scale.z)
        out.append(_cell(
            obj.id, obj.name,
            style,
            LAYER_IDS[layer],
            px(obj.position.x) - w / 2.0, py(obj.position.z) - h / 2.0,
            w, h, rotation=obj.rotation_deg.y,
        ))

    # Lights: small circles in the light's own color — 3D Game Objects
    # layer (R-1.5), overlap-exempt per R-3.5.
    for light in room.lights:
        r = 8.0
        out.append(_cell(
            light.id, light.kind,
            f"ellipse;whiteSpace=wrap;html=1;data-kind=light;"
            f"fillColor={light.color};strokeColor=#2b3550;aspect=fixed;",
            LAYER_IDS[LAYER_3D],
            px(light.position.x) - r, py(light.position.z) - r, 2 * r, 2 * r,
        ))

    # Player spawn marker + facing arrow.
    spawn = scene.player_spawn
    sx_px, sy_px = px(spawn.position.x), py(spawn.position.z)
    out.append(_cell(
        "player_spawn", "spawn",
        "ellipse;whiteSpace=wrap;html=1;data-kind=player_spawn;"
        "fillColor=#3cb45a;strokeColor=#1e5c2e;aspect=fixed;",
        LAYER_IDS[LAYER_3D], sx_px - 8, sy_px - 8, 16, 16,
    ))
    f_rad = math.radians(spawn.facing_deg)
    out.append(_edge(
        "spawn_facing",
        "data-kind=facing;endArrow=block;endFill=1;strokeColor=#3cb45a;"
        "strokeWidth=2;",
        LAYER_IDS[LAYER_3D], sx_px, sy_px,
        sx_px + math.sin(f_rad) * 30, sy_px - math.cos(f_rad) * 30,
    ))

    # Grid layer, topmost (R-1.4).
    if scene.map_kind == GRID_INDOOR:
        out.extend(_grid_squares(LAYER_IDS[LAYER_GRID], w_px, h_px))
    else:
        out.extend(_grid_hexes(LAYER_IDS[LAYER_GRID], w_px, h_px))

    out.append('      </root>\n    </mxGraphModel>\n  </diagram>\n</mxfile>\n')
    return "".join(out)


def _grid_squares(layer_id: str, w_px: float, h_px: float) -> list[str]:
    """Indoor grid: 5-ft square cell edges across the room bounds (R-1.4)."""
    style = ("data-kind=grid;endArrow=none;strokeColor=#c9c9d6;"
             "strokeWidth=1;opacity=60;")
    cells: list[str] = []
    x = 0.0
    while x <= w_px + 0.01:
        cells.append(_edge(f"grid_v_{_f(x)}", style, layer_id,
                           PAGE_MARGIN + x, PAGE_MARGIN,
                           PAGE_MARGIN + x, PAGE_MARGIN + h_px))
        x += GRID_PX_PER_CELL
    y = 0.0
    while y <= h_px + 0.01:
        cells.append(_edge(f"grid_h_{_f(y)}", style, layer_id,
                           PAGE_MARGIN, PAGE_MARGIN + y,
                           PAGE_MARGIN + w_px, PAGE_MARGIN + y))
        y += GRID_PX_PER_CELL
    return cells


def _grid_hexes(layer_id: str, w_px: float, h_px: float) -> list[str]:
    """Outdoor grid: 5-ft hex tiles (across-flats = one cell, flat-top).

    drawio's hexagon is pointy left/right, so the tile is
    w = 2/sqrt(3) * cell (point-to-point), h = cell (flat-to-flat); the
    flat-top tiling steps columns by 3/4 w and offsets odd columns by h/2.
    """
    style = ("shape=hexagon;perimeter=hexagonPerimeter2;whiteSpace=wrap;"
             "html=1;data-kind=grid;fillColor=none;strokeColor=#c9c9d6;"
             "strokeWidth=1;opacity=60;")
    w = GRID_PX_PER_CELL * 2.0 / math.sqrt(3.0)
    h = float(GRID_PX_PER_CELL)
    cells: list[str] = []
    col = 0
    x = 0.0
    while x <= w_px + 0.01:
        y_offset = (h / 2.0) if col % 2 else 0.0
        y = -h / 2.0 + y_offset
        row = 0
        while y <= h_px + 0.01:
            cells.append(_cell(
                f"grid_hex_{col:03d}_{row:03d}", "",
                style, layer_id,
                PAGE_MARGIN + x - w / 2.0, PAGE_MARGIN + y,
                w, h,
            ))
            y += h
            row += 1
        x += 0.75 * w
        col += 1
    return cells


# ---- import -----------------------------------------------------------------


def _style_key(style: str, key: str) -> str | None:
    """Read a `key=value;` pair out of an mxCell style string.

    Returns the LAST match: drawio semantics are last-wins when the same
    key appears twice (e.g. an edited rotation appended after the original).
    """
    found: str | None = None
    for part in (style or "").split(";"):
        if "=" in part:
            k, _, v = part.partition("=")
            if k.strip() == key:
                found = v.strip()
    return found


def _center(geom: ET.Element) -> tuple[float, float]:
    """Center of a vertex geometry (rotation happens around the center)."""
    x = float(geom.get("x") or 0.0)
    y = float(geom.get("y") or 0.0)
    w = float(geom.get("width") or 0.0)
    h = float(geom.get("height") or 0.0)
    return x + w / 2.0, y + h / 2.0


def from_drawio(
    xml: str, base: SceneDescription,
) -> tuple[SceneDescription, list[DrawioWarning]]:
    """Merge an edited `.drawio` file onto `base` (R-3.1 merge semantics).

    Grid-layer cells regenerate (never imported as objects); known ids have
    their transforms updated from geometry; new cells with a known catalog
    `data-kind` become new catalog-default objects; anything else is reported
    as a warning and skipped (the pane's assignment flow, R-3.3, will own
    that interactively). Returns a freshly validated scene copy.
    """
    warnings: list[DrawioWarning] = []
    scene = base.model_copy(deep=True)
    room = scene.rooms[0]
    root = ET.fromstring(xml).find("diagram/mxGraphModel/root")
    if root is None:
        raise ValueError("not a drawio mxGraphModel document")

    layers: dict[str, str] = {}   # layer id -> layer name
    for cell in root.findall("mxCell"):
        cid = cell.get("id") or ""
        # drawio layers are the children of the model root (parent="0"):
        # cell "1" (the default layer) plus any sibling layer cells.
        if cell.get("parent") == "0" and cid != "0" \
                and cell.get("vertex") is None and cell.get("edge") is None:
            layers[cid] = cell.get("value") or ""
    if not layers:
        raise ValueError("no drawio layers found (unwrapped document?)")
    grid_layer = next((lid for lid, name in layers.items()
                       if name == LAYER_GRID), None)
    floor_layer = next((lid for lid, name in layers.items()
                        if name == LAYER_ROOM), None)

    grid_cells = root.findall(
        f"mxCell[@parent='{grid_layer}']") if grid_layer else []
    hexes = any("shape=hexagon" in (c.get("style") or "") for c in grid_cells)
    if grid_cells:
        scene.map_kind = GRID_OUTDOOR if hexes else GRID_INDOOR
    else:
        warnings.append(DrawioWarning("no_grid", None,
                                      "no grid layer; map_kind unchanged"))

    floor_cell = None
    if floor_layer is not None:
        floor_cell = root.find(
            f"mxCell[@parent='{floor_layer}'][@vertex='1']")
    if floor_cell is not None and floor_cell.find("mxGeometry") is not None:
        geom = floor_cell.find("mxGeometry")
        assert geom is not None
        scene.rooms[0].size.x = round(_m(float(geom.get("width") or 0.0)), 3)
        scene.rooms[0].size.z = round(_m(float(geom.get("height") or 0.0)), 3)
        floor_x = float(geom.get("x") or 0.0)
        floor_y = float(geom.get("y") or 0.0)
    else:
        warnings.append(DrawioWarning(
            "no_floor", None, "no floor cell; transforms not resolvable"))
        return scene, warnings

    sx_m, sz_m = scene.rooms[0].size.x, scene.rooms[0].size.z

    def world(geom: ET.Element) -> tuple[float, float]:
        cx, cy = _center(geom)
        return (round(_m(cx - floor_x) - sx_m / 2.0, 3),
                round(_m(cy - floor_y) - sz_m / 2.0, 3))

    spawn_updated = False
    for cell in root.findall("mxCell"):
        cid = cell.get("id") or ""
        style = cell.get("style") or ""
        is_edge = cell.get("edge") is not None
        parent = cell.get("parent") or ""
        if parent == grid_layer or cid in layers.values():
            continue
        geom = cell.find("mxGeometry")
        if geom is None:
            continue

        data_kind = _style_key(style, "data-kind")

        if is_edge:
            if data_kind == "facing":
                src = geom.find("mxPoint[@as='sourcePoint']")
                tgt = geom.find("mxPoint[@as='targetPoint']")
                if src is not None and tgt is not None and not spawn_updated:
                    dx = (float(tgt.get("x") or 0.0)
                          - float(src.get("x") or 0.0))
                    dy = (float(tgt.get("y") or 0.0)
                          - float(src.get("y") or 0.0))
                    scene.player_spawn.facing_deg = round(
                        math.degrees(math.atan2(dx, -dy)) % 360.0, 2)
                continue
            warnings.append(DrawioWarning(
                "ignored_edge", cid,
                "connector ignored (edge associations are a WB-035 horizon "
                "feature)"))
            continue

        if data_kind == "player_spawn":
            x_m, z_m = world(geom)
            scene.player_spawn.position.x = x_m
            scene.player_spawn.position.z = z_m
            spawn_updated = True
            continue

        if data_kind == "light":
            light = next((lt for lt in room.lights if lt.id == cid), None)
            if light is None:
                warnings.append(DrawioWarning(
                    "unknown_light", cid, "light id not in base scene"))
                continue
            x_m, z_m = world(geom)
            light.position.x = x_m
            light.position.z = z_m
            color = _style_key(style, "fillColor")
            if color and color.startswith("#") and len(color) == 7:
                light.color = color
            continue

        if data_kind in ("floor", "grid"):
            continue  # floor consumed above; grid regenerates

        # object cell: existing id → transform update; else new object
        obj = next((o for o in room.objects if o.id == cid), None)
        rotation = float(_style_key(style, "rotation") or 0.0)
        if obj is not None:
            x_m, z_m = world(geom)
            obj.position.x = x_m
            obj.position.z = z_m
            obj.rotation_deg.y = round(rotation, 2)
            obj.scale.x = round(_m(float(geom.get("width")
                                        or obj.scale.x)), 3)
            obj.scale.z = round(_m(float(geom.get("height")
                                        or obj.scale.z)), 3)
        elif data_kind in CATALOG:
            if len(room.objects) >= 24:  # MAX_OBJECTS
                warnings.append(DrawioWarning(
                    "room_full", cid, "object cap reached; shape skipped"))
                continue
            entry = CATALOG[data_kind]
            w, h, d = entry.default_scale
            x_m, z_m = world(geom)
            new_id = "".join(ch if (ch.isalnum() or ch == "_")
                             else "_" for ch in cid)
            if not new_id or new_id[0].isdigit():
                new_id = "wb_" + new_id
            while any(o.id == new_id for o in room.objects):
                new_id += "_x"
            room.objects.append(SceneObject(
                id=new_id, name=cell.get("value") or data_kind,
                kind="primitive",
                primitive="CylinderMesh" if entry.collision == "cylinder"
                else "CubeMesh",
                position={"x": x_m, "y": 0.0, "z": z_m},
                rotation_deg={"x": 0.0, "y": round(rotation, 2), "z": 0.0},
                scale={"x": w, "y": h, "z": d},
                collision=entry.collision, type=data_kind,
            ))
        else:
            warnings.append(DrawioWarning(
                "unknown_shape", cid,
                f"shape {cid!r} has no library mapping (data_kind="
                f"{data_kind!r}); skipped — assign it in the pane"))

    out = SceneDescription(**scene.model_dump())
    return out, warnings



