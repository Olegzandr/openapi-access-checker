"""Показать один или несколько результатов audit_service.py в автономном HTML."""

import argparse
import json
from collections import Counter
from html import escape
from pathlib import Path


LABELS = {
    "match": "Совпадение",
    "access_difference": "Расхождение 2xx / 403",
    "response_difference": "Другой код ответа",
}

STYLE = """
* { box-sizing: border-box }
body { margin: 0; color: #172f32; background: #f3f6f5; font: 16px/1.5 'Segoe UI', sans-serif }
main { max-width: 1160px; margin: auto; padding: 38px 24px }
header { border-top: 4px solid #206059; padding-top: 12px }
h1 { font-size: 2rem; margin: .25em 0 }
h2 { font-size: 1.3rem; overflow-wrap: anywhere; margin: 0 }
section { margin: 26px 0; padding: 22px; background: #fff; border: 1px solid #c9d6d4 }
.scroll { overflow-x: auto }
table { border-collapse: collapse; width: 100%; font-size: .9rem }
th,td { border-bottom: 1px solid #d5dedd; padding: 7px 8px; text-align: left; vertical-align: top }
th { background: #e7efec }
code { white-space: normal; overflow-wrap: anywhere }
.finding { color: #803814; font-weight: 600 }
.missing { color: #585448 }
small { display: block; color: #405550 }
@media print { main,section { padding: 0 } section { border: 0 } tr { break-inside: avoid } }
"""


def markup(value):
    return escape(str(value), quote=True)


def table_row(cell):
    observations = cell["observations"]
    codes = ", ".join(str(item["status"]) for item in observations) or "—"
    counts = Counter(item["result"] for item in observations)
    if not counts:
        outcome = "Нет наблюдений"
        row_class = "missing"
    else:
        outcome = " · ".join(f"{LABELS[key]} ({n})" for key, n in counts.items())
        row_class = "finding" if any(key != "match" for key in counts) else ""
    scope = {"own": " · своя запись", "other": " · чужая запись"}.get(cell.get("ownership"), "")
    if "required_grant" in cell:
        scope += (" · есть " if cell["has_grant"] else " · нет ") + markup(cell["required_grant"])
    return (
        f"<tr><td>{markup(cell['role'])}{scope}</td><td><code>{markup(cell['operationId'])}</code>"
        f"<small>{markup(cell['method'])} {markup(cell['path'])}</small></td>"
        f"<td>{markup(cell['expected'])}</td><td>{markup(codes)}</td>"
        f'<td class="{row_class}">{markup(outcome)}</td></tr>'
    )


def service_section(data, title=None):
    cells = data["cells"]
    observed = sum(bool(cell["observations"]) for cell in cells)
    counts = Counter(item["result"] for cell in cells for item in cell["observations"])
    excluded = Counter(item["reason"] for item in data["excluded"])
    rejected = ""
    if excluded:
        reasons = ", ".join(f"{markup(key)} ({n})" for key, n in excluded.items())
        rejected = f"<p>Исключено из сверки: {sum(excluded.values())}. Причины: {reasons}.</p>"
    rows = "".join(table_row(cell) for cell in cells)
    heading = f"<h2>{markup(title or data['service_url'])}</h2>"
    if title:
        heading += f"<small>{markup(data['service_url'])}</small>"
    return (
        f"<section>{heading}"
        f"<p>Проверено сочетаний роли и операции: <b>{observed} из {len(cells)}</b>. "
        f"Учтено ответов: {sum(counts.values())}. Совпало: {counts['match']}. "
        f"Расхождений 2xx / 403: {counts['access_difference']}. "
        f"Других отклонений кода: {counts['response_difference']}.</p>"
        '<div class="scroll"><table><thead><tr><th>Роль</th><th>Операция</th>'
        f"<th>Ожидалось</th><th>Получено</th><th>Результат</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div>{rejected}</section>"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--title", action="append", help="Подпись раздела. По одной на каждый отчёт.")
    args = parser.parse_args()
    if args.out.resolve() in {file.resolve() for file in args.reports}:
        parser.error("Укажите отдельный выходной HTML-файл")
    titles = args.title if args.title else [None] * len(args.reports)
    if len(titles) != len(args.reports):
        parser.error("Число подписей должно совпадать с числом отчётов")
    sections = [service_section(json.loads(path.read_text(encoding="utf-8-sig")), title)
                for path, title in zip(args.reports, titles)]
    html = (
        '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>Проверка прав доступа к HTTP API</title><style>{STYLE}</style></head>"
        "<body><main><header><h1>Проверка прав доступа к HTTP API</h1>"
        "<p>Сопоставление ролевой матрицы с ответами, полученными в тестовых прогонах.</p>"
        "</header>" + "".join(sections) + "</main></body></html>"
    )
    args.out.write_text(html, encoding="utf-8")


if __name__ == "__main__":
    main()
