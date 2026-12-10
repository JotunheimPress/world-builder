"""WB-042 slice 1 — the /api/v1 skeleton (spec R-4, R-5, R-7..R-9, R-21).

Offline: no jp-auth, no files. The rules/auth machinery is exercised through a
probe route registered in the real rules table — the same registration shape
slice 2's routes use; `page` and `Problem` are unit-tested; the walker
(`api.unrouted_routes`) proves every /api/v1 route declared a rule.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import Depends, FastAPI
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient

from engine import api
from engine.api import Problem, WBDeps, build_router, declare, install, page

BASE = api.PREFIX


def _deps(enforce: bool, root=None) -> WBDeps:
    if not enforce:
        async def anonymous(request, given=None):
            return {"subject": "anonymous"}
        return WBDeps(verify=anonymous, projects_root=root or (lambda: Path("/nonexistent")))

    async def verify(request, given: HTTPAuthorizationCredentials | None = None):
        if given is None or not given.credentials:
            raise Problem("auth-required", "a Bearer token is required")
        if given.credentials != "good-token":
            raise Problem("auth-refused", "that token isn't good")
        return {"subject": "tester"}
    return WBDeps(verify=verify, projects_root=root or (lambda: Path("/nonexistent")))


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



class ProjectsTests(unittest.TestCase):
    """Slice 2 — spec §3: R-10 (project list), R-11 (one project), R-19
    (artifacts, flat, read-only), R-20 (traversal refused). A fixture user root
    in a tmp dir arrives through `deps.projects_root`; the real one is
    `userdata.user_root()`."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        tavern = self.root / "the-golden-goose-tavern-20261204"
        (tavern / "drawio").mkdir(parents=True)
        (tavern / "drawio" / "tavern.drawio").write_text("<mxfile/>")
        (tavern / "drawio" / "tavern.png").write_bytes(b"\x89PNG\r\n")
        (tavern / "godot" / "scenes" / "b1" / "scene_001.tscn").parent.mkdir(parents=True)
        (tavern / "godot" / "scenes" / "b1" / "scene_001.tscn").write_text("[node]")
        (tavern / "godot" / "project.godot").write_text("config_version=5")
        (tavern / "notes.txt").write_text("scratch")
        study = self.root / "the-study"
        (study / "drawio").mkdir(parents=True)
        (study / "drawio" / "study.drawio").write_text("<mxfile/>")
        # an entry that isn't a project folder (bad slug) must be invisible
        (self.root / "Not A Project").mkdir()
        self.client = TestClient(_app_root(self.root))

    def tearDown(self):
        self._tmp.cleanup()

    def test_list_projects(self):
        r = self.client.get(f"{BASE}/projects")
        self.assertEqual(r.status_code, 200)
        out = r.json()
        self.assertEqual([i["id"] for i in out["items"]],
                         ["the-study", "the-golden-goose-tavern-20261204"])
        tavern = next(i for i in out["items"] if i["id"].startswith("the-golden"))
        self.assertEqual(tavern["name"], "The Golden Goose Tavern")
        self.assertEqual(tavern["counts"], {"drawio": 1, "godot_builds": 1, "files": 5})
        self.assertIsNone(out["next_cursor"])

    def test_list_projects_paged(self):
        one = self.client.get(f"{BASE}/projects", params={"limit": 1}).json()
        self.assertEqual([i["id"] for i in one["items"]], ["the-study"])
        two = self.client.get(f"{BASE}/projects",
                              params={"limit": 1, "cursor": one["next_cursor"]}).json()
        self.assertEqual([i["id"] for i in two["items"]],
                         ["the-golden-goose-tavern-20261204"])
        self.assertIsNone(two["next_cursor"])

    def test_missing_root_is_an_empty_page(self):
        with TestClient(_app_root(self.root / "nope")) as client:
            r = client.get(f"{BASE}/projects")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json(), {"items": [], "next_cursor": None})

    def test_get_project(self):
        r = self.client.get(f"{BASE}/projects/the-study")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["name"], "The Study")
        self.assertGreater(r.json()["size_bytes"], 0)

    def test_get_unknown_project_is_404_problem(self):
        r = self.client.get(f"{BASE}/projects/no-such-tavern")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["type"], api.PROBLEM + "not-found")

    def test_artifacts_flat_and_classified(self):
        r = self.client.get(f"{BASE}/projects/the-golden-goose-tavern-20261204/artifacts")
        self.assertEqual(r.status_code, 200)
        out = r.json()
        paths = [i["path"] for i in out["items"]]
        self.assertEqual(paths, sorted(paths))                       # ascending
        self.assertEqual(len(paths), 5)
        kinds = {i["path"]: i["kind"] for i in out["items"]}
        self.assertEqual(kinds["notes.txt"], "other")
        self.assertEqual(kinds["drawio/tavern.drawio"], "drawio")
        self.assertEqual(kinds["drawio/tavern.png"], "png")
        self.assertEqual(kinds["godot/project.godot"], "godot")
        self.assertEqual(kinds["godot/scenes/b1/scene_001.tscn"], "godot")
        for i in out["items"]:
            self.assertIn("size", i)
            self.assertIn("modified", i)

    def test_artifacts_paged_by_path(self):
        r = self.client.get(f"{BASE}/projects/the-study/artifacts")
        self.assertEqual(r.json()["items"][0]["path"], "drawio/study.drawio")

    def test_artifacts_of_unknown_project_is_404(self):
        r = self.client.get(f"{BASE}/projects/nope/artifacts")
        self.assertEqual(r.status_code, 404)

    def test_traversal_refused(self):
        """R-20: dots aren't in the id's character class, so `..`-shaped ids are
        404 before any path arithmetic; a symlink that escapes the root gets
        the same answer."""
        for bad in ("..", "a..b"):
            r = self.client.get(f"{BASE}/projects/{bad}/artifacts")
            self.assertEqual(r.status_code, 404, bad)
        outside = Path(self._tmp.name).parent / "wb042-outside.txt"
        outside.write_text("secret")
        try:
            (self.root / "lured").symlink_to(outside.parent, target_is_directory=True)
            r = self.client.get(f"{BASE}/projects/lured/artifacts")
            self.assertEqual(r.status_code, 404)
        finally:
            outside.unlink(missing_ok=True)

    def test_projects_require_auth_when_enabled(self):
        with TestClient(_app_root(self.root, enforce=True)) as client:
            r = client.get(f"{BASE}/projects")
            self.assertEqual(r.status_code, 401)
            r = client.get(f"{BASE}/projects",
                           headers={"Authorization": "Bearer good-token"})
            self.assertEqual(r.status_code, 200)


def _app_root(root: Path, enforce: bool = False):
    router = build_router(_deps(enforce, root=lambda: root))
    application = FastAPI()
    application.include_router(router)
    install(application)
    return application


if __name__ == "__main__":
    unittest.main()

