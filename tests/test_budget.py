"""WB-008 budget tests (spec D-1 Amendment 1, 2026-12-03).

`engine/budget.py` is a thin re-export of muninn, the canonical implementation
(pinned `v0.1.0a2` in requirements.txt). These tests bind the wrapper to
muninn's actual behaviour — the reserve math, the max-prompt clamp, and the
strip-reasoning surface the scene pipeline consumes — rather than to WB-side
copies of muninn's constants. The old vendored math (1536) is asserted as
*gone*: the intentional semantic change of Amendment 1.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine import budget  # noqa: E402
from muninn.context import (  # noqa: E402
    CONTINUE_TOKENS,
    SAFETY_TOKENS,
    reply_reserve as muninn_reply_reserve,
)
from muninn.text import strip_reasoning as muninn_strip_reasoning  # noqa: E402


class ReplyReserveTests(unittest.TestCase):
    """`budget.reply_reserve` = muninn's reserve math with WB's beta defaults."""

    def test_beta_defaults_use_muninn_math(self) -> None:
        # 768 answer budget + 80 continue tokens (1 round) + 64 safety = 912.
        # The vendored linear math would have given 768 * (1 + 1) = 1536.
        self.assertEqual(budget.reply_reserve(), 768 + CONTINUE_TOKENS + SAFETY_TOKENS)
        self.assertEqual(budget.reply_reserve(), 912)

    def test_zero_rounds_adds_no_continue_headroom(self) -> None:
        self.assertEqual(budget.reply_reserve(768, continue_rounds=0), 768 + SAFETY_TOKENS)

    def test_none_max_tokens_falls_back_to_muninn_default(self) -> None:
        # muninn's own default answer cap is 220; the wrapper must not change it.
        self.assertEqual(budget.reply_reserve(None), 220 + CONTINUE_TOKENS + SAFETY_TOKENS)

    def test_wrapper_delegates_to_muninn(self) -> None:
        for max_tokens in (None, 0, 512, 768, 4096):
            for rounds in (0, 1, 3):
                self.assertEqual(
                    budget.reply_reserve(max_tokens, continue_rounds=rounds),
                    muninn_reply_reserve(max_tokens, continue_rounds=rounds),
                    f"divergence at max_tokens={max_tokens}, rounds={rounds}",
                )


class MaxPromptTokensTests(unittest.TestCase):
    """B-1: `budget = context_window − reply_reserve`, floored at zero."""

    def test_subtracts_the_reserve(self) -> None:
        self.assertEqual(budget.max_prompt_tokens(8192), 8192 - 912)

    def test_explicit_reserve_and_rounds(self) -> None:
        # 4096 window, 512 answer cap, one round: 8192-style math at small scale.
        self.assertEqual(
            budget.max_prompt_tokens(4096, reserve_tokens=512, continue_rounds=1),
            4096 - (512 + CONTINUE_TOKENS + SAFETY_TOKENS),
        )

    def test_clamps_at_zero_for_tiny_windows(self) -> None:
        self.assertEqual(budget.max_prompt_tokens(100), 0)
        self.assertEqual(budget.max_prompt_tokens(0), 0)


class StripReasoningTests(unittest.TestCase):
    """The surface consumed by engine/scene_pipeline.py and engine/intent.py."""

    def test_is_muninns_implementation(self) -> None:
        self.assertIs(budget.strip_reasoning, muninn_strip_reasoning)

    def test_matched_pair_removed(self) -> None:
        self.assertEqual(budget.strip_reasoning("<think>x</think>answer"), "answer")

    def test_stray_close_tag_only(self) -> None:
        self.assertEqual(budget.strip_reasoning("junk</think>answer"), "answer")


if __name__ == "__main__":
    unittest.main()
