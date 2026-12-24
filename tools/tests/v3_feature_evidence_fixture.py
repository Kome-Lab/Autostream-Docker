"""Entirely invented WS6 feature-evidence fixtures; never product CI records.

The event sequences are literal inputs, not generated from the tests' expected
inventory. Small ZIPs and their provenance claims are created in a temp folder.
"""
import hashlib
import json
import pathlib
import zipfile

REPOSITORY = "example.invalid/synthetic-feature-ci"
PRODUCT_COMMIT = "1" * 40
PRODUCT_TREE = "2" * 40
MEMBER = "synthetic-events.jsonl"
ALPHA = (
    ("start", "fixture/alpha", ""),
    ("run", "fixture/alpha", "TestAlpha"),
    ("run", "fixture/alpha", "TestAlpha/left"),
    ("pass", "fixture/alpha", "TestAlpha/left"),
    ("run", "fixture/alpha", "TestAlpha/right"),
    ("pass", "fixture/alpha", "TestAlpha/right"),
    ("pass", "fixture/alpha", "TestAlpha"),
    ("pass", "fixture/alpha", ""),
)
BETA = (
    ("start", "fixture/beta", ""),
    ("run", "fixture/beta", "TestBeta"),
    ("run", "fixture/beta", "TestBeta/check"),
    ("pass", "fixture/beta", "TestBeta/check"),
    ("pass", "fixture/beta", "TestBeta"),
    ("pass", "fixture/beta", ""),
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def event_bytes(events):
    rows = []
    for action, package, name in events:
        row = {"Action": action, "Package": package}
        if name:
            row["Test"] = name
        rows.append(json.dumps(row, separators=(",", ":")))
    return ("\n".join(rows) + "\n").encode("utf-8")


def put_zip(path, events):
    raw = event_bytes(events)
    info = zipfile.ZipInfo(MEMBER, (2000, 1, 1, 0, 0, 0))
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    info.compress_type = zipfile.ZIP_STORED
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(info, raw)
    blob = path.read_bytes()
    return {"zip_bytes": len(blob), "zip_sha256": sha(blob),
            "member": MEMBER, "json_bytes": len(raw), "json_sha256": sha(raw)}


def generate(directory):
    root = pathlib.Path(directory)
    paths = {key: root / (key + ".zip") for key in ("alpha-primary", "alpha-secondary", "beta-only")}
    plan = {
        "feature": "SYNTHETIC-FEATURE-CI",
        "writer": "UNASSIGNED_FORMAL_WRITER",
        "gate": "SYNTHETIC_EVIDENCE_ONLY",
        "repository": REPOSITORY,
        "product_commit": PRODUCT_COMMIT,
        "product_tree": PRODUCT_TREE,
        "sources": [
            {"id": "alpha-primary", "lane": "alpha", "repository": REPOSITORY,
             "run": 101, "job": 201, "attempt": 1, "event": "push",
             "published_commit": PRODUCT_COMMIT, "published_parent": "3" * 40,
             "published_tree": PRODUCT_TREE, "event_commit": PRODUCT_COMMIT,
             "event_tree": PRODUCT_TREE, "checkout_commit": PRODUCT_COMMIT,
             "checkout_tree": PRODUCT_TREE, "artifact_id": 301, "job_status": "success",
             **put_zip(paths["alpha-primary"], ALPHA)},
            {"id": "alpha-secondary", "lane": "alpha", "repository": REPOSITORY,
             "run": 102, "job": 202, "attempt": 1, "event": "pull_request",
             "published_commit": PRODUCT_COMMIT, "published_parent": "3" * 40,
             "published_tree": PRODUCT_TREE, "event_commit": "4" * 40,
             "event_tree": PRODUCT_TREE, "event_base": "5" * 40,
             "event_head": PRODUCT_COMMIT, "checkout_commit": "4" * 40,
             "checkout_tree": PRODUCT_TREE, "artifact_id": 302, "job_status": "success",
             **put_zip(paths["alpha-secondary"], ALPHA)},
            {"id": "beta-only", "lane": "beta", "repository": REPOSITORY,
             "run": 103, "job": 203, "attempt": 1, "event": "pull_request",
             "published_commit": "6" * 40, "published_parent": PRODUCT_COMMIT,
             "published_tree": "7" * 40, "event_commit": "8" * 40,
             "event_tree": "7" * 40, "event_base": "5" * 40,
             "event_head": "6" * 40, "checkout_commit": PRODUCT_COMMIT,
             "checkout_tree": PRODUCT_TREE, "artifact_id": 303, "job_status": "success",
             **put_zip(paths["beta-only"], BETA)},
        ],
    }
    return plan, paths
