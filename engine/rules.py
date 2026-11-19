"""WB-027 Phase 1 — the rule library loader (spec R-2).

Placement rules live as versioned data records (``data/rules/*.yaml``),
applied by code instead of prompt prose (design note:
``docs/design-wb-027-placement-memory.md``). This module is the single
loader: it parses the seed layer, layers Bill-authored and learned rules
over it with explicit precedence, and hands out typed records.

Layering (spec D-1/D-4; Phase 1 ships only the seed layer — the
``bill``/``learned`` arguments reserve the Phase-4 DB layers so call sites
never change):

    seed (data/rules/*.yaml, in-repo, PR-reviewed)
      -> bill (Bill's hand-authored overrides; Phase 4)
        -> learned (rules learned from review edits; Phase 4)

Later layers patch earlier ones per field. Unknown types fall back to code
defaults with a logged warning (spec R-6) — a missing or malformed record
never blocks generation. Everything here is best-effort: a loader failure
degrades to the built-in defaults, which equal the pre-Phase-1 constants.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# Repo root (engine/rules.py -> engine/ -> repo root). The same layout ships
# in the container (the whole repo is COPYed), so the default seed dir works
# in both.
_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SEED_DIR = _REPO_ROOT / "data" / "rules"

# Pre-Phase-1 constants as fallback defaults (spec R-4): with no rule files
# at all, every consumer gets exactly the values the old hardcoded constants
# held, so behaviour is identical even with a broken data dir.
_FALLBACK_GLOBAL: dict[str, Any] = {
    "door_apron": 1.0,
    "wall_mount_floor_snap": 0.25,
    "embedded_thickness_max": 0.5,
    "hanging_min_bottom": 2.0,
    "association_default_caps": {"furniture_set": 1.5, "decor_group": 2.5},
    "wall_thickness": 0.1,
}


class SizeSpec(BaseModel):
    """One record's canonical size, in meters (w/h/d as CatalogEntry maps them)."""

    w: float
    h: float
    d: float


class MountSpec(BaseModel):
    """Default mount fill: applied only when the LLM left the mount absent."""

    anchor: str
    relation: str
    height: float = 0.0


class Provenance(BaseModel):
    source: str = "catalog"
    version: int = 1


class RuleRecord(BaseModel):
    """One object type's placement rules (spec R-1).

    ``relations`` carries the design note's relation vocabulary as
    documentation in Phase 1; the Phase-2 solver consumes it. It is
    preserved as-is, not validated here.
    """

    type: str
    aliases: list[str] = Field(default_factory=list)
    size: SizeSpec
    mount: MountSpec | None = None
    collision: str = "box"
    clearance: float = 0.05
    apron: bool = False
    kind: str = "primitive"
    primitive: str = "CubeMesh"
    relations: list[dict[str, Any]] = Field(default_factory=list)
    provenance: Provenance = Field(default_factory=Provenance)
    # --- Phase 1.1 enforced invariants (spec R-8) --------------------------
    # These are enforced against EMITTED values (not just fill-when-absent):
    # the 2026-11-19 live run showed the removed prose was the only thing
    # keeping doors on the floor — a rule may only leave the prompt when
    # code enforces it.
    floor_reaching: bool = False
    mount_height_range: tuple[float, float] | None = None
    scale_ranges: dict[str, tuple[float, float]] | None = None
    # Wall-mount canonical axis order, largest→smallest scale mapped to
    # these axes (default "whd": width=max, height=mid, thickness=min —
    # the amendment-5 convention, right for windows). "hwd" for doors:
    # height is the largest axis, fixing the 1-m-tall-door class.
    # Must end with "d" (thickness = smallest) for the embedded clamp.
    wall_axis_order: str = "whd"


class GlobalRules(BaseModel):
    """Build/placement constants (spec R-1's ``global`` section).

    Defaults are the pre-Phase-1 hardcoded values (spec R-4).
    """

    door_apron: float = 1.0
    wall_mount_floor_snap: float = 0.25
    embedded_thickness_max: float = 0.5
    hanging_min_bottom: float = 2.0
    association_default_caps: dict[str, float] = Field(
        default_factory=lambda: dict(_FALLBACK_GLOBAL["association_default_caps"])
    )
    wall_thickness: float = 0.1


class RulesBundle(BaseModel):
    """The merged rule library (spec R-2)."""

    global_: GlobalRules = Field(default_factory=GlobalRules, alias="global")
    records: dict[str, RuleRecord] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)

    model_config = {"populate_by_name": True}

    def type_vocabulary(self) -> list[str]:
        """Known types in seed-file order — the prompt's vocabulary line (R-5)."""
        return list(self.records.keys())

    def record_for(self, type_name: str) -> RuleRecord | None:
        """Exact-type lookup; alias matching and code-default fallback (R-6)
        live in the consumers, which log a warning naming the type."""
        return self.records.get(type_name)


def _patch_record(base: RuleRecord, raw_patch: dict[str, Any]) -> RuleRecord:
    """A later-layer record patches the earlier one per field (spec R-2).

    ``raw_patch`` is the record's raw YAML dict, so only keys the later
    layer actually writes override — absent keys keep the earlier layer's
    value (a model_dump would clobber them with defaults).
    """
    data = base.model_dump()
    data.update({k: v for k, v in raw_patch.items() if k != "type"})
    return RuleRecord.model_validate(data)


def _load_layer(
    directory: Path | None, warnings: list[str]
) -> tuple[GlobalRules, dict[str, RuleRecord], dict[str, dict[str, Any]], dict[str, Any]]:
    """Load one layer directory (None -> pure defaults). Never raises.

    Returns (global, parsed records, raw record dicts, raw global dict) —
    the raw dicts drive per-field layer patches; patching from model dumps
    would clobber earlier layers with defaults.
    """
    if directory is None:
        return GlobalRules(), {}, {}, {}
    if not directory.is_dir():
        warnings.append(f"rules: layer directory missing: {directory}")
        return GlobalRules(), {}, {}, {}
    g = GlobalRules()
    records: dict[str, RuleRecord] = {}
    raw: dict[str, dict[str, Any]] = {}
    raw_global: dict[str, Any] = {}
    for path in sorted(directory.glob("*.yaml")):
        try:
            doc = yaml.safe_load(path.read_text()) or {}
        except Exception as e:  # noqa: BLE001 — a bad file must not block generation
            warnings.append(f"rules: {path.name} unreadable, skipped ({e})")
            continue
        if not isinstance(doc, dict):
            warnings.append(f"rules: {path.name} is not a mapping, skipped")
            continue
        raw_global.update({k: v for k, v in (doc.get("global") or {}).items()
                           if v not in (None, {})})
        try:
            g = g.model_copy(update=dict(raw_global))
        except Exception as e:  # noqa: BLE001
            warnings.append(f"rules: {path.name} global section invalid ({e})")
        for rec in doc.get("records") or []:
            if not isinstance(rec, dict) or not rec.get("type"):
                warnings.append(f"rules: {path.name} has a record without a type, skipped")
                continue
            try:
                parsed = RuleRecord.model_validate(rec)
            except Exception as e:  # noqa: BLE001
                warnings.append(
                    f"rules: {path.name} record '{rec.get('type')}' invalid, skipped ({e})"
                )
                continue
            records[parsed.type] = parsed
            raw[parsed.type] = rec
    return g, records, raw, raw_global


def load_rules(
    seed_dir: Path | None = None,
    bill_dir: Path | None = None,
    learned_dir: Path | None = None,
) -> RulesBundle:
    """Load and merge the rule layers (spec R-2). Never raises.

    Phase 1: ``seed_dir`` defaults to ``data/rules``; the bill/learned
    layers are None (reserved for Phase 4's ``data/memory.db`` export).
    Later layers patch earlier ones per field (records) and per constant
    (global); an empty section patches nothing.
    """
    warnings: list[str] = []
    g, records, raw, raw_global = _load_layer(seed_dir or DEFAULT_SEED_DIR, warnings)
    for layer_dir in (bill_dir, learned_dir):
        lg, lrec, lraw, lraw_global = _load_layer(layer_dir, warnings)
        # patch global per-field from the layer's RAW global section only —
        # a model_dump would clobber earlier layers with defaults
        if lraw_global:
            g = g.model_copy(update=dict(lraw_global))
        for t, raw_patch in lraw.items():
            records[t] = (
                _patch_record(records[t], raw_patch) if t in records else lrec[t]
            )
    return RulesBundle(global_=g, records=records, warnings=warnings)


_CACHED: RulesBundle | None = None


def get_rules() -> RulesBundle:
    """The cached merged bundle (consumers call this once at import)."""
    global _CACHED
    if _CACHED is None:
        _CACHED = load_rules()
        for w in _CACHED.warnings:
            logger.warning("%s", w)
    return _CACHED


def reset_rules_cache(bundle: RulesBundle | None = None) -> None:
    """Test/ops hook: drop the cache (or install a bundle for a test)."""
    global _CACHED
    _CACHED = bundle

