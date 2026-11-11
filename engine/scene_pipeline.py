"""WB-008 scene pipeline (spec §8) — prompt -> grammar-bound generate -> scene.

Orchestrates the full generation contract:
  1. build the flat ChatML prompt (prompt_builder, beta schema)
  2. one grammar-bound call on the native transport (llm.complete)
  3. strip_reasoning (budget) so think-blocks can never reach the parser
  4. json.loads -> SceneDescription.model_validate_json
  5. on failure: exactly one repair round (decision D-2) — the model sees its
     rejected output and the parser error, still under the same grammar
  6. on second failure: SceneGenError with both errors attached

Truncation guard (see spec B-5): a reply cut off at max_length is not a
scene — it is a valid *prefix* of one. It is never parsed; it fails straight
to repair.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Optional

from models.schema import SceneDescription
from engine import budget
from engine.grammar import get_grammar
from engine.llm import Generation, LLMError, complete
from engine.prompt_builder import build_flat_prompt, build_repair_flat_prompt

MAX_REPLY_TOKENS = 4096  # spec L-2 beta reply budget (raised from 2048 2026-11-11: tavern-class scenes are ~2.5k+ tokens of JSON; 2048 made the repair round structurally unable to succeed)


class SceneGenError(RuntimeError):
    """Both generation attempts failed (or the backend was unreachable)."""

    def __init__(self, message: str, attempts: Optional[list[Generation]] = None):
        super().__init__(message)
        self.attempts = attempts or []


@dataclass
class SceneResult:
    scene: SceneDescription
    generations: list[Generation] = field(default_factory=list)
    repaired: bool = False


def _validate(text: str) -> SceneDescription:
    """strip -> parse -> schema-validate. Raises ValueError with a short reason."""
    cleaned = budget.strip_reasoning(text)
    if not cleaned:
        raise ValueError("empty reply after reasoning strip")
    try:
        doc = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise ValueError(f"invalid JSON: {e.msg} at line {e.lineno} col {e.colno}") from e
    try:
        return SceneDescription.model_validate(doc)
    except Exception as e:  # pydantic ValidationError
        first = str(e).split("\n")
        raise ValueError("schema: " + (first[1].strip() if len(first) > 1 else first[0])) from e


DEFAULT_BASE_URL = "http://127.0.0.1:5001"


def generate_scene(
    user_prompt: str,
    base_url: str = DEFAULT_BASE_URL,
    *,
    seed: Optional[int] = None,
    context_size: int = 16384,
) -> SceneResult:
    """Generate one scene. Raises SceneGenError after the repair round fails."""
    grammar = get_grammar()
    prompt, version = build_flat_prompt(user_prompt)
    generations: list[Generation] = []
    errors: list[str] = []

    for attempt in range(2):  # main attempt + the single repair round (D-2)
        if attempt == 1:
            prompt, version = build_repair_flat_prompt(
                user_prompt, generations[-1].text[:4000], errors[-1]
            )
        try:
            gen = complete(
                prompt,
                base_url,
                max_length=MAX_REPLY_TOKENS,
                max_context_length=context_size,
                seed=seed,
                grammar=grammar,
                stage="scene" if attempt == 0 else "repair",
                prompt_version=version,
                attempt=attempt,
                wrap=False,  # prompt_builder already assembled the ChatML
            )
        except LLMError as e:
            raise SceneGenError(str(e), generations) from e
        generations.append(gen)

        if gen.truncated:
            errors.append("reply truncated at max_length; scene incomplete")
            continue
        try:
            scene = _validate(gen.text)
        except ValueError as e:
            errors.append(str(e))
            continue
        return SceneResult(scene=scene, generations=generations, repaired=attempt == 1)

    detail = "; ".join(errors) or "unknown failure"
    raise SceneGenError(f"scene generation failed after {len(generations)} attempt(s): {detail}", generations)
