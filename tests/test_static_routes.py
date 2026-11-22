import unittest
from fastapi.testclient import TestClient

from backend.main import app


class StaticRoutesTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_index_route(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Real-Time Multimodal Voice Agent", response.text)

    def test_privacy_route(self):
        response = self.client.get("/privacy")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Privacy Policy", response.text)
        self.assertIn("Human-in-the-Loop Confirmation", response.text)

    def test_support_route(self):
        response = self.client.get("/support")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Application Support", response.text)


if __name__ == "__main__":
    unittest.main()
