"""Построение офлайн-плана из двух локальных JSON-файлов."""

import argparse
import json
from pathlib import Path

from policy import expand_matrix

HTTP_OPERATIONS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
PATH_METADATA = {"parameters", "summary", "description", "servers"}


def extract_operations(spec):
    """Извлечь именованные операции из раздела paths OpenAPI 3.x."""
    if not isinstance(spec, dict) or not str(spec.get("openapi", "")).startswith("3."):
        raise ValueError("Требуется спецификация OpenAPI 3.x")
    paths = spec.get("paths")
    if not isinstance(paths, dict) or not paths:
        raise ValueError("Раздел paths должен содержать пути к операциям")
    operations = {}
    for path, path_item in paths.items():
        if path.startswith("x-"):
            continue
        if not path.startswith("/") or path.startswith("//") or not isinstance(path_item, dict):
            raise ValueError(f"Недопустимый шаблон пути: {path}")
        for key, definition in path_item.items():
            if key in PATH_METADATA or key.startswith("x-"):
                continue
            if key not in HTTP_OPERATIONS or not isinstance(definition, dict):
                raise ValueError(f"Операция должна быть описана непосредственно в paths: {key} {path}")
            name = definition.get("operationId")
            if not isinstance(name, str) or not name.strip() or name in operations:
                raise ValueError(f"Отсутствующий или повторный operationId: {key} {path}")
            operations[name] = (key.upper(), path)
    if not operations:
        raise ValueError("В paths нет операций")
    return operations


def build_plan(operations, matrix, roles=None):
    if roles is None:
        roles = matrix.get("roles")
    if not isinstance(roles, (list, tuple)) or not roles:
        raise ValueError("Для построения плана требуется хотя бы одна роль")
    if any(not isinstance(role, str) or not role.strip() for role in roles):
        raise ValueError("Имя каждой роли должно быть непустой строкой")
    if len(roles) != len(set(roles)):
        raise ValueError("Имена ролей в плане должны быть уникальными")
    expected = expand_matrix(matrix, operations, roles)
    rules = matrix.get("ownerOnly", {})
    if not isinstance(rules, dict):
        raise ValueError("ownerOnly должен задавать роли для именованных операций")
    for name, scoped_roles in rules.items():
        if name not in operations or not isinstance(scoped_roles, list) or not scoped_roles:
            raise ValueError(f"Недопустимое условие владения: {name}")
        if any(role not in matrix["operations"][name] for role in scoped_roles):
            raise ValueError(f"Условие владения требует разрешения для роли: {name}")
        if len(set(scoped_roles)) != len(scoped_roles):
            raise ValueError(f"Повтор роли в условии владения: {name}")
    grants = matrix.get("allowWithGrant", {})
    if not isinstance(grants, dict):
        raise ValueError("allowWithGrant должен задавать объектные права по операциям")
    for name, mapping in grants.items():
        if name not in rules or not isinstance(mapping, dict) or not mapping:
            raise ValueError(f"Для {name} требуется правило владения и карта объектных прав")
        for role, permission in mapping.items():
            if role not in rules[name] or not isinstance(permission, str) or not permission.strip():
                raise ValueError(f"Некорректное объектное право для {name}: {role}")
    rows = []
    for name, (method, path) in operations.items():
        for role in roles:
            row = {"operationId": name, "method": method, "path": path,
                   "role": role, "expected": expected[name, role]}
            if role in rules.get(name, []):
                rows.append(dict(row, ownership="own"))
                foreign = dict(row, ownership="other", expected=matrix["defaultDeny"])
                permission = grants.get(name, {}).get(role)
                if permission:
                    foreign.update(required_grant=permission, has_grant=False)
                    rows.append(dict(row, ownership="other", required_grant=permission, has_grant=True))
                rows.append(foreign)
            else:
                rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path, help="Локальный файл OpenAPI в формате JSON")
    parser.add_argument("matrix", type=Path, help="Локальный файл матрицы в формате JSON")
    args = parser.parse_args()
    try:
        spec = json.loads(args.spec.read_text(encoding="utf-8-sig"))
        matrix = json.loads(args.matrix.read_text(encoding="utf-8-sig"))
        rows = build_plan(extract_operations(spec), matrix)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f"Ошибка исходных данных: {error}\n")
    print(json.dumps(rows, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
