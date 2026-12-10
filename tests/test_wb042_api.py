"""WB-042 slice 1 — the /api/v1 skeleton (spec R-4, R-5, R-7..R-9, R-21).

Offline: no jp-auth, no files. The rules/auth machinery is exercised through a
probe route registered in the real rules table — the same registration shape
slice 2's routes use; `page` and `Problem` are unit-tested; the walker
(`api.unrouted_routes`) proves every /api/v1 route declared a rule.
"""

from __future__ import annotations

import unittest

from fastapi import Depends, FastAPI
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient

from engine import api
from engine.api import Problem, WBDeps, build_router, declare, install, page

BASE = api.PREFIX


def _deps(enforce: bool) -> WBDeps:
    if not enforce:
        async def anonymous(request, given=None):
            return {"subject": "anonymous"}
        return WBDeps(verify=anonymous)

    async def verify(request, given: HTTPAuthorizationCredentials | None = None):
        if given is None or not given.credentials:
            raise Problem("auth-required", "a Bearer token is required")
        if given.credentials != "good-token":
            raise Problem("auth-refused", "that token isn't good")
        return {"subject": "tester"}
    return WBDeps(verify=verify)


def _app(enforce: bool):
    """A minimal app carrying the real router plus one probe route declared in
    the real rules table."""
    router = build_router(_deps(enforce))

    @router.get(declare("GET", "/__probe"))
    async def probe(caller=Depends(router.who)):
        return {"caller": caller}

    application = FastAPI()
    application.include_router(router)
    install(application)
    return application


class ProblemTests(unittest.TestCase):
    def test_shape(self):
        out = Problem("not-found", "no such thing").response()
        self.assertEqual(out.status_code, 404)
        self.assertIn(b"urn:world-builder:problem:not-found", out.body)
        self.assertIn(b"no such thing", out.body)
        self.assertEqual(out.media_type, "application/problem+json")

    def test_unavailable_carries_retry_after(self):
        out = Problem("unavailable", "down").response()
        self.assertEqual(out.status_code, 503)
        self.assertEqual(out.headers["retry-after"], "5")
        self.assertEqual(out.headers["cache-control"], "no-store")

    def test_unknown_code_is_a_programming_error(self):
        with self.assertRaises(KeyError):
            Problem("nonsense")


class PageTests(unittest.TestCase):
    def _items(self, n):
        return [{"id": f"gen-{i:03d}", "name": str(i)} for i in range(n)]

    def test_newest_first_and_paged(self):
        out = page(self._items(5), 2, None)
        self.assertEqual([i["id"] for i in out["items"]], ["gen-004", "gen-003"])
        self.assertEqual(out["next_cursor"], "gen-003")

    def test_cursor_continues_and_ends(self):
        first = page(self._items(5), 2, None)
        second = page(self._items(5), 2, first["next_cursor"])
        self.assertEqual([i["id"] for i in second["items"]], ["gen-002", "gen-001"])
        last = page(self._items(5), 2, second["next_cursor"])
        self.assertEqual([i["id"] for i in last["items"]], ["gen-000"])
        self.assertIsNone(last["next_cursor"])

    def test_limit_capped_and_defaulted(self):
        self.assertEqual(len(page(self._items(300), 10_000, None)["items"]),
                         api.PAGE_MAX)
        self.assertEqual(len(page(self._items(60), None, None)["items"]),
                         api.PAGE_DEFAULT)

    def test_stale_cursor_answers_the_first_page(self):
        out = page(self._items(3), 2, "gen-does-not-exist")
        self.assertEqual([i["id"] for i in out["items"]], ["gen-002", "gen-001"])

class AuthTests(unittest.TestCase):
    def test_missing_token_is_401_problem(self):
        with TestClient(_app(enforce=True)) as client:
            r = client.get(f"{BASE}/__probe")
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.headers["content-type"], "application/problem+json")
            self.assertEqual(r.json()["type"], api.PROBLEM + "auth-required")

    def test_bad_token_is_401_auth_refused(self):
        with TestClient(_app(enforce=True)) as client:
            r = client.get(f"{BASE}/__probe",
                           headers={"Authorization": "Bearer wrong"})
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.json()["type"], api.PROBLEM + "auth-refused")

    def test_good_token_reaches_the_route(self):
        with TestClient(_app(enforce=True)) as client:
            r = client.get(f"{BASE}/__probe",
                           headers={"Authorization": "Bearer good-token"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json(), {"caller": {"subject": "tester"}})

    def test_auth_off_passes_anonymous(self):
        with TestClient(_app(enforce=False)) as client:
            r = client.get(f"{BASE}/__probe")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json(), {"caller": {"subject": "anonymous"}})

    def test_ruleless_route_is_never_allowed(self):
        """R-8: a route without a declared rule fails loudly, even with auth off."""
        who = api.auth_dependency(_deps(enforce=False))

        class FakeRoute:
            path = f"{BASE}/__undeclared"

        class FakeRequest:
            method = "GET"
            scope = {"route": FakeRoute()}

        import asyncio
        with self.assertRaises(RuntimeError):
            asyncio.run(who(FakeRequest(), given=None))

    def test_validation_errors_under_v1_are_invalid_request_problems(self):
        router = build_router(_deps(enforce=False))

        @router.get(declare("GET", "/__typed"))
        async def typed(limit: int):        # noqa: unused - FastAPI validates it
            return {"limit": limit}

        application = FastAPI()
        application.include_router(router)
        install(application)
        with TestClient(application) as client:
            r = client.get(f"{BASE}/__typed", params={"limit": "not-a-number"})
            self.assertEqual(r.status_code, 422)
            self.assertEqual(r.json()["type"], api.PROBLEM + "invalid-request")
            self.assertIn("loc", r.json()["errors"][0])


class RulesWalkerTests(unittest.TestCase):
    """R-21: `api.unrouted_routes` walks an app's /api/v1 routes against RULES —
    empty for a fully declared app, naming any route that skipped `declare`."""

    def test_every_v1_route_has_a_rule(self):
        self.assertEqual(api.unrouted_routes(_app(enforce=False)), [])

    def test_walker_names_a_ruleless_route(self):
        router = build_router(_deps(enforce=False))

        @router.get("/__unwalked")          # no declare() — the walker's catch
        async def unwalked():
            return {}

        application = FastAPI()
        application.include_router(router)
        self.assertEqual(api.unrouted_routes(application),
                         [("GET", f"{BASE}/__unwalked")])


if __name__ == "__main__":
    unittest.main()

