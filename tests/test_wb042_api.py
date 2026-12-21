"""WB-042 slice 1 — the /api/v1 skeleton (spec R-4, R-5, R-7..R-9, R-21).

Offline: no jp-auth, no files. The rules/auth machinery is exercised through a
probe route registered in the real rules table — the same registration shape
slice 2's routes use; `page` and `Problem` are unit-tested; the walker
(`api.unrouted_routes`) proves every /api/v1 route declared a rule.
"""

from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

_HERE = Path(__file__).resolve().parent.parent
for _p in (str(_HERE), str(_HERE / "appcode")):
    if _p not in sys.path:
        sys.path.insert(0, _p)          # engine.* and the appcode helpers (scenestate)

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

    def test_stale_cursor_is_an_error(self):
        """WB-047 #47.1: a stale cursor used to restart at page one, so a
        client paging behind a delete saw duplicates or never finished."""
        with self.assertRaises(ValueError):
            page(self._items(3), 2, "gen-does-not-exist")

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
                         ["the-golden-goose-tavern-20261204", "the-study"])
        tavern = next(i for i in out["items"] if i["id"].startswith("the-golden"))
        self.assertEqual(tavern["name"], "The Golden Goose Tavern")
        self.assertEqual(tavern["counts"], {"drawio": 1, "godot_builds": 1, "files": 5})
        self.assertIsNone(out["next_cursor"])

    def test_list_projects_paged(self):
        one = self.client.get(f"{BASE}/projects", params={"limit": 1}).json()
        self.assertEqual([i["id"] for i in one["items"]],
                         ["the-golden-goose-tavern-20261204"])
        two = self.client.get(f"{BASE}/projects",
                              params={"limit": 1, "cursor": one["next_cursor"]}).json()
        self.assertEqual([i["id"] for i in two["items"]], ["the-study"])
        self.assertIsNone(two["next_cursor"])

    def test_long_title_mints_a_serveable_id(self):
        """WB-047 #47.2: a title whose slug ran past the API's 120-char
        project-id pattern minted a folder the API could not list or GET."""
        import userdata
        from engine.api import _PROJECT_ID

        title = "A " * 60   # slug well over 111 chars
        folder = userdata.mint_project_dir(title)
        self.assertLessEqual(len(folder), 120)
        self.assertTrue(_PROJECT_ID.match(folder))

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


class FakeStore:
    """The history index in memory, `scenestate`-shaped."""

    def __init__(self):
        self.records: dict = {}

    def new(self, fields: dict) -> str:
        hid = f"gen-{len(self.records) + 1:03d}"
        self.records[hid] = {**fields}
        return hid

    def all(self) -> list:
        return [{"id": k} for k in sorted(self.records, reverse=True)]

    def one(self, hid: str):
        return self.records.get(hid)

    def patch(self, hid: str, fields: dict) -> bool:
        if hid not in self.records:
            return False
        self.records[hid].update(fields)
        return True


def fake_steps(root: Path, gate: dict | None = None):
    """Instant pipeline steps writing real files under `root` (the fixture user
    data root); `gate["go"]` False makes `generate` wait — the queueing test."""

    async def generate(text, mode, seed=None, hid="", project_title=""):
        while gate is not None and not gate.get("go", True):
            await asyncio.sleep(0.01)
        return {"scene": {"name": "The Golden Goose Tavern", "rooms": []},
                "prompt": text, "input_mode": mode}

    async def render(scene, title):
        return {"xml": "<mxfile/>", "scene": scene}

    async def save_drawio(project_dir, title, xml):
        folder = root / "the-golden-goose-tavern-20261209"
        (folder / "drawio").mkdir(parents=True, exist_ok=True)
        (folder / "drawio" / "tavern.drawio").write_text(xml)
        return {"project_dir": folder.name,
                "path": f"{folder.name}/drawio/tavern.drawio"}

    async def save_definition(project_dir, title, text):
        folder = root / project_dir
        (folder / "definitions").mkdir(parents=True, exist_ok=True)
        (folder / "definitions" / "snapshot.json").write_text(
            json.dumps({"prompt": text}))
        return f"{project_dir}/definitions/snapshot.json"

    async def handoff(scene, hid):
        return {"file": "the-golden-goose-tavern.json"}

    async def await_build(since, timeout):
        return "build-1"

    async def export(project_dir, dirname, title):
        d = root / project_dir / "godot" / "scenes" / dirname
        d.mkdir(parents=True, exist_ok=True)
        (d / "scene_001.tscn").write_text("[node]")
        return {"path": f"{project_dir}/godot/scenes/{dirname}",
                "scene_file": "scene_001.tscn"}

    async def file_count(project_dir):
        folder = root / project_dir
        return sum(1 for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else 0

    from engine.generations import Steps
    return Steps(generate=generate, render=render, save_drawio=save_drawio,
                 save_definition=save_definition, handoff=handoff,
                 await_build=await_build, export=export, file_count=file_count)


def _gen_app(root: Path, steps=None, build_timeout_s: float = 5.0,
             enforce: bool = False, gate: dict | None = None):
    from engine.generations import GenerationRunner, Generations

    store = FakeStore()
    gens = Generations(store, GenerationRunner(
        store, steps or fake_steps(root, gate), build_timeout_s=build_timeout_s))
    deps = _deps(enforce, root=lambda: root)
    deps.generations = gens
    router = build_router(deps)
    application = FastAPI()
    application.include_router(router)
    install(application)
    return application, gens


def _await_status(client, hid: str, statuses: tuple, timeout: float = 5.0) -> dict:
    """The worker runs on the app's loop in the TestClient's thread; poll."""
    import time as _time
    deadline = _time.monotonic() + timeout
    out: dict = {}
    while _time.monotonic() < deadline:
        out = client.get(f"{BASE}/generations/{hid}").json()
        if out.get("status") in statuses:
            return out
        _time.sleep(0.02)
    raise AssertionError(f"generation {hid} never reached {statuses}: {out}")


class GenerationsTests(unittest.TestCase):
    """Slice 3 — spec §4 (as amended A-1): R-12 (kick-off), R-13 (one lane,
    queueing), R-14 (status in the shared index), R-15/R-16 (the report),
    R-17 (History parity — same store), R-18 (failed is a status; the
    interrupt sweep)."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.gate = {"go": True}

    def tearDown(self):
        self._tmp.cleanup()

    def test_create_answers_202_queued_without_project(self):
        app, _ = _gen_app(self.root, gate=self.gate)
        with TestClient(app) as client:
            r = client.post(f"{BASE}/generations",
                            json={"description": "A cozy harbour tavern"})
            self.assertEqual(r.status_code, 202)
            out = r.json()
            self.assertEqual(out["status"], "queued")
            self.assertEqual(out["input_mode"], "description")
            self.assertIsNone(out["project_id"])
            self.assertEqual(out["name"], "A Cozy Harbour Tavern")

    def test_exactly_one_input_is_required(self):
        app, _ = _gen_app(self.root)
        with TestClient(app) as client:
            for body in ({}, {"description": "a", "prompt": "b"},
                         {"seed": "not-an-int", "description": "x"}):
                r = client.post(f"{BASE}/generations", json=body)
                self.assertEqual(r.status_code, 422)
                self.assertEqual(r.json()["type"], api.PROBLEM + "invalid-request")

    def test_full_run_reaches_done_with_the_artifact_report(self):
        app, _ = _gen_app(self.root)
        with TestClient(app) as client:
            hid = client.post(f"{BASE}/generations",
                              json={"description": "A cozy harbour tavern"}).json()["id"]
            out = _await_status(client, hid, ("done",))
            result = out["result"]
            self.assertEqual(result["project_id"], "the-golden-goose-tavern-20261209")
            self.assertTrue(result["project_folder"].startswith("the-golden-goose"))
            self.assertEqual(result["godot"]["scene_file"], "scene_001.tscn")
            self.assertTrue(result["godot"]["path"].startswith("the-golden-goose"))
            self.assertTrue(result["drawio"]["path"].endswith(".drawio"))
            self.assertIsNone(result["png"])             # the pane's PNG; an API caller has none
            self.assertGreaterEqual(result["files"], 2)  # the drawio + the built scene

    def test_generation_shares_the_history_store(self):
        """R-17: the same store the History screen reads — the record carries
        the scene, so the UI's History row shows it like any other."""
        app, gens = _gen_app(self.root)
        with TestClient(app) as client:
            hid = client.post(f"{BASE}/generations",
                              json={"prompt": "A cozy harbour tavern"}).json()["id"]
            _await_status(client, hid, ("done",))
        stored = gens.store.one(hid)
        self.assertEqual((stored.get("scene") or {}).get("name"),
                         "The Golden Goose Tavern")
        self.assertEqual(stored.get("api_status"), "done")

    def test_generation_failure_is_a_status_not_an_error(self):
        from engine.generations import Steps

        def broken_steps():
            async def generate(text, mode, seed=None, hid="", project_title=""):
                raise RuntimeError("the model is down")
            s = fake_steps(self.root)
            return Steps(generate=generate, render=s.render, save_drawio=s.save_drawio,
                         save_definition=s.save_definition, handoff=s.handoff,
                         await_build=s.await_build,
                         export=s.export, file_count=s.file_count)

        app, _ = _gen_app(self.root, steps=broken_steps())
        with TestClient(app) as client:
            hid = client.post(f"{BASE}/generations",
                              json={"prompt": "x"}).json()["id"]
            out = _await_status(client, hid, ("failed",))
            self.assertEqual(out["stage"], "asking the model")
            self.assertIn("model is down", out["error"])

    def test_build_timeout_fails_in_the_building_stage(self):
        from engine.generations import Steps

        def slow_build_steps():
            async def await_build(since, timeout):
                await asyncio.sleep(timeout + 0.5)
                return None
            s = fake_steps(self.root)
            return Steps(generate=s.generate, render=s.render, save_drawio=s.save_drawio,
                         save_definition=s.save_definition, handoff=s.handoff,
                         await_build=await_build,
                         export=s.export, file_count=s.file_count)

        app, _ = _gen_app(self.root, steps=slow_build_steps(), build_timeout_s=0.2)
        with TestClient(app) as client:
            hid = client.post(f"{BASE}/generations",
                              json={"description": "x"}).json()["id"]
            out = _await_status(client, hid, ("failed",))
            self.assertEqual(out["stage"], "building")
            self.assertIn("didn't come back", out["error"])

    def test_jobs_queue_one_lane(self):
        """R-13: while the first generates, the second stays queued (KoboldCPP
        is single-tenant); releasing the gate finishes both, in order."""
        app, _ = _gen_app(self.root, gate=self.gate)
        self.gate["go"] = False                    # hold the first job mid-generate
        with TestClient(app) as client:
            first = client.post(f"{BASE}/generations",
                                json={"description": "first"}).json()["id"]
            _await_status(client, first, ("generating",))
            self.gate["go"] = False
            second = client.post(f"{BASE}/generations",
                                 json={"description": "second"}).json()["id"]
            self.assertEqual(client.get(f"{BASE}/generations/{second}").json()["status"],
                             "queued")
            self.gate["go"] = True
            _await_status(client, first, ("done",))
            _await_status(client, second, ("done",))
            first_at = client.get(f"{BASE}/generations/{first}").json()["updated_at"]
            second_at = client.get(f"{BASE}/generations/{second}").json()["updated_at"]
            self.assertLessEqual(first_at, second_at)

    def test_list_and_project_filter(self):
        app, _ = _gen_app(self.root)
        with TestClient(app) as client:
            hid = client.post(f"{BASE}/generations",
                              json={"description": "A cozy harbour tavern"}).json()["id"]
            _await_status(client, hid, ("done",))
            listed = client.get(f"{BASE}/generations").json()["items"]
            self.assertEqual([i["id"] for i in listed], [hid])
            self.assertEqual(client.get(f"{BASE}/generations",
                                        params={"project_id": "the-golden-goose-tavern-20261209"}
                                        ).json()["items"][0]["id"], hid)
            self.assertEqual(client.get(f"{BASE}/generations",
                                        params={"project_id": "nope"}).json()["items"], [])

    def test_unknown_generation_is_404(self):
        app, _ = _gen_app(self.root)
        with TestClient(app) as client:
            for bad in ("gen-nope", "..", "a..b"):
                r = client.get(f"{BASE}/generations/{bad}")
                self.assertEqual(r.status_code, 404, bad)

    def test_interrupt_sweep_marks_in_flight_failed(self):
        """R-18: a record left `building` by a dead process is `failed`/
        `interrupted` after the sweep."""
        app, gens = _gen_app(self.root)
        hid = gens.store.new({"api_status": "building", "api_stage": "waiting",
                              "scene": {"name": "stuck"}})
        self.assertEqual(gens.mark_interrupted(), 1)
        out = gens.one(hid)
        self.assertEqual(out["status"], "failed")
        self.assertEqual(out["stage"], "interrupted")

    def test_generations_require_auth_when_enabled(self):
        app, _ = _gen_app(self.root, enforce=True)
        with TestClient(app) as client:
            r = client.post(f"{BASE}/generations", json={"description": "x"})
            self.assertEqual(r.status_code, 401)
            r = client.post(f"{BASE}/generations", json={"description": "x"},
                            headers={"Authorization": "Bearer good-token"})
            self.assertEqual(r.status_code, 202)


class JpAuthVerifierTests(unittest.TestCase):
    """R-7 with the real glue: `engine.apiauth`'s jp-auth verifier — bifrost's
    `JwksCache` behind a stub client, so no network. Requires bifrost importable
    (it is in the dev venv and the image; a checkout without it answers 503
    instead of failing open — that rule is covered by the missing-import branch)."""

    def setUp(self):
        from unittest.mock import patch
        self._patcher = patch("engine.jp_auth.client")
        self._client = self._patcher.start()

    def tearDown(self):
        self._patcher.stop()

    def _verify(self, token: str | None) -> dict:
        import asyncio

        from fastapi.security import HTTPAuthorizationCredentials
        from engine.apiauth import default_deps

        given = None if token is None else HTTPAuthorizationCredentials(
            scheme="Bearer", credentials=token)
        request = type("R", (), {"headers": {}})()
        return asyncio.run(default_deps().verify(request, given))

    def test_good_token_returns_the_claims(self):
        class StubJwks:
            async def verify(self, token):
                return {"subject": "tester", "project_id": None}

        self._client.return_value = type("C", (), {"jwks": StubJwks()})()
        out = self._verify("good-token")
        self.assertEqual(out["subject"], "tester")

    def test_bad_token_is_auth_refused_401(self):
        from bifrost.auth.tokens import AuthError

        class StubJwks:
            async def verify(self, token):
                raise AuthError("that token is no good")

        self._client.return_value = type("C", (), {"jwks": StubJwks()})()
        with self.assertRaises(Problem) as ctx:
            self._verify("bad-token")
        self.assertEqual(ctx.exception.status, 401)
        self.assertEqual(ctx.exception.code, "auth-refused")

    def test_jp_auth_down_is_unavailable_503(self):
        from bifrost.auth.tokens import AuthError

        class StubJwks:
            async def verify(self, token):
                raise AuthError("jp-auth can't be reached", code="auth-unavailable")

        self._client.return_value = type("C", (), {"jwks": StubJwks()})()
        with self.assertRaises(Problem) as ctx:
            self._verify("whatever")
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(ctx.exception.code, "unavailable")


class OpenApiTests(unittest.TestCase):
    """R-6: the committed `openapi/v1.json` matches the router — regenerate
    with `.venv/bin/python -m engine.api > openapi/v1.json` after a change."""

    def test_committed_document_matches_the_router(self):
        import json

        committed = json.loads(
            (Path(__file__).resolve().parent.parent / "openapi" / "v1.json").read_text())
        self.assertEqual(api.openapi_document(), committed)

    def test_document_covers_the_declared_routes(self):
        paths = set(api.openapi_document()["paths"])
        self.assertEqual(paths, {
            f"{BASE}/projects", f"{BASE}/projects/{{project_id}}",
            f"{BASE}/projects/{{project_id}}/artifacts",
            f"{BASE}/generations", f"{BASE}/generations/{{gen_id}}",
            # WB-043: the interview resource (spec R-1..R-4)
            f"{BASE}/interviews", f"{BASE}/interviews/{{iid}}",
            f"{BASE}/interviews/{{iid}}/next",
            f"{BASE}/interviews/{{iid}}/answer",
            f"{BASE}/interviews/{{iid}}/deeper",
            f"{BASE}/interviews/{{iid}}/aspects/{{key}}",
            f"{BASE}/interviews/{{iid}}/review",
            f"{BASE}/interviews/{{iid}}/generate"})

    def test_submit_carries_project_title(self):
        """WB-043's finalize submits with the interview's title, so the
        drawio/build/export mint lands in the interview's OWN project folder
        (the split-brain fix). The router's adapter must forward it — it once
        took only (text, mode, seed), so finalize died mid-stream with a
        TypeError and left an orphaned definition-only folder (found from
        Mythwarden's guided flow, 2026-12-16)."""
        from engine.generations import Generations

        class _SpyRunner:
            def __init__(self):
                self.got = None

            async def submit(self, text, mode, seed=None, project_title=""):
                self.got = (text, mode, seed, project_title)
                return {"id": "gen-x", "status": "queued"}

        runner = _SpyRunner()
        gens = Generations(FakeStore(), runner)
        out = asyncio.run(gens.submit("a tavern", "prompt", None,
                                      "The Saucy Wench"))
        self.assertEqual(out["id"], "gen-x")
        self.assertEqual(runner.got,
                         ("a tavern", "prompt", None, "The Saucy Wench"))


if __name__ == "__main__":
    unittest.main()

