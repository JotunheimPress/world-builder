"""WB-040 UI guard — the browser-entrypoint crash class, caught offline.

wb.py runs in Pyodide, so a missing method is invisible to every server-side
test until a user clicks the button in a browser (the 2026-12-06 live pass:
_creator_offer_html/_creator_source_html/_creator_draft_html were lost in a
staging splice and the interview crashed on Start). This test mechanically
compares the WorldBuilder class's AST against itself: every ``self._x(...)``
method call must have a definition in the class. No browser required.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WB_PY = REPO_ROOT / "appcode" / "wb.py"


class WorldBuilderMethodGuardTests(unittest.TestCase):
    def test_every_self_method_call_is_defined(self) -> None:
        tree = ast.parse(WB_PY.read_text(encoding="utf-8"))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef)
                   and n.name == "WorldBuilder")
        defined = {n.name for n in cls.body
                   if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        used = {n.func.attr for n in ast.walk(cls)
                if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id == "self"
                and n.func.attr.startswith("_")}
        missing = sorted(used - defined)
        self.assertEqual(
            missing, [],
            "wb.py calls methods that do not exist — this crashes the "
            "browser page (the browser-entrypoint crash class)")

    def test_creator_render_calls_all_panel_builders(self) -> None:
        """_creator_render must call every _creator_*_html builder — the
        splice that dropped three of them still parsed clean."""
        tree = ast.parse(WB_PY.read_text(encoding="utf-8"))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef)
                   and n.name == "WorldBuilder")
        methods = {n.name: n for n in cls.body
                   if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        render = methods["_creator_render"]
        called = {n.func.attr for n in ast.walk(render)
                  if isinstance(n, ast.Call)
                  and isinstance(n.func, ast.Attribute)
                  and isinstance(n.func.value, ast.Name)
                  and n.func.value.id == "self"}
        for builder in ("_creator_transcript_html", "_creator_question_html",
                        "_creator_offer_html", "_creator_source_html",
                        "_creator_draft_html"):
            self.assertIn(builder, called)


if __name__ == "__main__":
    unittest.main()
