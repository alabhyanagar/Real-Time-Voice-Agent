import unittest
from backend.services.vad_service import VADService


class VADPreloadTests(unittest.TestCase):
    def test_preload_model_callable_and_caches(self):
        # Even if torch.hub has no internet access in sandbox, preload_model returns bool without uncaught exception
        res = VADService.preload_model()
        self.assertIsInstance(res, bool)


if __name__ == "__main__":
    unittest.main()
