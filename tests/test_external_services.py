import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from backend.core.lifecycle import RuntimeResources


class ExternalServicesTests(unittest.TestCase):
    def test_default_lifecycle_startup_without_external_services(self):
        resources = RuntimeResources()
        asyncio.run(resources.startup())
        self.assertTrue(resources.ready)
        self.assertIn("configuration", resources.dependencies)
        self.assertEqual(resources.dependencies["configuration"], "ready")
        self.assertIn("vad_model", resources.dependencies)
        asyncio.run(resources.shutdown())
        self.assertFalse(resources.ready)

    def test_startup_fails_fast_on_redis_connection_failure(self):
        resources = RuntimeResources()
        mock_settings = SimpleNamespace(
            MEMORY_REDIS_REQUIRED=True,
            REQUIRE_EXTERNAL_SERVICES=False,
            REDIS_URL="redis://localhost:9999/0",
            POSTGRES_DSN="postgresql+asyncpg://user:pass@localhost:9999/db",
            CHROMA_PATH="data/chroma",
        )
        with patch("backend.core.lifecycle.settings", mock_settings):
            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(resources.startup())
            self.assertIn("External service startup failed", str(ctx.exception))
            self.assertFalse(resources.ready)

    def test_startup_fails_fast_on_postgres_connection_failure(self):
        resources = RuntimeResources()
        mock_redis = AsyncMock()
        mock_redis.ping.return_value = True

        mock_settings = SimpleNamespace(
            MEMORY_REDIS_REQUIRED=False,
            REQUIRE_EXTERNAL_SERVICES=True,
            REDIS_URL="redis://localhost:6379/0",
            POSTGRES_DSN="postgresql+asyncpg://invalid:pass@localhost:9999/nonexistent",
            CHROMA_PATH="data/chroma",
        )
        with patch("backend.core.lifecycle.settings", mock_settings):
            with patch("redis.asyncio.from_url", return_value=mock_redis):
                with self.assertRaises(RuntimeError) as ctx:
                    asyncio.run(resources.startup())
                self.assertIn("External service startup failed", str(ctx.exception))
                self.assertFalse(resources.ready)


if __name__ == "__main__":
    unittest.main()
