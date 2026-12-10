import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from insightpulse_api.app import _fault, create_app

ROOT = Path(__file__).resolve().parents[1]


class ReleaseApiTests(unittest.TestCase):
    def client(self, **env):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.dict(os.environ, env, clear=False):
            return TestClient(create_app(Path(tmp.name) / "t.db"))

    def test_release_endpoint_and_header(self):
        model = str(ROOT / "models/cfpb-aspect.joblib")
        c = self.client(INSIGHTPULSE_RELEASE_ID="r001", INSIGHTPULSE_ASPECT_MODEL_PATH=model)
        body = c.get("/release/current").json()
        self.assertEqual(body["release_id"], "r001")
        self.assertEqual(len(body["model_sha256"]), 64)
        r = c.post("/api/v1/analyze", json={"text": "my card was charged twice"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.headers["X-Model-Release"], "r001")

    def test_unreleased_default(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("INSIGHTPULSE_RELEASE_ID", None)
            c = self.client()
        self.assertEqual(c.get("/health").headers["X-Model-Release"], "unreleased")

    def test_error_fault_only_hits_analysis_routes(self):
        c = self.client(FAULT="errors:1", INSIGHTPULSE_RELEASE_ID="bad")
        r = c.post("/api/v1/analyze", json={"text": "my card was charged twice"})
        self.assertEqual((r.status_code, r.headers["X-Model-Release"]), (500, "bad"))
        self.assertEqual(c.get("/health").status_code, 200)

    def test_fault_parsing(self):
        self.assertIsNone(_fault(None))
        self.assertEqual(_fault("latency:250"), ("latency", 250.0))
        with self.assertRaises(ValueError):
            _fault("errors:2")
        with self.assertRaises(ValueError):
            _fault("cpu:1")


if __name__ == "__main__":
    unittest.main()
