"""Сохранить журналы двух фиксированных локальных наборов интеграционных испытаний."""

import json
import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit

from flask import request

EXAMPLES = Path(__file__).resolve().parent
CODE = EXAMPLES.parent
sys.path.insert(0, str(CODE))

import verify
from app import create_app
from observation_log import ObservationLog
from rooms.service import create_rooms_app


def observe(app, base_url, role_field, log):
    """Записать адрес, который действительно получил тестовый клиент WSGI."""
    location = urlsplit(base_url)
    app.config.update(SERVER_NAME=location.netloc, APPLICATION_ROOT=location.path,
                      PREFERRED_URL_SCHEME=location.scheme)

    @app.after_request
    def record_response(response):
        log.record(request.environ[role_field], request.method, request.url, response.status_code)
        return response

    return app


def collect_requests():
    output = EXAMPLES / "requests" / "observations.json"
    output.parent.mkdir(exist_ok=True)
    source = json.loads((CODE / "results.json").read_text(encoding="utf-8"))
    baseline = next(run for run in source["runs"] if run["mode"] == "baseline")
    with ObservationLog(output) as log:
        def observed_app(**options):
            app = create_app(**options)
            return observe(app, "https://requests.example.test/api", "practice.role", log)

        # Штатный набор сам создаёт приложение для каждой пары роли и операции.
        with patch.object(verify, "create_app", observed_app):
            repeated = verify.run_suite("baseline")
        TestCase().assertEqual(repeated, baseline)
    return output


def collect_rooms():
    output = EXAMPLES / "rooms" / "observations.json"
    check = TestCase()
    with ObservationLog(output) as log:
        app = observe(create_rooms_app(), "https://rooms.example.test/meeting", "rooms.role", log)
        client = app.test_client()
        booker = {"rooms.role": "booker"}
        viewer = {"rooms.role": "viewer"}

        occupied = client.get("/rooms/7", environ_overrides=booker)
        check.assertEqual(occupied.status_code, 200)
        check.assertTrue(occupied.get_json()["occupied"])

        available = client.get("/rooms/8", environ_overrides=viewer)
        check.assertEqual(available.status_code, 200)
        check.assertFalse(available.get_json()["occupied"])

        denied = client.post("/rooms/8/bookings", environ_overrides=viewer)
        check.assertEqual(denied.status_code, 403)
        check.assertEqual(denied.get_json(), {"error": "forbidden"})

        reserved = client.post("/rooms/8/bookings", environ_overrides=booker)
        check.assertEqual(reserved.status_code, 201)
        check.assertEqual(reserved.get_json(), {"id": 502, "room": 8})

        conflict = client.post("/rooms/8/bookings", environ_overrides=booker)
        check.assertEqual(conflict.status_code, 409)
        check.assertEqual(conflict.get_json(), {"error": "already_booked"})

        cancelled = client.delete("/bookings/502", environ_overrides=booker)
        check.assertEqual(cancelled.status_code, 204)
        check.assertEqual(cancelled.data, b"")
    return output


if __name__ == "__main__":
    for path in (collect_requests(), collect_rooms()):
        saved = json.loads(path.read_text(encoding="utf-8"))
        print(f'{path.relative_to(CODE)} — {len(saved["observations"])} наблюдений')
