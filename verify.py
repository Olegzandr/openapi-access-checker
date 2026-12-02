"""Локальная интеграционная проверка одного учебного приложения."""

import argparse
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

from app import create_app
from plan import build_plan, extract_operations
from policy import compare_status, exact_names

DIRECTORY = Path(__file__).resolve().parent
ROLES = ("author", "reviewer", "observer")
MODES = ("baseline", "tightened", "changed-expectation", "invalid-data")

# Каждая операция в спецификации должна иметь известный маршрут и свой пример данных.
LOCAL_ROUTES = {
    "listRequests": ("GET", "/requests"),
    "getRequest": ("GET", "/requests/{request_id}"),
    "createRequest": ("POST", "/requests"),
    "updateDraft": ("PATCH", "/requests/{request_id}"),
    "deleteDraft": ("DELETE", "/requests/{request_id}"),
    "submitRequest": ("POST", "/requests/{request_id}/submit"),
    "approveRequest": ("POST", "/requests/{request_id}/approve"),
}
EXAMPLES = {
    "listRequests": {},
    "getRequest": {"request_id": 101},
    "createRequest": {"body": {"title": "Training course"}},
    "updateDraft": {"request_id": 101, "body": {"title": "Printer paper"}},
    "deleteDraft": {"request_id": 101},
    "submitRequest": {"request_id": 101},
    "approveRequest": {"request_id": 102},
}
REQUIRED_STATE = {
    "updateDraft": "draft", "deleteDraft": "draft",
    "submitRequest": "draft", "approveRequest": "submitted",
}


def read_json(name):
    with (DIRECTORY / name).open(encoding="utf-8") as file:
        return json.load(file)


def read_operations(spec):
    operations = extract_operations(spec)
    exact_names(operations, LOCAL_ROUTES, "Операции спецификации")
    exact_names(EXAMPLES, operations, "Примеры данных")
    for name, route in LOCAL_ROUTES.items():
        if operations[name] != route:
            raise ValueError(f"Метод или путь не совпадает с адаптером: {name}")
    return {name: operations[name] for name in LOCAL_ROUTES}


def check_app_routes(app, operations):
    observed = set()
    for rule in app.url_map.iter_rules():
        path = rule.rule.replace("<int:request_id>", "{request_id}")
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            observed.add((method, path))
    exact_names(observed, operations.values(), "Маршруты учебного приложения")


def fixture_problem(operation, example, before):
    if "request_id" in example:
        record = before.get(example["request_id"])
        if record is None:
            return 404, "not_found", "Подготовленная заявка отсутствует"
        required = REQUIRED_STATE.get(operation)
        if required and record["status"] != required:
            return 409, "invalid_state", f"Подготовлено состояние {record['status']}, требуется {required}"
    if operation in ("createRequest", "updateDraft"):
        body = example.get("body")
        if not isinstance(body, dict) or set(body) != {"title"}:
            return 400, "invalid_payload", "Подготовленное тело должно содержать поле title"
        if not isinstance(body["title"], str) or not body["title"].strip():
            return 422, "invalid_title", "В данных примера отсутствует непустое название"
    return None


def expected_outcome(operation, example, expected_status, before, problem):
    """Сформировать эталон состояния и тела ответа независимо от обработчика API."""
    after = deepcopy(before)
    if problem:
        return after, {"error": problem[1]}
    if expected_status == 403:
        return after, {"error": "forbidden"}
    if operation == "listRequests":
        return after, {"items": list(after.values())}
    if operation == "createRequest":
        new_id = max(after, default=100) + 1
        after[new_id] = {"id": new_id, "title": example["body"]["title"], "status": "draft"}
        return after, after[new_id]
    request_id = example["request_id"]
    if operation == "deleteDraft":
        del after[request_id]
        return after, None
    record = after[request_id]
    if operation == "updateDraft":
        record["title"] = example["body"]["title"]
    elif operation == "submitRequest":
        record["status"] = "submitted"
    elif operation == "approveRequest":
        record["status"] = "approved"
    return after, record


def run_case(mode, operation, route, role, expected_status, example):
    # Новое приложение на каждую ячейку, без зависимости от порядка выполнения.
    app = create_app(pause_approval=mode == "tightened")
    client = app.test_client()
    before = deepcopy(app.extensions["requests_store"])
    problem = fixture_problem(operation, example, before)
    expected_state, expected_body = expected_outcome(operation, example, expected_status, before, problem)
    method, template = route
    path = template.format(**example)
    options = {"json": example["body"]} if "body" in example else {}
    identity = {"practice.role": role, "practice.user": "anna" if role == "author" else role}
    response = client.open(path, method=method, environ_overrides=identity, **options)
    actual = response.status_code
    body = response.get_json(silent=True)
    body_ok = body == expected_body
    if actual == 204:
        body_ok = body_ok and response.data == b""
    state_ok = app.extensions["requests_store"] == expected_state
    detail = []
    if problem:
        data_status, _, reason = problem
        detail.append(reason)
        result = "invalid_test_data"
        if actual != data_status:
            detail.append(f"Для ошибки данных ожидался HTTP {data_status}")
    else:
        result = compare_status(expected_status, actual)
        if result != "match":
            detail.append(f"Ожидался HTTP {expected_status}, получен {actual}")
    if not body_ok:
        detail.append("Тело ответа отличается от эталона")
        if result == "match":
            result = "response_difference"
    if not state_ok:
        detail.append("Состояние заявок отличается от ожидаемого")
        if result == "match":
            result = "state_difference"
    return {
        "role": role, "operationId": operation, "method": method, "path": path,
        "expected": expected_status, "actual": actual, "body": body, "result": result,
        "body_ok": body_ok, "state_ok": state_ok, "detail": detail,
    }


def run_suite(mode):
    if mode not in MODES:
        raise ValueError(f"Неизвестный режим: {mode}")
    operations = read_operations(read_json("openapi.json"))
    check_app_routes(create_app(), operations)
    matrix = read_json("matrix.json")
    if mode == "changed-expectation":
        # Ужесточается только контрольное ожидание. Сервис работает как в baseline.
        del matrix["operations"]["listRequests"]["observer"]
    rows = []
    for step in build_plan(operations, matrix, ROLES):
        operation, role = step["operationId"], step["role"]
        example = deepcopy(EXAMPLES[operation])
        if mode == "invalid-data" and (operation, role) == ("approveRequest", "reviewer"):
            example["request_id"] = 101   # Черновик вместо уже поданной заявки.
        rows.append(run_case(mode, operation, operations[operation], role, step["expected"], example))
    summary = dict(Counter(row["result"] for row in rows))
    return {"mode": mode, "total": len(rows), "summary": summary, "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=(*MODES, "all"), default="all")
    args = parser.parse_args()
    modes = MODES if args.mode == "all" else (args.mode,)
    runs = [run_suite(mode) for mode in modes]
    for run in runs:
        print(f"{run['mode']}: {run['total']} | {run['summary']}")
        for row in run["rows"]:
            if row["result"] != "match":
                print(f"  {row['role']} {row['operationId']} | {row['expected']} -> {row['actual']}"
                      f" | {row['result']} | {'; '.join(row['detail'])}")
    if args.mode == "all":
        with (DIRECTORY / "results.json").open("w", encoding="utf-8", newline="\n") as file:
            json.dump({"runs": runs}, file, ensure_ascii=False, indent=2)
            file.write("\n")
    if any(run["mode"] == "baseline" and run["summary"] != {"match": run["total"]} for run in runs):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
