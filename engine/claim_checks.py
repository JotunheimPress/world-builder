"""WB-036 R-3 — deterministic geometry checkers for prompt claims.

Geometry claims are checked in plain Python against the RESOLVED scene
(R-1.9 transforms applied — the built/built-artifact shape: rooms with
size in meters and objects with position/mount). No LLM in the loop;
semantic claims (loose presence, kind fidelity, extras) belong to
Fortuna (R-4) and are not handled here.

Coordinate conventions (solver): room center at origin, +x = east,
-x = west, +z = south, -z = north. wall_north face is z = -sz/2, etc.

All tolerances live here and are test-pinned (R-3.2).
"""

from __future__ import annotations

from dataclasses import dataclass

from models.claims import Claim

FT_PER_M = 3.28084
WALL_POS_TOL = 0.6      # m: object center to its claimed wall face
CORNER_TOL = 1.5        # m: XZ distance from a room-corner point
RELATIVE_TOL = 1.5      # m: center-to-center distance for relative_to
DEFAULT_SIZE_TOL = 0.2  # fraction per axis when a claim gives none

_WALLS = ("wall_north", "wall_south", "wall_east", "wall_west")


@dataclass
class CheckResult:
    """One claim's verdict plus a human-readable observed state."""

    claim: Claim
    passed: bool
    observed: str
    checker: str = "code"


def _tokens(text: str) -> set[str]:
    return {t for t in text.lower().replace("-", "_").split("_") if t} if text else set()


def _head(subject: str) -> str:
    """The subject's head noun: 'reading_chair' -> 'chair' (last token)."""
    parts = subject.lower().replace("-", "_").split("_")
    return parts[-1] if parts else subject.lower()


def _match_objects(objects: list[dict], subject: str,
                   records: dict | None) -> list[dict]:
    """Objects matching a claim subject: catalog alias resolution first,
    then exact type/id, then head-noun match against type/id/name."""
    subject = (subject or "").strip().lower()
    if not subject:
        return []
    resolved = None
    if records:
        if subject in records:
            resolved = subject
        else:
            for t, rec in records.items():
                aliases = getattr(rec, "aliases", None) or []
                if subject in aliases:
                    resolved = t
                    break
    matched = []
    for o in objects:
        otype = (o.get("type") or "").lower()
        oid = (o.get("id") or "").lower()
        oname = (o.get("name") or "").lower()
        if resolved is not None and otype == resolved:
            matched.append(o)
            continue
        haystack = _tokens(otype) | _tokens(oid) | _tokens(oname)
        if subject in haystack or _head(subject) in haystack:
            matched.append(o)
    return matched


def _room(scene: dict) -> dict:
    rooms = scene.get("rooms") or []
    return rooms[0] if rooms else {}


def _dims(room: dict) -> tuple[float, float]:
    size = room.get("size") or {}
    return float(size.get("x", 0.0)), float(size.get("z", 0.0))


def _xz(obj: dict) -> tuple[float, float]:
    pos = obj.get("position") or {}
    return float(pos.get("x", 0.0)), float(pos.get("z", 0.0))


def _wall_face(wall: str, sx: float, sz: float) -> tuple[str, float]:
    return {"wall_north": ("z", -sz / 2), "wall_south": ("z", sz / 2),
            "wall_west": ("x", -sx / 2), "wall_east": ("x", sx / 2)}[wall]


def _corner_point(corner: str, sx: float, sz: float) -> tuple[float, float]:
    return {"northwest": (-sx / 2, -sz / 2), "northeast": (sx / 2, -sz / 2),
            "southeast": (sx / 2, sz / 2), "southwest": (-sx / 2, sz / 2),
            "any": (0.0, 0.0)}[corner]


def _footprint(obj: dict) -> tuple[float, float, float, float]:
    x, z = _xz(obj)
    scale = obj.get("scale") or {}
    hw = float(scale.get("x", 0.5)) / 2
    hd = float(scale.get("z", 0.5)) / 2
    return x - hw, x + hw, z - hd, z + hd


def _on_wall(obj: dict, wall: str, sx: float, sz: float) -> bool:
    mount = obj.get("mount") or {}
    if mount.get("anchor") == wall:
        return True
    axis, face = _wall_face(wall, sx, sz)
    coord = _xz(obj)[0 if axis == "x" else 1]
    return abs(coord - face) <= WALL_POS_TOL


def _near_corner(obj: dict, corner: str, sx: float, sz: float) -> bool:
    cx, cz = _corner_point(corner, sx, sz)
    if corner == "any":
        return any(_near_corner(obj, c, sx, sz)
                   for c in ("northwest", "northeast", "southeast", "southwest"))
    x, z = _xz(obj)
    return ((x - cx) ** 2 + (z - cz) ** 2) ** 0.5 <= CORNER_TOL


def check_claim(claim: Claim, scene: dict, records: dict | None = None
                ) -> CheckResult:
    """Check one claim against the resolved scene (R-3.1). Never raises
    for scene content — an unverifiable claim fails with an explanation."""
    room = _room(scene)
    objects = room.get("objects") or []
    sx, sz = _dims(room)
    ctype = claim.type

    if ctype == "presence":
        matches = _match_objects(objects, claim.subject, records)
        return CheckResult(
            claim, bool(matches),
            f"{len(matches)} object(s) matching '{claim.subject}'")

    if ctype == "absence":
        matches = _match_objects(objects, claim.subject, records)
        return CheckResult(
            claim, not matches,
            f"{len(matches)} object(s) matching '{claim.subject}'"
            + ("" if not matches else " (prompt said none)") )

    if ctype == "count":
        matches = _match_objects(objects, claim.subject, records)
        want = claim.count or 1
        passed = len(matches) >= want
        note = "" if len(matches) <= want else " (more than requested)"
        return CheckResult(claim, passed,
                           f"{len(matches)} '{claim.subject}' (wanted {want}){note}")

    if ctype == "wall_placement":
        if claim.wall not in _WALLS:
            return CheckResult(claim, False, f"invalid wall '{claim.wall}'")
        matches = _match_objects(objects, claim.subject, records)
        if not matches:
            return CheckResult(claim, False,
                               f"no object matching '{claim.subject}'")
        on = [o for o in matches if _on_wall(o, claim.wall, sx, sz)]
        return CheckResult(
            claim, bool(on),
            f"{len(on)}/{len(matches)} '{claim.subject}' on {claim.wall}")

    if ctype == "corner_placement":
        corner = claim.corner or "any"
        matches = _match_objects(objects, claim.subject, records)
        if not matches:
            return CheckResult(claim, False,
                               f"no object matching '{claim.subject}'")
        placed = [o for o in matches if _near_corner(o, corner, sx, sz)]
        want = claim.count or 1
        if corner == "any" and want > 1:
            # distinct corners required when several units claim "corners"
            used = len({(round(_xz(o)[0], 2), round(_xz(o)[1], 2))
                        for o in placed})
            passed = len(placed) >= want and used >= want
            return CheckResult(
                claim, passed,
                f"{len(placed)}/{len(matches)} near a corner, {used} distinct"
                f" location(s) (wanted {want} in distinct corners)")
        return CheckResult(claim, bool(placed),
                           f"{len(placed)}/{len(matches)} near corner {corner}")

    if ctype == "center_containment":
        surfaces = _match_objects(objects, claim.surface or "", records)
        subjects = _match_objects(objects, claim.subject, records)
        if not surfaces:
            return CheckResult(claim, False,
                               f"no surface matching '{claim.surface}'")
        if not subjects:
            return CheckResult(claim, False,
                               f"no object matching '{claim.subject}'")
        inside = 0
        for sub in subjects:
            x, z = _xz(sub)
            for surf in surfaces:
                x0, x1, z0, z1 = _footprint(surf)
                if x0 <= x <= x1 and z0 <= z <= z1:
                    inside += 1
                    break
        return CheckResult(
            claim, inside > 0,
            f"{inside}/{len(subjects)} '{claim.subject}' within"
            f" '{claim.surface}' bounds")

    if ctype == "relative_to":
        surfaces = _match_objects(objects, claim.surface or "", records)
        subjects = _match_objects(objects, claim.subject, records)
        if not surfaces or not subjects:
            return CheckResult(
                claim, False,
                f"missing object(s): '{claim.subject}' or '{claim.surface}'")
        near = 0
        for sub in subjects:
            sx_, sz_ = _xz(sub)
            for surf in surfaces:
                fx, fz = _xz(surf)
                if ((sx_ - fx) ** 2 + (sz_ - fz) ** 2) ** 0.5 <= RELATIVE_TOL:
                    near += 1
                    break
        return CheckResult(
            claim, near > 0,
            f"{near}/{len(subjects)} '{claim.subject}' within"
            f" {RELATIVE_TOL} m of '{claim.surface}'")

    if ctype == "size_tolerance":
        if claim.size_a_ft is None or claim.size_b_ft is None:
            return CheckResult(
                claim, False,
                "claim lacks prompted dimensions (size_a_ft/size_b_ft)")
        tol = claim.tolerance if claim.tolerance is not None else DEFAULT_SIZE_TOL
        fx, fz = sx * FT_PER_M, sz * FT_PER_M
        a, b = claim.size_a_ft, claim.size_b_ft
        direct = abs(fx - a) <= tol * a and abs(fz - b) <= tol * b
        swapped = abs(fx - b) <= tol * b and abs(fz - a) <= tol * a
        return CheckResult(
            claim, direct or swapped,
            f"room {fx:.1f} x {fz:.1f} ft vs claimed {a} x {b} ft"
            f" (tolerance {tol:.0%})")

    return CheckResult(claim, False, f"unknown claim type '{ctype}'")


def check_claims(claims, scene: dict, records: dict | None = None
                 ) -> list[CheckResult]:
    """Check a claim list (ClaimsOutput or list[Claim]) against a scene."""
    items = getattr(claims, "claims", claims)
    return [check_claim(c, scene, records) for c in items]
