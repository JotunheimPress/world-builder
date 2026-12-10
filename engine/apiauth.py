"""WB-042 R-7/R-9: how `/api/v1` verifies a caller.

`WB_API_AUTH=0` (dev bring-up): every caller is anonymous and every rule passes.
Otherwise a jp-auth access token is required, checked against jp-auth's keys — the
same check npc_maker makes (`services/jp_auth.py` + `bifrost.auth.fastapi`).
bifrost is imported lazily inside the verifier: a checkout without it still runs
the page and the API with auth off; with auth on and bifrost or jp-auth missing,
the API answers `unavailable` rather than silently failing open — nothing may be
allowed when it can't be checked (the npc_maker `AuthUnavailable` rule).
"""
from __future__ import annotations

import os
from typing import Optional

from fastapi import Request
from fastapi.security import HTTPAuthorizationCredentials

from engine.api import Problem, WBDeps


def _projects_root():
    """The scene-lineage projects live in the app's user data root
    (WB-035/`userdata`): `~/jotunheimPress/world-builder/<project>/`."""
    import userdata

    return userdata.user_root()


def _generations():
    """The kick-off/report facade over the real history index (`scenestate`)
    and the real pipeline steps (`engine.scene_pipeline` etc.)."""
    import scenestate
    from engine.generations import (GenerationRunner, GenerationStore,
                                    Generations, real_steps)

    store = GenerationStore(
        new=scenestate.record_generated,
        all=scenestate.list_generated,
        one=scenestate.load_generated,
        patch=lambda hid, fields: scenestate.update_generated(hid, **fields))
    intent_mode = os.environ.get("WB_INTENT_MODE", "1") != "0"
    runner = GenerationRunner(store, real_steps(intent_mode=intent_mode))
    return Generations(store, runner)


def default_deps() -> WBDeps:
    """The deps the service mounts: anonymous when `WB_API_AUTH=0`, jp-auth
    otherwise (the real verifier lands with bifrost in slice 4; until then an
    enabled-but-unwired install answers `unavailable` instead of failing open)."""
    if os.environ.get("WB_API_AUTH", "1") == "0":

        async def anonymous(request, given=None):
            return {"subject": "anonymous"}

        return WBDeps(verify=anonymous, projects_root=_projects_root,
                      generations=_generations())

    async def verify(request: Request,
                     given: Optional[HTTPAuthorizationCredentials] = None):
        if given is None or not given.credentials:
            raise Problem("auth-required", "an Authorization: Bearer token is required")
        try:
            from bifrost.auth.tokens import AuthError

            from engine import jp_auth
        except Exception:  # noqa: BLE001 - bifrost isn't installed in this checkout
            raise Problem("unavailable",
                          "authentication can't be checked right now") from None
        try:
            # Not `bf.caller`: that also matches a token's project against
            # `{project_id}` in the path. World Builder's projects are scene
            # folders, not jp-auth projects — v1 checks validity only (R-7/D-2).
            return await jp_auth.client().jwks.verify(given.credentials)
        except AuthError as exc:
            if exc.code == "auth-unavailable":
                raise Problem("unavailable",
                              "sign-in can't be checked right now") from None
            raise Problem("auth-refused", str(exc)) from None
        except Exception:  # noqa: BLE001 - jp-auth unreachable, cache failure
            raise Problem("unavailable",
                          "authentication can't be checked right now") from None

    return WBDeps(verify=verify, projects_root=_projects_root,
                  generations=_generations())
