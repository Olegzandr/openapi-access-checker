import io
import json
import os
import sys
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

import audit_service as service


BASE = "https://desk.example:443/api/v1/"
SPEC = {"openapi": "3.1.0", "paths": {
    "/jobs/{id}": {"get": {"operationId": "getJob"}, "patch": {"operationId": "editJob"}},
    "/jobs/latest": {"get": {"operationId": "latestJob"}},
}}
MATRIX = {"roles": ["clerk", "reader"], "defaultDeny": 403,
          "operations": {"getJob": {"clerk": 200, "reader": 200},
                         "editJob": {"clerk": 204}, "latestJob": {"clerk": 200, "reader": 200}}}


def event(path, status=200, role="reader", method="GET"):
    return {"role": role, "method": method, "url": "https://desk.example/api/v1" + path, "status": status}


def get_cell(report, operation, role):
    return next(row for row in report["cells"] if (row["operationId"], row["role"]) == (operation, role))


class ObservationTests(unittest.TestCase):
    def test_absence_of_observations_is_not_a_pass(self):
        for journal in (None, {"observations": []}):
            with self.subTest(journal=journal):
                result = service.audit(BASE, SPEC, MATRIX, journal)
                self.assertEqual(result["summary"]["total_cells"], 6)
                self.assertEqual(result["summary"]["missing_cells"], 6)
                self.assertEqual(result["summary"]["match"], 0)
                self.assertTrue(all(c["coverage"] == "missing" for c in result["cells"]))

    def test_repeated_observations_keep_every_status_and_reason(self):
        events = [event("/jobs/8?tracking=private", s) for s in (200, 201, 401, 403, 409, 422, 503)]
        events.append(event("/jobs/8", 204, method="PATCH"))
        result = service.audit(BASE, SPEC, MATRIX, {"observations": events})
        observed = get_cell(result, "getJob", "reader")["observations"]
        self.assertEqual([x["status"] for x in observed], [200, 201, 401, 403, 409, 422, 503])
        self.assertEqual([x["status_kind"] for x in observed],
                         ["success", "success", "authentication", "forbidden", "conflict", "unprocessable", "server_error"])
        self.assertEqual([x["result"] for x in observed],
                         ["match", "response_difference", "response_difference", "access_difference",
                          "response_difference", "response_difference", "response_difference"])
        self.assertEqual(get_cell(result, "editJob", "reader")["observations"][0]["result"], "access_difference")
        summary = result["summary"]
        self.assertEqual((summary["observed_cells"], summary["missing_cells"], summary["cells_with_differences"]), (2, 4, 2))
        self.assertEqual((summary["match"], summary["access_difference"], summary["response_difference"]), (1, 2, 5))
        self.assertNotIn("tracking", json.dumps(result))

    def test_origin_prefix_and_role_are_enforced(self):
        urls = [
            "https://DESK.example:443/api/v1/jobs/%38?view=full#fragment",
            "http://desk.example/api/v1/jobs/8", "https://desk.example:8443/api/v1/jobs/8",
            "https://other.example/api/v1/jobs/8", "https://desk.example/api/v10/jobs/8",
        ]
        events = [dict(event("/"), url=url) for url in urls]
        events.append(event("/jobs/8", role="guest"))
        result = service.audit(BASE, SPEC, MATRIX, {"observations": events})
        self.assertEqual(result["summary"]["included_observations"], 1)
        self.assertEqual([item["reason"] for item in result["excluded"]],
                         ["other_origin", "other_origin", "other_origin", "outside_base_path", "unknown_role"])
        self.assertEqual([item["index"] for item in result["excluded"]], [2, 3, 4, 5, 6])

    def test_exact_path_precedes_template_and_methods_do_not_leak_between_them(self):
        events = [event("/jobs/latest"), event("/jobs/latest", method="PATCH"), event("/jobs/37", method="patch", status=403)]
        result = service.audit(BASE, SPEC, MATRIX, {"observations": events})
        self.assertEqual(get_cell(result, "latestJob", "reader")["observations"][0]["index"], 1)
        self.assertEqual(get_cell(result, "editJob", "reader")["observations"][0]["index"], 3)
        self.assertEqual(result["excluded"], [{"index": 2, "reason": "unknown_route"}])

    def test_ambiguous_template_is_not_assigned(self):
        spec = {"openapi": "3.0.3", "paths": {"/{group}/recent": {"get": {"operationId": "recent"}},
                                             "/jobs/{id}": {"get": {"operationId": "one"}}}}
        matrix = {"roles": ["reader"], "defaultDeny": 403,
                  "operations": {"recent": {"reader": 200}, "one": {"reader": 200}}}
        result = service.audit(BASE, spec, matrix, {"observations": [event("/jobs/recent")]})
        self.assertEqual(result["excluded"], [{"index": 1, "reason": "ambiguous_route"}])
        self.assertEqual(result["summary"]["missing_cells"], 2)

    def test_invalid_records_and_ambiguous_path_encoding_are_excluded(self):
        events = [None, event("/jobs"), event("/jobs/42", status=True), event("/jobs/42", status=999),
                  dict(event("/"), url="/api/v1/jobs/8"), event("/jobs/a%2Fb"), event("/jobs/%5c"),
                  event("/jobs/%2e%2e"), event("/jobs/%QQ"), dict(event("/"), url="https://desk.example:BAD/api/v1/")]
        result = service.audit(BASE, SPEC, MATRIX, {"observations": events})
        self.assertEqual(result["summary"]["excluded_observations"], len(events))
        reasons = [x["reason"] for x in result["excluded"]]
        self.assertEqual(reasons.count("invalid_observation"), len(events) - 1)
        self.assertEqual(reasons[1], "unknown_route")


class SourceAndCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix="practice_audit_test_")
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.spec = self.directory / "openapi.json"
        self.matrix = self.directory / "matrix.json"
        self.output = self.directory / "report.json"
        self.spec.write_text(json.dumps(SPEC), encoding="utf-8")
        self.matrix.write_text(json.dumps(MATRIX), encoding="utf-8")

    def run_cli(self, spec=None, base=BASE, extra=(), output=True):
        args = ["audit_service.py", "--service-url", base, "--spec", str(spec or self.spec),
                "--matrix", str(self.matrix), *extra]
        if output:
            args.extend(["--output", str(self.output)])
        stdout = io.StringIO()
        with patch.object(sys, "argv", args), redirect_stdout(stdout), redirect_stderr(io.StringIO()):
            service.main()
        return stdout.getvalue()

    def start_document_server(self):
        requests = []
        contract = self.spec.read_bytes()

        class DocumentHandler(BaseHTTPRequestHandler):
            def do_GET(handler):
                requests.append(handler.path)
                if handler.path == "/redirect":
                    handler.send_response(302)
                    handler.send_header("Location", "/contract.json")
                    handler.end_headers()
                elif handler.path == "/contract.json":
                    handler.send_response(200)
                    handler.send_header("Content-Type", "application/json")
                    handler.send_header("Content-Length", str(len(contract)))
                    handler.end_headers()
                    handler.wfile.write(contract)
                else:
                    handler.send_error(404)

            def log_message(handler, format, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), DocumentHandler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}", requests

    def test_local_spec_and_journal_from_stdin_have_no_network_dependency(self):
        with patch.object(service, "build_opener", side_effect=AssertionError):
            empty_report = json.loads(self.run_cli(output=False))
        self.assertEqual(empty_report["summary"]["missing_cells"], 6)
        self.assertFalse(self.output.exists())
        source = io.StringIO(json.dumps({"observations": [event("/jobs/1")]}))
        with patch.object(sys, "stdin", source), patch.object(service, "build_opener", side_effect=AssertionError):
            self.run_cli(extra=("--observations", "-"))
        result = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(result["summary"]["observed_cells"], 1)
        self.assertEqual(result["summary"]["missing_cells"], 5)

    def test_only_the_document_is_fetched_from_a_loopback_http_server(self):
        origin, requests = self.start_document_server()
        journal = self.directory / "log.json"
        observed = {"role": "reader", "method": "GET", "url": origin + "/sample/jobs/4", "status": 200}
        journal.write_text(json.dumps({"observations": [observed]}), encoding="utf-8")
        with patch.dict(os.environ, {"no_proxy": "127.0.0.1"}):
            self.run_cli(spec=origin + "/contract.json", base=origin + "/sample",
                         extra=("--observations", str(journal)))
        self.assertEqual(requests, ["/contract.json"])
        result = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(result["summary"]["match"], 1)

    def test_document_download_rejects_redirects_and_enforces_size_limit(self):
        origin, requests = self.start_document_server()
        with patch.dict(os.environ, {"no_proxy": "127.0.0.1"}):
            with self.assertRaises(HTTPError):
                service.read_spec(origin + "/redirect")
            with patch.object(service, "MAX_SPEC_BYTES", 16):
                with self.assertRaises(ValueError):
                    service.read_spec(origin + "/contract.json")
                with self.assertRaises(ValueError):
                    service.read_spec(str(self.spec))
        self.assertEqual(requests, ["/redirect", "/contract.json"])

    def test_invalid_input_and_failed_replacement_preserve_existing_output(self):
        original = b"previous result"
        self.output.write_bytes(original)
        journal = self.directory / "invalid.json"
        for example in ("null", "[]", "{"):
            with self.subTest(example=example):
                journal.write_text(example, encoding="utf-8")
                with self.assertRaises(SystemExit) as failure:
                    self.run_cli(extra=("--observations", str(journal)))
                self.assertEqual(failure.exception.code, 2)
                self.assertEqual(self.output.read_bytes(), original)
        with patch.object(service.os, "replace", side_effect=PermissionError), self.assertRaises(SystemExit):
            self.run_cli()
        self.assertEqual(self.output.read_bytes(), original)
        self.assertFalse(list(self.directory.glob(".audit-*.tmp")))

    def test_unsupported_sources_and_service_urls_fail_cleanly(self):
        with self.assertRaises(ValueError):
            service.read_spec("file:///example.json")
        for url in ("desk.example", "https://desk.example:BAD", "https://user@desk.example",
                    "https://desk.example/api?key=abc", "https://desk.example/api/../data"):
            with self.subTest(base=url), self.assertRaises(ValueError):
                service.audit(url, SPEC, MATRIX)


if __name__ == "__main__":
    unittest.main()
