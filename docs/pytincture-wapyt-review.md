# pytincture + wapyt — patterns & traps review (WB-017)

> Research note produced 2026-11-10 by reading the library sources and the
> two migrated reference apps (ai-stack `stack-ui`, iguana_studio
> `comfyui-auto`). Feeds WB-009 scoping. Local artifacts:
> `~/jotunheimPress/lib/wa_pytincture_widgetset` (pinned `0457960`),
> `~/jotunheimPress/lib/wheels/server/wapyt-0.2.0-py3-none-any.whl`,
> `~/jotunheimPress/lib/wheels/browser/wapyt-99.99.99-py3-none-any.whl`,
> and `pytincture==1.0.0` from PyPI (review extract was ephemeral — reinstall
> from PyPI when needed).

## What the two packages are

- **pytincture (PyPI, pin `==1.0.0`)** — the *server* framework: a FastAPI/
  Starlette application factory that serves a Pyodide runtime and the widget
  assets, and hosts the app's Python-declared UI. **Requires Python 3.13+.**
  Brings FastAPI and Starlette transitively.
- **wapyt (NOT on PyPI)** — the widgetset: DHTMLX-free widgets (layouts,
  forms, datatables, chat, kanban, terminal, menus…) declared in Python,
  rendered in the browser. Consumed as **two wheels built from the same
  repo** at a pinned commit:
  1. **`wapyt 0.2.0` — server wheel**, installed into the server's Python;
     pytincture reads the widgetset assets/manifest from it.
  2. **`wapyt 99.99.99` — browser/dev wheel**; the browser installs this one
     from `appcode/`. Its `pytincture-assets.json` manifest is **regenerated
     for that version** because pytincture hash-checks the manifest against
     the wheel version — this is why the dev wheel carries the absurd
     version: it must differ from the server wheel so the two never satisfy
     the same requirement.

Build recipe (verified working on this machine, from the stack-ui
Containerfile): clone `wa_pytincture_widgetset` at a pin, copy to a build
dir, bump the dev copy's version to `99.99.99`, build both wheels, keep them
under `lib/wheels/{server,browser}/`. The pinned clone stays clean.

## Patterns to follow (verified in reference apps)

1. **`appcode/` layout + `service.py` entry.** UI is declared in
   `appcode/` (pure Python, runs in Pyodide); `service.py` builds the server
   app with `create_app(...)` and mounts plain FastAPI routes.
2. **Mount plain routes BEFORE the pytincture app.** pytincture registers
   catch-all routes (favicon assets at
   `/{application}/favicon-assets/{asset_name}`, plus the main app route).
   Anything plain — `/api/health`, `/upload`, `/outputs/...` — must be added
   to the FastAPI app *before* the pytincture routes, or it is shadowed.
3. **Name-style imports only in `appcode/`.** The browser packager follows
   `from ui.common import spawn`-style *name* imports; module imports
   (`import ui.common`) are not tracked. Keep `appcode/` dependency chains
   import-name-clean.
4. **Same-origin is enforced by the framework, not the app.** pytincture
   validates `Origin`/`Sec-Fetch-Site` for browser connects, builds CSP from
   `browser_script_origins`/`browser_style_origins`/`browser_frame_origins`,
   and supports `PYTINCTURE_CANONICAL_ORIGIN`. Startup validators
   (`validate_modules_path_trust_configuration`,
   `validate_bff_policy_configuration`, replay-store config) run before
   serving — misconfiguration fails fast, which is good. World Builder
   should not add its own same-origin layer; configure the framework's.
5. **BFF for writes.** State-changing endpoints go through pytincture's BFF
   policy machinery rather than raw POST routes; the framework owns replay
   protection. WB file uploads/exports should follow the stack-ui pattern
   (`/upload`, `/outputs` serving) with path-traversal-safe file serving.

## Traps observed

- **Python 3.13+ required** for pytincture — check the container base and
  any local venv before WB-009 coding; Bazzite's system python may lag.
- **The dev-wheel version trick is mandatory** if you serve a locally built
  wapyt: skipping the `99.99.99` + manifest regeneration step makes the
  browser fail the hash check.
- **Catch-all shadowing** (pattern 2) produces no error — plain routes just
  404. Always smoke-test `/api/health` after any route reorder.
- **Two wheels, one repo, one pin** — always rebuild *both* wheels from the
  same commit; a server/browser widgetset mismatch surfaces as subtle
  client-side rendering breakage, not a crash.
- **Reference apps disagree on maturity:** stack-ui is the fuller example
  (upload/outputs/BFF wiring); iguana_studio's is smaller. Treat stack-ui as
  canonical for WB-009.

## Decision record

WB-017's decision (issue #35): convert to pytincture + wapyt. Remaining work
moves to WB-009 scoping: define WB's `appcode/` module set, `service.py`
route list (health, upload, outputs, scene export), and whether the 3D
editor panel (WB-002 open question) is a wapyt widget or a dedicated canvas
surface — that last one needs a wapyt widget-inventory pass, not a decision
today.
