#!/usr/bin/env python3
"""Run exactly the named synthetic feature-evidence controls and retain a receipt.

No private artifacts, provider calls or product tests. Failure and missing tests
remain failure. The PR event merge SHA is separate from the actual checkout.
"""
import argparse
import collections
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
UPDATER = "3d0df14f1b01fdc32fa5ad21ee7ea912be718c37"
sys.dont_write_bytecode = True


def require(condition, code):
    if not condition:
        raise ValueError(code)


def git(*args):
    return subprocess.check_output(["git", "--no-optional-locks", "-C", str(ROOT), *args],
                                   text=True, stderr=subprocess.PIPE).strip()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def binding(args):
    require(re.fullmatch(r"[0-9a-f]{40}", args.docker_head) is not None, "head_invalid")
    require(re.fullmatch(r"[0-9a-f]{40}", args.docker_tree) is not None, "tree_invalid")
    require(git("rev-parse", "HEAD") == args.docker_head, "head_mismatch")
    require(not git("ls-files", "--others", "--exclude-standard"), "unexpected_untracked")
    git("diff", "--exit-code", "--")
    if args.scope == "pr-ci":
        require(re.fullmatch(r"[0-9a-f]{40}", args.event_sha) is not None, "event_sha_invalid")
        require(git("rev-parse", "HEAD^{tree}") == args.docker_tree, "tree_mismatch")
        git("diff", "--cached", "--exit-code", "--")
    else:
        require(args.event_sha == "NONE", "local_event_sha_invalid")
        git("diff", "--cached", "--exit-code", args.docker_tree, "--")
    require(os.environ["IU_WS6_UPDATER_COMMIT"] == UPDATER, "updater_mismatch")
    joiner = pathlib.Path(os.environ["IU_WS605_JOINER"]).resolve(strict=True)
    binary_hash = os.environ["IU_WS605_JOINER_SHA256"]
    require(re.fullmatch(r"[0-9a-f]{64}", binary_hash) is not None
            and digest(joiner) == binary_hash, "joiner_digest_mismatch")
    return binary_hash


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_key(test):
    pieces = test.id().split(".")
    if len(pieces) >= 3 and pieces[-2] in ("FeatureEvidenceBoundary", "FeatureEvidenceCLI"):
        return ("direct" if pieces[-2] == "FeatureEvidenceBoundary" else "cli", pieces[-1])
    return ("error", "suite_error")


class Events(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.events = []

    def event(self, test, action):
        lane, name = test_key(test)
        self.events.append({"Lane": lane, "Test": name, "Action": action})

    def startTest(self, test):
        self.event(test, "run")
        super().startTest(test)

    def addSuccess(self, test):
        self.event(test, "pass")
        super().addSuccess(test)

    def addSkip(self, test, reason):
        self.event(test, "skip")
        super().addSkip(test, reason)

    def addFailure(self, test, err):
        self.event(test, "fail")
        super().addFailure(test, err)

    def addError(self, test, err):
        self.event(test, "fail")
        super().addError(test, err)

    def addSubTest(self, test, subtest, err):
        lane, name = test_key(test)
        self.events.append({"Lane": lane, "Test": name, "Action": "subpass" if err is None else "fail",
                            "Subtest": str(subtest)})
        super().addSubTest(test, subtest, err)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", choices=("pr-ci", "local-staged"), required=True)
    parser.add_argument("--docker-head", required=True)
    parser.add_argument("--docker-tree", required=True)
    parser.add_argument("--event-sha", required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args()
    require(not args.output.exists(), "evidence_output_exists")
    joiner_digest = binding(args)
    raw_inventory = (ROOT / "tools/ws6-feature-evidence-required-tests.txt").read_bytes()
    required = [tuple(row.split("|")) for row in raw_inventory.decode("utf-8").splitlines()]
    require(len(required) == len(set(required)) == 40
            and collections.Counter(key[0] for key in required) == {"direct": 25, "cli": 15}
            and all(len(key) == 2 for key in required), "invalid_expected_names")
    direct = load("feature_direct", "tools/tests/test_v3_feature_evidence.py")
    cli = load("feature_cli", "tools/tests/test_v3_feature_evidence_cli.py")
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite((loader.loadTestsFromModule(direct), loader.loadTestsFromModule(cli)))
    expected_direct = [name for lane, name in required if lane == "direct"]
    expected_cli = [name for lane, name in required if lane == "cli"]
    require(loader.getTestCaseNames(direct.FeatureEvidenceBoundary) == expected_direct
            and loader.getTestCaseNames(cli.FeatureEvidenceCLI) == expected_cli
            and suite.countTestCases() == 40, "test_inventory_mismatch")
    result = unittest.TextTestRunner(verbosity=2, resultclass=Events).run(suite)
    counts = collections.Counter((e["Lane"], e["Test"], e["Action"]) for e in result.events)
    subpasses = [e for e in result.events if e["Action"] == "subpass"]
    observed = {(e["Lane"], e["Test"]) for e in result.events}
    records = cli.FeatureEvidenceCLI.records
    all_pass = (result.wasSuccessful() and result.testsRun == 40 and not result.skipped
                and observed == set(required)
                and all(counts[(lane, name, "run")] == counts[(lane, name, "pass")] == 1
                        for lane, name in required)
                and all(e["Action"] in {"run", "pass", "subpass"} for e in result.events)
                and len(subpasses) == 3
                and all(e["Lane"] == "direct" and e["Test"] == "test_qualification_never_promoted"
                        for e in subpasses)
                and len({e["Subtest"] for e in subpasses}) == 3
                and [record["Test"] for record in records] == expected_cli
                and cli.FeatureEvidenceCLI.originals_unchanged)
    require(binding(args) == joiner_digest, "binding_changed")
    receipt = {"Scope": args.scope, "DockerHead": args.docker_head, "DockerTree": args.docker_tree,
               "EventSHA": args.event_sha, "UpdaterCommit": UPDATER, "JoinerSHA256": joiner_digest,
               "RequiredInventorySHA256": hashlib.sha256(raw_inventory).hexdigest(),
               "SyntheticOnly": True, "AuthorizesMutation": False, "ReleaseQualified": False,
               "ProductionQualified": False, "DirectRequired": 25, "CLIRequired": 15,
               "OriginalSyntheticInputsUnchanged": cli.FeatureEvidenceCLI.originals_unchanged,
               "Status": "SYNTHETIC_CONTROL_PASS" if all_pass else "CONTROL_FAILURE",
               "Events": result.events, "CLIReceipts": records}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2)
        stream.write("\n")
    if not all_pass:
        return 1
    print("WS6 feature evidence controls PASS direct=25 cli=15 subcases=3 Fail=0 Skip=0 synthetic_only=yes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
