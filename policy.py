"""Развёртывание разрешающих записей матрицы и классификация наблюдаемого статуса."""


def exact_names(actual, expected, label):
    extra = sorted(set(actual) - set(expected))
    missing = sorted(set(expected) - set(actual))
    if extra or missing:
        raise ValueError(f"{label}: лишние {extra}, отсутствуют {missing}")


def expand_matrix(matrix, operations, roles):
    """Вернуть ожидаемый статус для каждой пары. Нет разрешения – применяется defaultDeny."""
    if matrix.get("defaultDeny") != 403:
        raise ValueError("Для данной политики требуется defaultDeny=403")
    declared = matrix["roles"]
    if (not isinstance(declared, list) or not declared
            or any(not isinstance(role, str) or not role.strip() for role in declared)
            or len(declared) != len(set(declared))):
        raise ValueError("Список ролей должен содержать уникальные имена")
    exact_names(declared, roles, "Роли матрицы")
    exact_names(matrix["operations"], operations, "Операции матрицы")
    result = {}
    for operation in operations:
        allowed = matrix["operations"][operation]
        if not isinstance(allowed, dict):
            raise ValueError(f"{operation}: требуется объект с разрешениями")
        for role, status in allowed.items():
            if role not in roles or type(status) is not int or not 200 <= status < 300:
                raise ValueError(f"{operation}: некорректное разрешение {role}={status}")
        for role in declared:
            result[operation, role] = allowed.get(role, matrix["defaultDeny"])
    return result


def compare_status(expected, actual):
    if actual == expected:
        return "match"
    if (expected == 403 and 200 <= actual < 300) or (200 <= expected < 300 and actual == 403):
        return "access_difference"
    return "response_difference"
