import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from cryptography.fernet import Fernet

from backend.integrations.google_oauth import (
    OAuthError,
    OAuthState,
    PostgresTokenStore,
    RedisOAuthStateStore,
)


class DurableOAuthTests(unittest.TestCase):
    def setUp(self):
        self.key = Fernet.generate_key().decode()

    def test_redis_oauth_state_store_create_and_consume(self):
        mock_redis = AsyncMock()
        mock_redis.set = AsyncMock(return_value=True)
        store = RedisOAuthStateStore(redis_client=mock_redis, ttl_seconds=300)

        item = store.create("user-123", ["https://www.googleapis.com/auth/gmail.readonly"])
        self.assertIsInstance(item, OAuthState)
        self.assertEqual(item.user_id, "user-123")
        self.assertTrue(mock_redis.set.called)

        # Mock Redis getdel returning serialized item
        state_data = {
            "state": item.state,
            "user_id": item.user_id,
            "code_verifier": item.code_verifier,
            "scopes": list(item.scopes),
            "expires_at": item.expires_at,
        }
        mock_redis.getdel = AsyncMock(return_value=json.dumps(state_data))

        consumed = store.consume(item.state, "user-123")
        self.assertEqual(consumed.user_id, "user-123")
        self.assertEqual(consumed.code_verifier, item.code_verifier)

    def test_redis_oauth_state_store_rejects_wrong_user(self):
        mock_redis = AsyncMock()
        store = RedisOAuthStateStore(redis_client=mock_redis, ttl_seconds=300)
        state_data = {
            "state": "state-xyz",
            "user_id": "user-A",
            "code_verifier": "verifier-xyz",
            "scopes": [],
            "expires_at": 9999999999.0,
        }
        mock_redis.getdel = AsyncMock(return_value=json.dumps(state_data))

        with self.assertRaises(OAuthError) as ctx:
            store.consume("state-xyz", "user-B")
        self.assertIn("bound to another user", str(ctx.exception))

    def test_redis_oauth_state_store_fallback_on_redis_error(self):
        mock_redis = AsyncMock()
        mock_redis.set.side_effect = ConnectionError("Redis down")
        store = RedisOAuthStateStore(redis_client=mock_redis, ttl_seconds=300)

        # Fallback to local memory dictionary
        item = store.create("user-123", ["https://www.googleapis.com/auth/calendar.readonly"])
        self.assertIn(item.state, store._fallback._items)

        mock_redis.getdel.side_effect = ConnectionError("Redis down")
        consumed = store.consume(item.state, "user-123")
        self.assertEqual(consumed.user_id, "user-123")

    def test_postgres_token_store_dsn_normalization(self):
        with patch.object(PostgresTokenStore, "_ensure_table"):
            store = PostgresTokenStore(
                "postgresql+asyncpg://user:pass@localhost:5432/mydb",
                encryption_key=self.key,
            )
            self.assertEqual(store.dsn, "postgresql://user:pass@localhost:5432/mydb")

    def test_postgres_token_store_put_and_get(self):
        mock_conn = AsyncMock()
        mock_conn.execute = AsyncMock()

        test_token = {
            "access_token": "ya29.test-access-token",
            "refresh_token": "1//test-refresh-token",
            "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
        }

        with patch("asyncpg.connect", return_value=mock_conn):
            store = PostgresTokenStore(
                "postgresql://user:pass@localhost:5432/mydb",
                encryption_key=self.key,
            )
            store.put("user-456", test_token)
            self.assertTrue(mock_conn.execute.called)

            # Encrypted payload exists in memory and was sent to DB
            encrypted_payload = store._items["user-456"]
            mock_conn.fetchrow = AsyncMock(return_value={"token": encrypted_payload})

            loaded = store.get("user-456")
            self.assertEqual(loaded["access_token"], "ya29.test-access-token")
            self.assertEqual(loaded["refresh_token"], "1//test-refresh-token")

            # Scopes check
            scopes = store.scopes("user-456")
            self.assertIn("https://www.googleapis.com/auth/gmail.readonly", scopes)

            # Delete
            store.delete("user-456")
            self.assertNotIn("user-456", store._items)


if __name__ == "__main__":
    unittest.main()
