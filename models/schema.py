"""Scene JSON schema for world-builder (WB-008, spec S-1..S-9).

Beta constraints (per docs/spec-wb-008-prompt-to-scene-json.md):
  * exactly one room (WB-016 relaxes to many — relax `rooms` length only)
  * at most 24 objects and 24 lights per room (G-3 keeps the *grammar*
    bounded too; these validators are the backstop)
  * every model uses extra="forbid" (S-9) so unknown LLM-emitted fields
    fail validation instead of silently passing through

This model is the beta base; WB-016's canonical superset (#37) extends it
additively — do not rename or repurpose existing fields.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

PrimitiveKind = Literal[
    "CubeMesh",
    "CylinderMesh",
    "SphereMesh",
    "PlaneMesh",
    "PrismMesh",
    "TorusMesh",
]

MAX_OBJECTS = 24
MAX_LIGHTS = 24


class Vec3(BaseModel):
    """A 3-component vector in meters (positions, sizes)."""

    model_config = ConfigDict(extra="forbid")

    x: float = Field(ge=-100.0, le=100.0)
    y: float = Field(ge=-100.0, le=100.0)
    z: float = Field(ge=-100.0, le=100.0)


class RotationDeg(BaseModel):
    """A 3-component rotation vector in degrees (±360 per axis).

    Deliberately not Vec3: rotations legitimately reach 360 while
    positions are bounded at ±100 meters. Splitting the types keeps
    the meter bound from rejecting valid scene content (WB-008 e2e
    finding, 2026-11-10: a chair at rotation_deg.y=270 was correct
    content that Vec3's ±100 cap wrongly rejected).
    """

    model_config = ConfigDict(extra="forbid")

    x: float = Field(ge=-360.0, le=360.0)
    y: float = Field(ge=-360.0, le=360.0)
    z: float = Field(ge=-360.0, le=360.0)


class PlayerSpawn(BaseModel):
    """Where the player enters the scene (S-6)."""

    model_config = ConfigDict(extra="forbid")

    position: Vec3
    facing_deg: float = Field(ge=0.0, le=360.0)


class NavmeshHint(BaseModel):
    """Navigation guidance for the Godot builder (S-7)."""

    model_config = ConfigDict(extra="forbid")

    floor_y: float = Field(ge=-100.0, le=100.0)
    walkable_area: Literal["full_floor", "center_only"]


class Light(BaseModel):
    """A scene light (S-5).

    WB-023 amendment 3 (R-A3): optional `parent_id` (a sconce light follows
    its sconce object) and `mount` (surface-anchored placement, same
    MountSpec rules as objects — walls→adjacent, ceiling→hanging in
    practice). Lights without either keep free placement but are clamped
    inside the room shell by the builder: a light can never be emitted
    outside the room bounds.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_]+$")
    kind: Literal["omni", "spot", "directional"]
    position: Vec3
    energy: float = Field(ge=0.1, le=16.0)
    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    parent_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[a-z0-9_]+$",
        description=(
            "WB-023 amendment 3 (R-A3): object id this light belongs to "
            "(e.g. its sconce fixture). Optional."
        ),
    )
    mount: MountSpec | None = None


class MountSpec(BaseModel):
    """Surface-anchored placement intent (WB-022, spec §3).

    The LLM declares *which surface* and *how attached*; the Godot builder
    derives position/rotation from room geometry (D-1/D-2). Anchors are the
    six room surfaces only — object-to-object anchoring is WB-016 scope.
    """

    model_config = ConfigDict(extra="forbid")

    anchor: Literal[
        "wall_north", "wall_south", "wall_east", "wall_west", "floor", "ceiling"
    ]
    relation: Literal["embedded", "adjacent", "on", "hanging"]
    offset_along: float = Field(default=0.0, ge=-100.0, le=100.0)
    height: float = Field(default=0.0, ge=-100.0, le=100.0)

    @model_validator(mode="after")
    def _relation_matches_anchor(self) -> "MountSpec":
        pairs = {
            "wall_north": ("embedded", "adjacent"),
            "wall_south": ("embedded", "adjacent"),
            "wall_east": ("embedded", "adjacent"),
            "wall_west": ("embedded", "adjacent"),
            "floor": ("on",),
            "ceiling": ("hanging",),
        }
        allowed = pairs[self.anchor]
        if self.relation not in allowed:
            raise ValueError(
                f"relation={self.relation!r} is invalid for anchor="
                f"{self.anchor!r} (allowed: {', '.join(allowed)})"
            )
        return self


# Light (defined before MountSpec above) forward-references it.
Light.model_rebuild()


class SceneObject(BaseModel):
    """A placeable scene object (S-4).

    `kind` selects the payload: primitives use `primitive`; custom models
    must carry a `meshy_prompt` (validated conditionally below).
    WB-022: optional `mount` tags surface-anchored placement intent — the
    builder derives the object's transform from room geometry; unmounted
    objects keep the free-placement code path unchanged (D-4).
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["primitive", "custom_model"]
    primitive: PrimitiveKind | None = None
    meshy_prompt: str | None = Field(default=None, max_length=500)
    position: Vec3
    rotation_deg: RotationDeg
    scale: Vec3
    collision: Literal["box", "cylinder", "sphere", "mesh", "none"]
    mount: MountSpec | None = None
    clearance: float = Field(
        default=0.05,
        ge=0.0,
        le=1.0,
        description=(
            "WB-022 amendment 2: personal-space buffer in meters around this "
            "solid object that other solids must honor (deterministic "
            "push-out). Ignored for collision='none' decor."
        ),
    )
    type: str | None = Field(
        default=None,
        min_length=1,
        max_length=32,
        pattern=r"^[a-z0-9_]+$",
        description=(
            "WB-025: catalog type tag (engine/catalog.py). Optional — the "
            "catalog fills omitted fields for known types; unknown or "
            "omitted types fall back to raw LLM output."
        ),
    )
    parent_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[a-z0-9_]+$",
        description=(
            "WB-023: id of an EARLIER object in this room's objects list "
            "that this object is associated with (R-1). Optional."
        ),
    )
    association: Literal["furniture_set", "decor_group"] | None = Field(
        default=None,
        description=(
            "WB-023: relationship kind — required iff parent_id is set (R-2). "
            "furniture_set: chairs/stools around a table (cap 1.5 m); "
            "decor_group: decorative cluster (cap 2.5 m)."
        ),
    )
    max_distance: float | None = Field(
        default=None,
        ge=0.5,
        le=20.0,
        description=(
            "WB-023: explicit distance cap in meters overriding the "
            "association type default (R-5). Requires parent_id (R-2)."
        ),
    )


    @model_validator(mode="after")
    def _kind_payload(self) -> "SceneObject":
        if self.kind == "primitive" and self.primitive is None:
            raise ValueError("kind='primitive' requires a 'primitive' name")
        if self.kind == "custom_model":
            if self.primitive is not None:
                raise ValueError("kind='custom_model' must not set 'primitive'")
            if not self.meshy_prompt:
                raise ValueError("kind='custom_model' requires 'meshy_prompt'")
        return self

    @model_validator(mode="after")
    def _association_rules(self) -> "SceneObject":
        """WB-023 R-2: association pairing and cap preconditions."""
        if (self.parent_id is None) != (self.association is None):
            raise ValueError(
                "parent_id and association must be set together (R-2)"
            )
        if self.max_distance is not None and self.parent_id is None:
            raise ValueError("max_distance requires parent_id (R-2)")
        return self


class Room(BaseModel):
    """The single beta room (S-3)."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=1, max_length=120)
    size: Vec3  # meters; 1.0-50.0 per axis enforced below (S-3)
    objects: list[SceneObject] = Field(max_length=MAX_OBJECTS)
    lights: list[Light] = Field(max_length=MAX_LIGHTS)
    navmesh_hint: NavmeshHint

    @model_validator(mode="after")
    def _room_rules(self) -> "Room":
        for axis in (self.size.x, self.size.y, self.size.z):
            if not (1.0 <= axis <= 50.0):
                raise ValueError("room size axes must be within 1.0-50.0 meters")
        if not self.objects:
            raise ValueError(
                "room must contain at least one object — an empty scene is a "
                "degenerate generation and triggers a repair round"
            )
        ids = [obj.id for obj in self.objects]
        if len(ids) != len(set(ids)):
            raise ValueError("object ids must be unique within the room")
        seen: set[str] = set()
        for obj in self.objects:
            if obj.parent_id is not None and obj.parent_id not in seen:
                raise ValueError(
                    f"parent_id '{obj.parent_id}' must reference an object "
                    "earlier in this room's objects list (R-1)"
                )
            seen.add(obj.id)
        for light in self.lights:
            if light.parent_id is not None and light.parent_id not in seen:
                raise ValueError(
                    f"light parent_id '{light.parent_id}' must reference an "
                    "object in this room (amendment 3, R-A3)"
                )
        return self


class SceneDescription(BaseModel):
    """Root of the beta scene JSON (S-1, S-2)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1"]
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=500)
    map_kind: Literal["indoor", "outdoor"] = Field(
        default="indoor",
        description=(
            "WB-035 R-0: plan-surface grid kind — indoor maps render a "
            "5-ft square grid, outdoor maps a 5-ft hex grid (drawio plan "
            "pane). The LLM never emits this; the default applies."
        ),
    )
    rooms: list[Room]  # exactly 1 in beta, enforced below
    player_spawn: PlayerSpawn

    @model_validator(mode="after")
    def _beta_one_room(self) -> "SceneDescription":
        if len(self.rooms) != 1:
            raise ValueError(
                f"beta schema requires exactly 1 room (got {len(self.rooms)})"
            )
        return self

