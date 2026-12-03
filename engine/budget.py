"""Context-budget helpers — thin re-exports of muninn (spec WB-008 D-1 amendment 1).

D-1 (2026-11-10) vendored local copies of muninn's reply_reserve / strip_reasoning
semantics because muninn was not importable from the container build. muninn is now
a pinned dependency (requirements.txt, release tag v0.1.0a2 — memory behaviour is
prompt behaviour, so the pin is deliberate), and the vendored copies are gone: this
module keeps the call-site surface (`budget.strip_reasoning`, `budget.max_prompt_tokens`)
but the logic lives in muninn, the canonical implementation.

**Amendment 1 (2026-12-03, approved by the owner):** `reply_reserve` now uses
muninn's real math — `max_tokens + CONTINUE_TOKENS * rounds + SAFETY_TOKENS`
(768 + 80 + 64 = 912 for the beta defaults) instead of the vendored linear
`reserve_tokens * (1 + rounds)` (1536). More prompt room per generation; the
semantic difference is intentional and covered by tests/test_budget.py.
"""

from __future__ import annotations

from muninn.context import reply_reserve as _muninn_reply_reserve
from muninn.text import strip_reasoning  # noqa: F401 — re-exported verbatim

DEFAULT_RESERVE_TOKENS = 768   # the beta answer budget (V-4: one repair round)
DEFAULT_CONTINUE_ROUNDS = 1    # decision D-2: exactly one repair round


def reply_reserve(
    max_tokens: int | None = DEFAULT_RESERVE_TOKENS,
    continue_rounds: int = DEFAULT_CONTINUE_ROUNDS,
) -> int:
    """Room the reply needs: muninn.context.reply_reserve(max_tokens, rounds)."""
    return _muninn_reply_reserve(max_tokens, continue_rounds=continue_rounds)


def max_prompt_tokens(
    context_size: int,
    reserve_tokens: int = DEFAULT_RESERVE_TOKENS,
    continue_rounds: int = DEFAULT_CONTINUE_ROUNDS,
) -> int:
    """Largest prompt (system + user) that still fits the context window."""
    return max(0, context_size - reply_reserve(reserve_tokens, continue_rounds))
