"""WB-040 — the guided scene interview's state model (spec R-2).

The provenance model is ported from npc_maker (models/schema.py: Aspect /
AspectState / InterviewTurn / InterviewSource / Interview): the pattern is
theirs, the code here is world-builder's smaller shape. models stays
standalone (no engine imports) per the repo layering.

Statuses are closed vocabularies, frozen by tests/test_wb040_creator.py:
  aspect    open | yours | ai | source | skipped
  interview asking | offered | saved
(npc_maker's generated/imported become `saved` — WB-040 stops at the
definition file; the interview itself never generates a scene, D-10.)
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List

from pydantic import BaseModel, Field, field_validator

ASPECT_STATUSES = ("open", "yours", "ai", "source", "skipped")
INTERVIEW_STATUSES = ("asking", "offered", "saved")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _uid() -> str:
    return uuid.uuid4().hex[:12]


class Aspect(BaseModel):
    """One thing the interview asks about (spec R-1). `shape`: a text value
    or a list of short phrases. Required aspects are asked first; optional
    ones only after "Go deeper"."""

    key: str
    label: str
    hint: str = ""                # what to find out, for the question prompt
    required: bool = True
    shape: str = "text"           # "text" | "list"
    max_chars: int = 600          # per text value, or per list item
    max_items: int = 8

    @field_validator("shape")
    @classmethod
    def _check_shape(cls, v: str) -> str:
        if v not in ("text", "list"):
            raise ValueError(f"shape '{v}' not one of ('text', 'list')")
        return v


class AspectState(BaseModel):
    """Where an aspect stands. Every settled value carries its status — no
    field is ever written without one (spec R-3.5). `value` follows the
    aspect's shape."""

    status: str = "open"
    value: Any = None
    note: str = ""                # e.g. which source it came from

    @field_validator("status", mode="before")
    @classmethod
    def _check_status(cls, v: Any) -> Any:
        if v not in ASPECT_STATUSES:
            raise ValueError(f"status {v!r} not one of {ASPECT_STATUSES}")
        return v


class InterviewTurn(BaseModel):
    role: str                     # "ai" | "you"
    text: str
    options: List[str] = Field(default_factory=list)   # suggested answers (an AI question)
    aspect: str = ""              # the aspect a question is about
    at: str = Field(default_factory=_now)


class InterviewSource(BaseModel):
    """A document the user gave the interview to consider. Its text is kept
    beside the state file (`sources/<id>.txt`); `notes` is the digest:
    aspect key -> what it says (source fills only — READ_THEN_ASK)."""

    id: str = Field(default_factory=lambda: _uid())
    name: str
    chars: int = 0
    notes: Dict[str, List[str]] = Field(default_factory=dict)
    digested: bool = False


class Interview(BaseModel):
    """One guided scene interview (spec R-2.1). Persisted at
    `<project>/interview.json`; `working` is the marker that lets a step
    outlive a dropped stream (2026-11-12 npc_maker lesson)."""

    schema_version: int = 1
    id: str = Field(default_factory=_uid)
    kind: str = "scene"
    title: str = ""
    status: str = "asking"
    aspects: Dict[str, AspectState] = Field(default_factory=dict)
    turns: List[InterviewTurn] = Field(default_factory=list)
    sources: List[InterviewSource] = Field(default_factory=list)
    current: str = ""             # the aspect the next question is about
    deeper: bool = False          # the user chose to go through the optional aspects
    # One summary line per model call (spec R-8.1): stage, prompt version,
    # seed, latency, sizes, truncation. Full prompts stay out of the state
    # file; the backend log has the rest.
    calls: List[Dict[str, Any]] = Field(default_factory=list)
    working: str = ""             # the step still running; "" when idle
    created_at: str = Field(default_factory=_now)
    updated_at: str = Field(default_factory=_now)

    @field_validator("status", mode="before")
    @classmethod
    def _check_status(cls, v: Any) -> Any:
        if v not in INTERVIEW_STATUSES:
            raise ValueError(f"status {v!r} not one of {INTERVIEW_STATUSES}")
        return v
