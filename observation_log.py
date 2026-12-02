"""Сбор сведений об ответах, уже полученных штатными тестами сервиса."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from urllib.parse import urlsplit, urlunsplit


class ObservationLog:
    """Один контекст на журнал тестового процесса. Роль задаёт тестовая фикстура."""

    def __init__(self, path):
        self.path = Path(path)
        self.events = []
        self.lock = Lock()

    def record(self, role, method, url, status, *, ownership=None, grants=None):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("Для события требуется абсолютный URL HTTP(S)")
        if parts.username is not None or parts.password is not None:
            raise ValueError("Учётные данные не допускаются в адресе запроса")
        if not isinstance(role, str) or not role.strip():
            raise ValueError("Роль события должна быть непустой строкой")
        if not isinstance(method, str) or not method.strip():
            raise ValueError("В событии требуется метод HTTP")
        if type(status) is not int or not 100 <= status <= 599:
            raise ValueError("Недопустимый статус HTTP")
        address = urlunsplit((parts.scheme, parts.netloc, parts.path or "/", "", ""))
        event = {"role": role, "method": method.upper(), "url": address, "status": status}
        if ownership is not None:
            if ownership not in ("own", "other"):
                raise ValueError("Для ownership требуется own или other")
            event["ownership"] = ownership
        if grants is not None:
            if not isinstance(grants, list) or not all(isinstance(p, str) and p.strip() for p in grants):
                raise ValueError("grants должен быть списком имён объектных прав")
            event["grants"] = sorted(set(grants))
        with self.lock:
            self.events.append(event)

    def requests_hook(self, role):
        """Обработчик response для requests.Session, используемой тестами одной роли."""
        def capture(response, *args, **kwargs):
            request = response.request
            self.record(role, request.method, request.url, response.status_code)
        return capture

    def save(self):
        target = self.path
        temp_path = None
        try:
            with self.lock:
                with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                        dir=target.parent, delete=False) as out:
                    temp_path = Path(out.name)
                    json.dump({"observations": self.events}, out, ensure_ascii=False, indent=2)
                    out.write("\n")
                os.replace(temp_path, target)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.save()
