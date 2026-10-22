"""kobold.cpp client for the narrative engine.

Deliberately separate from `services/kobold.py`, which serves the story SPA and
streams prose over the OpenAI-compatible `/v1/chat/completions`. The engine has
different needs and they pull in opposite directions:

  * **Native endpoint only.** `grammar` and `sampler_seed` exist on KoboldCPP's
    native `/api/v1/generate` and not on the OpenAI-compatible one. Grammar is
    the whole basis of §8 and the seed is the whole basis of §9.2, so the engine
    lives on the native API. Native also means `max_length`, not `max_tokens`.
  * **No thinking.** Qwen3 emits `<think>` before answering, which collides with
    grammar-constrained JSON — under a grammar the model cannot emit the opening
    tag at all. Every engine call uses the ChatML prefilled-empty-think wrapper
    that `services/kobold.py` arrived at for its classifier calls.
  * **Recorded.** Every call returns a `Generation` carrying the seed, grammar
    hash, latency and prompt version. §12 makes storing these non-optional —
    arc-quality tuning is impossible without them. `store.py` (step 6) persists
    them; until then callers can read them off the return value.
"""

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx

DEFAULT_URL = os.environ.get("KOBOLD_URL", "http://koboldcpp:5001")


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
    stage: str = ""                      # "plan" | "expand" | "repair"
    attempt: int = 0                     # 0 = first try, 1.. = repairs
    truncated: bool = False              # hit max_length — output is not complete
    raw: dict[str, Any] = field(default_factory=dict)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12] if text else ""


# ---------------------------------------------------------------------------
# JSON extraction
#
# Ungrammared calls (Stage A) come back as prose-wrapped JSON often enough that
# a tolerant extractor is worth more than a retry. Grammared calls (Stage B)
# will not need this.
# ---------------------------------------------------------------------------
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json(text: str, expect: type | None = dict) -> Any:
    """Parse the first JSON value in `text`. Raises LLMError if there isn't one.

    `expect` guards against a genuinely nasty silent failure: when a
    grammar-constrained object is truncated mid-field, the outermost `[...]`
    span still parses — as the inner `objectives` array. The caller then holds a
    list where it wanted a quest and fails somewhere far away. Pass
    `expect=None` to accept any shape.
    """
    candidates = [text.strip()]
    fenced = _FENCE.search(text)
    if fenced:
        candidates.insert(0, fenced.group(1).strip())

    # Fall back to the outermost brace/bracket span.
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = text.find(opener), text.rfind(closer)
        if start != -1 and end > start:
            candidates.append(text[start:end + 1])

    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            continue
        if expect is None or isinstance(value, expect):
            return value
    raise LLMError(
        f"no parseable JSON {expect.__name__ if expect else 'value'} in model "
        f"output: {text[:400]!r}"
    )


class KoboldLLM:
    """Async client over KoboldCPP's native generate API."""

    def __init__(self, base_url: str = DEFAULT_URL, timeout: float = 300.0):
        self.base_url = base_url.rstrip("/")
        self._client: Optional[httpx.AsyncClient] = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=10.0))
        return self._client

    async def aclose(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    async def status(self) -> dict:
        try:
            version = (await self.client.get(
                f"{self.base_url}/api/v1/info/version", timeout=5.0)).json()
            model = (await self.client.get(
                f"{self.base_url}/api/v1/model", timeout=5.0)).json()
            return {"online": True,
                    "version": version.get("result", "unknown"),
                    "model": model.get("result", "unknown")}
        except Exception as e:
            return {"online": False, "error": str(e)}

    async def complete(
        self,
        prompt: str,
        *,
        max_length: int = 512,
        temperature: float = 0.8,
        top_p: float = 0.92,
        top_k: int = 40,
        rep_pen: float = 1.05,
        max_context_length: int = 8192,
        seed: Optional[int] = None,
        grammar: Optional[str] = None,
        stop: Optional[list[str]] = None,
        stage: str = "",
        prompt_version: str = "",
        attempt: int = 0,
    ) -> Generation:
        """One completion, wrapped so the model answers instead of thinking.

        `grammar` is passed straight through as GBNF; `grammar.py` (step 4)
        builds it. `seed` makes the call reproducible — pass `arc.seed + beat`.
        """
        wrapped = (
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
        if seed is not None:
            params["sampler_seed"] = seed
        if grammar:
            params["grammar"] = grammar

        started = time.monotonic()
        try:
            resp = await self.client.post(
                f"{self.base_url}/api/v1/generate", json={"prompt": wrapped, **params}
            )
            resp.raise_for_status()
            body = resp.json()
        except httpx.HTTPError as e:
            raise LLMError(f"kobold request failed ({self.base_url}): {e}") from e
        latency = int((time.monotonic() - started) * 1000)

        try:
            result = body["results"][0]
            text = result["text"]
        except (KeyError, IndexError) as e:
            raise LLMError(f"unexpected kobold response shape: {body!r}") from e

        # A grammar keeps output well-formed only if it is allowed to finish. Cut
        # it off at max_length and you get a valid prefix of a valid object,
        # which is not the same thing at all.
        truncated = result.get("finish_reason") == "length"

        # Belt and braces: the prefill usually suppresses thinking, but a model
        # that opens a fresh block anyway must not leak it into stored output.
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

    async def complete_json(
        self, prompt: str, expect: type | None = dict, **kwargs
    ) -> tuple[Any, Generation]:
        """`complete`, then parse the output as JSON. Returns (value, generation)."""
        gen = await self.complete(prompt, **kwargs)
        if gen.truncated:
            raise LLMError(
                f"output truncated at max_length={gen.params['max_length']}; "
                f"raise the budget rather than parsing a partial object"
            )
        return extract_json(gen.text, expect=expect), gen
