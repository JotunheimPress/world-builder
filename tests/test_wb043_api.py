"""WB-043 — the interview resource over /api/v1 (spec R-1..R-8).

Offline: fake creator model calls (the wiring under test is OURS — the
engine's own behavior is test_wb040_creator's job), fake generations
submit, temp user root. SSE responses are asserted by parsing the
`data:` lines."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

_HERE = Path(__file__).resolve().parent.parent
for _p in (str(_HERE), str(_HERE / "appcode")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_TMP = TemporaryDirectory()
os.environ.setdefault("JOTUNHEIM_USER_ROOT", _TMP.name)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from engine import api, creator, interviews  # noqa: E402
import userdata  # noqa: E402
from engine.api import WBDeps, build_router, install  # noqa: E402

BASE = api.PREFIX


class _FakeGens:
    def __init__(self):
        self.submitted = []

    async def submit(self, text, mode, seed, project_title=""):
        self.submitted.append({"text": text, "mode": mode, "seed": seed,
                               "project_title": project_title})
        return {"id": "gen-1", "status": "queued"}


def _deps(gens=None):
    async def anonymous(request, given=None):
        return {"subject": "anonymous"}

    return WBDeps(verify=anonymous, projects_root=lambda: Path(_TMP.name),
                  generations=gens or _FakeGens())


def _app(gens=None):
    application = FastAPI()
    application.include_router(build_router(_deps(gens)))
    install(application)
    return application


def _events(resp):
    return [json.loads(line[6:])
            for line in resp.text.splitlines()
            if line.startswith("data: ")]


class InterviewWalkTests(unittest.TestCase):
    """R-8.1 — the full walk: start → next → answer → edit → deeper →
    generate → the generation job."""

    def setUp(self):
        self.gens = _FakeGens()
        self.client = TestClient(_app(self.gens))
        r = self.client.post(BASE + "/interviews",
                             json={"title": "The Golden Goose"})
        self.assertEqual(r.status_code, 201, r.text)
        body = r.json()
        self.assertRegex(body["id"], r"^i-[0-9a-f]{12}$")
        self.assertIn("purpose", body["labels"])
        self.iid = body["id"]

    def test_state_roundtrip(self):
        r = self.client.get(f"{BASE}/interviews/{self.iid}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["state"]["title"], "The Golden Goose")

    def test_walk_to_generation(self):
        with mock.patch.object(creator, "ask", lambda st, **kw: None), \
                mock.patch.object(creator, "answer",
                                  lambda st, text, **kw: None), \
                mock.patch.object(creator, "decide", lambda st, **kw: None), \
                mock.patch.object(creator, "go_deeper",
                                  lambda st, **kw: None):
            r = self.client.post(f"{BASE}/interviews/{self.iid}/next")
            self.assertEqual(r.status_code, 200)
            evs = _events(r)
            self.assertEqual(evs[0]["type"], "start")
            self.assertEqual(evs[0]["kind"], "ask")
            self.assertEqual(evs[-1]["type"], "result")

            r = self.client.post(f"{BASE}/interviews/{self.iid}/answer",
                                 json={"text": "a cozy study"})
            self.assertEqual(_events(r)[-1]["type"], "result")

            r = self.client.post(f"{BASE}/interviews/{self.iid}/deeper")
            self.assertEqual(_events(r)[-1]["type"], "result")

            key = next(iter(interviews.labels()))
            r = self.client.put(f"{BASE}/interviews/{self.iid}/aspects/{key}",
                                json={"text": "hand value"})
            self.assertEqual(r.status_code, 200)
            aspect = r.json()["state"]["aspects"][key]
            self.assertEqual(aspect["status"], "yours")



    def test_finalize_flow(self):
        with mock.patch.object(creator, "fill_open", lambda st, **kw: None):
            r = self.client.post(f"{BASE}/interviews/{self.iid}/generate")
        self.assertEqual(r.status_code, 200)
        evs = _events(r)
        self.assertEqual(evs[0]["type"], "start")
        self.assertEqual(evs[0]["kind"], "generate")
        self.assertEqual(evs[-1]["type"], "result")
        self.assertEqual(evs[-1]["generation_id"], "gen-1")
        # the split-brain fix: the submission carries the interview's title,
        # so the mint lands in the interview's own project folder
        self.assertEqual(self.gens.submitted[-1]["project_title"],
                         "The Golden Goose")
        project_id = evs[-1]["project_id"]
        self.assertTrue(project_id)
        # R-5.2: the state moved into the project folder (assert against
        # the REAL user root — whichever module won the env var)
        root = userdata.user_root()
        self.assertTrue((root / project_id / "interview.json").is_file())
        self.assertFalse((root / "drafts" / self.iid).exists())
        # R-4.1: a definition snapshot was saved
        self.assertTrue((root / project_id / "definitions").is_dir())

    def test_finalized_id_is_gone(self):
        """R-4.3: finalize adopts the draft — the id ceases to exist."""
        with mock.patch.object(creator, "fill_open", lambda st, **kw: None):
            self.client.post(f"{BASE}/interviews/{self.iid}/generate")
        self.assertEqual(self.client.get(
            f"{BASE}/interviews/{self.iid}").status_code, 404)
        self.assertEqual(self.client.post(
            f"{BASE}/interviews/{self.iid}/generate").status_code, 404)


class InterviewProblemTests(unittest.TestCase):
    """R-8.2 — unknown ids and bad payloads answer problem+json."""

    def setUp(self):
        self.client = TestClient(_app())

    def test_unknown_id_is_404_everywhere(self):
        base = f"{BASE}/interviews/i-000000000000"
        self.assertEqual(self.client.get(base).status_code, 404)
        self.assertEqual(self.client.delete(base).status_code, 404)
        self.assertEqual(self.client.post(base + "/next").status_code, 404)
        self.assertEqual(self.client.post(base + "/answer",
                                          json={"text": "x"}).status_code, 404)
        self.assertEqual(self.client.post(base + "/generate").status_code, 404)

    def test_bad_action_is_invalid_request(self):
        r = self.client.post(BASE + "/interviews", json={"title": "t"})
        iid = r.json()["id"]
        r = self.client.post(f"{BASE}/interviews/{iid}/answer",
                             json={"text": "x", "action": "vanish"})
        self.assertEqual(r.status_code, 422)

    def test_delete_removes_the_draft(self):
        r = self.client.post(BASE + "/interviews", json={"title": "t"})
        iid = r.json()["id"]
        r = self.client.delete(f"{BASE}/interviews/{iid}")
        self.assertEqual(r.status_code, 204)
        self.assertEqual(self.client.get(
            f"{BASE}/interviews/{iid}").status_code, 404)


class ContractTests(unittest.TestCase):
    """R-6 — rules walk + OpenAPI drift cover the new routes."""

    def test_rules_walk_covers_interviews(self):
        app = _app()
        self.assertEqual(api.unrouted_routes(app), [])

    def test_openapi_has_the_interview_paths(self):
        doc = api.openapi_document()
        paths = doc["paths"]
        self.assertIn("/api/v1/interviews", paths)
        self.assertIn("/api/v1/interviews/{iid}", paths)
        self.assertIn("/api/v1/interviews/{iid}/generate", paths)


if __name__ == "__main__":
    unittest.main()
