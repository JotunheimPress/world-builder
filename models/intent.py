"""WB-027 Phase 2 — the intent model (spec R-1).

What the model says instead of coordinates: *what is in the room and
roughly where*. Types are validated against the rule vocabulary in the
solver (models stays standalone; the grammar stays static per the
Grammar Files directive).
"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

_PLACES = {"wall_north", "wall_south", "wall_east", "wall_west", "floor", "ceiling"}
_PAIR_KINDS = {"near", "faces", "flank", "avoid"}


class IntentRoom(BaseModel):
    """Explicit room dimensions the model echoed from the prompt (D-4)."""

    x: float
    y: float
    z: float


STYLE_MAX = 200


class IntentItem(BaseModel):
    """One requested object group: `count` of `type`, roughly `place`d."""

    type: str
    count: int = 1
    place: str | None = None
    note: str | None = None

    @field_validator("count")
    @classmethod
    def _clamp_count(cls, v: int) -> int:
        return max(1, min(int(v), 12))

    @field_validator("place")
    @classmethod
    def _check_place(cls, v: str | None) -> str | None:
        if v is not None and v not in _PLACES:
            raise ValueError(f"place '{v}' not one of {sorted(_PLACES)}")
        return v

    @field_validator("note")
    @classmethod
    def _cap_note(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 80:
            return v[:80]
        return v


class IntentPair(BaseModel):
    """A semantic relation the solver must honour ('windows flank the door')."""

    kind: str
    a: str
    b: str

    @field_validator("kind")
    @classmethod
    def _check_kind(cls, v: str) -> str:
        if v not in _PAIR_KINDS:
            raise ValueError(f"pair kind '{v}' not one of {sorted(_PAIR_KINDS)}")
        return v


class IntentOutput(BaseModel):
    """Stage-1 output: inventory + rough placement + style words. No coordinates."""

    archetype: str | None = None
    room: IntentRoom | None = None
    items: list[IntentItem] = Field(min_length=1, max_length=24)
    pairs: list[IntentPair] = Field(default_factory=list, max_length=8)
    style: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("style")
    @classmethod
    def _cap_style(cls, v: list[str]) -> list[str]:
        # the interview's mood/light/materials are full sentences, not style
        # keywords — cap each string, never mid-thought (40 chars produced
        # fragments like "A cool, ethereal glow that suggests floa")
        return [s[:STYLE_MAX] for s in v][:8]

    def types(self) -> list[str]:
        """Requested types in emission order, deduplicated."""
        seen: list[str] = []
        for it in self.items:
            if it.type not in seen:
                seen.append(it.type)
        return seen
