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

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

from fastapi import APIRouter, Request, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

PREFIX = "/api/v1"
PROBLEM = "urn:world-builder:problem:"
PAGE_DEFAULT, PAGE_MAX = 50, 200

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


def page(items: list, limit: int, cursor: Optional[str], *, key: str = "id") -> dict:
    """One page of `items` (dicts with a unique `key`), newest-first (descending
    `key`). `cursor` is the previous page's last id; the page starts strictly after
    it. `limit` is capped at `PAGE_MAX`."""
    limit = max(1, min(int(limit or PAGE_DEFAULT), PAGE_MAX))
    ordered = sorted(items, key=lambda it: it[key], reverse=True)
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
    apiauth.default_deps`), or a fake in tests. Later slices extend this with the
    projects resolver and the generation starter."""
    verify: Callable[[Request, Optional[HTTPAuthorizationCredentials]], Awaitable[Any]]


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
    """The v1 router. The `who` dependency rides on the router (npc_maker's
    `router.llm_holder` pattern) so tests can register probe routes against the
    real rules table. Routes arrive with the slices: projects (slice 2),
    generations (slice 3)."""
    router = APIRouter(prefix=PREFIX)
    router.who = auth_dependency(deps)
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

