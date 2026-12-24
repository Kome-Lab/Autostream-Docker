"""End-to-end tests of the actual feature checker and pinned Updater CLI.

The expected inventory and support below are literal independent observations;
fixture generation does not consume these expectations.
"""
import copy
import hashlib
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHECKER = ROOT / "tools/check-v3-feature-evidence.py"
spec = importlib.util.spec_from_file_location("fixture", ROOT / "tools/tests/v3_feature_evidence_fixture.py")
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
UPDATER = "3d0df14f1b01fdc32fa5ad21ee7ea912be718c37"
EXPECTED = (
    ("alpha", "fixture/alpha", "TestAlpha", "TestAlpha"),
    ("alpha", "fixture/alpha", "TestAlpha", "TestAlpha/left"),
    ("alpha", "fixture/alpha", "TestAlpha", "TestAlpha/right"),
    ("beta", "fixture/beta", "TestBeta", "TestBeta"),
    ("beta", "fixture/beta", "TestBeta", "TestBeta/check"),
)
SUPPORT = {"alpha": {"alpha-primary", "alpha-secondary"}, "beta": {"beta-only"}}
REDACTED = b"feature_evidence_check_unavailable\n"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    return sha(path.read_bytes())


class FeatureEvidenceCLI(unittest.TestCase):
    records = []
    originals_unchanged = False
    baseline = None

    @classmethod
    def setUpClass(cls):
        cls.records = []
        cls.baseline = None
        cls.originals_unchanged = False
        cls.joiner = pathlib.Path(os.environ["IU_WS605_JOINER"]).resolve(strict=True)
        cls.joiner_digest = os.environ["IU_WS605_JOINER_SHA256"]
        cls.updater = os.environ["IU_WS6_UPDATER_COMMIT"]
        if cls.updater != UPDATER or digest(cls.joiner) != cls.joiner_digest:
            raise ValueError("fixed_joiner_identity_mismatch")
        work = tempfile.TemporaryDirectory(prefix="ws605-public-synthetic-")
        cls.addClassCleanup(work.cleanup)
        cls.directory = pathlib.Path(work.name)
        cls.plan, cls.zips = fixture.generate(cls.directory)
        cls.plan_path = cls.directory / "plan.json"
        cls.plan_path.write_text(json.dumps(cls.plan, sort_keys=True) + "\n", encoding="utf-8")
        cls.inventory = cls.directory / "inventory.txt"
        cls.inventory.write_text("\n".join("|".join(x) for x in EXPECTED) + "\n", encoding="utf-8")
        cls.artifacts = list(cls.zips.items())
        cls.original_paths = [cls.joiner, cls.plan_path, cls.inventory, *cls.zips.values()]
        cls.input_snapshot = cls.snapshot()

    @classmethod
    def snapshot(cls):
        return {str(path): (path.stat().st_size, path.stat().st_mtime_ns, digest(path))
                for path in cls.original_paths}

    @classmethod
    def tearDownClass(cls):
        cls.originals_unchanged = cls.snapshot() == cls.input_snapshot
        if not cls.originals_unchanged:
            raise AssertionError("original_fixture_changed")

    def mutated_plan(self, change):
        plan = copy.deepcopy(self.plan)
        change(plan)
        path = self.directory / (self._testMethodName + "-plan.json")
        path.write_text(json.dumps(plan, sort_keys=True) + "\n", encoding="utf-8")
        return {"--plan": path, "--plan-sha256": digest(path)}

    def check(self, exit_code, status=None, issue=None, passed=None, artifacts=None, replace=None):
        argv = [sys.executable, str(CHECKER), "--joiner", str(self.joiner),
                "--joiner-sha256", self.joiner_digest, "--updater-commit", self.updater,
                "--plan", str(self.plan_path), "--plan-sha256", digest(self.plan_path),
                "--inventory", str(self.inventory), "--inventory-sha256", digest(self.inventory)]
        for key, value in (replace or {}).items():
            argv[argv.index(key) + 1] = str(value)
        for identity, path in (self.artifacts if artifacts is None else artifacts):
            argv.extend(["--artifact", identity + "=" + str(path)])
        result = subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL,
                                timeout=45, check=False, shell=False, cwd=self.directory,
                                env={"PATH": os.defpath, "HOME": str(self.directory),
                                     "TMP": str(self.directory), "TEMP": str(self.directory),
                                     "TMPDIR": str(self.directory), "PYTHONDONTWRITEBYTECODE": "1",
                                     **({"SYSTEMROOT": os.environ["SYSTEMROOT"]} if os.name == "nt" else {})})
        self.assertEqual(result.returncode, exit_code, "unexpected_cli_exit")
        record = {"Test": self._testMethodName, "Exit": result.returncode,
                  "StdoutBytes": len(result.stdout), "StdoutSHA256": sha(result.stdout),
                  "StderrBytes": len(result.stderr), "StderrSHA256": sha(result.stderr)}
        if exit_code == 2:
            self.assertEqual(result.stdout, b"")
            self.assertEqual(result.stderr, REDACTED)
            record["Status"] = "UNAVAILABLE"
        else:
            self.assertEqual(result.stderr, b"")
            output = json.loads(result.stdout)
            self.assertEqual(output["Status"], status)
            self.assertEqual(output["Required"], len(EXPECTED))
            self.assertEqual(output["Passed"], passed)
            self.assertEqual(output["Writer"], "UNASSIGNED_FORMAL_WRITER")
            self.assertEqual(output["Gate"], "SYNTHETIC_EVIDENCE_ONLY")
            for field in ("ProductionQualified", "ReleaseQualified", "AuthorizesMutation"):
                self.assertIs(output[field], False)
            self.assertEqual(output["Issues"], [] if issue is None else [issue])
            record.update(Status=status, Passed=output["Passed"], Required=output["Required"],
                          Issues=output["Issues"])
            if exit_code == 0:
                self.assertEqual(output["Feature"], "SYNTHETIC-FEATURE-CI")
                self.assertEqual(output["ProductCommit"], "1" * 40)
                self.assertEqual(output["ProductTree"], "2" * 40)
                self.assertEqual(output["PlanSHA256"], digest(self.plan_path))
                self.assertEqual(output["InventorySHA256"], digest(self.inventory))
                self.assertEqual(len(output["Names"]), len(EXPECTED))
                names = {tuple(item[field] for field in ("Lane", "Package", "Prefix", "Name")): item
                         for item in output["Names"]}
                self.assertEqual(set(names), set(EXPECTED))
                for key, item in names.items():
                    self.assertEqual(item["Status"], "PASS")
                    self.assertEqual(set(item["Sources"]), SUPPORT[key[0]])
                    self.assertEqual(len(item["Sources"]), len(SUPPORT[key[0]]))
                self.assertEqual(len(output["Sources"]), 3)
                claims = {item["provenance"]["id"]: item for item in output["Sources"]}
                self.assertEqual(set(claims), {"alpha-primary", "alpha-secondary", "beta-only"})
                for claim in self.plan["sources"]:
                    item = claims[claim["id"]]
                    self.assertEqual(item["provenance"], claim)
                    self.assertEqual(item["status"], "PASS")
                    self.assertEqual(item["passed"], 3 if claim["lane"] == "alpha" else 2)
        self.records.append(record)
        return result.stdout

    def test_01_normal(self):
        type(self).baseline = self.check(0, "SYNTHETIC_EVIDENCE_PASS", passed=5)

    def test_02_identical_duplicate(self):
        self.assertIsNotNone(self.baseline, "normal control must run first")
        duplicate = self.check(0, "SYNTHETIC_EVIDENCE_PASS", passed=5,
                               artifacts=self.artifacts + [self.artifacts[0]])
        self.assertEqual(duplicate, self.baseline)

    def test_03_missing_beta(self):
        self.check(1, "UNKNOWN", "beta-only:artifact_missing", 3, artifacts=self.artifacts[:2])

    def test_04_missing_duplicate_alpha(self):
        self.check(1, "UNKNOWN", "alpha-primary:artifact_missing", 5, artifacts=self.artifacts[1:])

    def test_05_wrong_zip_digest(self):
        wrong = self.directory / "wrong-digest.zip"
        raw = bytearray(self.zips["beta-only"].read_bytes())
        raw[-1] ^= 1
        wrong.write_bytes(raw)
        self.check(1, "CONTRADICTION", "beta-only:zip_digest", 3,
                   artifacts=self.artifacts[:2] + [("beta-only", wrong)])

    def test_06_conflicting_duplicate(self):
        wrong = self.directory / "conflicting-duplicate.zip"
        wrong.write_bytes(self.zips["beta-only"].read_bytes() + b"synthetic-conflict")
        self.check(1, "CONTRADICTION", "input_duplicate_conflict", 0,
                   artifacts=self.artifacts + [("beta-only", wrong)])

    def test_07_wrong_updater_commit(self):
        self.check(2, replace={"--updater-commit": "f" * 40})

    def test_08_wrong_joiner_digest(self):
        self.check(2, replace={"--joiner-sha256": "f" * 64})

    def test_09_wrong_plan_digest(self):
        self.check(2, replace={"--plan-sha256": "f" * 64})

    def test_10_wrong_inventory_digest(self):
        self.check(2, replace={"--inventory-sha256": "f" * 64})

    def test_11_wrong_checkout(self):
        self.check(1, "CONTRADICTION", "source_provenance_invalid", 0,
                   replace=self.mutated_plan(lambda plan: plan["sources"][2].update(checkout_commit="f" * 40)))

    def test_12_wrong_lane(self):
        self.check(1, "CONTRADICTION", "source_provenance_invalid", 0,
                   replace=self.mutated_plan(lambda plan: plan["sources"][0].update(lane="unreviewed")))

    def test_13_gate_promotion(self):
        self.check(2, replace=self.mutated_plan(lambda plan: plan.update(gate="PRODUCTION")))

    def test_14_unknown_name(self):
        path = self.directory / "unknown-name.zip"
        events = fixture.BETA[:-1] + (("run", "fixture/beta", "TestBeta/unreviewed"),
                                      ("pass", "fixture/beta", "TestBeta/unreviewed")) + fixture.BETA[-1:]
        metadata = fixture.put_zip(path, events)
        self.check(1, "CONTRADICTION", "beta-only:unexpected_named_event", 3,
                   artifacts=self.artifacts[:2] + [("beta-only", path)],
                   replace=self.mutated_plan(lambda plan: plan["sources"][2].update(metadata)))

    def test_15_missing_plan_lane(self):
        self.check(2, replace=self.mutated_plan(lambda plan: plan["sources"].pop(2)))
