"""Сверка ролевой матрицы с готовым журналом штатных тестов HTTP API."""

import argparse
import json
import os
import re
import sys
from collections import Counter
from http.client import HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from plan import build_plan, extract_operations
from policy import compare_status

MAX_SPEC_BYTES = 4 * 1024 * 1024
FETCH_TIMEOUT = 10
PLACEHOLDER = re.compile(r"\{[^/{}]+\}")
PERCENT = re.compile(r"%([0-9a-fA-F]{2})")
UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


def parse_address(value):
    if not isinstance(value, str) or not value or any(char.isspace() for char in value):
        raise ValueError("Требуется абсолютный HTTP(S)-адрес")
    address = urlsplit(value)
    if (address.scheme not in {"http", "https"} or not address.hostname or address.username is not None
            or "\\" in address.netloc):
        raise ValueError("Требуется абсолютный HTTP(S)-адрес без реквизитов доступа")
    port = address.port if address.port is not None else (443 if address.scheme == "https" else 80)
    return address, (address.scheme, address.hostname.lower(), port)


def normalize_path(path):
    def normalize_escape(match):
        char = chr(int(match.group(1), 16))
        return char if char in UNRESERVED else match.group().upper()

    if re.search(r"%(?![0-9a-fA-F]{2})", path) or "\\" in path:
        raise ValueError("Недопустимая запись пути")
    path = PERCENT.sub(normalize_escape, path) or "/"
    if "%2F" in path or "%5C" in path or any(part in {".", ".."} for part in path.split("/")):
        raise ValueError("Неоднозначная запись пути")
    return path


def compile_template(path):
    parts = []
    start = 0
    for parameter in PLACEHOLDER.finditer(path):
        parts.extend([re.escape(path[start:parameter.start()]), "[^/]+"])
        start = parameter.end()
    parts.append(re.escape(path[start:]))
    if "{" in PLACEHOLDER.sub("", path) or "}" in PLACEHOLDER.sub("", path):
        raise ValueError(f"Некорректный шаблон пути в спецификации: {path}")
    return re.compile("".join(parts))


def make_route_index(operations):
    exact = {}
    templates = []
    for operation, (method, raw_path) in operations.items():
        path = normalize_path(raw_path)
        if "{" in path or "}" in path:
            templates.append((method, compile_template(path), operation))
        else:
            methods = exact.setdefault(path, {})
            if method in methods:
                raise ValueError(f"Дублирующиеся нормализованные пути: {method} {raw_path}")
            methods[method] = operation
    return exact, templates


def find_operation(index, method, path):
    exact, templates = index
    if path in exact:
        operation = exact[path].get(method)
        return (operation, None) if operation else (None, "unknown_route")
    candidates = [name for verb, pattern, name in templates if verb == method and pattern.fullmatch(path)]
    if len(candidates) == 1:
        return candidates[0], None
    return None, "ambiguous_route" if candidates else "unknown_route"


def match_observation(event, origin, base_path, route_index, roles):
    if not isinstance(event, dict):
        return None, "invalid_observation"
    role, method, status = event.get("role"), event.get("method"), event.get("status")
    if (not isinstance(role, str) or not role.strip()
            or not isinstance(method, str) or not method.isascii() or not method.isalpha()
            or type(status) is not int or not 100 <= status <= 599):
        return None, "invalid_observation"
    try:
        url, actual_origin = parse_address(event.get("url"))
        if actual_origin != origin:
            return None, "other_origin"
        path = normalize_path(url.path)
    except ValueError:
        return None, "invalid_observation"
    if base_path and path != base_path and not path.startswith(base_path + "/"):
        return None, "outside_base_path"
    if role not in roles:
        return None, "unknown_role"
    operation, issue = find_operation(route_index, method.upper(), path[len(base_path):] or "/")
    if issue:
        return None, issue
    return (operation, role), None


def status_kind(status):
    special = {400: "bad_request", 401: "authentication", 403: "forbidden", 404: "not_found",
               405: "method_not_allowed", 409: "conflict", 422: "unprocessable"}
    groups = ("informational", "success", "redirect", "client_error", "server_error")
    return special.get(status, groups[status // 100 - 1])


def audit(service_url, spec, matrix, journal=None):
    base, origin = parse_address(service_url)
    if base.query or base.fragment:
        raise ValueError("Адрес сервиса должен содержать только origin и префикс пути")
    base_path = normalize_path(base.path).rstrip("/")
    operations = extract_operations(spec)
    if not isinstance(matrix, dict):
        raise ValueError("Матрица должна содержать объект JSON")
    plan = build_plan(operations, matrix)
    route_index = make_route_index(operations)
    roles = set(matrix["roles"])
    cells = {
        (row["operationId"], row["role"], row.get("ownership"), row.get("has_grant")):
        dict(row, coverage="missing", observations=[])
        for row in plan
    }
    if journal is None:
        events = []
    elif not isinstance(journal, dict) or not isinstance(journal.get("observations"), list):
        raise ValueError("Журнал должен содержать массив observations")
    else:
        events = journal["observations"]
    excluded = []
    results = Counter()
    for number, event in enumerate(events, 1):
        key, issue = match_observation(event, origin, base_path, route_index, roles)
        if issue:
            excluded.append({"index": number, "reason": issue})
            continue
        cell = cells.get((*key, None, None))
        if cell is None:
            ownership = event.get("ownership")
            if ownership not in ("own", "other"):
                excluded.append({"index": number, "reason": "missing_ownership"})
                continue
            cell = cells.get((*key, ownership, None))
            if cell is None:
                grants = event.get("grants")
                if not isinstance(grants, list) or not all(isinstance(p, str) and p.strip() for p in grants):
                    excluded.append({"index": number, "reason": "missing_grants"})
                    continue
                permission = cells[(*key, ownership, True)]["required_grant"]
                cell = cells[(*key, ownership, permission in grants)]
        status = event["status"]
        result = compare_status(cell["expected"], status)
        cell["coverage"] = "observed"
        cell["observations"].append({"index": number, "status": status, "status_kind": status_kind(status),
                                     "result": result})
        results[result] += 1
    observed = sum(row["coverage"] == "observed" for row in cells.values())
    differences = sum(any(event["result"] != "match" for event in row["observations"]) for row in cells.values())
    return {
        "service_url": service_url,
        "summary": {
            "total_cells": len(cells), "observed_cells": observed, "missing_cells": len(cells) - observed,
            "cells_with_differences": differences, "received_observations": len(events),
            "included_observations": sum(results.values()), "excluded_observations": len(excluded),
            "match": results["match"], "access_difference": results["access_difference"],
            "response_difference": results["response_difference"],
        },
        "interpretation": "Сопоставлены коды ответов. Переход между 2xx и 403 требует проверки причины. "
                          "Для ячеек без наблюдений результат проверки доступа неизвестен.",
        "cells": list(cells.values()), "excluded": excluded,
    }


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def local_path(value):
    if str(value).startswith(("\\\\", "//")):
        raise ValueError("Требуется локальный путь к файлу")
    return Path(value)


def read_spec(source):
    if re.match(r"^https?://", source, re.I):
        parse_address(source)
        request = Request(source, headers={"Accept": "application/json, application/vnd.oai.openapi+json"})
        with build_opener(NoRedirect()).open(request, timeout=FETCH_TIMEOUT) as response:
            content = response.read(MAX_SPEC_BYTES + 1)
    else:
        if "://" in source:
            raise ValueError("Для получения спецификации поддерживаются только HTTP и HTTPS")
        with local_path(source).open("rb") as stream:
            content = stream.read(MAX_SPEC_BYTES + 1)
    if len(content) > MAX_SPEC_BYTES:
        raise ValueError("Объём спецификации превышает 4 МиБ")
    return json.loads(content.decode("utf-8-sig"))


def save_result(target, result):
    content = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=target.parent,
                                prefix=".audit-", suffix=".tmp", delete=False) as out:
            temporary = Path(out.name)
            out.write(content)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service-url", required=True, help="Адрес сервиса и префикс его операций")
    parser.add_argument("--spec", required=True, help="Локальный файл или прямая HTTP(S)-ссылка на JSON OpenAPI")
    parser.add_argument("--matrix", type=Path, required=True, help="Локальный JSON с матрицей")
    parser.add_argument("--observations", help="Локальный журнал в JSON или - для чтения из stdin")
    parser.add_argument("--output", type=Path, help="Итоговый файл JSON. По умолчанию результат выводится в stdout")
    args = parser.parse_args()
    try:
        matrix_file = local_path(args.matrix)
        from_stdin = args.observations == "-"
        observation_file = local_path(args.observations) if args.observations and not from_stdin else None
        target = local_path(args.output) if args.output else None
        inputs = [matrix_file]
        if observation_file:
            inputs.append(observation_file)
        if not re.match(r"^https?://", args.spec, re.I):
            inputs.append(local_path(args.spec))
        if target is not None and target.resolve() in {file.resolve() for file in inputs}:
            raise ValueError("Для результата требуется отдельный файл")
        matrix = json.loads(matrix_file.read_text(encoding="utf-8-sig"))
        if from_stdin:
            journal = json.load(sys.stdin)
        elif observation_file:
            journal = json.loads(observation_file.read_text(encoding="utf-8-sig"))
        else:
            journal = None
        if args.observations and journal is None:
            raise ValueError("Журнал должен содержать объект с массивом observations")
        result = audit(args.service_url, read_spec(args.spec), matrix, journal)
        if target is None:
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return
        save_result(target, result)
    except (OSError, ValueError, TypeError, KeyError, HTTPException, URLError) as error:
        parser.exit(2, f"Ошибка исходных данных: {error}\n")
    summary = result["summary"]
    print(f"Ячеек: {summary['total_cells']}; наблюдалось: {summary['observed_cells']}; "
          f"без наблюдений: {summary['missing_cells']}; исключено записей: {summary['excluded_observations']}.")


if __name__ == "__main__":
    main()
