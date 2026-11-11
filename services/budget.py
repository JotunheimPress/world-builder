"""Vendored context-budget helpers (spec WB-008 decision D-1).

Local implementations of the muninn reply_reserve / strip_reasoning semantics:
muninn is only reachable via container build contexts (spec §5), so
world-builder vendors the minimal logic it needs. Revisit at WB-016 when the
service is containerized and muninn becomes importable again.
"""

from __future__ import annotations

import re

DEFAULT_RESERVE_TOKENS = 768
DEFAULT_CONTINUE_ROUNDS = 1  # decision D-2: exactly one repair round

_THINK_BLOCK = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


def reply_reserve(
    context_size: int,
    reserve_tokens: int = DEFAULT_RESERVE_TOKENS,
    continue_rounds: int = DEFAULT_CONTINUE_ROUNDS,
) -> int:
    """Tokens reserved for the assistant across every generation round.

    The reservation covers the main answer plus `continue_rounds` repair
    continuations, so it scales linearly with rounds and never exceeds the
    context window itself.
    """
    rounds = 1 + max(0, continue_rounds)
    return min(max(0, context_size), max(0, reserve_tokens) * rounds)


def max_prompt_tokens(
    context_size: int,
    reserve_tokens: int = DEFAULT_RESERVE_TOKENS,
    continue_rounds: int = DEFAULT_CONTINUE_ROUNDS,
) -> int:
    """Largest prompt (system + user) that still fits the context window."""
    return max(0, context_size - reply_reserve(context_size, reserve_tokens, continue_rounds))


def strip_reasoning(text: str) -> str:
    """Remove <think>...</think> reasoning blocks (GLM/DeepSeek style).

    Applied to every completion before GBNF/JSON parsing so reasoning tags
    can never leak into the scene document (spec G-trap, §8 cross-cutting).
    Unterminated <think> blocks (model cut off mid-reasoning) are also
    stripped from the opening tag onward.
    """
    text = _THINK_BLOCK.sub("", text)
    if "<think>" in text:  # unclosed block: drop everything from the tag on
        text = text.split("<think>", 1)[0]
    return text.strip()
