"""Godot 4 ``.tscn`` text-scene (format 3) emission primitives — WB-010.

Hand-written, reviewable primitives (no runtime introspection or
generation): ``build.py`` composes scenes from these, and the offline
unit tests assert on the emitted text (spec R-2/R-3/R-4/R-5/R-8).

Emission target — Godot 4 text resources, ``format=3``::

    [gd_scene load_steps=3 format=3]

    [sub_resource type="BoxMesh" id="BoxMesh_1"]
    size = Vector3(1, 1, 1)

    [node name="Root" type="Node3D"]

    [node name="Child" type="MeshInstance3D" parent="."]
    transform = Transform3D(1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0)
    mesh = SubResource("BoxMesh_1")

Notes:
  * No ``uid`` attribute is emitted: Godot 4.x parses such scenes and
    assigns UIDs when the project is opened in the editor. Phase 1 emits
    no ``ext_resource`` entries, so ``load_steps`` is always
    ``1 + len(sub_resources)``.
  * ``Transform3D`` text serialization is row-major: the first nine
    floats are the basis ``R * diag(scale)`` rows, the last three are
    the origin (column-vector convention).
  * Node rotation uses Godot's YXZ Euler order (``R = Ry * Rx * Rz``),
    matching what the editor shows as ``rotation`` degrees.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

__all__ = [
    "TscnBuilder",
    "color_from_hex",
    "fmt_float",
    "sanitize_node_name",
    "string_literal",
    "transform3d",
    "vec3",
]

# Characters Godot forbids inside node names (Node::_validate_node_name).
_FORBIDDEN_NAME_CHARS = frozenset('.:/@"%')


def fmt_float(value: float) -> str:
    """Format a float as a Godot-variant scalar literal.

    Integral values print without a fractional part (``1`` not ``1.0``);
    everything else uses Python's shortest round-trip repr so positions
    survive the JSON -> text -> Godot round trip exactly (R-3).
    """
    if not math.isfinite(value):
        raise ValueError(f"non-finite float cannot be serialized: {value!r}")
    if value.is_integer() and abs(value) < 1e16:
        return str(int(value))
    return repr(value)


def vec3(x: float, y: float, z: float) -> str:
    """Format a ``Vector3(x, y, z)`` literal from meter components."""
    return f"Vector3({fmt_float(x)}, {fmt_float(y)}, {fmt_float(z)})"


def color_from_hex(hex_color: str, alpha: float = 1.0) -> str:
    """Format a ``Color(r, g, b, a)`` literal from a ``#rrggbb`` string.

    Channels are converted 0-255 -> 0.0-1.0 and printed with six
    significant digits, matching how the Godot editor serializes them.
    """
    digits = hex_color.lstrip("#")
    if len(digits) != 6 or any(c not in "0123456789abcdefABCDEF" for c in digits):
        raise ValueError(f"expected '#rrggbb' hex color, got {hex_color!r}")
    channels = [int(digits[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    channels.append(alpha)
    rendered = ", ".join(f"{c:.6g}" for c in channels)
    return f"Color({rendered})"


def string_literal(value: str) -> str:
    """Escape ``value`` into a Godot text-resource string literal."""
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\t", "\\t")
        .replace("\r", "\\r")
    )
    return f'"{escaped}"'


def sanitize_node_name(name: str) -> str:
    """Replace characters Godot rejects in node names with ``_``."""
    cleaned = "".join("_" if c in _FORBIDDEN_NAME_CHARS else c for c in name)
    return cleaned.strip() or "Node"


# --- transform math -----------------------------------------------------------


def _mat3_mul(
    a: tuple[tuple[float, ...], ...], b: tuple[tuple[float, ...], ...]
) -> tuple[tuple[float, float, float], ...]:
    """Row-major 3x3 matrix product ``a * b`` (column-vector convention)."""
    return tuple(
        tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3))
        for i in range(3)
    )


def _snap(value: float, eps: float = 1e-14) -> float:
    """Collapse float trig noise (e.g. ``cos(pi/2) -> 6.1e-17``) to ``0.0``."""
    return 0.0 if abs(value) < eps else value


def _euler_yxz_rows(
    euler_rad: tuple[float, float, float],
) -> tuple[tuple[float, float, float], ...]:
    """Rotation matrix rows for Godot's YXZ Euler order: ``Ry * Rx * Rz``."""
    x, y, z = euler_rad
    cx, sx = _snap(math.cos(x)), _snap(math.sin(x))
    cy, sy = _snap(math.cos(y)), _snap(math.sin(y))
    cz, sz = _snap(math.cos(z)), _snap(math.sin(z))
    ry = ((cy, 0.0, sy), (0.0, 1.0, 0.0), (-sy, 0.0, cy))
    rx = ((1.0, 0.0, 0.0), (0.0, cx, -sx), (0.0, sx, cx))
    rz = ((cz, -sz, 0.0), (sz, cz, 0.0), (0.0, 0.0, 1.0))
    return _mat3_mul(ry, _mat3_mul(rx, rz))


def transform3d(
    origin: tuple[float, float, float],
    euler_rad: tuple[float, float, float] = (0.0, 0.0, 0.0),
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0),
) -> str:
    """Format a 12-float ``Transform3D`` literal (basis rows + origin).

    ``euler_rad`` is an ``(x, y, z)`` triple in radians applied in Godot's
    YXZ order; ``scale`` is applied along local axes after rotation
    (``basis = R * diag(scale)``), matching Godot semantics.
    """
    rows = _euler_yxz_rows(euler_rad)
    scaled = tuple(tuple(rows[i][j] * scale[j] for j in range(3)) for i in range(3))
    flat = [scaled[i][j] for i in range(3) for j in range(3)]
    flat.extend(origin)
    return "Transform3D(" + ", ".join(fmt_float(v) for v in flat) + ")"


# --- scene builder ------------------------------------------------------------


@dataclass
class _SubResource:
    res_type: str
    res_id: str
    properties: dict[str, str] = field(default_factory=dict)


@dataclass
class _NodeEntry:
    header: str
    properties: dict[str, str] = field(default_factory=dict)


class TscnBuilder:
    """Accumulates sub-resources and nodes, then renders format-3 text.

    Property values are pre-formatted literal strings — use the module
    helpers (``vec3``, ``color_from_hex``, ``transform3d``,
    ``string_literal``) and the ``SubResource("...")`` reference returned
    by :meth:`add_sub_resource`. Rendering is deferred so ``load_steps``
    is always consistent with the final contents (R-2).
    """

    def __init__(self) -> None:
        self._sub_resources: list[_SubResource] = []
        self._nodes: list[_NodeEntry] = []
        self._sub_counters: dict[str, int] = {}

    def add_sub_resource(
        self, res_type: str, properties: dict[str, str] | None = None
    ) -> str:
        """Register a ``[sub_resource]``; returns its reference literal.

        IDs are ``<Type>_<n>`` with a per-type counter, mirroring how the
        Godot editor names them while staying unique within the file.
        """
        count = self._sub_counters.get(res_type, 0) + 1
        self._sub_counters[res_type] = count
        res_id = f"{res_type}_{count}"
        self._sub_resources.append(
            _SubResource(res_type, res_id, dict(properties or {}))
        )
        return f'SubResource("{res_id}")'

    def add_node(
        self,
        name: str,
        node_type: str | None = None,
        parent: str | None = None,
        properties: dict[str, str] | None = None,
    ) -> None:
        """Append a ``[node]`` entry.

        ``parent`` uses Godot path syntax: ``None`` for the root node,
        ``"."`` for direct children, ``"Path/To/Parent"`` (node names)
        for deeper descendants.
        """
        header = f'[node name="{sanitize_node_name(name)}"'
        if node_type is not None:
            header += f' type="{node_type}"'
        if parent is not None:
            header += f' parent="{parent}"'
        header += "]"
        self._nodes.append(_NodeEntry(header, dict(properties or {})))

    def render(self) -> str:
        """Render the accumulated scene as format-3 text with trailing newline."""
        parts: list[str] = [
            f"[gd_scene load_steps={1 + len(self._sub_resources)} format=3]",
            "",
        ]
        for sub in self._sub_resources:
            parts.append(f'[sub_resource type="{sub.res_type}" id="{sub.res_id}"]')
            for key, value in sub.properties.items():
                parts.append(f"{key} = {value}")
            parts.append("")
        for node in self._nodes:
            parts.append(node.header)
            for key, value in node.properties.items():
                parts.append(f"{key} = {value}")
            parts.append("")
        return "\n".join(parts)

