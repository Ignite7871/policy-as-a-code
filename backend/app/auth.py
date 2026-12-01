"""Who is calling: every policy, scan, exception and audit event belongs to one workspace.

With Supabase Auth on (AUTH=supabase, the default when SUPABASE_URL is set), the web app signs each browser in
anonymously and sends the access token as ``Authorization: Bearer <jwt>``. The token is verified here, with the
project's published signing keys (JWKS) or, for projects still on the legacy shared secret, SUPABASE_JWT_SECRET.
The token's ``sub`` (the Supabase user id) is the workspace owner.

With AUTH=none (local runs and tests without Supabase) everyone shares the single workspace "local".
"""
from __future__ import annotations

import logging
import threading

import jwt
from fastapi import HTTPException, Request

from .config import settings

log = logging.getLogger(__name__)
LOCAL_OWNER = "local"
_jwks: jwt.PyJWKClient | None = None
_jwks_lock = threading.Lock()


def enabled() -> bool:
    return settings.auth_mode == "supabase"


def _jwks_client() -> jwt.PyJWKClient:
    global _jwks
    with _jwks_lock:
        if _jwks is None:
            _jwks = jwt.PyJWKClient(f"{settings.supabase_url}/auth/v1/.well-known/jwks.json",
                                    cache_keys=True, lifespan=3600, timeout=10)
        return _jwks


def verify(token: str) -> str:
    """The user id in a valid Supabase access token; raises ValueError otherwise."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as e:
        raise ValueError("malformed token") from e
    alg = header.get("alg", "")
    opts = {"require": ["sub", "exp"]}
    try:
        if alg.startswith("HS"):
            if not settings.supabase_jwt_secret:
                raise ValueError("token signed with a shared secret, but SUPABASE_JWT_SECRET is not set")
            claims = jwt.decode(token, settings.supabase_jwt_secret, algorithms=[alg], audience="authenticated", options=opts)
        else:
            if not settings.supabase_url:
                raise ValueError("SUPABASE_URL is needed to fetch the signing keys")
            key = _jwks_client().get_signing_key_from_jwt(token)
            claims = jwt.decode(token, key.key, algorithms=["ES256", "RS256", "EdDSA"], audience="authenticated", options=opts)
    except jwt.PyJWTError as e:
        raise ValueError(str(e)) from e
    sub = str(claims.get("sub") or "")
    if not sub:
        raise ValueError("token has no user")
    return sub


def current_owner(request: Request) -> str:
    """FastAPI dependency: the caller's workspace id (401 when a token is required and missing or invalid)."""
    if not enabled():
        return LOCAL_OWNER
    h = request.headers.get("authorization", "")
    if not h.lower().startswith("bearer "):
        raise HTTPException(401, "Sign-in required")
    try:
        return verify(h[7:].strip())
    except ValueError as e:
        log.info("rejected token: %s", e)
        raise HTTPException(401, "Your session is not valid; reload the page") from e


def optional_owner(request: Request) -> str | None:
    """Like current_owner, but None when no token is sent (for endpoints that also answer anonymous callers)."""
    if enabled() and not request.headers.get("authorization"):
        return None
    return current_owner(request)
