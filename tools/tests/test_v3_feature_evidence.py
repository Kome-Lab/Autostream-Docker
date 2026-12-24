"""Direct result-boundary tests: no provider, Docker, or release operations."""
import copy
import importlib.util
import pathlib
import os
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("feature_checker", ROOT / "tools/check-v3-feature-evidence.py")
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


class FeatureEvidenceBoundary(unittest.TestCase):
    def setUp(self):
        self.plan = {"feature": "synthetic-fixture", "writer": "UNASSIGNED_FORMAL_WRITER",
                     "gate": "SYNTHETIC_EVIDENCE_ONLY", "repository": "fixture/repo",
                     "product_commit": "a" * 40, "product_tree": "b" * 40,
                     "sources": [{"id": "a", "lane": "lifecycle"},
                                 {"id": "b", "lane": "lifecycle"},
                                 {"id": "c", "lane": "archive"}]}
        self.expected = {("lifecycle", "pkg/lifecycle", "Test", "TestLife"),
                         ("archive", "pkg/archive", "Test", "TestArchive")}
        self.result = {"Feature": self.plan["feature"], "Writer": self.plan["writer"],
                       "Gate": self.plan["gate"], "ProductCommit": self.plan["product_commit"],
                       "ProductTree": self.plan["product_tree"], "PlanSHA256": "c" * 64,
                       "InventorySHA256": "d" * 64, "Status": checker.PASS, "Passed": 2,
                       "Required": 2, "Sources": [{"provenance": copy.deepcopy(s), "status": "PASS",
                                                   "passed": 1} for s in self.plan["sources"]],
                       "Names": [{"Lane": "lifecycle", "Package": "pkg/lifecycle", "Prefix": "Test",
                                  "Name": "TestLife", "Status": "PASS", "Sources": ["a", "b"]},
                                 {"Lane": "archive", "Package": "pkg/archive", "Prefix": "Test",
                                  "Name": "TestArchive", "Status": "PASS", "Sources": ["c"]}],
                       "Issues": [], "ProductionQualified": False, "ReleaseQualified": False,
                       "AuthorizesMutation": False}

    def verify(self, code=0):
        checker.validate_result(self.result, code, self.plan, self.expected, "c" * 64, "d" * 64)

    def reject(self, code=0):
        with self.assertRaises(ValueError):
            self.verify(code)

    def test_complete_unique_count(self):
        self.verify()

    def test_duplicate_source(self):
        self.result["Sources"].append(copy.deepcopy(self.result["Sources"][0]))
        self.reject()

    def test_duplicate_name(self):
        self.result["Names"].append(copy.deepcopy(self.result["Names"][0]))
        self.reject()

    def test_double_count(self):
        self.result["Passed"] = 3
        self.reject()

    def test_unknown_name(self):
        self.result["Names"][0]["Name"] = "TestUnexpected"
        self.reject()

    def test_wrong_binding(self):
        self.result["ProductCommit"] = "e" * 40
        self.reject()

    def test_wrong_inventory_digest(self):
        self.result["InventorySHA256"] = "e" * 64
        self.reject()

    def test_wrong_plan_digest(self):
        self.result["PlanSHA256"] = "e" * 64
        self.reject()

    def test_wrong_source_provenance(self):
        self.result["Sources"][0]["provenance"]["lane"] = "archive"
        self.reject()

    def test_wrong_support(self):
        self.result["Names"][0]["Sources"] = ["a", "c"]
        self.reject()

    def test_no_source(self):
        self.result["Sources"].pop()
        self.reject()

    def test_missing_name(self):
        self.result["Names"].pop()
        self.reject()

    def test_qualification_never_promoted(self):
        for field in ("ProductionQualified", "ReleaseQualified", "AuthorizesMutation"):
            with self.subTest(field=field):
                self.result[field] = True
                self.reject()
                self.result[field] = 0
                self.reject()
                self.result[field] = False

    def test_writer_never_inferred(self):
        self.result["Writer"] = "INVENTED_OWNER"
        self.reject()

    def test_gate_never_promoted(self):
        self.result["Gate"] = self.plan["gate"] = "PRODUCTION"
        self.reject()

    def test_unknown_field(self):
        self.result["ProductionReady"] = False
        self.reject()

    def test_canonical_nonpass_preserves_missing(self):
        self.result["Status"] = "UNKNOWN"
        self.result["Issues"] = ["c:artifact_missing"]
        self.result["Sources"][2].update(status="UNKNOWN", passed=0)
        self.result["Names"][1].update(Status="UNKNOWN", Sources=[])
        self.result["Passed"] = 1
        self.verify(1)
        self.reject(0)

    def test_missing_duplicate_lane_not_pass(self):
        self.result["Status"] = "UNKNOWN"
        self.result["Issues"] = ["a:artifact_missing"]
        self.result["Sources"][0].update(status="UNKNOWN", passed=0)
        self.result["Names"][0]["Sources"] = ["b"]
        self.verify(1)
        self.reject(0)

    def test_early_contradiction_not_pass(self):
        self.result.update(Status="CONTRADICTION", Issues=["source_provenance_invalid"],
                           Sources=[], Names=[], Passed=0)
        self.verify(1)
        self.reject(0)

    def test_pass_with_nonzero_exit_rejected(self):
        self.reject(1)

    def test_nonpass_without_issue_rejected(self):
        self.result["Status"] = "UNKNOWN"
        self.reject(1)

    def test_missing_plan_lane_rejected(self):
        sources = {"a": {"id": "a", "lane": "lifecycle"}}
        with self.assertRaises(ValueError):
            checker.require_declared_lanes(sources, self.expected)

    def test_nonregular_file_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                checker.read_bounded(directory, 10)
            if hasattr(os, "mkfifo"):
                fifo = pathlib.Path(directory) / "fifo"
                os.mkfifo(fifo)
                with self.assertRaises(ValueError):
                    checker.read_bounded(fifo, 10)

    def test_duplicate_json_field(self):
        with self.assertRaises(ValueError):
            checker.strict_json(b'{"Status":"UNKNOWN","status":"PASS"}')

    def test_duplicate_inventory_name(self):
        with self.assertRaises(ValueError):
            checker.inventory_keys(b"archive|pkg|Test|TestOne\narchive|pkg|Test|TestOne\n")


if __name__ == "__main__":
    unittest.main()
