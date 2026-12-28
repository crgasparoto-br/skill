"""Narrow manifest binding: genuine exact-head controls, no aliases or publisher trust in report alone."""
from __future__ import annotations

import copy
import json
import subprocess
import sys

import pytest
from bind_grounding_execution import PENDING_REASON, bind_grounding_execution, sha256
from build_test_candidate_index import collect
from publish_actions_handoff import revalidate_manifest_grounding
from validate_codebase_grounding import check_manifest_controls, check_passed_test_evidence

ROLES = ("positive", "negative", "regression")
PATH = "tests/test_lock.py"


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=test", "-c",
                           "user.email=test@example.invalid", *args], check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    temp = tmp_path_factory.mktemp("package-manifest-real")
    root, out = temp / "repo", temp / "bundle"
    root.mkdir()
    out.mkdir()
    git(root, "init", "-q")
    (root / "tests").mkdir()
    (root / PATH).write_text(
        "import json, pytest\n"
        "from pathlib import Path\n"
        "def validate(manifest):\n"
        "    if manifest['packageManager'] != 'pnpm@10.0.0':\n"
        "        raise ValueError('unpinned')\n"
        "def test_positive():\n"
        "    validate(json.loads(Path('package.json').read_text()))\n"
        "def test_negative():\n"
        "    with pytest.raises(ValueError, match='unpinned'):\n"
        "        validate({'packageManager': 'pnpm@latest'})\n"
        "def test_regression():\n"
        "    validate({'packageManager':'pnpm@10.0.0', 'name':'unrelated'})\n"
        "    with pytest.raises(ValueError): validate({'packageManager':'pnpm@9'})\n"
        "def test_unrelated(): assert True\n",
        encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "base")
    base = git(root, "rev-parse", "HEAD")
    write_json(root / "package.json", {"packageManager": "pnpm@10.0.0"})
    roles = {role: {"case": f"{PATH}::test_{role}", "test_case_id": f"tests.test_lock::test_{role}"}
             for role in ROLES}
    controls = {role: [value["test_case_id"]] for role, value in roles.items()}
    item = {"path": "package.json", "operation": "added", "decision": "new-test-required",
            "requirement": "OBL-001", "manifest_test_controls": {"toolchain": roles},
            "verification": {"status": "unknown", "reason": PENDING_REASON}}
    report = {"subject_sha": "__MATERIAL_HEAD_SHA__", "base_sha": base, "test_decisions": [item]}
    bindings = {"package.json": list(roles.values())}
    obligations = {"OBL-001": controls}
    dossier = root / ".github/handoff-evidence/issue-1/pr-2"
    write_json(dossier / "codebase-grounding.json", report)
    manifest = {"schema_version": 1, "repository": "owner/repo", "issue_number": 1,
                "pull_request_number": 2, "base_ref": "develop", "head_ref": "fix/example",
                "work_item_start_sha": base, "review_state": "approved", "test_bindings": obligations,
                "grounding_test_bindings": bindings, "artifact_sha256": {
                    "codebase-grounding.json": sha256((dossier / "codebase-grounding.json").read_bytes())}}
    write_json(dossier / "manifest.json", manifest)
    git(root, "add", ".")
    git(root, "commit", "-qm", "candidate")
    head = git(root, "rev-parse", "HEAD")
    junit = out / "pytest-exact-head.xml"
    cmd = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-vv", "--color=no",
           f"--junitxml={junit}"]
    result = subprocess.run(cmd, cwd=root, capture_output=True, check=True, timeout=30)
    log = result.stdout + result.stderr
    (out / "pytest-exact-head.log").write_bytes(log)
    write_json(out / "test-execution-facts.json", {"subject_sha": head, "verification": "passed",
                                                "execution": {"exit_code": 0, "command": "pytest -vv",
                                                              "log_sha256": sha256(log)}})
    index = collect(junit, head)
    write_json(out / "test-candidate-index.json", index)
    closure = out / ".audit/entregar-issue/requirement-closure.json"
    write_json(closure, {"obligations": [{"disposition": "covered", "requirement_ids": ["OBL-001"]}]})
    cert = {"subject": {key: manifest[key] for key in
                         ("repository","issue_number","pull_request_number","base_ref","head_ref")},
            "scope": {"work_item_start_sha": base}, "artifacts": {"requirement_closure": {
                "name": closure.name, "sha256": sha256(closure.read_bytes())}}}
    report["subject_sha"] = head
    return root, out, base, head, report, bindings, obligations, index, cert


def test_real_manifest_control_binding_and_publisher(sample):
    root, out, base, head, report, bindings, obligations, index, cert = sample
    bound = bind_grounding_execution(root, out, report, bindings, head, index,
                                     obligation_bindings=obligations)
    item = bound["test_decisions"][0]
    errors = []
    check_manifest_controls(item, root, base, head, errors)
    check_passed_test_evidence(item, root, head, errors)
    assert errors == []
    assert all(case.startswith(PATH + "::") for case in item["verification"]["reached_tests"])
    assert report["test_decisions"][0]["verification"]["status"] == "unknown"
    revalidate_manifest_grounding(root, out, cert, head, bound, None)


@pytest.mark.parametrize("mutation", ["wrong-obligation", "swapped-role", "alias", "arbitrary",
                                      "missing-role", "wrong-path", "legacy-manifest"])
def test_manifest_controls_reject_invalid_review_bindings(sample, mutation):
    root, out, _, head, report, bindings, obligations, index, _ = sample
    report, bindings, obligations = copy.deepcopy((report, bindings, obligations))
    item = report["test_decisions"][0]
    controls = item["manifest_test_controls"]["toolchain"]
    if mutation == "wrong-obligation":
        item["requirement"] = "OBL-002"
    elif mutation == "swapped-role":
        controls["positive"], controls["negative"] = controls["negative"], controls["positive"]
    elif mutation == "alias":
        controls["regression"] = controls["positive"]
    elif mutation == "arbitrary":
        controls["regression"] = {"case": PATH + "::test_unrelated",
                                  "test_case_id": "tests.test_lock::test_unrelated"}
        bindings["package.json"] = list(controls.values())
    elif mutation == "missing-role":
        del controls["negative"]
    elif mutation == "wrong-path":
        controls["positive"]["case"] = "package.json::test_positive"
    else:
        del item["manifest_test_controls"]
    with pytest.raises(ValueError):
        bind_grounding_execution(root, out, report, bindings, head, index,
                                 obligation_bindings=obligations, write=False)


def test_metadata_cannot_cover_module_semantics(sample):
    root, _, base, head, report, *_ = sample
    item = copy.deepcopy(report["test_decisions"][0])
    changed = json.loads((root / "package.json").read_text())
    changed["type"] = "module"
    write_json(root / "package.json", changed)
    try:
        git(root, "add", "package.json")
        git(root, "commit", "-qm", "module change")
        errors = []
        check_manifest_controls(item, root, base, git(root, "rev-parse", "HEAD"), errors)
        assert any("module semantics" in error for error in errors)
    finally:
        git(root, "reset", "--hard", head)


def test_publisher_rejects_adulterated_report(sample):
    root, out, _, head, report, bindings, obligations, index, cert = sample
    bound = bind_grounding_execution(root, out, report, bindings, head, index,
                                     obligation_bindings=obligations)
    bound["test_decisions"][0]["requirement"] = "OBL-999"
    with pytest.raises(ValueError, match="differs from exact committed"):
        revalidate_manifest_grounding(root, out, cert, head, bound, None)


def test_publisher_rejects_altered_original_execution(sample):
    root, out, _, head, report, bindings, obligations, index, cert = sample
    bound = bind_grounding_execution(root, out, report, bindings, head, index,
                                     obligation_bindings=obligations)
    log = out / "pytest-exact-head.log"
    original = log.read_bytes()
    try:
        log.write_bytes(original + b"changed")
        with pytest.raises(ValueError, match="attestation failed"):
            revalidate_manifest_grounding(root, out, cert, head, bound, None)
    finally:
        log.write_bytes(original)
