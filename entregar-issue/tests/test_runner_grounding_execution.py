"""Adversarial controls for the runner receipt reconciliation boundary."""
from __future__ import annotations

import copy
import hashlib
import json
import subprocess
from xml.etree import ElementTree as ET

import pytest
from runner_grounding_execution import (
    canonical_case_id, reconcile_runner_shards, require_runner_binding,
)


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True,
                          check=True, text=True).stdout.strip()


@pytest.fixture
def evidence(tmp_path):
    root, out = tmp_path / "repo", tmp_path / "reports"
    root.mkdir()
    out.mkdir()
    git(root, "init")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.invalid")
    for path in ("first.test.ts", "second.test.ts", "third.test.mjs"):
        (root / path).write_text("// fixture\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "fixture")
    identity = {"repository": "example/consumer", "pull_request_number": 1,
                "subject_sha": git(root, "rev-parse", "HEAD"),
                "run_id": 17, "run_attempt": 2, "tooling_sha": "b" * 40}

    def source(name, raw):
        (out / name).write_bytes(raw)
        return {"path": name, "sha256": hashlib.sha256(raw).hexdigest()}

    def vitest_shard(key, path, names):
        suite = ET.Element("testsuites", name="vitest tests", tests=str(len(names)),
                           errors="0", failures="0")
        file = ET.SubElement(suite, "testsuite", name=path, tests=str(len(names)),
                             errors="0", failures="0", skipped="0")
        for name in names:
            ET.SubElement(file, "testcase", classname=path, name=name)
        companion = {"success": True, "numTotalTests": len(names), "numPassedTests": len(names),
                     "numFailedTests": 0, "testResults": [
                         {"name": "/workspace/" + path, "status": "passed",
                          "assertionResults": [{"ancestorTitles": [], "title": name,
                                                "status": "passed"} for name in names]}]}
        return {"shard": key, "runner": "vitest", "version": "2.1.9",
                "workspace": "/workspace", "exit_code": 0,
                "junit": source(key + ".xml", ET.tostring(suite)),
                "companion": source(key + ".json", json.dumps(companion).encode()),
                "log": source(key + ".log", b"native process output\n")}

    node = {"shard": "node", "runner": "node:test", "version": "24.1.0",
            "workspace": "/workspace", "exit_code": 0,
            "junit": source("node.xml", b'<testsuites><testcase file="/workspace/third.test.mjs"'
                            b' classname="nested" name="same"/></testsuites>'),
            "companion": source("node.jsonl", json.dumps({
                "schema_version": 1, "runner": "node:test", "file": "/workspace/third.test.mjs",
                "entry_file": "/workspace/third.test.mjs", "classname": "nested",
                "name": "same", "status": "passed"}).encode() + b"\n"),
            "log": source("node.log", b"native process output\n")}
    shards = [vitest_shard("one", "first.test.ts", ["same", "same"]),
              vitest_shard("two", "second.test.ts", ["same"]), node]
    plan = {shard["shard"]: {field: shard[field] for field in ("runner", "version", "workspace")}
            for shard in shards}
    return root, out, {"schema_version": 1, "identity": copy.deepcopy(identity),
                       "shards": shards}, identity, plan, vitest_shard


def reconcile(evidence):
    root, out, receipt, identity, plan, _ = evidence
    return reconcile_runner_shards(root, out, receipt, expected_identity=identity,
                                   expected_shards=plan)


def test_original_occurrences_and_same_labels_across_files_remain_distinct(evidence):
    rows = reconcile(evidence)
    assert len(rows) == 4
    first = [row for row in rows.values() if row["path"] == "first.test.ts"]
    assert {row["occurrence"] for row in first} == {1, 2}
    assert all(row["id"] in rows and row["status"] == "passed" for row in rows.values())
    assert len({row["id"] for row in rows.values()}) == 4
    assert all(row["binding_eligible"] is False for row in first)
    assert all(row["binding_eligible"] is True for row in rows.values()
               if row["path"] != "first.test.ts")
    assert canonical_case_id("node:test", "third.test.mjs", "nested", "same", 1) in rows
    assert canonical_case_id("vitest", "second.test.ts", "second.test.ts", "same", 1) in rows


@pytest.mark.parametrize("field", ["subject_sha", "tooling_sha", "run_id", "run_attempt",
                                  "repository", "pull_request_number"])
def test_stale_receipt_cannot_choose_its_own_identity(evidence, field):
    receipt = evidence[2]
    receipt["identity"][field] = "changed"
    with pytest.raises(ValueError, match="authenticated execution identity"):
        reconcile(evidence)


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "exit", "runner", "version",
                                      "log", "junit", "companion", "symlink", "alias"])
def test_receipt_rejects_incomplete_or_adulterated_shards(evidence, mutation):
    _, out, receipt, _, _, _ = evidence
    shard = receipt["shards"][0]
    if mutation == "missing":
        receipt["shards"].pop()
    elif mutation == "duplicate":
        receipt["shards"].append(copy.deepcopy(shard))
    elif mutation == "exit":
        shard["exit_code"] = 1
    elif mutation in {"runner", "version"}:
        shard[mutation] = "fake"
    elif mutation == "symlink":
        path = out / shard["log"]["path"]
        moved = path.with_suffix(".original")
        path.rename(moved)
        path.symlink_to(moved)
    elif mutation == "alias":
        shard["companion"] = shard["junit"].copy()
    else:
        path = out / shard[mutation]["path"]
        path.write_bytes(path.read_bytes() + b"tampered")
    with pytest.raises(ValueError):
        reconcile(evidence)


def test_cross_shard_replay_cannot_create_an_extra_control(evidence):
    _, _, receipt, _, plan, shard_factory = evidence
    replay = shard_factory("replayed", "first.test.ts", ["same", "same"])
    receipt["shards"].append(replay)
    plan["replayed"] = {field: replay[field] for field in ("runner", "version", "workspace")}
    with pytest.raises(ValueError, match="repeated across runner shards"):
        reconcile(evidence)


def test_nonexistent_material_file_cannot_be_proved_by_matching_reports(evidence):
    _, _, receipt, _, _, shard_factory = evidence
    receipt["shards"][1] = shard_factory("two", "invented.test.ts", ["same"])
    with pytest.raises(ValueError, match="absent or ambiguous"):
        reconcile(evidence)


def test_original_identity_serialization_does_not_collapse_delimiters():
    first = canonical_case_id("node:test", "a.test.mjs", "x::y", "z", 1)
    second = canonical_case_id("node:test", "a.test.mjs", "x", "y::z", 1)
    assert first != second


@pytest.mark.parametrize("runner,path,suite", [
    ("node:test", "third.test.mjs", "nested"),
    ("vitest", "second.test.ts", "second.test.ts"),
])
def test_runner_binding_selects_original_case_with_exact_path(evidence, runner, path, suite):
    rows = reconcile(evidence)
    identity = canonical_case_id(runner, path, suite, "same", 1)
    selected = require_runner_binding(rows, case=path + "::" + identity,
                                      test_case_id=identity, expected_paths={path})
    assert selected == rows[identity]


@pytest.mark.parametrize("mutation", ["alias", "file", "absent", "skipped",
                                      "wrong-runner", "repeated-first", "repeated-second"])
def test_runner_binding_refuses_ineligible_or_mismatched_controls(evidence, mutation):
    rows = reconcile(evidence)
    path = "second.test.ts"
    identity = canonical_case_id("vitest", path, path, "same", 1)
    case = path + "::" + identity
    expected = {path}
    if mutation == "alias":
        case = path + "::same"
    elif mutation == "file":
        expected = {"first.test.ts"}
    elif mutation == "absent":
        identity = canonical_case_id("vitest", path, path, "absent", 1)
        case = path + "::" + identity
    elif mutation == "skipped":
        # A skipped status cannot be promoted by an inconsistent eligibility flag.
        rows[identity]["status"] = "skipped"
    elif mutation == "wrong-runner":
        identity = canonical_case_id("node:test", path, path, "same", 1)
        case = path + "::" + identity
    else:
        path = "first.test.ts"
        occurrence = 1 if mutation == "repeated-first" else 2
        identity = canonical_case_id("vitest", path, path, "same", occurrence)
        case = path + "::" + identity
        expected = {path}
    with pytest.raises(ValueError, match="runner grounding case"):
        require_runner_binding(rows, case=case, test_case_id=identity,
                               expected_paths=expected)
