# backend/app/auth.py
from __future__ import annotations

import hashlib
import os
import time
import uuid
from functools import wraps
from typing import Any

import httpx
import jwt
from flask import current_app, g, has_app_context, jsonify, request

DEFAULT_TEST_USER_ID = "00000000-0000-0000-0000-000000000001"

# In-memory caches to avoid hitting Supabase JWKS / auth endpoints on every request
_JWKS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_TOKEN_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def is_supabase_auth_configured() -> bool:
    url = os.getenv("SUPABASE_URL", "").strip()
    anon = os.getenv("SUPABASE_ANON_KEY", "").strip()
    return bool(url and anon and "YOUR_" not in url and "YOUR_" not in anon)


def _fetch_jwks(supabase_url: str, force: bool = False) -> dict[str, Any] | None:
    now = time.time()
    cached = _JWKS_CACHE.get(supabase_url)
    if cached and not force and cached[0] > now:
        return cached[1]

    jwks_url = f"{supabase_url}/auth/v1/.well-known/jwks.json"
    try:
        resp = httpx.get(jwks_url, timeout=5.0)
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, dict) and data.get("keys"):
            _JWKS_CACHE[supabase_url] = (now + 3600, data)
            return data
    except Exception as exc:
        print(f"[auth] Failed to fetch JWKS from {jwks_url}: {exc}")
        if cached:
            return cached[1]
    return None


def _verify_via_supabase_api(token: str) -> dict[str, Any] | None:
    """
    Fallback verification against Supabase Auth (/auth/v1/user) using httpx.
    Useful if SUPABASE_JWT_SECRET is a key ID rather than the HS256 secret or
    when asymmetric JWKS rotation occurs. Cached briefly by token hash.
    """
    supabase_url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    anon_key = os.getenv("SUPABASE_ANON_KEY", "").strip()
    if not supabase_url or not anon_key or "YOUR_" in supabase_url or "YOUR_" in anon_key:
        return None

    now = time.time()
    cache_key = hashlib.sha256(token.encode("utf-8")).hexdigest()
    cached = _TOKEN_CACHE.get(cache_key)
    if cached and cached[0] > now:
        return cached[1]

    try:
        resp = httpx.get(
            f"{supabase_url}/auth/v1/user",
            headers={
                "Authorization": f"Bearer {token}",
                "apikey": anon_key,
            },
            timeout=5.0,
        )
        if resp.status_code != 200:
            print(f"[auth] Supabase /auth/v1/user returned {resp.status_code}")
            return None
        user = resp.json()
        if not isinstance(user, dict) or not user.get("id"):
            return None
        claims = {
            "sub": str(user["id"]),
            "email": user.get("email"),
            "user_metadata": user.get("user_metadata") or {},
        }
        exp_ttl = 60.0
        try:
            unverified = jwt.decode(token, options={"verify_signature": False})
            if unverified.get("exp"):
                exp_ttl = min(60.0, max(1.0, float(unverified["exp"]) - now))
        except jwt.PyJWTError:
            pass
        _TOKEN_CACHE[cache_key] = (now + exp_ttl, claims)
        return claims
    except Exception as exc:
        print(f"[auth] Supabase /auth/v1/user check failed: {exc}")
        return None


def decode_supabase_jwt(token: str) -> dict[str, Any] | None:
    """
    Verifies a Supabase Access Token (JWT).
    Supports:
      - HS256 (symmetric SUPABASE_JWT_SECRET)
      - ES256 / RS256 (asymmetric Supabase Signing Keys via httpx-fetched JWKS)
      - Direct Supabase /auth/v1/user verification fallback (outside TESTING mode)
    """
    if not token or token.count(".") != 2:
        return None

    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        print(f"[auth] Invalid JWT header: {exc}")
        return None

    alg = (header.get("alg") or "").upper()
    kid = header.get("kid")
    expired = False

    if alg == "HS256":
        secret = os.getenv("SUPABASE_JWT_SECRET", "").strip()
        if secret and "YOUR_" not in secret:
            try:
                return jwt.decode(
                    token,
                    secret,
                    algorithms=["HS256"],
                    audience="authenticated",
                    options={"verify_aud": True},
                )
            except jwt.ExpiredSignatureError:
                expired = True
                print("[auth] HS256 JWT expired")
            except jwt.PyJWTError as exc:
                print(f"[auth] HS256 local JWT verify failed: {exc}")

    elif alg in ("ES256", "RS256"):
        supabase_url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
        if supabase_url and "YOUR_" not in supabase_url:
            jwks_data = _fetch_jwks(supabase_url)
            if jwks_data:
                try:
                    jwk_set = jwt.PyJWKSet.from_dict(jwks_data)
                    jwk = jwk_set[kid] if kid else (jwk_set.keys[0] if jwk_set.keys else None)
                    if jwk is None and kid:
                        # Key may have rotated — refresh JWKS once
                        jwks_data = _fetch_jwks(supabase_url, force=True)
                        if jwks_data:
                            jwk_set = jwt.PyJWKSet.from_dict(jwks_data)
                            jwk = jwk_set[kid]
                    if jwk is not None:
                        return jwt.decode(
                            token,
                            jwk.key,
                            algorithms=[alg],
                            audience="authenticated",
                            options={"verify_aud": True},
                        )
                except jwt.ExpiredSignatureError:
                    expired = True
                    print(f"[auth] {alg} JWT expired")
                except (jwt.PyJWTError, KeyError) as exc:
                    print(f"[auth] {alg} JWKS verify failed: {exc}")

    else:
        print(f"[auth] Unsupported JWT alg '{alg}'")
        return None

    is_testing = has_app_context() and bool(current_app.config.get("TESTING"))
    if not expired and not is_testing and is_supabase_auth_configured():
        return _verify_via_supabase_api(token)

    return None


def get_current_user_claims() -> tuple[str | None, dict[str, Any]]:
    """
    Retrieves the authenticated user ID and optional JWT claims.
    1. If an Authorization: Bearer <jwt> header is present, ALWAYS validate it
       against Supabase (never fall back to dev bypass on an invalid token).
    2. If no Bearer header is sent and ALLOW_AUTH_BYPASS=true, allow X-Test-User-Id
       or TEST_USER_ID for local dev/testing.
    """
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header.split(" ", 1)[1].strip()
        if not token:
            return None, {}
        claims = decode_supabase_jwt(token)
        if not claims or not claims.get("sub"):
            return None, {}
        return str(claims["sub"]), claims

    allow_bypass = os.getenv("ALLOW_AUTH_BYPASS", "false").lower() == "true"
    if allow_bypass:
        test_user_id = request.headers.get("X-Test-User-Id")
        if test_user_id:
            return test_user_id, {}
        return os.getenv("TEST_USER_ID", DEFAULT_TEST_USER_ID), {}

    return None, {}


def get_current_user_id() -> str | None:
    user_id, _ = get_current_user_claims()
    return user_id


def require_auth(f):
    """
    Route decorator ensuring a valid authenticated user_id exists before executing.
    Injects g.user_id, g.user_email, and g.user_metadata into Flask's request context.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        user_id, claims = get_current_user_claims()
        if not user_id:
            return jsonify({
                "error": "Unauthorized",
                "message": "Missing or invalid authentication credentials.",
            }), 401

        try:
            g.user_id = str(uuid.UUID(str(user_id)))
        except ValueError:
            return jsonify({
                "error": "Bad Request",
                "message": f"Malformed user UUID: {user_id}",
            }), 400

        g.user_email = claims.get("email")
        g.user_metadata = claims.get("user_metadata") or {}
        return f(*args, **kwargs)

    return decorated
