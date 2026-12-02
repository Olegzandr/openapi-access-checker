import unittest

from audit_service import audit
from ownership_demo import BASE, observe_edit
from verify import read_json


class OwnerIntegrationTests(unittest.TestCase):
    def check_edit(self, actor, owner, status, submitted=False):
        case = observe_edit(actor, owner, submitted)
        self.assertEqual(case["actual"], status)
        self.assertTrue(case["state_ok"])
        if status == 200:
            self.assertEqual(case["body"], case["after"])
            self.assertEqual(case["after"]["title"], "Revised")
        else:
            self.assertEqual(case["before"], case["after"])
            error = "forbidden" if status == 403 else "invalid_state"
            self.assertEqual(case["body"], {"error": error})

    def test_first_author_own(self):
        self.check_edit("anna", "anna", 200)

    def test_second_author_own(self):
        self.check_edit("boris", "boris", 200)

    def test_foreign_drafts(self):
        for actor, owner in (("anna", "boris"), ("boris", "anna")):
            with self.subTest(actor=actor):
                self.check_edit(actor, owner, 403)

    def test_own_submitted(self):
        self.check_edit("anna", "anna", 409, submitted=True)


class OwnerMatrixTests(unittest.TestCase):
    def test_expected_status_depends_on_known_relationship(self):
        template = {"role": "author", "method": "PATCH", "url": BASE + "/requests/103", "status": 200}
        journal = {"observations": [template, dict(template, ownership="own"),
                                    dict(template, ownership="other")]}
        result = audit(BASE, read_json("openapi.json"), read_json("matrix_ownership.json"), journal)
        self.assertEqual(result["summary"]["total_cells"], 22)
        self.assertEqual(result["summary"]["match"], 1)
        self.assertEqual(result["summary"]["access_difference"], 1)
        self.assertEqual(result["excluded"], [{"index": 1, "reason": "missing_ownership"}])
