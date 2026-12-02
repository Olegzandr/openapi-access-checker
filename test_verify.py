import unittest
from collections import Counter

from app import create_app
from plan import build_plan, extract_operations
from policy import compare_status, expand_matrix
from verify import LOCAL_ROUTES, ROLES, check_app_routes, read_json, read_operations, run_case, run_suite


class CoverageTests(unittest.TestCase):
    def test_build_offline_plan_for_an_independent_contract(self):
        spec = {"openapi": "3.1.0", "paths": {"/rooms/{id}": {
            "parameters": [], "x-internal": True,
            "get": {"operationId": "readRoom"}, "patch": {"operationId": "renameRoom"},
        }}}
        matrix = {"roles": ["clerk", "reader"], "defaultDeny": 403,
                  "operations": {"readRoom": {"clerk": 200, "reader": 200},
                                 "renameRoom": {"clerk": 204}}}
        operations = extract_operations(spec)
        rows = build_plan(operations, matrix)
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[-1], {"operationId": "renameRoom", "method": "PATCH",
                                    "path": "/rooms/{id}", "role": "reader", "expected": 403})
        for invalid_roles in ([], [""], ["  "], ["reader", 7], [None], ["reader", "reader"]):
            with self.subTest(roles=invalid_roles):
                invalid_matrix = {"roles": invalid_roles, "defaultDeny": 403,
                                  "operations": {"readRoom": {}, "renameRoom": {}}}
                with self.assertRaises(ValueError):
                    build_plan(operations, invalid_matrix)

    def test_matrix_expands_every_role_and_operation(self):
        matrix = read_json("matrix.json")
        expanded = expand_matrix(matrix, LOCAL_ROUTES, ROLES)
        self.assertEqual(len(expanded), 21)
        self.assertEqual(Counter(expanded.values()), {200: 9, 201: 1, 204: 1, 403: 10})
        self.assertEqual(expanded["updateDraft", "observer"], 403)

    def test_matrix_rejects_missing_extra_and_duplicate_names(self):
        changes = {
            "missing role": lambda m: m["roles"].remove("reviewer"),
            "unknown role": lambda m: m["roles"].append("extra"),
            "duplicate role": lambda m: m["roles"].append("author"),
            "unknown grant": lambda m: m["operations"]["updateDraft"].update(extra=200),
            "missing operation": lambda m: m["operations"].pop("getRequest"),
            "unknown operation": lambda m: m["operations"].update(extra={}),
            "invalid status": lambda m: m["operations"]["getRequest"].update(author=403),
            "invalid default": lambda m: m.update(defaultDeny=200),
        }
        for label, change in changes.items():
            with self.subTest(case=label):
                matrix = read_json("matrix.json")
                change(matrix)
                with self.assertRaises(ValueError):
                    expand_matrix(matrix, LOCAL_ROUTES, ROLES)

    def test_spec_must_name_all_operations_uniquely_with_correct_routes(self):
        for variant in ("missing", "unknown", "duplicate", "changed path"):
            with self.subTest(case=variant):
                spec = read_json("openapi.json")
                paths = spec["paths"]
                if variant == "missing":
                    del paths["/requests"]["get"]
                elif variant == "unknown":
                    paths["/requests"]["get"]["operationId"] = "other"
                elif variant == "duplicate":
                    paths["/requests/{request_id}"]["get"]["operationId"] = "listRequests"
                else:
                    paths["/extra"] = paths.pop("/requests")
                with self.assertRaises(ValueError):
                    read_operations(spec)

    def test_local_app_routes_match_and_an_undocumented_route_is_flagged(self):
        spec = read_operations(read_json("openapi.json"))
        app = create_app()
        check_app_routes(app, spec)
        app.add_url_rule("/health", "health", lambda: "ok", methods=["GET"])
        with self.assertRaises(ValueError):
            check_app_routes(app, spec)


class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline = run_suite("baseline")

    def test_baseline_status_body_and_state(self):
        rows = self.baseline["rows"]
        self.assertEqual(self.baseline["summary"], {"match": 21})
        self.assertEqual({(row["role"], row["operationId"]) for row in rows},
                         {(role, op) for role in ROLES for op in LOCAL_ROUTES})
        self.assertTrue(all(row["body_ok"] and row["state_ok"] for row in rows))
        self.assertEqual(Counter(row["actual"] for row in rows), {200: 9, 201: 1, 204: 1, 403: 10})

    def test_allowed_changes_and_denied_responses(self):
        rows = self.baseline["rows"]
        granted = {row["operationId"]: row for row in rows if row["actual"] < 300}
        self.assertEqual(granted["createRequest"]["body"]["id"], 103)
        self.assertEqual(granted["updateDraft"]["body"]["title"], "Printer paper")
        self.assertIsNone(granted["deleteDraft"]["body"])
        self.assertEqual(granted["submitRequest"]["body"]["status"], "submitted")
        self.assertEqual(granted["approveRequest"]["body"]["status"], "approved")
        for row in rows:
            if row["actual"] == 403:
                self.assertEqual(row["body"], {"error": "forbidden"})
                self.assertTrue(row["state_ok"])

    def test_three_controls_have_one_distinct_outcome_each(self):
        controls = [
            ("tightened", "reviewer", "approveRequest", 200, 403, "access_difference", False, False),
            ("changed-expectation", "observer", "listRequests", 403, 200, "access_difference", False, True),
            ("invalid-data", "reviewer", "approveRequest", 200, 409, "invalid_test_data", True, True),
        ]
        keys = ("role", "operationId", "expected", "actual", "result", "body_ok", "state_ok")
        for mode, *expected in controls:
            with self.subTest(mode=mode):
                suite = run_suite(mode)
                self.assertEqual(suite["summary"], {"match": 20, expected[4]: 1})
                different, = [row for row in suite["rows"] if row["result"] != "match"]
                self.assertEqual([different[key] for key in keys], expected)

    def test_shape_and_title_errors_are_flagged_as_test_data(self):
        for payload, code, cause in [({}, 400, "invalid_payload"), ({"title": " "}, 422, "invalid_title")]:
            with self.subTest(status=code):
                result = run_case("baseline", "createRequest", LOCAL_ROUTES["createRequest"],
                                  "author", 201, {"body": payload})
                self.assertEqual(result["actual"], code)
                self.assertEqual(result["body"], {"error": cause})
                self.assertEqual(result["result"], "invalid_test_data")
                self.assertTrue(result["body_ok"] and result["state_ok"])

    def test_unexpected_status_is_not_automatically_an_access_difference(self):
        self.assertEqual(compare_status(200, 200), "match")
        self.assertEqual(compare_status(200, 403), "access_difference")
        self.assertEqual(compare_status(403, 200), "access_difference")
        for actual in (201, 400, 409, 422, 500):
            with self.subTest(actual=actual):
                self.assertEqual(compare_status(200, actual), "response_difference")

    def test_local_identity_required(self):
        client = create_app().test_client()
        for environment in ({}, {"practice.role": "unknown"}):
            with self.subTest(environment=environment):
                response = client.get("/requests", environ_overrides=environment)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers.get("WWW-Authenticate"),
                                 'PracticeRole realm="requests"')
                self.assertEqual(response.get_json(), {"error": "test_identity_required"})

    def test_repeat_execution_is_independent_of_previous_changes(self):
        self.assertEqual(run_suite("baseline"), self.baseline)


if __name__ == "__main__":
    unittest.main()
