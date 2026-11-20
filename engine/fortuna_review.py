"""Fortuna second-opinion spike (WB-029 slice 5, spec R-18/R-19).

A cheap second reviewer for the review pipeline: ai-stack's Fortuna answers
typed yes/no (`noul`), choice, and score questions about a piece of text in
~0.4 s on a small GGUF (JevK5 via llama.cpp) — nothing is generated. World
Builder renders compact scene FACTS as the state text and asks a small,
hand-written, subject-gated question set; the verdicts surface as review
notes. The main LLM stays responsible for generative fixes.

Graceful absence is the contract (spec R-18): if Fortuna is unreachable,
unloaded, erroring, or slow, every entry point returns a skip — generation
and review are never blocked or failed because of it.

The question set is hand-written and fixed (the WB-027 grammar discipline —
no runtime generation of questions or schemas). Questions are gated on their
subjects existing in the scene, so Fortuna is never asked about a fireplace
the room does not have.
"""
from __future__ import annotations

import logging
from typing import Optional

import httpx

log = logging.getLogger(__name__)

DEFAULT_FORTUNA_URL = "http://127.0.0.1:8009"  # router-published loopback; fortuna:8009 on ai-net
HEALTH_TIMEOUT_S = 3.0
ASK_TIMEOUT_S = 8.0

_WALL_NAMES = {
    "wall_north": "north", "wall_south": "south",
    "wall_east": "east", "wall_west": "west",
}


def fortuna_url() -> str:
    import os

    return os.environ.get("FORTUNA_URL", DEFAULT_FORTUNA_URL)

DEFAULT_ACTION_THRESHOLD = 0.75
_P_LIKE = ("p", "p_true", "p_answer", "confidence", "probability")


def action_threshold() -> float:
    """R-5.2: FORTUNA_ACTION_THRESHOLD (default 0.75); invalid -> default + warning."""
    import os

    raw = os.environ.get("FORTUNA_ACTION_THRESHOLD", "")
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_ACTION_THRESHOLD
    if not 0.0 <= v <= 1.0:
        log.warning("FORTUNA_ACTION_THRESHOLD %r out of [0,1] — using default %s",
                    raw, DEFAULT_ACTION_THRESHOLD)
        return DEFAULT_ACTION_THRESHOLD
    return v


class FortunaClient:
    """Typed-decision client for ai-stack's Fortuna (/v1/systemone shape).

    Every failure mode returns None — the caller never sees an exception."""

    def __init__(self, base_url: str | None = None,
                 ask_timeout: float = ASK_TIMEOUT_S,
                 health_timeout: float = HEALTH_TIMEOUT_S):
        self._base = (base_url or fortuna_url()).rstrip("/")
        self._ask_timeout = ask_timeout
        self._health_timeout = health_timeout

    def health(self) -> bool:
        """True only when Fortuna answers /health with its model loaded."""
        try:
            r = httpx.get(f"{self._base}/health", timeout=self._health_timeout)
            return r.status_code == 200 and bool(r.json().get("ok"))
        except Exception:  # noqa: BLE001 — unreachable/timeout/bad body all mean "no"
            return False

    def ask(self, state: str, questions: dict[str, dict]) -> Optional[dict]:
        """One /v1/systemone call; the raw answers dict, or None on any failure."""
        if not questions:
            return {}
        try:
            r = httpx.post(
                f"{self._base}/v1/systemone",
                json={"state": state, "questions": questions},
                timeout=self._ask_timeout,
            )
            if r.status_code != 200:
                log.info("fortuna ask failed: HTTP %s %s", r.status_code, r.text[:200])
                return None
            return r.json().get("answers")
        except Exception as e:  # noqa: BLE001 — spike: degrade, never raise
            log.info("fortuna ask unreachable: %r", e)
            return None


def _objects_by_type(scene: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for room in scene.get("rooms") or []:
        for obj in room.get("objects") or []:
            out.setdefault(obj.get("type") or "unknown", []).append(obj)
    return out


def _walls_of(objects: list[dict]) -> set[str]:
    walls = set()
    for obj in objects:
        anchor = (obj.get("mount") or {}).get("anchor") or ""
        if anchor in _WALL_NAMES:
            walls.add(anchor)
    return walls


def scene_state(scene: dict) -> str:
    """Compact prose facts - the `state` text Fortuna reads (spec R-19)."""
    room = (scene.get("rooms") or [{}])[0]
    size = room.get("size") or {}
    sx, sz = size.get("x", 0.0), size.get("z", 0.0)
    sy = size.get("y", 0.0)
    by_type = _objects_by_type(scene)
    facts: list[str] = [
        f"Room floor {sx:.1f}m x {sz:.1f}m ({sx * sz:.0f} m2), ceiling {sy:.1f}m."
    ]
    for otype, objs in sorted(by_type.items()):
        mounts: dict[str, int] = {}
        for obj in objs:
            anchor = (obj.get("mount") or {}).get("anchor") or "floor"
            key = _WALL_NAMES.get(anchor, anchor)
            mounts[key] = mounts.get(key, 0) + 1
        mount_txt = ", ".join(f"{n} on the {w} wall" if w in _WALL_NAMES.values()
                              else f"{n} on the {w}" for w, n in sorted(mounts.items()))
        noun = "object" if len(objs) == 1 else "objects"
        facts.append(f"{otype}: {len(objs)} {noun} ({mount_txt}).")
        # WB-030: floor-anchored objects pushed against a wall (fireplaces!) —
        # the hearth-wall question is unanswerable unless the facts locate them.
        if otype in ("fireplace", "hearth"):
            half_x = (size.get("x") or 0.0) / 2
            half_z = (size.get("z") or 0.0) / 2
            for obj in objs:
                pos = obj.get("position") or {}
                x, z = pos.get("x", 0.0), pos.get("z", 0.0)
                if abs(x) >= half_x - 0.8 and abs(x) > abs(z):
                    wall = "west" if x < 0 else "east"
                elif abs(z) >= half_z - 0.8:
                    wall = "north" if z < 0 else "south"
                else:
                    continue
                facts.append(f"Note: one {otype} stands against the {wall} wall.")
    lights = ((scene.get("rooms") or [{}])[0].get("lights")) or []
    if lights:
        facts.append(f"{len(lights)} light source(s).")
    return " ".join(facts)


def scene_questions(scene: dict) -> dict[str, dict]:
    """Hand-written, subject-gated question set (spec R-19). Fixed in code."""
    by_type = _objects_by_type(scene)
    room = (scene.get("rooms") or [{}])[0]
    size = room.get("size") or {}
    floor_area = (size.get("x") or 0.0) * (size.get("z") or 0.0)
    questions: dict[str, dict] = {}

    fireplaces = by_type.get("fireplace", [])
    doors = by_type.get("door", [])
    if fireplaces and doors:
        same = bool(_walls_of(fireplaces) & _walls_of(doors))
        questions["fireplace_door_same_wall"] = {
            "type": "noul",
            "instructions": (
                "A room has a fireplace and one or more doors. Is it a layout "
                "problem when a door is mounted on the same wall as the "
                "fireplace (the hearth wall)? Answer for THIS room: "
                + ("a door IS on the fireplace wall." if same else
                   "no door is on the fireplace wall.")
            ),
            "criteria": {
                "true": "same-wall placement is a layout problem worth fixing",
                "false": "no problem (or the door is not on the hearth wall)",
            },
        }

    tables = len(by_type.get("table", []))
    if tables and floor_area > 0:
        questions["tables_crowding"] = {
            "type": "noul",
            "instructions": (
                f"A {floor_area:.0f} square-meter common room holds {tables} "
                "table(s) plus chairs around them. Is that crowded for moving "
                "around the room?"
            ),
            "criteria": {
                "true": "too crowded for comfortable movement",
                "false": "acceptable density",
            },
        }

    if not by_type.get("window", []) and floor_area > 0:
        questions["no_windows"] = {
            "type": "noul",
            "instructions": (
                "An enclosed common room (tavern hall, great hall, workshop) "
                "has NO windows at all. Is that a problem for a livable space?"
            ),
            "criteria": {
                "true": "a windowless common room is implausible or grim",
                "false": "windowless is fine for this kind of room",
            },
        }

    description = (scene.get("description") or "").strip()
    if description:
        questions["plausibility"] = {
            "type": "score",
            "instructions": (
                "How plausible is this room as a coherent fantasy interior, "
                "given the object list? Scene notes: " + description
            ),
            "criteria": ["implausible", "plausible"],
        }
    return questions


def review_scene(scene: dict, client=None) -> dict:
    """Ask Fortuna for second opinions on the scene. Never raises (spec R-18).

    Returns {ok, available, opinions|reason}. Opinion entries:
    {id, question, answer, detail}."""
    client = client or FortunaClient()
    if not client.health():
        return {"ok": False, "available": False,
                "reason": "Fortuna unavailable - second opinion skipped"}
    state = scene_state(scene)
    questions = scene_questions(scene)
    if not questions:
        return {"ok": True, "available": True, "opinions": []}
    answers = client.ask(state, questions)
    if answers is None:
        return {"ok": False, "available": False,
                "reason": "Fortuna did not answer - second opinion skipped"}
    threshold = action_threshold()
    opinions = []
    for qid, q in questions.items():
        a = answers.get(qid) or {}
        detail = {k: v for k, v in a.items() if k != "answer"}
        answer, p = _answer_and_p(a, q)
        opinions.append({
            "id": qid,
            "question": (q.get("instructions") or "").split(". ")[0],
            "answer": answer,
            "p": p,
            "actionable": bool(p is not None and p >= threshold and answer is not None),
            "detail": detail,
        })
    return {"ok": True, "available": True, "opinions": opinions}


def _answer_and_p(a: dict, q: dict) -> tuple[Optional[str], Optional[float]]:
    """Answer + probability per the live /v1/systemone shape (2026-11-19):
    noul answers carry the true-probability under the question-type key
    ("noul": 0.52); score/choice carry a probabilities map keyed by option."""
    qtype = (a.get("type") or q.get("type") or "").lower()
    if qtype == "noul" and isinstance(a.get("noul"), (int, float)):
        p_true = float(a["noul"])
        return ("true" if p_true >= 0.5 else "false"), p_true
    probs = a.get("probabilities") or a.get("probs")
    if isinstance(probs, dict) and probs:
        best = max(probs.items(), key=lambda kv: kv[1] if isinstance(kv[1], (int, float)) else -1)
        if isinstance(best[1], (int, float)):
            label = str(best[0])
            criteria = q.get("criteria")
            if isinstance(criteria, list) and label.isdigit() and int(label) < len(criteria):
                label = str(criteria[int(label)])  # "1" -> "plausible"
            return label, float(best[1])
    if isinstance(a.get("answer"), str):
        conf = a.get("confidence")
        return a["answer"], (float(conf) if isinstance(conf, (int, float))
                             else _probability(a))
    return None, _probability(a)


def _probability(detail: dict) -> Optional[float]:
    """Best-effort probability from the answer payload (R-2.3: defensive —
    the engine's decide() shape is the engine's business, WB reads what is
    recognizably a probability and otherwise reports None)."""
    for key in _P_LIKE:
        v = detail.get(key)
        if isinstance(v, (int, float)) and 0.0 <= v <= 1.0:
            return float(v)
    probs = detail.get("probs") or detail.get("probabilities")
    if isinstance(probs, dict):
        values = [v for v in probs.values() if isinstance(v, (int, float))]
        if values:
            return float(max(values))
    return None
