"""WB-036 R-2 — the prompt-claim model (closed taxonomy).

What the extraction call emits instead of coordinates: *what the prompt
asserts*, as typed claims the verifier can check. The taxonomy is CLOSED
(frozen by tests/test_wb036_claims.py): the extraction grammar cannot
express a claim outside these eight types, and free-form questions never
reach Fortuna (design D-2/D-6).

models stays standalone (no engine imports) per the repo layering.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

CLAIM_TYPES = frozenset({
    "presence", "count", "wall_placement", "corner_placement",
    "center_containment", "relative_to", "size_tolerance", "absence",
})

WALLS = frozenset({"wall_north", "wall_south", "wall_east", "wall_west"})
CORNERS = frozenset({"northwest", "northeast", "southeast", "southwest", "any"})


class Claim(BaseModel):
    """One verifiable prompt assertion. All claims share one shape (the
    grammar stays small); per-type fields are null when not applicable."""

    model_config = ConfigDict(extra="forbid")

    type: str
    subject: str = Field(min_length=1, max_length=64)
    count: int | None = None
    wall: str | None = None
    corner: str | None = None
    surface: str | None = None
    tolerance: float | None = None
    size_a_ft: float | None = None
    size_b_ft: float | None = None
    fragment: str = Field(min_length=1)

    @field_validator("type")
    @classmethod
    def _check_type(cls, v: str) -> str:
        if v not in CLAIM_TYPES:
            raise ValueError(f"claim type '{v}' not one of {sorted(CLAIM_TYPES)}")
        return v

    @field_validator("count")
    @classmethod
    def _clamp_count(cls, v: int | None) -> int | None:
        return None if v is None else max(1, min(int(v), 12))

    @field_validator("wall")
    @classmethod
    def _check_wall(cls, v: str | None) -> str | None:
        if v is not None and v not in WALLS:
            raise ValueError(f"wall '{v}' not one of {sorted(WALLS)}")
        return v

    @field_validator("corner")
    @classmethod
    def _check_corner(cls, v: str | None) -> str | None:
        if v is not None and v not in CORNERS:
            raise ValueError(f"corner '{v}' not one of {sorted(CORNERS)}")
        return v

    @field_validator("surface")
    @classmethod
    def _check_surface(cls, v: str | None) -> str | None:
        if v is not None and not (1 <= len(v) <= 64):
            raise ValueError("surface must be 1-64 chars")
        return v

    @field_validator("tolerance")
    @classmethod
    def _check_tolerance(cls, v: float | None) -> float | None:
        if v is not None and not (0.01 <= float(v) <= 0.5):
            raise ValueError("tolerance must be 0.01-0.5 (fraction per axis)")
        return None if v is None else round(float(v), 3)

    @field_validator("size_a_ft", "size_b_ft")
    @classmethod
    def _check_size_ft(cls, v: float | None) -> float | None:
        if v is not None and not (1.0 <= float(v) <= 500.0):
            raise ValueError("size must be 1-500 ft")
        return None if v is None else round(float(v), 2)

    @field_validator("fragment")
    @classmethod
    def _cap_fragment(cls, v: str) -> str:
        return v.strip()[:160]


class ClaimsOutput(BaseModel):
    """The extraction call's reply: zero or more claims for one prompt."""

    model_config = ConfigDict(extra="forbid")

    claims: list[Claim] = Field(default_factory=list, max_length=16)
