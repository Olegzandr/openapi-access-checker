"""Контрольные примеры для фиксированного локального сервиса заявок."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from app import create_app, owns_request
from audit_service import audit
from verify import read_json

ROOT = Path(__file__).resolve().parent
BASE = "https://requests.example.test/api"


def observe_edit(actor, owner, submitted=False):
    app = create_app()
    client = app.test_client()
    creator = {"practice.role": "author", "practice.user": owner}
    editor = {"practice.role": "author", "practice.user": actor}
    created = client.post("/requests", json={"title": "Original"}, environ_overrides=creator)
    if created.status_code != 201:
        raise RuntimeError("Не удалось подготовить запись")
    key = created.get_json()["id"]
    path = f"/requests/{key}"
    if submitted:
        prepared = client.post(path + "/submit", environ_overrides=creator)
        if prepared.status_code != 200:
            raise RuntimeError("Не удалось подготовить поданную заявку")
    store = app.extensions["requests_store"]
    before = deepcopy(store)
    reply = client.patch(path, json={"title": "Revised"}, environ_overrides=editor)
    relation = "own" if actor == owner else "other"
    expected = 403 if relation == "other" else (409 if submitted else 200)
    expected_store = deepcopy(before)
    if expected == 200:
        expected_store[key]["title"] = "Revised"
    return {
        "actor": actor, "owner": owner, "before": before[key], "after": deepcopy(store[key]),
        "expected": expected, "actual": reply.status_code, "body": reply.get_json(),
        "state_ok": store == expected_store,
        "event": {"role": "author", "method": "PATCH", "url": BASE + path,
                  "status": reply.status_code, "ownership": relation},
    }


def suite_result(name):
    suite = unittest.defaultTestLoader.loadTestsFromName(name)
    result = unittest.TestResult()
    suite.run(result)
    if result.errors:
        raise RuntimeError(result.errors[0][1])
    return {"ran": result.testsRun, "failures": [test.id() for test, _ in result.failures]}


def experiment():
    cases = [observe_edit("anna", "anna"), observe_edit("boris", "boris"),
             observe_edit("anna", "boris"), observe_edit("boris", "anna"),
             observe_edit("anna", "anna", submitted=True)]
    names = {"old": "test_verify", "new": "test_ownership.OwnerIntegrationTests"}
    normal = {k: suite_result(v) for k, v in names.items()}
    # Контрольная регрессия только сужает разрешение второго автора.
    with patch("app.owns_request", side_effect=lambda actor, owner: actor == "anna" and owns_request(actor, owner)):
        restricted = {k: suite_result(v) for k, v in names.items()}
        rejected_own_draft = observe_edit("boris", "boris")
    # Модель ошибочного успеха на уровне журнала, без изменения обработчика и записей.
    sample = dict(cases[2]["event"], status=200)
    journal = {"observations": [sample]}
    replay = {}
    for matrix in ("matrix.json", "matrix_ownership.json"):
        report = audit(BASE, read_json("openapi.json"), read_json(matrix), journal)
        replay[matrix] = next(c for c in report["cells"] if c["observations"])
    return {"observed_cases": cases, "normal": normal, "restricted": restricted,
            "restricted_own_draft": rejected_own_draft,
            "simulated_foreign_success": replay}


if __name__ == "__main__":
    result = experiment()
    (ROOT / "ownership_results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({key: result[key] for key in ("normal", "restricted")}, ensure_ascii=False, indent=2))
