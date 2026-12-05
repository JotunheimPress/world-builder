"""WB-036 R-1 — prompt-claim extraction (separate, independent call).

Reads ONLY the user's prompt plus the taxonomy instructions; never the
scene (R-1.1: no self-grading — a generator emitting its own claims can
silently omit the ones it is about to fail). The call queues behind the
main generation on the KoboldCPP backend (design D-1); graceful
 degradation is the CALLER's contract (service catches ClaimsError).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Optional

from models.claims import Claim, ClaimsOutput
from engine import budget
from engine.claims_grammar import get_claims_grammar
from engine.llm import Generation, LLMError, complete
from engine.prompt_builder import _to_chatml

MAX_CLAIMS_TOKENS = 1024  # reply budget: claims are small by design
_PROMPT_VERSION = "wb036-claims-1"


class ClaimsError(RuntimeError):
    """Both extraction attempts failed (or the backend was unreachable)."""

    def __init__(self, message: str, attempts: Optional[list[Generation]] = None):
        super().__init__(message)
        self.attempts = attempts or []


@dataclass
class ClaimsResult:
    claims: ClaimsOutput
    generations: list[Generation] = field(default_factory=list)
    repaired: bool = False


def build_claims_prompt(user_prompt: str) -> tuple[str, str]:
    """Return (chatml_prompt, prompt_version) for the extraction call."""
    system = (
        "You extract verifiable claims from a room description for a VR world"
        " builder. Reply with ONE JSON object and nothing else.\n"
        'Schema: {"claims": [{"type": string, "subject": string,'
        ' "count": number or null, "wall": string or null, "corner": string or'
        ' null, "surface": string or null, "tolerance": number or null,'
        ' "fragment": string}]}\n'
        "type MUST be one of: presence | count | wall_placement |"
        " corner_placement | center_containment | relative_to |"
        " size_tolerance | absence\n"
        "subject: the object kind in snake_case (wood_stove, tapestry, chair);"
        " use room for whole-room claims.\n"
        "count: only for count claims. wall: wall_north | wall_south |"
        " wall_east | wall_west, only for wall_placement. corner: northwest |"
        " northeast | southeast | southwest | any, only for corner_placement."
        " surface: the referenced object kind, only for center_containment and"
        " relative_to. tolerance: fraction per axis (0.01-0.5), only for"
        " size_tolerance.\n"
        "fragment: copy the exact prompt words the claim comes from (max 160"
        " chars).\n"
        "size_tolerance claims MUST carry size_a_ft and size_b_ft: the room"
        " dimensions in feet as the request states them (a 20 by 20 feet room"
        " -> size_a_ft 20, size_b_ft 20).\n"
        "rules: valid JSON only; no markdown; no comments; extract ONLY what"
        " the request states or clearly implies — do not invent claims; use"
        " absence for things the request says are NOT there; at most 16"
        " claims; zero claims is a valid reply."
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_prompt.strip()},
    ]
    return _to_chatml(messages), _PROMPT_VERSION


def build_claims_repair_prompt(user_prompt: str, bad_reply: str,
                               error: str) -> tuple[str, str]:
    """Flat prompt for the single extraction repair round."""
    prompt, version = build_claims_prompt(user_prompt)
    prompt += (
        "<|im_start|>user\nYour last reply was rejected: "
        f"{error[:300]}\nReply again with ONLY the corrected JSON object.<|im_end|>\n"
    )
    return prompt, version + "+repair"


def _validate(text: str) -> tuple[ClaimsOutput, list[str]]:
    """strip -> parse -> per-claim validation. Malformed claims are DROPPED
    with a collected warning (R-1.3), never fatal while any claim survives.
    Raises ValueError only when the reply is unusable as a whole."""
    cleaned = budget.strip_reasoning(text)
    if not cleaned:
        raise ValueError("empty reply after reasoning strip")
    try:
        doc = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise ValueError(f"invalid JSON: {e.msg} at line {e.lineno} col {e.colno}") from e
    if not isinstance(doc, dict) or not isinstance(doc.get("claims"), list):
        raise ValueError('schema: reply must be {"claims": [...]}')
    kept = []
    dropped = []
    for raw in doc["claims"]:
        try:
            kept.append(Claim.model_validate(raw))
        except Exception as e:  # noqa: BLE001 — R-1.3: drop, keep the rest
            first = str(e).split("\n")[0].strip()
            dropped.append(f"{(raw or {}).get('type', '?')}: {first[:120]}")
    return ClaimsOutput(claims=kept), dropped


def extract_claims(
    user_prompt: str,
    base_url: str,
    *,
    seed: Optional[int] = None,
    context_size: int = 16384,
) -> ClaimsResult:
    """Extraction call with one repair round (mirrors generate_intent)."""
    grammar = get_claims_grammar()
    prompt, version = build_claims_prompt(user_prompt)
    generations: list[Generation] = []
    errors: list[str] = []

    for attempt in range(2):
        if attempt == 1:
            prompt, version = build_claims_repair_prompt(
                user_prompt, generations[-1].text[:1500], errors[-1]
            )
        try:
            gen = complete(
                prompt,
                base_url,
                max_length=MAX_CLAIMS_TOKENS,
                max_context_length=context_size,
                seed=seed,
                grammar=grammar,
                stage="claims" if attempt == 0 else "claims-repair",
                prompt_version=version,
                attempt=attempt,
                wrap=False,
            )
        except LLMError as e:
            raise ClaimsError(str(e), generations) from e
        generations.append(gen)
        if gen.truncated:
            errors.append("reply truncated at max_length; claims incomplete")
            continue
        try:
            claims, dropped = _validate(gen.text)
        except ValueError as e:
            errors.append(str(e))
            continue
        for d in dropped:
            gen_note = f"claim dropped ({d})"
            errors.append(gen_note)  # surfaced via attempts' error trail
        return ClaimsResult(claims=claims, generations=generations,
                            repaired=attempt == 1)

    detail = "; ".join(errors) or "unknown failure"
    raise ClaimsError(f"claim extraction failed after {len(generations)} attempt(s): {detail}", generations)
