"""Controls for the protected plan and native runner artifact boundary."""
from __future__ import annotations

import hashlib
import io
import json
from zipfile import ZipFile

import pytest
from runner_grounding_provenance import (
    compare_archive_to_bundle,
    parse_policy,
    validate_preterminal_run_identity,
    validate_run_identity,
    verify_artifact_metadata,
)


@pytest.fixture
def policy():
    return {
        "schema_version": 1, "tooling_repository": "example/tooling",
        "tooling_sha": "a" * 40, "caller_path": ".github/workflows/handoff.yml",
        "caller_sha256": "b" * 64, "collector_contract": "isolated-native-runner-v1",
        "shards": {"one": {"runner": "vitest", "version": "2.1.9", "workspace": "/work/repo"}},
        "runtime": {
            "node_image": "example/node@sha256:" + "c" * 64,
            "package_manager": "npm", "package_manager_version": "10.0.0",
            "environment": {}, "pytest_selectors": [],
            "invocations": {"one": {"selectors": ["tests"], "partition": [1, 1]}},
        },
    }


def test_protected_plan_requires_immutable_runtime(policy):
    assert parse_policy(json.dumps(policy).encode()) == policy
    policy["runtime"]["node_image"] = "example/node:latest"
    with pytest.raises(ValueError, match="immutable OCI"):
        parse_policy(json.dumps(policy).encode())


@pytest.mark.parametrize("change", ["environment", "selector", "inventory"])
def test_protected_plan_rejects_unsafe_invocations(policy, change):
    runtime = policy["runtime"]
    if change == "environment":
        runtime["environment"] = {"GITHUB_TOKEN": "not-a-token"}
    elif change == "selector":
        runtime["invocations"]["one"]["selectors"] = ["--reporter=custom"]
    else:
        runtime["invocations"]["extra"] = runtime["invocations"]["one"]
    with pytest.raises(ValueError):
        parse_policy(json.dumps(policy).encode())


@pytest.fixture
def run(policy):
    return {"id": 17, "run_attempt": 2, "head_sha": "d" * 40, "event": "pull_request",
            "status": "completed", "conclusion": "success", "path": policy["caller_path"],
            "repository": {"full_name": "example/consumer"},
            "pull_requests": [{"number": 1, "base": {"sha": "e" * 40}, "head": {"sha": "d" * 40}}],
            "referenced_workflows": [{
                "path": "example/tooling/.github/workflows/reusable-handoff.yml@" + "a" * 40,
                "sha": "a" * 40}]}


def identity(run, policy):
    return validate_run_identity(run, repository="example/consumer", number=1, head="d" * 40,
                                 base="e" * 40, run_id=17, attempt=2, policy=policy)


def test_run_identity_uses_external_facts(run, policy):
    assert identity(run, policy)["run_attempt"] == 2


@pytest.mark.parametrize("key,value", [("run_attempt", 1), ("head_sha", "f" * 40),
                                      ("conclusion", "failure"), ("referenced_workflows", [])])
def test_run_identity_rejects_stale_or_foreign_execution(run, policy, key, value):
    run[key] = value
    with pytest.raises(ValueError):
        identity(run, policy)


def test_authenticated_archive_requires_exact_extracted_bytes(tmp_path):
    receipt = b'{"receipt": true}'
    member = "runner-execution-receipt.json"
    (tmp_path / member).write_bytes(receipt)
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr(member, receipt)
    raw = buffer.getvalue()
    artifact = {"id": 19, "expired": False, "workflow_run": {"id": 17, "head_sha": "d" * 40},
                "digest": "sha256:" + hashlib.sha256(raw).hexdigest(), "size_in_bytes": len(raw)}
    verify_artifact_metadata(artifact, run_id=17, head="d" * 40, raw=raw)
    assert compare_archive_to_bundle(raw, tmp_path) == receipt
    (tmp_path / member).write_bytes(b'{"receipt": null}')
    with pytest.raises(ValueError, match="differs"):
        compare_archive_to_bundle(raw, tmp_path)
    with pytest.raises(ValueError, match="digest mismatch"):
        verify_artifact_metadata(artifact, run_id=17, head="d" * 40, raw=raw + b"x")

def test_preterminal_gate_does_not_weaken_terminal_publisher(run, policy):
    args = {"repository": "example/consumer", "number": 1, "head": "d" * 40,
            "base": "e" * 40, "run_id": 17, "attempt": 2, "policy": policy}
    original = validate_run_identity(run, **args)
    with pytest.raises(ValueError, match="preterminal"):
        validate_preterminal_run_identity(run, **args)
    run.update(status="in_progress", conclusion=None)
    assert validate_preterminal_run_identity(run, **args) == original
    with pytest.raises(ValueError, match="terminal"):
        validate_run_identity(run, **args)
