import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from backend.core.quota_manager import QuotaManager


class QuotaManagerTests(unittest.TestCase):
    def test_local_quota_turn_limit_enforcement(self):
        manager = QuotaManager()
        mock_settings = SimpleNamespace(
            QUOTA_ENABLED=True,
            QUOTA_MAX_TURNS_PER_DAY=3,
            QUOTA_MAX_SEARCHES_PER_DAY=2,
            QUOTA_MAX_VOICE_MINUTES_PER_DAY=1.0,
        )
        with patch("backend.core.quota_manager.settings", mock_settings):
            # First 3 turns allowed
            for _ in range(3):
                allowed, msg = asyncio.run(manager.check_turn("user-test"))
                self.assertTrue(allowed)
                self.assertEqual(msg, "")

            # 4th turn rejected
            allowed, msg = asyncio.run(manager.check_turn("user-test"))
            self.assertFalse(allowed)
            self.assertIn("Daily turn limit of 3 turns reached", msg)

    def test_local_quota_search_limit_enforcement(self):
        manager = QuotaManager()
        mock_settings = SimpleNamespace(
            QUOTA_ENABLED=True,
            QUOTA_MAX_TURNS_PER_DAY=10,
            QUOTA_MAX_SEARCHES_PER_DAY=2,
            QUOTA_MAX_VOICE_MINUTES_PER_DAY=1.0,
        )
        with patch("backend.core.quota_manager.settings", mock_settings):
            allowed1, _ = asyncio.run(manager.check_search("user-search"))
            self.assertTrue(allowed1)
            allowed2, _ = asyncio.run(manager.check_search("user-search"))
            self.assertTrue(allowed2)

            allowed3, msg = asyncio.run(manager.check_search("user-search"))
            self.assertFalse(allowed3)
            self.assertIn("Daily web search limit of 2 queries reached", msg)

    def test_redis_quota_increment(self):
        mock_redis = AsyncMock()
        mock_redis.incr = AsyncMock(side_effect=[1, 2, 3])
        mock_redis.expire = AsyncMock(return_value=True)

        manager = QuotaManager(redis_client=mock_redis)
        mock_settings = SimpleNamespace(
            QUOTA_ENABLED=True,
            QUOTA_MAX_TURNS_PER_DAY=2,
            QUOTA_MAX_SEARCHES_PER_DAY=2,
            QUOTA_MAX_VOICE_MINUTES_PER_DAY=1.0,
        )
        with patch("backend.core.quota_manager.settings", mock_settings):
            allowed1, _ = asyncio.run(manager.check_turn("user-redis"))
            self.assertTrue(allowed1)
            self.assertTrue(mock_redis.expire.called)

            allowed2, _ = asyncio.run(manager.check_turn("user-redis"))
            self.assertTrue(allowed2)

            allowed3, msg = asyncio.run(manager.check_turn("user-redis"))
            self.assertFalse(allowed3)
            self.assertIn("Daily turn limit of 2 turns reached", msg)


if __name__ == "__main__":
    unittest.main()
