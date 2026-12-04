# backend/tests/test_auth_jwt.py
import os
import time
import unittest
import uuid
from unittest.mock import MagicMock, patch

import jwt

from app import create_app
from app.auth import _TOKEN_CACHE, _verify_via_supabase_api
from app.extensions import db


class TestSupabaseJwtAuth(unittest.TestCase):
    def setUp(self):
        self._orig_env = {
            k: os.environ.get(k)
            for k in (
                "ALLOW_AUTH_BYPASS",
                "SUPABASE_URL",
                "SUPABASE_ANON_KEY",
                "SUPABASE_JWT_SECRET",
            )
        }
        os.environ["ALLOW_AUTH_BYPASS"] = "true"
        os.environ["SUPABASE_URL"] = "https://demo-project.supabase.co"
        os.environ["SUPABASE_ANON_KEY"] = "demo-anon-key"
        os.environ["SUPABASE_JWT_SECRET"] = "super-secret-jwt-key-for-unit-tests-only-12345"

        self.app = create_app({
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        })
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _make_token(
        self,
        sub: str,
        secret: str | None = None,
        aud: str = "authenticated",
        exp_offset: int = 3600,
        email: str = "miles@example.com",
        username: str = "miles",
    ) -> str:
        now = int(time.time())
        payload = {
            "sub": sub,
            "aud": aud,
            "email": email,
            "user_metadata": {"username": username},
            "iat": now,
            "exp": now + exp_offset,
        }
        return jwt.encode(
            payload,
            secret or os.environ["SUPABASE_JWT_SECRET"],
            algorithm="HS256",
        )

    def test_valid_hs256_jwt_authenticates_and_creates_account(self):
        uid = str(uuid.uuid4())
        token = self._make_token(sub=uid, email="miles@example.com", username="miles")

        res = self.client.get(
            "/api/v1/account/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body["id"], uid)
        self.assertEqual(body["username"], "miles")
        self.assertEqual(body["email"], "miles@example.com")
        self.assertTrue(body["player_id"].startswith("P-"))

    def test_invalid_bearer_tokens_rejected_even_when_bypass_enabled(self):
        uid = str(uuid.uuid4())
        wrong_sig = self._make_token(sub=uid, secret="wrong-secret-key-for-unit-tests-only")
        expired = self._make_token(sub=uid, exp_offset=-60)
        wrong_aud = self._make_token(sub=uid, aud="anon")

        for token in (wrong_sig, expired, wrong_aud, "not-a-jwt"):
            res = self.client.get(
                "/api/v1/account/me",
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-Test-User-Id": uid,
                },
            )
            self.assertEqual(res.status_code, 401)

    def test_bypass_disabled_blocks_unauthenticated_and_dev_login(self):
        os.environ["ALLOW_AUTH_BYPASS"] = "false"

        leagues_res = self.client.get(
            "/api/v1/leagues",
            headers={"X-Test-User-Id": str(uuid.uuid4())},
        )
        self.assertEqual(leagues_res.status_code, 401)

        login_res = self.client.post(
            "/api/v1/account/login",
            json={"username": "miles", "password": "password"},
        )
        self.assertEqual(login_res.status_code, 403)

    def test_auth_config_exposes_public_keys_only(self):
        res = self.client.get("/api/v1/account/auth-config")
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertTrue(body["supabase_configured"])
        self.assertEqual(body["supabase_url"], "https://demo-project.supabase.co")
        self.assertEqual(body["supabase_anon_key"], "demo-anon-key")
        self.assertNotIn("supabase_jwt_secret", body)
        self.assertNotIn("super-secret-jwt-key", str(body))

    def test_supabase_user_endpoint_fallback_verifies_and_caches(self):
        _TOKEN_CACHE.clear()
        uid = str(uuid.uuid4())
        token = self._make_token(sub=uid, secret="different-secret")

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "id": uid,
            "email": "miles@example.com",
            "user_metadata": {"username": "miles_api"},
        }

        with patch("app.auth.httpx.get", return_value=mock_resp) as mock_get:
            claims1 = _verify_via_supabase_api(token)
            claims2 = _verify_via_supabase_api(token)
            self.assertIsNotNone(claims1)
            self.assertEqual(claims1["sub"], uid)
            self.assertEqual(claims1["user_metadata"]["username"], "miles_api")
            self.assertEqual(claims2["sub"], uid)
            mock_get.assert_called_once()


if __name__ == "__main__":
    unittest.main()
