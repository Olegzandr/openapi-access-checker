"""Reproduce the three document-title tests against a local checkout of Paperless-ngx."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from tempfile import TemporaryDirectory
from types import ModuleType

COMMIT = "49b658a9447e82326c4dfc9ec4983495533b1ea4"


def collect(checkout, temp):
    head = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip()
    if head != COMMIT:
        raise ValueError("This experiment is pinned to Paperless-ngx v2.14.7")
    sys.path.insert(0, str(checkout / "src"))
    if os.name == "nt":
        # UNIX directory ownership diagnostics are not run in this in-process API test.
        for module in ("grp", "pwd"):
            sys.modules.setdefault(module, ModuleType(module))
    for subdir in ("data", "media", "scratch", "logs", "data/index"):
        (temp / subdir).mkdir(parents=True, exist_ok=True)
    os.environ.update(DJANGO_SETTINGS_MODULE="paperless.settings", PAPERLESS_DATA_DIR=str(temp/"data"),
                      PAPERLESS_MEDIA_ROOT=str(temp/"media"), PAPERLESS_SCRATCH_DIR=str(temp/"scratch"),
                      PAPERLESS_LOGGING_DIR=str(temp/"logs"), PAPERLESS_SECRET_KEY="local-fixture",
                      PAPERLESS_AUDIT_LOG_ENABLED="false")
    import django
    from django.conf import settings
    settings.DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
    settings.ALLOWED_HOSTS = ["testserver"]
    settings.LOGGING_CONFIG = None
    settings.GNUPG_HOME = str(temp)
    settings.CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
    settings.INSTALLED_APPS = [a for a in settings.INSTALLED_APPS if not a.startswith("paperless_tesseract")]
    django.setup()
    from django.core.management import call_command
    from django.contrib.auth.models import Permission, User
    from django.urls import resolve
    from django.db import transaction
    from guardian.shortcuts import assign_perm, get_perms
    from rest_framework.test import APIClient, APIRequestFactory
    from rest_framework.request import Request
    from rest_framework.schemas.openapi import SchemaGenerator
    from documents.models import Document

    call_command("migrate", interactive=False, verbosity=0, skip_checks=True)
    upstream = "documents.tests.test_api_permissions.TestApiAuth.test_api_set_doc_permissions"
    checked = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromName(upstream).run(checked)
    if not checked.wasSuccessful() or checked.testsRun != 1 or checked.skipped:
        raise RuntimeError(f"Upstream test failed: {checked.errors} {checked.failures} {checked.skipped}")
    people = {kind: User.objects.create_user(username=kind) for kind in ("owner", "viewer", "editor")}
    globals_ = Permission.objects.filter(content_type__app_label="documents",
                                         codename__in=["view_document", "change_document"])
    assert globals_.count() == 2
    for person in people.values():
        person.user_permissions.add(*globals_)
    doc = Document.objects.create(owner=people["owner"], title="Original", mime_type="text/plain",
                                  checksum=hashlib.md5(b"paperless practice").hexdigest())
    for who in ("viewer", "editor"):
        assign_perm("view_document", people[who], doc)
    assign_perm("change_document", people["editor"], doc)
    path = f"/api/documents/{doc.pk}/"
    match = resolve(path)
    assert match.func.actions["patch"] == "partial_update"
    template = "/api/documents/{id}/"
    request = Request(APIRequestFactory().patch(path))
    view = SchemaGenerator().create_view(match.func, "PATCH", request=request)
    op = view.schema.get_operation(template, "PATCH")
    components = view.schema.get_components(template, "PATCH")
    spec = {"openapi":"3.0.2", "info":{"title":"Paperless-ngx: document PATCH projection",
            "version":"2.14.7"}, "paths":{template:{"patch":op}}, "components":{"schemas":components}}
    rows = []
    for kind, person in people.items():
        with transaction.atomic():
            doc.refresh_from_db()
            before = doc.title
            client = APIClient()
            client.force_authenticate(person)
            reply = client.patch(path, {"title": "Revised"}, format="json")
            doc.refresh_from_db()
            perms = sorted(get_perms(person, doc))
            rows.append({"case": kind, "global_permissions": sorted(person.get_all_permissions()),
                         "object_permissions": perms, "before": before, "after": doc.title,
                         "event": {"role":"member", "method":"PATCH", "url":"http://testserver" + path,
                                   "ownership":"own" if person.pk==doc.owner_id else "other",
                                   "grants":perms, "status":reply.status_code}})
            transaction.set_rollback(True)
    return {"release":"v2.14.7","commit":head,"view":match.func.cls.__name__,
            "action":match.func.actions["patch"],"upstream_test":upstream,
            "upstream_test_result":"passed","cases":rows}, spec


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as working:
        data, spec = collect(args.checkout.resolve(), Path(working))
    here = Path(__file__).parent
    for name, result in (("measured",data), ("openapi",spec),
                         ("observations",{"observations":[c["event"] for c in data["cases"]]})):
        (here / (name+".json")).write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8", newline="\n")
    print([(c["case"], c["event"]["status"], c["after"]) for c in data["cases"]])
