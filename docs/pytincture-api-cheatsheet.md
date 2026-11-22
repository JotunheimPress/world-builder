# pytincture + wapyt API cheatsheet (WB-009)

Verified against pytincture 1.0.0 (PyPI) and wapyt 0.2.0 @ `0457960b`
(`~/jotunheimPress/lib/wa_pytincture_widgetset`). Sources: stack-ui
`service.py` + `appcode/stackui.py` (canonical, in production), wapyt
source in the pinned checkout. Keep this file updated when a signature
turns out different in practice.

## Server side (service.py)

```python
from pytincture import PytinctureConfig, create_app

app = create_app(PytinctureConfig(
    modules_path=str(APPCODE),          # dir of browser modules
    default_application="wb",           # module name in appcode/
    cookie_namespace="wb",
))

@app.get("/api/health")                 # plain routes via decorator AFTER
def health(): return {"ok": True}       # create_app — proven by stack-ui
```

- Run: `uvicorn.run(app, host, port)`; serve on `0.0.0.0`, LAN-wide, no auth
  (same-origin JSON write-guard is pytincture's, not ours).
- **URL map (verified live 2026-11-11):** `/` → 302 → `/{app}` → 307 →
  `/{app}/` (bootstrap HTML). Browser assets live under `/{app}/appcode/`:
  **`appcode.pyt`** (200; a zip bundling every browser module — individual
  `/{app}/appcode/wb.py` requests 404 "Asset not found" *by design*) and
  `wapyt-99.99.99-py3-none-any.whl` (200). Decorator routes like
  `/api/health` serve at the root as written.
- Route-order trap is for *mounted* sub-apps, not decorator routes
  (stack-ui registers all `/api/*` after `create_app` and works).
- Startup logs a `security.modules_path_writable` notice with
  `"enforcement": false` in dev — production control is a read-only mount;
  cosmetic in dev.

## Browser side (appcode/wb.py)

Module contract (how pytincture finds the app):

```python
APP_ENTRYPOINT = "WorldBuilder"         # module-level symbol pytincture loads

class WorldBuilder(MainWindow):
    layout_config = LayoutConfig(rows=[
        CellConfig(id="header", height="auto"),
        CellConfig(id="body", grow=1),
    ])
    def load_ui(self): ...              # build UI here, never __init__
```

- `import js` for DOM (`js.document.title = ...`); DOM misses are `JsNull`
  (falsy, not None).
- **Import names, never modules** — the browser packager follows only
  name-style imports (`from wapyt import MainWindow`, never
  `import wapyt.widgets`).
- BFF calls: `await X().method_async(...)`; every BFF result is
  `{"ok": ...}` envelope; BFF writes must be same-origin `application/json`.
- Theme: `self.set_theme("dark"/"light")`; toolbar:
  `self.add_toolbar("header", ToolbarConfig(label=..., items=[ToolbarText(...),
  ToolbarButton(id=..., label=..., icon="mdi-*", variant="primary")]))`.
- Notifications: `toast(...)` (wapyt 0.3.1 — `from wapyt.message import
  toast`; `alert`/`confirm`/`prompt`/`dismiss` also live in that subpackage
  and the package root does NOT re-export them). NB: the subpackage
  `wapyt.message` SHADOWS any callable of the same name — `from wapyt import
  message` binds the module and `message(...)` raises ``'module' object is
  not callable`` (WB-031 bug: it silently overwrote the real error in every
  failure toast). `ProgressBar`/`ProgressBarConfig` for long-running
  generation progress.
