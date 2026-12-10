"""WB-042 R-7: World Builder as a client of jp-auth — the token check only.

Trimmed from npc_maker `services/jp_auth.py` (2026-12-09; the shared contract is
jp-parent `docs/spec-shared-auth.md`). Sign-in stays the page's business
(loopback, pytincture); the API only verifies Bearer tokens against jp-auth's
keys. Every call goes to `{base}/api/v1/auth`.
"""
from __future__ import annotations

import os
from typing import Optional

import httpx
from bifrost.auth.jwks import JwksCache

PREFIX = "/api/v1/auth"
TIMEOUT = 5.0

_client: Optional["AuthClient"] = None


def base_url() -> str:
    return (os.environ.get("JP_AUTH_URL") or "http://jp-auth:8080").rstrip("/")


def client() -> "AuthClient":
    """The one client (its JWKS cache is shared); created lazily on first use."""
    global _client
    if _client is None:
        _client = AuthClient()
    return _client


class AuthClient:
    def __init__(self, base: Optional[str] = None, http: Optional[httpx.AsyncClient] = None):
        self.base = (base or base_url()).rstrip("/")
        self.http = http or httpx.AsyncClient(timeout=TIMEOUT)
        self.jwks = JwksCache(self.base + PREFIX + "/jwks", self.http)

    async def close(self) -> None:
        await self.http.aclose()

    async def verify(self, token: str):
        """The token's claims, checked against jp-auth's keys. Raises bifrost's
        `AuthError` (`auth-refused` for a bad token, `auth-unavailable` when
        jp-auth can't be reached) — the caller maps those to problems."""
        return await self.jwks.verify(token)
