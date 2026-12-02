"""Подготовить автономный HTML-отчёт по соседнему файлу results.json."""

import json
from collections import Counter
from html import escape
from pathlib import Path


DIRECTORY = Path(__file__).resolve().parent
MODES = {
    "baseline": ("Исходная проверка", "Приложение и матрица работают с исходными правилами."),
    "tightened": ("Ограничение в приложении", "Согласование заявки приостановлено в приложении. Матрица сохранена в исходном виде."),
    "changed-expectation": ("Изменение матрицы", "Из контрольной матрицы исключено право наблюдателя получать список заявок. Приложение работает с исходными правилами."),
    "invalid-data": ("Ошибка подготовки данных", "Для согласования подготовлена заявка в состоянии черновика."),
}
RESULTS = {
    "match": "Совпадение",
    "access_difference": "Расхождение в решении о доступе",
    "state_difference": "Расхождение состояния",
    "response_difference": "Расхождение ответа",
    "invalid_test_data": "Ошибка тестовых данных",
}


STYLE = """
* { box-sizing: border-box }
:root { color-scheme: light; font-family: "Segoe UI", Arial, sans-serif; color: #172e35; background: #f3f6f5 }
body { margin: 0; line-height: 1.5 }
main { max-width: 1032px; margin: auto; padding: 48px 32px 72px }
h1, h2, h3, p { margin: 0 }
h1 { max-width: 800px; font-size: clamp(2rem, 5vw, 3.3rem); line-height: 1.06; letter-spacing: -.045em }
h2 { font-size: 1.6rem; line-height: 1.2; letter-spacing: -.025em }
h3 { font-size: 1rem }
header { border-top: 5px solid #14645c; padding-top: 24px }
.lead { margin: 18px 0 24px; font-size: 1.12rem; max-width: 780px }
.summary { overflow-x: auto; background: white; border: 1px solid #cdd9d7; border-radius: 6px }
table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums }
th, td { padding: 11px 16px; text-align: right; border-bottom: 1px solid #e1e9e7; white-space: nowrap }
th { font-size: .83rem; color: #415b60; font-weight: 600 }
th:first-child, td:first-child { text-align: left }
thead, tfoot { background: #e8efed }
tfoot td { font-weight: 650; border: 0 }
a { color: #075d58; text-underline-offset: .15em }
.run { margin-top: 38px; scroll-margin-top: 16px }
.intro { margin: 6px 0 14px; color: #455e63 }
.case { margin: 10px 0; padding: 15px 18px; border: 1px solid #ccd9d7; background: white; border-radius: 5px }
.attention { border-left: 4px solid #ab502c }
.invalid { border-left-color: #9c720a }
.case-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 5px 16px }
code, pre { font-family: Consolas, "Courier New", monospace; overflow-wrap: anywhere }
.route { color: #485e61; font-size: .88rem }
.status { font-size: .84rem; font-weight: 650; color: #874322 }
.invalid .status { color: #75530d }
.fields { display: flex; flex-wrap: wrap; gap: 12px 30px; margin: 15px 0 10px; font-size: .94rem }
.fields div { min-width: 88px }
dt { color: #496065; font-size: .8rem }
dd { margin: 1px 0 0; font-weight: 600 }
.detail { margin: 9px 0 12px; padding-left: 22px }
.data-label { margin-top: 10px; font-size: .83rem; font-weight: 600; color: #496065 }
pre { background: #f2f5f4; padding: 10px 12px; margin: 4px 0 0; font-size: .87rem; line-height: 1.4; white-space: pre-wrap }
summary { cursor: pointer; color: #145f59 }
summary:focus-visible, a:focus-visible { outline: 2px solid #1754a0; outline-offset: 3px }
.matches { padding: 10px 1px 0 }
.matches > summary { font-weight: 600 }
.matches .case { margin-left: 14px }
.matches .case > summary { color: #203d41 }
@media (max-width: 620px) {
  main { padding: 24px 14px 42px }
  th, td { padding: 8px 10px }
  .case { padding: 12px }
  .matches .case { margin-left: 0 }
}
@media print {
  :root { background: white }
  main { padding: 0 }
  a { color: inherit; text-decoration: none }
  .case, .summary { break-inside: avoid }
  h2 { break-after: avoid }
}
"""


def safe(value):
    return escape(str(value), quote=True)


def category_counts(counter):
    matches = counter["match"]
    invalid = counter["invalid_test_data"]
    total = sum(counter.values())
    return (total, matches, total - matches - invalid, invalid)


def table_row(title, counts):
    return "<tr><td>" + title + "</td>" + "".join(f"<td>{n}</td>" for n in counts) + "</tr>"


def case_html(row):
    result = row["result"]
    label = safe(RESULTS.get(result, result))
    operation = f'<code>{safe(row["operationId"])}</code>'
    role = f'<code>{safe(row["role"])}</code>'
    route = f'<code class="route">{safe(row["method"])} {safe(row["path"])}</code>'
    attributes = f'class="case" data-result="{safe(result)}"'
    if result == "match":
        head = f'<details {attributes}><summary>{role} · {operation} · {route}</summary>'
        tail = "</details>"
    else:
        cls = "case attention invalid" if result == "invalid_test_data" else "case attention"
        head = (
            f'<article class="{cls}" data-result="{safe(result)}"><div class="case-head">'
            f'<h3>{role} · {operation}</h3>{route}<span class="status">{label}</span></div>'
        )
        tail = "</article>"

    fields = [
        ("Роль", role),
        ("Ожидалось по матрице", f'HTTP {safe(row["expected"])}'),
        ("Получено", f'HTTP {safe(row["actual"])}'),
        ("Тело по эталону", "Совпало" if row["body_ok"] else "Расхождение"),
        ("Состояние по эталону", "Совпало" if row["state_ok"] else "Расхождение"),
        ("Результат", f'{label} <code>({safe(result)})</code>'),
    ]
    facts = "".join(f"<div><dt>{name}</dt><dd>{value}</dd></div>" for name, value in fields)
    detail = ""
    if row["detail"]:
        detail = '<ul class="detail">' + "".join(f"<li>{safe(line)}</li>" for line in row["detail"]) + "</ul>"
    body = json.dumps(row["body"], ensure_ascii=False, indent=2)
    if row["actual"] == 204 and row["body"] is None and row["body_ok"]:
        body = "Пустое тело ответа"
    return f'{head}<dl class="fields">{facts}</dl>{detail}<p class="data-label">Фактическое тело ответа</p><pre>{safe(body)}</pre>{tail}'


def render(data):
    runs = data["runs"]
    total_counts = Counter()
    overview = []
    sections = []
    baseline = None
    for index, run in enumerate(runs, 1):
        rows = run["rows"]
        counts = Counter(row["result"] for row in rows)
        if counts != Counter(run["summary"]) or len(rows) != run["total"]:
            raise ValueError(f'Число строк не соответствует сводке режима {run["mode"]}')
        total_counts.update(counts)
        if run["mode"] == "baseline":
            baseline = f'Исходная проверка дала совпадение в {counts["match"]} из {len(rows)} случаев. '
        name, description = MODES.get(run["mode"], (run["mode"], ""))
        link = f'<a href="#run-{index}">{safe(name)}</a>'
        overview.append(table_row(link, category_counts(counts)))
        highlighted = "".join(case_html(row) for row in rows if row["result"] != "match")
        matched = "".join(case_html(row) for row in rows if row["result"] == "match")
        expandable = ""
        if matched:
            expandable = (
                f'<details class="matches"><summary>Совпавшие проверки ({counts["match"]})</summary>'
                + matched + "</details>"
            )
        sections.append(
            f'<section class="run" id="run-{index}"><h2>{safe(name)}</h2>'
            f'<p class="intro">{safe(description)}</p>{highlighted}{expandable}</section>'
        )
    total, matches, differences, invalid = category_counts(total_counts)
    lead = (
        (baseline or "") + f"По всем прогонам выполнено {total} проверок. "
        f"Совпадений — {matches}, расхождений — {differences}, случаев с ошибкой тестовых данных — {invalid}."
    )
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Проверка прав доступа к операциям HTTP API</title><style>{STYLE}</style></head>
<body><main><header><h1>Проверка прав доступа к операциям HTTP API</h1><p class="lead">{lead}</p></header>
<div class="summary"><table aria-label="Результаты по прогонам"><thead><tr>
<th scope="col">Прогон</th><th scope="col">Проверок</th><th scope="col">Совпадения</th>
<th scope="col">Расхождения</th><th scope="col">Ошибки данных</th>
</tr></thead><tbody>{"".join(overview)}</tbody><tfoot>{table_row("Итого", category_counts(total_counts))}</tfoot></table></div>
{"".join(sections)}</main></body></html>
"""


if __name__ == "__main__":
    source = DIRECTORY / "results.json"
    target = DIRECTORY / "Отчёт_проверки.html"
    target.write_text(render(json.loads(source.read_text(encoding="utf-8"))), encoding="utf-8")
    print(target)
