import copy
import json
import unittest
from pathlib import Path

from audit_service import audit

FIXTURES = Path(__file__).parent / "examples" / "paperless"


def load(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class DocumentGrantTests(unittest.TestCase):
    def test_compare_two_policies_with_independent_observations(self):
        events = load("observations")
        for policy, counts in [("matrix_before", (2, 1)), ("matrix", (3, 0))]:
            with self.subTest(policy=policy):
                result = audit("http://testserver", load("openapi"), load(policy), events)
                self.assertEqual((result["summary"]["match"], result["summary"]["access_difference"]), counts)
                self.assertEqual(result["summary"]["excluded_observations"], 0)
        rows = load("measured")["cases"]
        self.assertEqual([r["after"] for r in rows], ["Revised", "Original", "Revised"])
        self.assertEqual(len({tuple(r["global_permissions"]) for r in rows}), 1)

    def test_missing_object_grants_are_unknown(self):
        journal = load("observations")
        del journal["observations"][1]["grants"]
        result = audit("http://testserver", load("openapi"), load("matrix"), journal)
        self.assertEqual(result["excluded"], [{"index": 2, "reason": "missing_grants"}])
        self.assertEqual(result["summary"]["missing_cells"], 1)

    def test_empty_grants_are_known_and_a_rule_requires_ownership(self):
        journal = load("observations")
        journal["observations"][1]["grants"] = []
        matrix = load("matrix")
        result = audit("http://testserver", load("openapi"), matrix, journal)
        self.assertEqual(result["summary"]["match"], 3)
        invalid = copy.deepcopy(matrix)
        del invalid["ownerOnly"]
        with self.assertRaises(ValueError):
            audit("http://testserver", load("openapi"), invalid, journal)
