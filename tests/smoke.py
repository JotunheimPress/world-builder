"""Smoke test: open every WB screen, fail on any browser console error,
screenshot each step — the ai_ecosystem Playwright convention (wiki:
"Playwright testing", skeleton + house rules).

    WB_URL=http://127.0.0.1:7899 uv run --with playwright python tests/smoke.py

Start a dev instance on a side port first (never the live container):

    WB_PORT=7899 .venv/bin/python service.py

Read-only by default: the smoke walks the screens, checks the theme picker
and the Accept/Build controls, and does NOT press Generate or Build (house
rule 3). Screenshots land in tests/shots/ (git-ignored).
"""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = os.environ.get("WB_URL", "http://127.0.0.1:7899").rstrip("/")
CHROME = os.path.expanduser(os.environ.get("CHROME", "")) or None
SHOTS = Path(sys.argv[1] if len(sys.argv) > 1 else "tests/shots")
SCREENS = ["scene", "plan", "confirm", "history"]


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        # 1. Every browser-side error fails the run (JS and Pyodide alike).
        page.on(
            "console",
            lambda m: errors.append(m.text) if m.type == "error" else None,
        )
        page.on("pageerror", lambda e: errors.append(f"pageerror {e}"))
        # 2. Pyodide boot is slow on a cold cache — long first-selector timeout.
        page.goto(f"{URL}/#/{SCREENS[0]}")
        page.wait_for_selector("#wb-prompt", timeout=120_000)
        page.wait_for_selector(".wapyt-toolbar", timeout=30_000)

        # Structural checks (WB-031 round 3).
        checks = page.evaluate(
            """() => ({
                swatches: document.querySelectorAll('.wb-swatch').length,
                themesInToolbar: !!document.querySelector('.wapyt-toolbar .wb-themes'),
                auto2ndGone: !document.getElementById('wb-auto-2nd'),
                acceptBtn: !!document.getElementById('wb-accept'),
                acceptTitle: (document.getElementById('wb-accept') || {}).title || '',
                // the per-object Apply only renders once an object is selected;
                // what must NEVER exist is the old duplicate 'wb-apply' id
                objApplyCount: document.querySelectorAll('#wb-obj-apply').length,
                oldApplyGone: !document.getElementById('wb-apply'),
            })"""
        )
        print("checks:", checks)
        problems = []
        if checks["swatches"] != 6:
            problems.append(f"expected 6 theme swatches, got {checks['swatches']}")
        if not checks["themesInToolbar"]:
            problems.append("theme picker is not inside the header toolbar")
        if not checks["auto2ndGone"]:
            problems.append("auto 2nd opinion checkbox still present")
        if not checks["acceptBtn"] or checks["acceptTitle"] != "accept the current scene":
            problems.append("Accept button missing or mislabelled")
        if checks["objApplyCount"] > 1 or not checks["oldApplyGone"]:
            problems.append("editor Apply id is not unique (wb-obj-apply)")
        for problem in problems:
            print("CHECK FAIL:", problem)

        # 3. Walk every screen via the hash route; screenshot each.
        for screen in SCREENS:
            page.evaluate(f"location.hash = '#/{screen}'")
            page.wait_for_timeout(2000)
            page.screenshot(path=str(SHOTS / f"{screen}.png"))

        # 4. Theme interaction (persisted state is reset below).
        page.click(".wb-swatch[data-theme='dusk']")
        page.wait_for_timeout(1000)
        theme = page.evaluate("document.documentElement.dataset.sutheme")
        if theme != "dusk":
            problems.append(f"theme click did not apply dusk (got {theme})")
        page.evaluate("localStorage.removeItem('wb.theme')")
        browser.close()

    real = [e for e in errors if "favicon" not in e]
    for e in real:
        print("ERROR", e[:800])
    for problem in problems:
        print("CHECK FAIL:", problem)
    print(f"{len(real)} console error(s), {len(problems)} check failure(s); "
          f"screenshots in {SHOTS}")
    return 1 if (real or problems) else 0


if __name__ == "__main__":
    raise SystemExit(main())
