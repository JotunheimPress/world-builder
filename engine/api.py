"""WB-042: the World Builder API — `/api/v1` for cross-app callers (Mythwarden, scripts).

Design note: `docs/design-wb-042-api.md`; spec: `docs/spec-wb-042-api.md`. The
conventions are the ecosystem's (npc_maker `/api/v1`, N2_PLAN S-5; narrative_engine's
campaign API, jp-parent#13): additive-only within v1, `application/problem+json`
errors with stable `urn:world-builder:problem:*` types, cursor-paged lists, a
committed OpenAPI document with a drift test, and one authorization rule per route
that a test walks (R-8, R-21).

The router imports nothing from the service module: everything arrives in `WBDeps`
(the narrative_engine `CampaignDeps` shape), so tests wire fakes and the app wires
the real stores. `deps.verify` is the auth seam (R-7): today it checks only that a
jp-auth Bearer token is valid; per-project roles and client manifests are later,
additive phases — `RULES` is where they land.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from fastapi import APIRouter, Depends, Request, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

PREFIX = "/api/v1"
PROBLEM = "urn:world-builder:problem:"
PAGE_DEFAULT, PAGE_MAX = 50, 200

# A project id is a scene-lineage folder name — the same slug rule as a history
# id (appcode/scenestate.py _HISTORY_ID). Dots are not in the class, so `.` and
# `..` are refused before any path arithmetic happens (spec R-20).
_PROJECT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,119}$")
_DATE_STAMP = re.compile(r"-\d{8}$")

# The problem types of the v1 contract (spec R-4) and their HTTP status. The auth
# types mirror bifrost's (R-7); they are ours until the real bifrost wiring maps
# them (slice 4).
_STATUS = {"not-found": 404, "refused": 400, "invalid-request": 422,
           "unavailable": 503, "auth-required": 401, "auth-refused": 401}


class Problem(Exception):
    """A problem+json answer. `code` is one of the contract's types; `detail` is
    for the caller's human, `extra` rides along as further members."""

    def __init__(self, code: str, detail: str = "", status: Optional[int] = None,
                 **extra: Any):
        super().__init__(detail)
        self.code, self.detail, self.extra = code, detail, extra
        self.status = status or _STATUS[code]

    def response(self) -> JSONResponse:
        body = {"type": PROBLEM + self.code, "title": self.code.title().replace("-", " "),
                "status": self.status}
        if self.detail:
            body["detail"] = self.detail
        body.update(self.extra)
        headers = None
        if self.code == "unavailable":
            headers = {"Cache-Control": "no-store", "Retry-After": "5"}
        return JSONResponse(body, self.status, headers,
                            media_type="application/problem+json")


def install(app) -> None:
    """Problem answers for `Problem` and for invalid requests under /api/v1 (R-4);
    anything outside /api/v1 keeps the handler the app already had."""

    @app.exception_handler(Problem)
    async def _problem(request: Request, exc: Problem):
        return exc.response()

    previous = app.exception_handlers.get(RequestValidationError)

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError):
        if request.url.path.startswith(PREFIX + "/"):
            errors = [{"loc": list(e.get("loc", [])), "msg": e.get("msg", "")}
                      for e in exc.errors()]
            return Problem("invalid-request", "Invalid request", errors=errors).response()
        if previous is not None:
            return await previous(request, exc)
        from fastapi.exception_handlers import request_validation_exception_handler
        return await request_validation_exception_handler(request, exc)


# ---- lists -----------------------------------------------------------------------------------------
class Page(BaseModel):
    """A cursor page (spec R-5): items in the resource's natural order, newest
    first, and the cursor to pass as `?cursor=` for the next one (None at the end)."""
    items: list
    next_cursor: Optional[str] = None


def page(items: list, limit: int, cursor: Optional[str], *, key: str = "id",
         reverse: bool = True) -> dict:
    """One page of `items` (dicts with a unique `key`). `reverse` gives the
    natural order: newest-first (descending `key`) for history-shaped resources,
    ascending by path for artifact listings. `cursor` is the previous page's last
    id; the page starts strictly after it. `limit` is capped at `PAGE_MAX`."""
    limit = max(1, min(int(limit or PAGE_DEFAULT), PAGE_MAX))
    ordered = sorted(items, key=lambda it: it[key], reverse=reverse)
    if cursor:
        for i, it in enumerate(ordered):
            if it[key] == cursor:
                ordered = ordered[i + 1:]
                break
        # an unknown (stale) cursor falls through: the answer is the first page
    window = ordered[:limit]
    return {"items": window,
            "next_cursor": window[-1][key] if len(ordered) > limit else None}


# ---- rules -----------------------------------------------------------------------------------------
# What each route requires of the caller (spec R-8): today only "token" (a valid
# jp-auth token, R-7); the role/manifest rules of a later phase land here, keyed the
# same way. Keyed by (method, path) as routed. A test walks every /api/v1 route and
# fails on one without a rule (R-21); `who` refuses to allow a route by default.
RULES: dict[tuple, str] = {}


def declare(method: str, path: str, need: str = "token") -> str:
    """Record the route's rule; returns `path` so a decorator can inline it:
    `@router.get(declare("GET", "/projects"))`."""
    RULES[(method.upper(), PREFIX + path)] = need
    return path


@dataclass
class WBDeps:
    """What the router needs from the app hosting it (spec R-1). `verify` is the
    auth seam: `(request, credentials) -> caller` — the jp-auth check (`engine.
    apiauth.default_deps`), or a fake in tests. `projects_root` resolves the app's
    user-data folder that holds the scene-lineage projects (`userdata.user_root`).
    `generations` is the kick-off/report facade (`engine.generations.Generations`);
    `None` answers `unavailable` (the slice-3 wiring isn't installed)."""
    verify: Callable[[Request, Optional[HTTPAuthorizationCredentials]], Awaitable[Any]]
    projects_root: Callable[[], Path]
    generations: Optional[Any] = None


# ---- projects (slice 2, spec §3) -------------------------------------------------------------------
def project_dir(root: Path, project_id: str) -> Path:
    """The project folder for `project_id`, or a `not-found` problem. The slug
    check refuses anything that isn't a plain folder name, and the resolve check
    keeps a symlink from carrying the caller outside the root (spec R-20)."""
    if not _PROJECT_ID.match(project_id or ""):
        raise Problem("not-found", "no such project")
    folder = (root / project_id).resolve()
    root_resolved = root.resolve()
    if folder != root_resolved and root_resolved not in folder.parents:
        raise Problem("not-found", "no such project")
    if not folder.is_dir():
        raise Problem("not-found", "no such project")
    return folder


def display_name(folder_name: str) -> str:
    """The user-facing project name: the minted date stamp comes off, dashes
    become spaces ("the-golden-goose-tavern-20261204" → "The Golden Goose Tavern")."""
    return _DATE_STAMP.sub("", folder_name).replace("-", " ").title()


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _counts(folder: Path) -> dict:
    drawio_dir, scenes = folder / "drawio", folder / "godot" / "scenes"
    return {"drawio": sum(1 for _ in drawio_dir.glob("*.drawio")) if drawio_dir.is_dir() else 0,
            "godot_builds": sum(1 for d in scenes.iterdir() if d.is_dir()) if scenes.is_dir() else 0,
            "files": sum(1 for p in folder.rglob("*") if p.is_file())}


def project_summary(folder: Path) -> dict:
    stat = folder.stat()
    return {"id": folder.name, "name": display_name(folder.name),
            "created": _iso(stat.st_mtime), "counts": _counts(folder)}


def _kind(rel: str) -> str:
    if rel.endswith(".drawio"):
        return "drawio"
    if rel.endswith(".png"):
        return "png"
    if rel.startswith("godot/"):
        return "godot"
    return "other"


def artifact_summary(folder: Path) -> dict:
    """One project's artifacts as flat entries (spec R-19): path relative to the
    project folder, ascending; `kind` classifies by suffix first, then the godot
    tree. Symlinks are not followed (a project folder's own contents only)."""
    items = []
    for p in sorted(folder.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        rel = p.relative_to(folder).as_posix()
        items.append({"path": rel, "kind": _kind(rel), "size": p.stat().st_size,
                      "modified": _iso(p.stat().st_mtime)})
    return {"files": len(items), "bytes": sum(i["size"] for i in items), "items": items}


def auth_dependency(deps: WBDeps):
    """The `Depends` for every /api/v1 route: the route must have declared a rule
    (R-8 — never allow by default), then the caller is verified (R-7)."""
    _bearer = HTTPBearer(auto_error=False, bearerFormat="JWT",
                         description="A jp-auth access token")

    async def who(request: Request,
                  given: Optional[HTTPAuthorizationCredentials] = Security(_bearer)):
        route = request.scope.get("route")
        key = (request.method, getattr(route, "path", ""))
        if key not in RULES:
            raise RuntimeError(f"no rule for {request.method} {getattr(route, 'path', '?')}")
        return await deps.verify(request, given)

    return who


def build_router(deps: WBDeps) -> APIRouter:
    """The v1 router (spec §3: projects; §4: generations, slice 3). The `who`
    dependency rides on the router (npc_maker's `router.llm_holder` pattern) so
    tests can register probe routes against the real rules table."""
    router = APIRouter(prefix=PREFIX)
    router.who = auth_dependency(deps)

    # ---- projects (slice 2) ------------------------------------------------------------------------
    @router.get(declare("GET", "/projects"))
    async def list_projects(limit: int = PAGE_DEFAULT, cursor: Optional[str] = None,
                            caller=Depends(router.who)):
        """Scene-lineage projects under the user data root (spec R-10): read-only,
        cursor-paged, newest id first. A missing root is an empty page, not an
        error — the root appears when the first project is minted."""
        root = deps.projects_root()
        if not root.is_dir():
            return {"items": [], "next_cursor": None}
        folders = [d for d in root.iterdir() if d.is_dir() and _PROJECT_ID.match(d.name)]
        return page([project_summary(f) for f in folders], limit, cursor)

    @router.get(declare("GET", "/projects/{project_id}"))
    async def get_project(project_id: str, caller=Depends(router.who)):
        """One project (spec R-11): the summary plus its artifact size."""
        folder = project_dir(deps.projects_root(), project_id)
        summary = project_summary(folder)
        summary["size_bytes"] = artifact_summary(folder)["bytes"]
        return summary

    @router.get(declare("GET", "/projects/{project_id}/artifacts"))
    async def list_artifacts(project_id: str, limit: int = PAGE_DEFAULT,
                             cursor: Optional[str] = None, caller=Depends(router.who)):
        """The project's files, flat and read-only (spec R-19): path relative to
        the project folder, ascending, cursor-paged by path. No delete, no write."""
        folder = project_dir(deps.projects_root(), project_id)
        summary = artifact_summary(folder)
        return page(summary["items"], limit, cursor, key="path", reverse=False)

    # ---- generations (slice 3, spec §4 as amended A-1) -----------------------------------------------
    @router.post(declare("POST", "/generations"))
    async def create_generation(body: dict, caller=Depends(router.who)):
        """Kick off a generation (spec R-12): `description` (one-shot) or
        `prompt` (the intent flow) — exactly one. `202` + the resource; the job
        runs in the background lane and its status is read back with GET."""
        if deps.generations is None:
            raise Problem("unavailable", "generations aren't wired in this install")
        body = body or {}
        description = (body.get("description") or "").strip()
        prompt = (body.get("prompt") or "").strip()
        if bool(description) == bool(prompt):
            raise Problem("invalid-request",
                          "exactly one of `description` or `prompt` is required")
        text, mode = (description, "description") if description else (prompt, "prompt")
        seed = body.get("seed")
        if seed is not None and not isinstance(seed, int):
            raise Problem("invalid-request", "`seed` must be an integer")
        resource_ = await deps.generations.submit(text, mode, seed)
        return JSONResponse(resource_, status_code=202)

    @router.get(declare("GET", "/generations"))
    async def list_generations(limit: int = PAGE_DEFAULT, cursor: Optional[str] = None,
                               project_id: Optional[str] = None,
                               caller=Depends(router.who)):
        """Generations, newest first, cursor-paged (spec R-15); optional
        `?project_id=` filter for the project-scoped listing."""
        if deps.generations is None:
            raise Problem("unavailable", "generations aren't wired in this install")
        return deps.generations.page_of(limit=limit, cursor=cursor,
                                        project_id=project_id)

    @router.get(declare("GET", "/generations/{gen_id}"))
    async def get_generation(gen_id: str, caller=Depends(router.who)):
        """One generation's status/stages, and the artifact report once done
        (spec R-15/R-16). A `failed` generation answers 200 with its reason."""
        if deps.generations is None:
            raise Problem("unavailable", "generations aren't wired in this install")
        found = deps.generations.one(gen_id)
        if found is None:
            raise Problem("not-found", "no such generation")
        return found

    return router


def unrouted_routes(app) -> list[tuple]:
    """The /api/v1 routes of `app` with no rule in `RULES` — empty when the
    route table is complete (spec R-21; the test turns a non-empty answer
    into a failure naming the route). Newer FastAPI keeps an included router
    whole as a private wrapper (`original_router`); walk through it."""
    missing = []
    for route in app.routes:
        routes = getattr(route, "original_router", None)
        routes = getattr(routes, "routes", None) or [route]
        for r in routes:
            path = getattr(r, "path", "")
            if not path.startswith(PREFIX + "/"):
                continue
            for method in sorted(getattr(r, "methods", ()) or ()):
                if method == "HEAD":            # FastAPI adds HEAD to GETs
                    continue
                if (method, path) not in RULES:
                    missing.append((method, path))
    return missing


# ---- the committed OpenAPI document (spec R-6) ------------------------------------------------------
def openapi_document() -> dict:
    """The router's OpenAPI document — regenerated with
    `.venv/bin/python -m engine.api > openapi/v1.json` and kept under a drift
    test. The stubs never run; only the schema matters."""
    from fastapi import FastAPI

    async def _stub_verify(request, given=None):        # pragma: no cover - schema only
        return {"subject": "stub"}

    app = FastAPI(title="world-builder", version="1")
    app.include_router(build_router(WBDeps(verify=_stub_verify,
                                           projects_root=lambda: Path("/"))))
    return app.openapi()


if __name__ == "__main__":
    import json
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    print(json.dumps(openapi_document(), indent=2))

