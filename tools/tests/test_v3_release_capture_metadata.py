"""Cross-consumer cases for the same fixed, separately built Updater checker."""
import copy
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "release_baseline", ROOT / "tools/tests/test_v3_release_requirements.py")
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)


class ReleaseCaptureContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        baseline.ReleaseRequirementsContract.setUpClass()
        cls.evaluator = baseline.ReleaseRequirementsContract.evaluator
        cls.descriptor = baseline.ReleaseRequirementsContract.fixture["base"]

    def test_same_canonical_result(self):
        d = copy.deepcopy(self.descriptor)
        v = d["capture_vector"][0]
        f = {
            "tuple": d["captured_original_tuple"], "capture_ref": d["capture_ref"],
            "membership_ref": d["capture_membership"]["Header"]["DomainRef"]["SnapshotRef"],
            "owner_ref": v["Key"]["OwnerID"], "generation_ref": v["Incarnation"],
            "frame_ref": v["SourceFrameRef"], "coverage_ref": "synthetic-coverage",
        }
        result = self.evaluator.evaluate_capture({"descriptor": d, "before": f, "after": f}, 2 * 1024 * 1024, 64)
        self.assertEqual(result["state"], "OBSERVED_METADATA")
        self.assertEqual(result["requirements"], self.evaluator.evaluate(d, 2 * 1024 * 1024, 64))

    def test_missing_has_no_evaluator_result(self):
        result = self.evaluator.evaluate_capture({"descriptor": self.descriptor, "before": None, "after": None}, 2 * 1024 * 1024, 64)
        self.assertEqual(result["state"], "NOT_OBSERVED")
        self.assertNotIn("requirements", result)
