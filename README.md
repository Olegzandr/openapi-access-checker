# Проверка прав доступа к HTTP API

Модуль сверяет коды ответов API с ролевой матрицей. Перечень операций берётся из OpenAPI, фактические статусы — из журнала тестов. В отчёте видны расхождения и пары «роль – операция», для которых в журнале нет ответа.

## Быстрый запуск

Нужен Python 3.12. Выполните из корня репозитория.

```powershell
python audit_service.py --service-url https://rooms.example.test/meeting --spec examples/rooms/openapi.json --matrix examples/rooms/matrix.json --observations examples/rooms/observations.json --output audit.json
python audit_report.py audit.json --out audit.html
```

Откройте `audit.html`. В журнале сервиса бронирования есть ответы по пяти из шести пар. Повторное бронирование вернуло `409`. Для отмены брони от имени `viewer` ответа в журнале нет.

## Данные для своего сервиса

- `--service-url` — базовый URL с общим префиксом путей API. Модуль использует его для сопоставления адресов из журнала со спецификацией.
- `--spec` — файл OpenAPI 3.x в формате JSON или прямая ссылка на этот файл. Для каждой операции нужен уникальный `operationId`. Ссылка должна вести на JSON без перенаправления.
- `--matrix` — JSON с ролями и ожидаемыми кодами. Разрешённым ролям задают точный код успеха, остальным соответствует `defaultDeny`. Пример — [matrix.json](matrix.json).
- `--observations` — JSON-журнал с ролью, методом, URL и кодом ответа. Без него модуль строит план проверок. Формат журнала показан в [примере бронирования](examples/rooms/observations.json).

Запросы к сервису выполняют его тесты. Чтобы записывать ответы, используйте `ObservationLog.record()` или обработчик `requests_hook()` из [observation_log.py](observation_log.py). Роль передаёт тест.

## Локальные тесты

Flask нужен для проверок сервиса согласования заявок и сервиса бронирования. Для сверки готовых журналов достаточно стандартной библиотеки Python.

```powershell
python -m pip install -r requirements.txt
python -m unittest discover -v
python verify.py --mode all
python render_report.py
```

`verify.py` сохраняет результаты четырёх прогонов в `results.json`. `render_report.py` строит из него `Отчёт_проверки.html`. Команда `python ownership_demo.py` отдельно проверяет доступ к своим и чужим черновикам и сохраняет `ownership_results.json`.

## Проверка на Paperless-ngx

На Paperless-ngx 2.14.7 проверили изменение названия документа. Владелец и пользователь с правом изменения получили `200`, пользователь с правом просмотра — `403`. После каждого запроса название сверяли с записью в базе.

Матрица с одним условием `ownerOnly` ошибочно ожидала отказ при явно выданном праве изменения. С правилом `allowWithGrant` все три ответа совпали с ожиданиями. Спецификация проверенной операции, матрицы и журнал лежат в [examples/paperless](examples/paperless/).

Обе матрицы можно сверить с сохранённым журналом.

```powershell
python audit_service.py --service-url http://testserver --spec examples/paperless/openapi.json --matrix examples/paperless/matrix_before.json --observations examples/paperless/observations.json --output audit-before.json
python audit_service.py --service-url http://testserver --spec examples/paperless/openapi.json --matrix examples/paperless/matrix.json --observations examples/paperless/observations.json --output audit-after.json
python audit_report.py audit-before.json audit-after.json --title "Только владение" --title "Владение и право на изменение" --out paperless.html
```

Для повторного сбора журнала на Windows нужны Python 3.12 и Git for Windows с `gpg.exe` в `PATH`.

```powershell
git clone --branch v2.14.7 --depth 1 https://github.com/paperless-ngx/paperless-ngx.git paperless-src
py -3.12 -m venv .paperless-env
.\.paperless-env\Scripts\python.exe -m pip install -r examples/paperless/requirements-win-py312.txt
.\.paperless-env\Scripts\python.exe examples/paperless/collect.py paperless-src
```

Сценарий сверяет коммит Paperless-ngx и выполняет запросы через локальный тестовый клиент Django REST Framework с временной базой SQLite. Сгенерированный `openapi.json` описывает операцию изменения названия.
