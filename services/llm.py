"""WB-008 KoboldCPP client (spec §7, L-1..L-4) — native transport.

Transport (L-1): KoboldCPP's **native** ``/api/v1/generate`` endpoint, per
narrative_engine's live-verified pattern (rhapsode/llm.py, 21/21 parsed in
Brian's harness). `grammar` and `sampler_seed` are first-class native
fields; the OpenAI-compatible chat endpoint's grammar support is not
something we can rely on. Native also means `max_length`, not `max_tokens`.

Adopted verbatim from Brian's pattern (this is a sync adaptation — the
world-builder pipeline is sync for CLI/testability; semantics identical):
  * ChatML prefilled-empty-think wrapper so Qwen3 answers instead of
    thinking (under a grammar it could not open a <think> block anyway,
    but the wrapper costs nothing and protects ungrammared retries)
  * max_length / max_context_length / stop_sequence / trim_stop
  * truncated flag from finish_reason == "length" — a grammar keeps output
    well-formed only if it is allowed to finish
  * belt-and-braces think-strip after the fact
  * a Generation record carrying seed, grammar hash, latency, stage,
    attempt — reproducibility data the spec requires us to keep

The repair round (L-4, decision D-2) lives in services/scene_pipeline.py;
this module is transport only.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx
import random

DEFAULT_BASE_URL = os.environ.get("KOBOLD_URL", "http://127.0.0.1:5001")
GENERATE_PATH = "/api/v1/generate"
TIMEOUT_S = 300.0
DEFAULT_CONTEXT_SIZE = 16384  # B-2 fallback when the backend context is unknown


class LLMError(RuntimeError):
    """The model was unreachable, or returned something unusable."""


@dataclass
class Generation:
    """One request/response pair, with everything needed to explain it later."""

    text: str
    prompt: str
    params: dict[str, Any]
    latency_ms: int
    seed: Optional[int] = None
    grammar_hash: str = ""
    prompt_version: str = ""
    stage: str = ""          # "scene" | "repair"
    attempt: int = 0         # 0 = first try, 1 = the repair round
    truncated: bool = False  # hit max_length — output is not complete
    raw: dict[str, Any] = field(default_factory=dict)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12] if text else ""


def complete(
    prompt: str,
    base_url: str = DEFAULT_BASE_URL,
    *,
    max_length: int = 2048,
    temperature: float = 0.7,          # L-3 beta default
    top_p: float = 0.95,               # L-3 beta default
    top_k: int = 40,
    rep_pen: float = 1.05,
    max_context_length: int = DEFAULT_CONTEXT_SIZE,
    seed: Optional[int] = None,
    grammar: Optional[str] = None,
    stop: Optional[list[str]] = None,
    stage: str = "",
    prompt_version: str = "",
    attempt: int = 0,
    wrap: bool = True,
) -> Generation:
    """One completion, wrapped so the model answers instead of thinking.

    `grammar` is passed straight through as GBNF (services.grammar builds
    it); `seed` makes the call reproducible. `wrap=False` sends the prompt
    verbatim — used by scene_pipeline, which assembles the full ChatML
    prompt (system + user + prefilled-empty-think assistant turn) itself
    via prompt_builder.
    """
    if wrap:
        prompt = (
            f"<|im_start|>user\n{prompt}<|im_end|>\n"
            f"<|im_start|>assistant\n<think>\n\n</think>\n\n"
        )
    params: dict[str, Any] = {
        "max_length": max_length,           # native API: NOT max_tokens
        "max_context_length": max_context_length,
        "temperature": temperature,
        "top_p": top_p,
        "top_k": top_k,
        "rep_pen": rep_pen,
        "stop_sequence": ["<|im_end|>", *(stop or [])],
        "trim_stop": True,
    }
    if seed is None:
        seed = random.randint(0, 2**31 - 1)  # generate when unset: every run reproducible (Rhapsode pattern)
    if seed is not None:
        params["sampler_seed"] = seed
    if grammar:
        params["grammar"] = grammar

    started = time.monotonic()
    try:
        resp = httpx.post(
            f"{base_url}{GENERATE_PATH}", json={"prompt": prompt, **params},
            timeout=TIMEOUT_S,
        )
        resp.raise_for_status()
        body: dict[str, Any] = resp.json()
    except httpx.HTTPError as e:
        raise LLMError(f"kobold request failed ({base_url}): {e}") from e
    latency = int((time.monotonic() - started) * 1000)

    try:
        result = body["results"][0]
        text = result["text"]
    except (KeyError, IndexError, TypeError) as e:
        raise LLMError(f"unexpected kobold response shape: {body!r}") from e

    # A grammar keeps output well-formed only if it is allowed to finish.
    # Cut it off at max_length and you get a valid prefix of a valid
    # object, which is not the same thing at all.
    truncated = result.get("finish_reason") == "length"

    # Belt and braces: the prefill usually suppresses thinking, but a
    # model that opens a fresh block anyway must not leak it into output.
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()

    return Generation(
        text=text,
        prompt=prompt,
        params=params,
        latency_ms=latency,
        seed=seed,
        grammar_hash=_hash(grammar or ""),
        prompt_version=prompt_version,
        stage=stage,
        attempt=attempt,
        truncated=truncated,
        raw=body,
    )

