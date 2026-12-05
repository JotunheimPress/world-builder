"""WB-036 R-4..R-7 — claim verification pipeline (code + Fortuna).

Orchestrates: claim extraction (R-1, graceful) -> deterministic geometry
checks (R-3) -> Fortuna semantic battery (R-4: presence kind-fidelity via
fixed templates, extras check R-5) -> a repair-feedback text (R-6).

Graceful by contract end to end: extraction or Fortuna unavailable means
notes + skipped checks, never a failed generation.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from models.claims import ClaimsOutput
from engine.claim_checks import CheckResult, check_claims
from engine.claims import ClaimsError, extract_claims
from engine.fortuna_review import FortunaClient, action_threshold, scene_state

EXTRAS_MAX_QUESTIONS = 12  # cap the per-kind extras battery (R-8.2)


@dataclass
class VerificationReport:
    """One verification pass over a scene.

    findings: failed checks (dicts: type/subject/fragment/observed) —
    these are what repair-feeding consumes (R-6.1).
    notes: review-note lines (skips, Loose extras, uncertainty).
    extras: object kinds Fortuna judged not implied by the request.
    """

    findings: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    extras: list[str] = field(default_factory=list)
    checked: int = 0
    fortuna_used: bool = False

    @property
    def ok(self) -> bool:
        return not self.findings


def repair_feedback(report: VerificationReport) -> str:
    """Targeted repair instructions from failed checks (R-6.1): each line
    carries the claim type, the observed state, and the verbatim prompt
    fragment the claim came from."""
    lines = [
        f"- {f['type']} '{f['subject']}': {f['observed']}"
        f" (request said: \"{f['fragment']}\")"
        for f in report.findings
    ]
    return ("A verification pass found these deviations from the request;"
            " correct them:\n" + "\n".join(lines))


def _noul(qid: str, instructions: str) -> dict:
    return {qid: {"type": "noul", "instructions": instructions,
                  "criteria": {"true": "yes", "false": "no"}}}


def _answer_p(answers: dict, qid: str) -> tuple[str | None, float | None]:
    """(answer, p) from a /v1/systemone reply (same shape handling as
    fortuna_review._answer_and_p)."""
    a = answers.get(qid) or {}
    qtype = (a.get("type") or "noul").lower()
    if qtype == "noul" and isinstance(a.get("noul"), (int, float)):
        p = float(a["noul"])
        return ("true" if p >= 0.5 else "false"), p
    probs = a.get("probabilities") or a.get("probs")
    if isinstance(probs, dict) and probs:
        best = max(probs.items(),
                   key=lambda kv: kv[1] if isinstance(kv[1], (int, float)) else -1)
        if isinstance(best[1], (int, float)):
            return str(best[0]), float(best[1])
    if isinstance(a.get("answer"), str):
        conf = a.get("confidence")
        p = float(conf) if isinstance(conf, (int, float)) else None
        return a["answer"], p
    return None, None


def verify_scene(
    user_prompt: str,
    scene_dict: dict,
    base_url: str,
    *,
    records: dict | None = None,
    strict: bool = False,
    client: FortunaClient | None = None,
    on_progress=None,
) -> VerificationReport:
    """One verification pass (R-4..R-5). Never raises: every failure mode
    degrades into notes (R-1.4/R-4.3/R-8.2)."""
    if not callable(on_progress):
        on_progress = None
    notes: list[str] = []
    findings: list[dict] = []
    extras: list[str] = []

    # -- R-1: extraction (separate call, prompt only) -----------------------
    if on_progress:
        on_progress("claim extraction (local LLM)")
    try:
        result = extract_claims(user_prompt, base_url)
    except ClaimsError as e:
        return VerificationReport(
            notes=[f"claim extraction unavailable - verification skipped ({e})"])
    claims = result.claims
    if result.repaired:
        notes.append("claim extraction repaired")
    if not claims.claims:
        notes.append("no verifiable claims extracted - verification skipped")
        return VerificationReport(notes=notes)

    # -- R-3: deterministic geometry checks ---------------------------------
    if on_progress:
        on_progress(f"checking {len(claims.claims)} claim(s)")
    results: list[CheckResult] = check_claims(claims.claims, scene_dict,
                                              records)
    verdicts: dict[int, bool] = {i: r.passed for i, r in enumerate(results)}
    observed = {i: r.observed for i, r in enumerate(results)}

    # -- R-4: Fortuna semantic pass over presence claims ---------------------
    client = client or FortunaClient()
    fortuna_used = False
    presence_idx = [i for i, c in enumerate(claims.claims)
                    if c.type == "presence"]
    if presence_idx and client.health():
        state = scene_state(scene_dict)
        questions: dict[str, dict] = {}
        qids: dict[int, str] = {}
        for i in presence_idx:
            c = claims.claims[i]
            qid = f"presence_{i}"
            qids[i] = qid
            questions.update(_noul(
                qid,
                f"A room request says: \"{c.fragment}\". Room facts: {state} "
                f"Does the room contain a {c.subject.replace('_', ' ')}?"))
        answers = client.ask(state, questions)
        if answers is not None:
            fortuna_used = True
            threshold = action_threshold()
            for i, qid in qids.items():
                answer, p = _answer_p(answers, qid)
                if answer is None or p is None:
                    continue
                if answer == "false" and p is not None \
                        and (1.0 - p) >= threshold:
                    # p is the TRUE-probability: confidence in "false" is
                    # 1 - p (same reading as fortuna_review)
                    verdicts[i] = False  # semantic kind mismatch overrides
                    observed[i] += (f" (Fortuna: not present, p={p:.2f})")
                elif answer == "true" and not verdicts[i] and p >= threshold:
                    # Fortuna says present while the structural match failed:
                    # keep the code verdict (kind fidelity is Fortuna's call
                    # only in the failing direction), note the disagreement.
                    observed[i] += f" (Fortuna: present, p={p:.2f})"
    elif presence_idx:
        notes.append("Fortuna unavailable - presence claims checked "
                     "structurally only")

    for i, c in enumerate(claims.claims):
        if not verdicts[i]:
            findings.append({"type": c.type, "subject": c.subject,
                             "fragment": c.fragment, "observed": observed[i]})

    # -- R-5: extras check (always runs; Loose reports, Strict repair-feeds)-
    kinds = sorted({(o.get("type") or "unknown") for o in
                    (scene_dict.get("rooms") or [{}])[0].get("objects") or []})
    if kinds and client.health():
        state = scene_state(scene_dict)
        questions = {}
        for j, kind in enumerate(kinds[:EXTRAS_MAX_QUESTIONS]):
            questions.update(_noul(
                f"extra_{j}",
                f"A room request says: \"{user_prompt[:400]}\". Room facts: "
                f"{state} Does the request imply a {kind.replace('_', ' ')}?"))
        answers = client.ask(state, questions)
        if answers is not None:
            fortuna_used = True
            threshold = action_threshold()
            for j, kind in enumerate(kinds[:EXTRAS_MAX_QUESTIONS]):
                answer, p = _answer_p(answers, f"extra_{j}")
                if answer == "false" and p is not None \
                        and (1.0 - p) >= threshold:
                    extras.append(kind)
    if extras:
        if strict:
            findings.append({"type": "extras", "subject": ", ".join(extras),
                             "fragment": "(the request as a whole)",
                             "observed": f"{len(extras)} object kind(s) not "
                                         "implied by the request"})
        else:
            notes.append("not implied by the request (kept): "
                         + ", ".join(extras))

    return VerificationReport(findings=findings, notes=notes, extras=extras,
                              checked=len(claims.claims),
                              fortuna_used=fortuna_used)
