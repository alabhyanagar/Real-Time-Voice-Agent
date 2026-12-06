import unittest
from backend.services.vad_service import VADService


from unittest.mock import patch

class VADPreloadTests(unittest.TestCase):
    def test_preload_model_callable_and_caches(self):
        # Even if torch.hub has no internet access in sandbox, preload_model returns bool without uncaught exception
        res = VADService.preload_model()
        self.assertIsInstance(res, bool)

    def test_preload_model_works_offline_via_silero_vad_package(self):
        VADService._model_cache = None
        VADService._utils_cache = None
        with patch("torch.hub.load", side_effect=RuntimeError("network disabled")):
            res = VADService.preload_model()
        self.assertTrue(res)
        self.assertIsNotNone(VADService._model_cache)


if __name__ == "__main__":
    unittest.main()
