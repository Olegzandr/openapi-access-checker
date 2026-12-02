import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from observation_log import ObservationLog


class ObservationLogTests(unittest.TestCase):
    def test_requests_hook_keeps_role_and_status_without_query_or_body(self):
        response = SimpleNamespace(
            request=SimpleNamespace(method="GET", url="https://rooms.example/api/rooms/5?key=example#part"),
            status_code=403, content=b"response content",
        )
        with TemporaryDirectory() as work:
            path = Path(work) / "run.json"
            with ObservationLog(path) as log:
                self.assertIsNone(log.requests_hook("viewer")(response, stream=False))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"observations": [
                {"role": "viewer", "method": "GET", "url": "https://rooms.example/api/rooms/5",
                 "status": 403},
            ]})

    def test_partial_run_is_saved_on_test_failure(self):
        with TemporaryDirectory() as work:
            path = Path(work) / "run.json"
            with self.assertRaises(AssertionError):
                with ObservationLog(path) as log:
                    log.record("viewer", "GET", "http://localhost/status", 200)
                    raise AssertionError("Остановился прикладной тест")
            self.assertEqual(len(json.loads(path.read_text())["observations"]), 1)

    def test_invalid_identity_and_url_credentials_are_rejected(self):
        with TemporaryDirectory() as work:
            with ObservationLog(Path(work) / "run.json") as log:
                for args in (("", "GET", "http://localhost", 200),
                             ("user", "GET", "http://name:password@localhost", 200),
                             ("user", "GET", "http://localhost", True)):
                    with self.subTest(args=args), self.assertRaises(ValueError):
                        log.record(*args)
