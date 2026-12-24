#!/usr/bin/env python3
"""Check a reviewed synthetic-evidence join through Updater's canonical CLI.

The supplied digests and source claims must be independently reviewed. This is
not an authenticator, a release decision, or an authority to mutate anything.
Exit 0 = scoped synthetic evidence only; 1 = canonical non-pass; 2 = unavailable
or invalid. On 0/1, stdout is the validated, unmodified canonical result JSON.
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile

UPDATER_COMMIT = "3d0df14f1b01fdc32fa5ad21ee7ea912be718c37"
MAX_JSON = 16 << 20
MAX_ZIP = 8 << 20
MAX_BINARY = 64 << 20
MAX_INPUTS = 64
PASS = "SYNTHETIC_EVIDENCE_PASS"
RESULT_FIELDS = {
    "Feature", "Writer", "Gate", "ProductCommit", "ProductTree",
    "PlanSHA256", "InventorySHA256", "Status", "Passed", "Required",
    "Sources", "Names", "Issues", "ProductionQualified", "ReleaseQualified",
    "AuthorizesMutation",
}
IDENTITY_FIELDS = {
    "Feature": "feature", "Writer": "writer", "Gate": "gate",
    "ProductCommit": "product_commit", "ProductTree": "product_tree",
}
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}")


class RedactedParser(argparse.ArgumentParser):
    def error(self, _message):
        self.exit(2, "feature_evidence_arguments_invalid\n")


def require(condition):
    if not condition:
        raise ValueError("feature_evidence_invalid")


def strict_json(data):
    def pairs(items):
        out, keys = {}, set()
        for key, value in items:
            require(key.lower() not in keys)
            keys.add(key.lower())
            out[key] = value
        return out
    return json.loads(data.decode("utf-8"), object_pairs_hook=pairs,
                      parse_constant=lambda _: require(False))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_bounded(path, maximum, digest=None):
    path = pathlib.Path(path)
    require(stat.S_ISREG(path.stat().st_mode))
    # O_NONBLOCK also protects against a FIFO replacing the initially checked
    # pathname on POSIX before open; fstat validates the actual opened handle.
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= maximum)
        data = stream.read(maximum + 1)
    require(0 < len(data) <= maximum and len(data) == info.st_size)
    if digest is not None:
        require(re.fullmatch(r"[a-f0-9]{64}", digest) is not None and sha(data) == digest)
    return data


def inventory_keys(data):
    # This is the independently reviewed expectation set, not a derivation of
    # test outcomes from event rows. Updater remains the only event evaluator.
    keys = set()
    identities = set()
    for line in data.decode("utf-8").replace("\r\n", "\n").split("\n"):
        if not line or line.startswith("#"):
            continue
        key = tuple(line.split("|"))
        require(len(key) == 4 and all(TOKEN.fullmatch(x) and ".." not in x for x in key))
        require(key not in keys and (key[1], key[3]) not in identities and key[3].startswith(key[2]))
        keys.add(key)
        identities.add((key[1], key[3]))
        require(len(keys) <= 4096)
    require(bool(keys))
    return keys


def plan_sources(plan):
    require(isinstance(plan, dict) and set(plan) == {
        "feature", "writer", "gate", "repository", "product_commit", "product_tree", "sources"})
    require(plan["gate"] == "SYNTHETIC_EVIDENCE_ONLY")
    for field in ("feature", "writer", "repository", "product_commit", "product_tree"):
        require(isinstance(plan[field], str) and bool(plan[field]))
    require(isinstance(plan["sources"], list) and 0 < len(plan["sources"]) <= 32)
    sources = {}
    for source in plan["sources"]:
        require(isinstance(source, dict))
        identity = source.get("id")
        require(isinstance(identity, str) and TOKEN.fullmatch(identity) and identity not in sources)
        sources[identity] = source
    return sources


def require_declared_lanes(sources, expected):
    # A missing source declaration is an invalid review input, not evidence
    # that no events occurred. Join otherwise can return UNKNOWN without issue.
    require({key[0] for key in expected} <= {s.get("lane") for s in sources.values()})


def validate_result(result, code, plan, expected, plan_hash, inventory_hash):
    """Verify the consumer boundary; never recalculate event outcomes."""
    require(isinstance(result, dict) and set(result) == RESULT_FIELDS)
    for output, key in IDENTITY_FIELDS.items():
        require(result[output] == plan[key])
    require(result["PlanSHA256"] == plan_hash and result["InventorySHA256"] == inventory_hash)
    for field in ("ProductionQualified", "ReleaseQualified", "AuthorizesMutation"):
        require(result[field] is False)
    require(type(result["Passed"]) is int and type(result["Required"]) is int)
    require(result["Required"] == len(expected) and 0 <= result["Passed"] <= len(expected))
    issues = result["Issues"]
    require(isinstance(issues, list) and all(isinstance(x, str) and bool(x) for x in issues))
    require((code == 0 and result["Status"] == PASS and not issues)
            or (code == 1 and result["Status"] in ("UNKNOWN", "CONTRADICTION") and bool(issues)))

    sources = plan_sources(plan)
    require(isinstance(result["Sources"], list) and isinstance(result["Names"], list))
    seen_sources = {}
    for item in result["Sources"]:
        require(isinstance(item, dict) and set(item) == {"provenance", "status", "passed"})
        provenance = item["provenance"]
        require(isinstance(provenance, dict))
        identity = provenance.get("id")
        require(isinstance(identity, str) and identity in sources and identity not in seen_sources)
        require(provenance == sources[identity])
        lane_count = sum(key[0] == provenance["lane"] for key in expected)
        require(item["status"] in ("PASS", "UNKNOWN", "CONTRADICTION")
                and type(item["passed"]) is int and 0 <= item["passed"] <= lane_count)
        if item["status"] == "PASS":
            require(item["passed"] == lane_count and lane_count > 0)
        seen_sources[identity] = item["status"]

    seen_names = set()
    passed = 0
    for item in result["Names"]:
        require(isinstance(item, dict) and set(item) == {"Lane", "Package", "Prefix", "Name", "Status", "Sources"})
        key = tuple(item[field] for field in ("Lane", "Package", "Prefix", "Name"))
        require(all(isinstance(x, str) for x in key) and key in expected and key not in seen_names)
        seen_names.add(key)
        support = item["Sources"]
        require(isinstance(support, list) and all(isinstance(x, str) for x in support)
                and len(support) == len(set(support)))
        # A completed source contributes all its reviewed lane's names.
        wanted = {identity for identity, status in seen_sources.items()
                  if status == "PASS" and sources[identity]["lane"] == key[0]}
        require(set(support) == wanted)
        require(item["Status"] == ("PASS" if support else "UNKNOWN"))
        passed += bool(support)
    require(passed == result["Passed"])
    if code == 0:
        require(set(seen_sources) == set(sources) and all(s == "PASS" for s in seen_sources.values())
                and seen_names == expected and passed == len(expected))
    # Early contradiction may have no per-name records. All other outcomes
    # still remain a non-pass; callers must never treat partial counts as pass.
    elif result["Status"] == "UNKNOWN":
        require(seen_names == expected and set(seen_sources) == set(sources))


def check(args):
    require(args.updater_commit == UPDATER_COMMIT)
    binary = read_bounded(args.joiner, MAX_BINARY, args.joiner_sha256)
    plan_raw = read_bounded(args.plan, MAX_JSON, args.plan_sha256)
    inventory_raw = read_bounded(args.inventory, MAX_JSON, args.inventory_sha256)
    plan = strict_json(plan_raw)
    sources = plan_sources(plan)
    expected = inventory_keys(inventory_raw)
    require_declared_lanes(sources, expected)
    require(len(args.artifact) <= MAX_INPUTS)
    # Snapshot exact verified inputs into a disposable private directory so
    # pathname replacement after hashing cannot substitute a different joiner
    # or input. No evidence is rewritten in its original location.
    with tempfile.TemporaryDirectory(prefix="ws605-check-") as work:
        root = pathlib.Path(work)
        exe = root / ("joiner.exe" if os.name == "nt" else "joiner")
        exe.write_bytes(binary)
        exe.chmod(0o700)
        plan_file = root / "plan.json"
        inventory_file = root / "inventory.txt"
        plan_file.write_bytes(plan_raw)
        inventory_file.write_bytes(inventory_raw)
        argv = [str(exe), "-plan", str(plan_file), "-inventory", str(inventory_file)]
        for number, arg in enumerate(args.artifact):
            identity, sep, path = arg.partition("=")
            require(bool(sep) and identity in sources and bool(path))
            artifact = root / ("artifact-%02d.zip" % number)
            artifact.write_bytes(read_bounded(path, MAX_ZIP))
            argv.extend(["-artifact", identity + "=" + str(artifact)])
        # Capture via regular files to avoid unbounded PIPE memory; reviewed
        # joiner has a bounded input contract and a hard execution timeout.
        output = root / "stdout.json"
        diagnostic = root / "stderr.txt"
        with output.open("wb") as stdout, diagnostic.open("wb") as stderr:
            run = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=stdout,
                                 stderr=stderr, timeout=30, check=False,
                                 shell=False, cwd=root,
                                 env={"PATH": os.defpath,
                                      **({"SYSTEMROOT": os.environ["SYSTEMROOT"]} if os.name == "nt" else {}),
                                      "HOME": str(root), "TMP": str(root), "TEMP": str(root)})
        require(run.returncode in (0, 1) and diagnostic.stat().st_size == 0)
        raw = read_bounded(output, MAX_JSON)
        validate_result(strict_json(raw), run.returncode, plan, expected,
                        args.plan_sha256, args.inventory_sha256)
        return run.returncode, raw


def main():
    parser = RedactedParser(description=__doc__)
    parser.add_argument("--joiner", required=True)
    parser.add_argument("--joiner-sha256", required=True)
    parser.add_argument("--updater-commit", required=True)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--plan-sha256", required=True)
    parser.add_argument("--inventory", required=True)
    parser.add_argument("--inventory-sha256", required=True)
    parser.add_argument("--artifact", action="append", default=[])
    args = parser.parse_args()
    try:
        code, result = check(args)
        sys.stdout.buffer.write(result)
        return code
    except (ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError, RecursionError):
        print("feature_evidence_check_unavailable", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
