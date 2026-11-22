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
import logging
import os
from dataclasses import dataclass, field
from typing import Callable, Optional

from models.schema import SceneDescription
from engine import budget
from engine.grammar import get_grammar
from engine.intent_grammar import get_intent_grammar  # noqa: F401 (re-export)
from engine.llm import Generation, LLMError, complete
from engine.intent import IntentError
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
    # WB-027 Phase 2 (spec R-6): populated only on the intent path
    intent: Optional[object] = None
    solver_warnings: list[str] = field(default_factory=list)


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


# The container reaches KoboldCPP by its ai-net name (KOBOLD_URL, set in the
# Containerfile); a bare `service.py` run on the dev host uses the default.
# WB-031 fix: this was hardcoded to 127.0.0.1, which is unreachable from
# inside the container — every generation failed there (the UI masked the
# real error; see the message/toast fix in wb.py).
DEFAULT_BASE_URL = os.environ.get("KOBOLD_URL", "http://127.0.0.1:5001")


def generate_scene(
    user_prompt: str,
    base_url: str = DEFAULT_BASE_URL,
    *,
    seed: Optional[int] = None,
    context_size: int = 16384,
    intent_mode: bool = False,
    on_progress: Optional[Callable[[str], None]] = None,
) -> SceneResult:
    """Generate one scene. Raises SceneGenError after the repair round fails.

    WB-027 Phase 2 (spec R-6): ``intent_mode=True`` runs the two-stage path
    (intent call -> solver) and falls back to the v1 one-shot path on any
    intent failure — the fallback is logged, never silent.

    WB-029 slice 4 (spec R-14): ``on_progress`` receives one short string per
    pass boundary for UI progress streams. Purely observational — guarded so
    a missing or throwing callback can never affect generation."""
    if not callable(on_progress):
        on_progress = None
    elif on_progress is not None:
        # R-14: observational only — a throwing consumer must not fail the run.
        raw_cb = on_progress
        _log = logging.getLogger(__name__)

        def on_progress(message: str, _raw=raw_cb) -> None:  # type: ignore[misc]
            try:
                _raw(message)
            except Exception:  # noqa: BLE001 — progress reporting never fatal
                _log.debug("on_progress callback failed", exc_info=True)
    if intent_mode:
        try:
            if on_progress:
                on_progress("intent path: loading rules")
            return _generate_intent_scene(
                user_prompt, base_url, seed=seed, context_size=context_size,
                on_progress=on_progress,
            )
        except Exception as e:  # noqa: BLE001 — spec R-6: never fail the request
            # IntentError, solver/validation ValueErrors, anything unexpected:
            # the v1 path is the safety net (logged, never silent).
            logging.getLogger(__name__).warning(
                "intent path failed, falling back to v1 one-shot: %r", e
            )
            if on_progress:
                on_progress(f"intent path failed ({e}); v1 fallback")
    if on_progress:
        on_progress("one-shot path: building prompt")
    return _generate_v1_scene(user_prompt, base_url, seed=seed, context_size=context_size,
                              on_progress=on_progress)


def _generate_intent_scene(
    user_prompt: str, base_url: str, *, seed: Optional[int], context_size: int,
    on_progress: Optional[Callable[[str], None]] = None,
) -> SceneResult:
    """Two-stage path: intent -> rules -> solver (spec R-5/R-6)."""
    from models.intent import IntentOutput  # local import: keeps v1 import graph unchanged
    from engine.intent import generate_intent
    from engine.rules import get_rules
    from engine.solver import solve_intent

    vocab = get_rules().type_vocabulary()
    if on_progress:
        on_progress("intent call running (local LLM)")
    intent_result = generate_intent(
        user_prompt, vocab, base_url, seed=seed, context_size=context_size
    )
    if on_progress:
        on_progress("intent parsed"
                    + (" (repaired)" if intent_result.repaired else ""))
    solved = solve_intent(intent_result.intent, user_prompt=user_prompt)
    if on_progress:
        on_progress("solver pass complete"
                    + (f" ({len(solved.warnings)} warning(s))" if solved.warnings else ""))
    scene = _validate(json.dumps(solved.scene_dict))
    if on_progress:
        on_progress("scene validated")
    return SceneResult(
        scene=scene,
        generations=intent_result.generations,
        repaired=intent_result.repaired,
        intent=intent_result.intent,
        solver_warnings=solved.warnings,
    )


def _generate_v1_scene(
    user_prompt: str, base_url: str, *, seed: Optional[int], context_size: int,
    on_progress: Optional[Callable[[str], None]] = None,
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
            if on_progress:
                on_progress("repair attempt 2/2 (schema/length recovery)")
        elif on_progress:
            on_progress("one-shot LLM call 1/2")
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
        if on_progress:
            on_progress("scene validated")
        return SceneResult(scene=scene, generations=generations, repaired=attempt == 1)

    detail = "; ".join(errors) or "unknown failure"
    raise SceneGenError(f"scene generation failed after {len(generations)} attempt(s): {detail}", generations)
