"""WB-027 Phase 2, stage 1 — the intent call (spec R-3/R-4).

The model plans; it does not place. The system prompt carries ONLY the
type vocabulary, the place words, the pair kinds and the output contract —
never the placement rules (design note: rules reach the model only when
semantic, and then in Phase 2 slice 2). Budget target: ~400 system tokens,
400–800 reply — measured, not assumed (WB-018).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Optional

from models.intent import IntentOutput
from engine import budget
from engine.intent_grammar import get_intent_grammar
from engine.llm import Generation, LLMError, complete
from engine.prompt_builder import _to_chatml

MAX_INTENT_TOKENS = 1024  # reply budget: an inventory is small by design
_PROMPT_VERSION = "wb027-intent-1"


class IntentError(RuntimeError):
    """Both intent attempts failed (or the backend was unreachable)."""

    def __init__(self, message: str, attempts: Optional[list[Generation]] = None):
        super().__init__(message)
        self.attempts = attempts or []


@dataclass
class IntentResult:
    intent: IntentOutput
    generations: list[Generation] = field(default_factory=list)
    repaired: bool = False


def build_intent_prompt(user_prompt: str, vocabulary: list[str]) -> tuple[str, str]:
    """Return (chatml_prompt, prompt_version) for the intent call (spec R-3)."""
    vocab = " | ".join(vocabulary)
    system = (
        "You are a scene planner for a VR world builder. Reply with ONE JSON object"
        " and nothing else.\n"
        'Schema: {"archetype": string or null, "room": {"x": number, "y": number,'
        ' "z": number} or null, "items": [{"type": string, "count": number,'
        ' "place": string or null, "note": string or null}], "pairs": [{"kind":'
        ' string, "a": string, "b": string}], "style": [string, ...]}\n'
        f"types MUST be from: {vocab}\n"
        "place: wall_north | wall_south | wall_east | wall_west | floor | ceiling"
        " or null (null = you don't care).\n"
        "room: include ONLY if the request states explicit dimensions in meters;"
        " a typical common room is 10-14 m across — omit it otherwise.\n"
        "pair kinds: near | faces | flank | avoid (a and b are types).\n"
        "rules: valid JSON only; no markdown; no comments; NO coordinates and NO"
        " sizes — the builder places and sizes everything; count is how many;"
        " note carries style words for that item (max 80 chars); style lists"
        " overall look words (max 8)."
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_prompt.strip()},
    ]
    return _to_chatml(messages), _PROMPT_VERSION


def build_intent_repair_prompt(
    user_prompt: str, bad_reply: str, error: str, vocabulary: list[str]
) -> tuple[str, str]:
    """Flat prompt for the single intent repair round (same D-2 contract)."""
    prompt, version = build_intent_prompt(user_prompt, vocabulary)
    prompt += (
        "<|im_start|>user\nYour last reply was rejected: "
        f"{error[:300]}\nReply again with ONLY the corrected JSON object.<|im_end|>\n"
    )
    return prompt, version + "+repair"


def _validate(text: str) -> IntentOutput:
    """strip -> parse -> model-validate. Raises ValueError with a short reason."""
    cleaned = budget.strip_reasoning(text)
    if not cleaned:
        raise ValueError("empty reply after reasoning strip")
    try:
        doc = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise ValueError(f"invalid JSON: {e.msg} at line {e.lineno} col {e.colno}") from e
    try:
        return IntentOutput.model_validate(doc)
    except Exception as e:  # pydantic ValidationError
        first = str(e).split("\n")
        raise ValueError("schema: " + (first[1].strip() if len(first) > 1 else first[0])) from e


def generate_intent(
    user_prompt: str,
    vocabulary: list[str],
    base_url: str,
    *,
    seed: Optional[int] = None,
    context_size: int = 16384,
) -> IntentResult:
    """Stage-1 call: grammar-bound intent generation + one repair round (R-4)."""
    grammar = get_intent_grammar()
    prompt, version = build_intent_prompt(user_prompt, vocabulary)
    generations: list[Generation] = []
    errors: list[str] = []

    for attempt in range(2):
        if attempt == 1:
            prompt, version = build_intent_repair_prompt(
                user_prompt, generations[-1].text[:1500], errors[-1], vocabulary
            )
        try:
            gen = complete(
                prompt,
                base_url,
                max_length=MAX_INTENT_TOKENS,
                max_context_length=context_size,
                seed=seed,
                grammar=grammar,
                stage="intent" if attempt == 0 else "intent-repair",
                prompt_version=version,
                attempt=attempt,
                wrap=False,
            )
        except LLMError as e:
            raise IntentError(str(e), generations) from e
        generations.append(gen)
        if gen.truncated:
            errors.append("reply truncated at max_length; intent incomplete")
            continue
        try:
            intent = _validate(gen.text)
        except ValueError as e:
            errors.append(str(e))
            continue
        return IntentResult(intent=intent, generations=generations, repaired=attempt == 1)

    detail = "; ".join(errors) or "unknown failure"
    raise IntentError(f"intent generation failed after {len(generations)} attempt(s): {detail}", generations)
