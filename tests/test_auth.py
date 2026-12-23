import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import jwt

from backend.core.config import Settings
from backend.core.security import authenticate_http, authenticate_websocket


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.secret = "test-secret-key-32-chars-minimum-length"
        self.payload = {
            "sub": "user-123",
            "exp": int(time.time()) + 3600,
            "iss": "test-issuer",
            "aud": "test-audience",
        }

    def _create_token(self, payload=None, secret=None, algorithm="HS256"):
        p = payload if payload is not None else self.payload
        s = secret if secret is not None else self.secret
        return jwt.encode(p, s, algorithm=algorithm)

    def test_authenticate_websocket_with_valid_bearer_token(self):
        token = self._create_token()
        mock_ws = SimpleNamespace(
            headers={"authorization": f"Bearer {token}"},
            query_params={},
            client=SimpleNamespace(host="127.0.0.1"),
        )
        mock_settings = SimpleNamespace(
            JWT_SECRET=self.secret,
            JWT_ALGORITHM="HS256",
            JWT_ISSUER="test-issuer",
            JWT_AUDIENCE="test-audience",
            ENVIRONMENT="production",
        )
        with patch("backend.core.security.settings", mock_settings):
            claims = authenticate_websocket(mock_ws)
            self.assertIsNotNone(claims)
            self.assertEqual(claims["sub"], "user-123")

    def test_authenticate_websocket_rejects_missing_token_in_production(self):
        mock_ws = SimpleNamespace(
            headers={},
            query_params={},
            client=SimpleNamespace(host="127.0.0.1"),
        )
        mock_settings = SimpleNamespace(
            JWT_SECRET=self.secret,
            JWT_ALGORITHM="HS256",
            JWT_ISSUER=None,
            JWT_AUDIENCE=None,
            ENVIRONMENT="production",
        )
        with patch("backend.core.security.settings", mock_settings):
            claims = authenticate_websocket(mock_ws)
            self.assertIsNone(claims)

    def test_authenticate_websocket_rejects_expired_token(self):
        expired_payload = dict(self.payload, exp=int(time.time()) - 60)
        token = self._create_token(payload=expired_payload)
        mock_ws = SimpleNamespace(
            headers={"authorization": f"Bearer {token}"},
            query_params={},
            client=SimpleNamespace(host="127.0.0.1"),
        )
        mock_settings = SimpleNamespace(
            JWT_SECRET=self.secret,
            JWT_ALGORITHM="HS256",
            JWT_ISSUER=None,
            JWT_AUDIENCE=None,
            ENVIRONMENT="production",
        )
        with patch("backend.core.security.settings", mock_settings):
            claims = authenticate_websocket(mock_ws)
            self.assertIsNone(claims)

    def test_authenticate_websocket_rejects_invalid_signature(self):
        token = self._create_token(secret="wrong-secret-key-32-chars-minimum-length")
        mock_ws = SimpleNamespace(
            headers={"authorization": f"Bearer {token}"},
            query_params={},
            client=SimpleNamespace(host="127.0.0.1"),
        )
        mock_settings = SimpleNamespace(
            JWT_SECRET=self.secret,
            JWT_ALGORITHM="HS256",
            JWT_ISSUER=None,
            JWT_AUDIENCE=None,
            ENVIRONMENT="production",
        )
        with patch("backend.core.security.settings", mock_settings):
            claims = authenticate_websocket(mock_ws)
            self.assertIsNone(claims)

    def test_authenticate_http_with_valid_token(self):
        token = self._create_token()
        mock_req = SimpleNamespace(headers={"authorization": f"Bearer {token}"})
        mock_settings = SimpleNamespace(
            JWT_SECRET=self.secret,
            JWT_ALGORITHM="HS256",
            JWT_ISSUER="test-issuer",
            JWT_AUDIENCE="test-audience",
            ENVIRONMENT="production",
        )
        with patch("backend.core.security.settings", mock_settings):
            claims = authenticate_http(mock_req)
            self.assertIsNotNone(claims)
            self.assertEqual(claims["sub"], "user-123")

    def test_authenticate_http_rejects_missing_token_in_production(self):
        mock_req = SimpleNamespace(headers={})
        mock_settings = SimpleNamespace(
            JWT_SECRET=self.secret,
            JWT_ALGORITHM="HS256",
            JWT_ISSUER=None,
            JWT_AUDIENCE=None,
            ENVIRONMENT="production",
        )
        with patch("backend.core.security.settings", mock_settings):
            claims = authenticate_http(mock_req)
            self.assertIsNone(claims)

    def test_dev_mode_unifies_http_and_websocket_anonymous_identity(self):
        mock_req = SimpleNamespace(headers={})
        mock_ws = SimpleNamespace(headers={}, query_params={}, client=SimpleNamespace(host="127.0.0.1"))
        mock_settings = SimpleNamespace(
            JWT_SECRET=None,
            JWT_ALGORITHM="HS256",
            JWT_ISSUER=None,
            JWT_AUDIENCE=None,
            ENVIRONMENT="development",
        )
        with patch("backend.core.security.settings", mock_settings):
            http_claims = authenticate_http(mock_req)
            ws_claims = authenticate_websocket(mock_ws)
            self.assertEqual(http_claims["sub"], "anonymous:local")
            self.assertEqual(ws_claims["sub"], "anonymous:local")


if __name__ == "__main__":
    unittest.main()
