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


@pytest.mark.parametrize(("before", "after", "material"), [
    ({"packageManager": "pnpm@9"}, {"packageManager": "pnpm@10"}, True),
    ({"engines": {"node": "20"}}, {"engines": {"node": "24"}}, True),
    ({"devDependencies": {"typescript": "5.4"}}, {"devDependencies": {"typescript": "5.8"}}, True),
    ({"devDependencies": {"typescript": "5.4"}}, {"devDependencies": {}}, True),
    ({"version": "1"}, {"version": "2", "packageManager": "pnpm@10"}, True),
    ({"types": "old.d.ts"}, {"types": "new.d.ts"}, True),
    ({"version": "1", "scripts": {"test": "vitest"}}, {"version": "2", "scripts": {"test": "vitest"}}, False),
    ({"type": "commonjs", "version": "1"}, {"type": "module", "version": "2"}, True),
])
def test_existing_package_material_toolchain_diff_requires_decision(tmp_path, before, after, material):
    from validate_codebase_grounding import changed_tests, check_test_decisions, diff_name_status, runner_manifest_affects_tests
    git(tmp_path, "init", "-q")
    write_json(tmp_path / "package.json", before)
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    write_json(tmp_path / "package.json", after)
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "head")
    head = git(tmp_path, "rev-parse", "HEAD")
    errors = []
    diff = diff_name_status(tmp_path, base, head, errors)
    assert runner_manifest_affects_tests(tmp_path, base, head, "package.json") is material
    assert changed_tests(tmp_path, base, head, errors, diff, {}, {}) == (
        {"package.json": ("modified", None)} if material else {})
    assert not errors
    check_test_decisions({"schema_version": 2, "test_decisions": []}, tmp_path, base, head, errors, [])
    assert bool(errors) is material
    if material:
        assert any("test diff lacks decision: package.json" in error for error in errors)


def test_version_metadata_does_not_require_toolchain_role_for_module_change(tmp_path):
    git(tmp_path, "init", "-q")
    write_json(tmp_path / "package.json", {"type": "commonjs", "version": "1"})
    (tmp_path / PATH).parent.mkdir()
    (tmp_path / PATH).write_text("def test_positive(): pass\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    write_json(tmp_path / "package.json", {"type": "module", "version": "2"})
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "head")
    head = git(tmp_path, "rev-parse", "HEAD")
    roles = {role: {"case": f"{PATH}::test_{role}", "test_case_id": f"tests.test_lock::test_{role}"}
             for role in ROLES}
    item = {"path": "package.json", "operation": "modified",
            "manifest_test_controls": {"module-semantics": roles}}
    errors = []
    check_manifest_controls(item, tmp_path, base, head, errors)
    assert not errors  # classification only; not evidence of execution or semantics
    item["manifest_test_controls"] = {"toolchain": roles}
    check_manifest_controls(item, tmp_path, base, head, errors)
    assert any("module semantics" in error for error in errors)


NODE_TEST_PATH = "tests/module.test.mjs"
MODULE_TEST = """
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, writeFile, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const actual = new URL('../value.js', import.meta.url);
async function changedPackage(type, version, callback) {
  const dir = await mkdtemp(join(tmpdir(), 'module-grounding-'));
  try {
    await writeFile(join(dir, 'package.json'), JSON.stringify({type, version}));
    const module = join(dir, 'value.js');
    await writeFile(module, await readFile(actual));
    await callback(pathToFileURL(module));
  } finally { await rm(dir, {recursive: true, force: true}); }
}
test('positive', async () => assert.equal((await import(actual)).value, 42));
test('negative', async () => changedPackage('commonjs', '2', async url => {
  await assert.rejects(import(url), SyntaxError);
}));
test('regression', async () => changedPackage('module', '99', async url => {
  assert.equal((await import(url)).value, 42);
}));
"""


def native_roles(runner, path, suite):
    from runner_grounding_execution import canonical_case_id
    result = {}
    for role in ROLES:
        identity = canonical_case_id(runner, path, suite, role, 1)
        result[role] = {"case": path + "::" + identity, "test_case_id": identity}
    return result


def source_descriptor(path):
    return {"path": path.name, "sha256": sha256(path.read_bytes())}


@pytest.fixture(scope="module")
def native_manifest_sample(tmp_path_factory):
    import shutil
    from pathlib import Path

    from build_test_candidate_index import collect_with_runner_execution

    node = shutil.which("node")
    if not node:
        pytest.skip("Node 24 unavailable (native module oracle)")
    version = subprocess.check_output([node, "--version"], text=True, timeout=10).strip().removeprefix("v")
    if not version.startswith("24."):
        pytest.skip("Node 24 required by original reporter contract")
    temp = tmp_path_factory.mktemp("native-package-module")
    root, out = temp / "repo", temp / "reports"
    root.mkdir()
    out.mkdir()
    git(root, "init", "-q")
    (root / "tests").mkdir()
    (root / "value.js").write_text("export const value = 42;\n", encoding="utf-8")
    (root / NODE_TEST_PATH).write_text(MODULE_TEST, encoding="utf-8")
    (root / PATH).write_text(
        "import json, pytest\nfrom pathlib import Path\n"
        "def validate(data):\n    if data['packageManager'] != 'pnpm@10.0.0': raise ValueError('pin')\n"
        "def test_positive(): validate(json.loads(Path('package.json').read_text()))\n"
        "def test_negative():\n    with pytest.raises(ValueError): validate({'packageManager':'pnpm@latest'})\n"
        "def test_regression():\n    validate({'packageManager':'pnpm@10.0.0','version':'99'})\n",
        encoding="utf-8")
    write_json(root / "package.json", {"type": "commonjs", "packageManager": "pnpm@9.0.0", "version": "1"})
    git(root, "add", ".")
    git(root, "commit", "-qm", "base")
    base = git(root, "rev-parse", "HEAD")
    write_json(root / "package.json", {"type": "module", "packageManager": "pnpm@10.0.0", "version": "2"})
    toolchain = {role: {"case": f"{PATH}::test_{role}", "test_case_id": f"tests.test_lock::test_{role}"}
                 for role in ROLES}
    roles = {"module-semantics": native_roles("node:test", NODE_TEST_PATH, "test"), "toolchain": toolchain}
    bindings = {"package.json": [entry for aspect in roles.values() for entry in aspect.values()]}
    obligations = {"OBL-001": {role: [aspect[role]["test_case_id"] for aspect in roles.values()] for role in ROLES}}
    item = {"path": "package.json", "operation": "modified", "decision": "covered-by-existing",
            "scenario": "module loading and package manager pin", "requirement": "OBL-001",
            "search": {"queries": ["git tracked executable tests"], "scope": "tests/",
                       "runner": "pytest and node:test", "candidates": [
                           {"path": p, "case": "three distinct roles", "oracle": "runtime behavior",
                            "comparison": "same existing test path"} for p in (PATH, NODE_TEST_PATH)]},
            "justification": "existing controls distinguish runtime semantics and pin", "disposition": "keep",
            "manifest_test_controls": roles, "verification": {"status": "unknown", "reason": PENDING_REASON}}
    report = {"schema_version": 2, "subject_sha": "__MATERIAL_HEAD_SHA__", "base_sha": base,
              "creations": [], "references": [], "replacements": [], "test_decisions": [item]}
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
    node_xml, node_jsonl, node_log = (out / name for name in ("node.xml", "node.jsonl", "node.log"))
    reporter = Path(__file__).resolve().parents[1] / "scripts" / "node_test_execution_reporter.mjs"
    proc = subprocess.run([node, "--test", "--test-reporter=junit", f"--test-reporter={reporter.as_uri()}",
                           "--test-reporter=spec", f"--test-reporter-destination={node_xml}",
                           f"--test-reporter-destination={node_jsonl}", "--test-reporter-destination=stdout",
                           str(root / NODE_TEST_PATH)], cwd=root, capture_output=True, timeout=30, check=False)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout
    node_log.write_bytes(proc.stdout + proc.stderr)
    junit = out / "pytest-exact-head.xml"
    proc = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-vv", "--color=no",
                           PATH, f"--junitxml={junit}"], cwd=root, capture_output=True, timeout=30, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    log = proc.stdout + proc.stderr
    (out / "pytest-exact-head.log").write_bytes(log)
    write_json(out / "test-execution-facts.json", {"subject_sha": head, "verification": "passed",
               "execution": {"exit_code": 0, "command": "pytest -vv and node --test", "log_sha256": sha256(log)}})
    identity = {"repository": "owner/repo", "pull_request_number": 2, "subject_sha": head,
                "run_id": 17, "run_attempt": 1, "tooling_sha": "b" * 40}
    shard = {"shard": "node", "runner": "node:test", "version": version, "workspace": str(root), "exit_code": 0,
             "junit": source_descriptor(node_xml), "companion": source_descriptor(node_jsonl),
             "log": source_descriptor(node_log)}
    receipt = out / "runner-execution-receipt.json"
    write_json(receipt, {"schema_version": 1, "identity": identity, "shards": [shard]})
    # Unit-level external context fixture, not an assertion of GitHub authentication.
    context = {"identity": identity, "shards": {"node": {k: shard[k] for k in ("runner", "version", "workspace")}},
               "receipt_sha256": sha256(receipt.read_bytes())}
    index = collect_with_runner_execution(junit, head, root=root, authenticated_runner_context=context)
    write_json(out / "test-candidate-index.json", index)
    closure = out / ".audit/entregar-issue/requirement-closure.json"
    write_json(closure, {"obligations": [{"disposition": "covered", "requirement_ids": ["OBL-001"]}]})
    cert = {"subject": {key: manifest[key] for key in
                         ("repository", "issue_number", "pull_request_number", "base_ref", "head_ref")},
            "scope": {"work_item_start_sha": base}, "artifacts": {"requirement_closure": {
                "name": closure.name, "sha256": sha256(closure.read_bytes())}}}
    report["subject_sha"] = head
    return root, out, base, head, report, bindings, obligations, index, cert, context


def test_real_module_semantics_and_toolchain_native_binding_publisher(native_manifest_sample):
    from produce_actions_handoff_evidence import collect_exact_tests
    from publish_actions_handoff import verify_published_runner_index
    from validate_codebase_grounding import check_test_decisions
    root, out, base, head, report, bindings, obligations, index, cert, context = native_manifest_sample
    tests, reconstructed = collect_exact_tests(out, head, root=root, authenticated_runner_context=context)
    assert reconstructed == index and all(tests[row["test_case_id"]] == "passed" for row in bindings["package.json"])
    bound = bind_grounding_execution(root, out, report, bindings, head, index,
                                     obligation_bindings=obligations, authenticated_runner_context=context)
    errors, unknown = [], []
    check_test_decisions(bound, root, base, head, errors, unknown)
    assert not errors and not unknown
    verify_published_runner_index(root, out, head, context)
    revalidate_manifest_grounding(root, out, cert, head, bound, context)
    assert len(bound["test_decisions"][0]["verification"]["reached_tests"]) == 6


@pytest.mark.parametrize("mutation", ["missing-context", "stale-context", "swapped-aspects", "aliased-node"])
def test_native_manifest_publisher_rejects_untrusted_or_adulterated_binding(native_manifest_sample, mutation):
    root, out, _, head, report, bindings, obligations, index, cert, context = native_manifest_sample
    bound = bind_grounding_execution(root, out, report, bindings, head, index,
                                     obligation_bindings=obligations, authenticated_runner_context=context)
    bound, context = copy.deepcopy((bound, context))
    if mutation == "missing-context":
        context = None
    elif mutation == "stale-context":
        context["identity"]["run_id"] += 1
    elif mutation == "swapped-aspects":
        controls = bound["test_decisions"][0]["manifest_test_controls"]
        controls["module-semantics"], controls["toolchain"] = controls["toolchain"], controls["module-semantics"]
    else:
        controls = bound["test_decisions"][0]["manifest_test_controls"]["module-semantics"]
        controls["positive"]["case"] = NODE_TEST_PATH + "::positive"
    with pytest.raises(ValueError):
        revalidate_manifest_grounding(root, out, cert, head, bound, context)

def test_scoped_real_manifest_reconstruction_and_publication(sample):
    from action_handoff_selection import Profile, TrustedSelection
    from bind_grounding_execution import grounding_result_paths
    from publish_actions_handoff import materialize_grounding_proofs

    root, out, _, head, report, bindings, obligations, index, original = sample
    selection = TrustedSelection("owner/repo", 1, 2, Profile.ISSUE_DELIVERY, "a" * 64)
    prefix = selection.prefix + "/"
    closure = out / prefix / "requirement-closure.json"
    closure.parent.mkdir(parents=True)
    closure.write_bytes((out / ".audit/entregar-issue/requirement-closure.json").read_bytes())
    bound = bind_grounding_execution(root, out, report, bindings, head, index,
                                     obligation_bindings=obligations, selection=selection)
    proof = bound["test_decisions"][0]["verification"]["evidence_path"]
    assert proof.startswith(prefix + "execution/")
    assert grounding_result_paths(root, out, bound, selection=selection) == [proof]
    grounded = out / prefix / "codebase-grounding.json"
    write_json(grounded, bound)
    cert = copy.deepcopy(original)
    cert["phase"] = "final"
    cert["artifacts"]["codebase_grounding"] = {"name": grounded.name, "sha256": sha256(grounded.read_bytes())}
    cert["certificate_commit_policy"] = {
        "mode": "result-only-child",
        "allowed_paths": [selection.certificate_path, prefix + closure.name, prefix + grounded.name, proof],
    }
    selection.check_artifacts(out, cert)
    (root / proof).unlink()
    materialize_grounding_proofs(root, out, cert, grounded, head, selection=selection)
    assert (root / proof).read_bytes() == (out / proof).read_bytes()
    errors = []
    check_passed_test_evidence(bound["test_decisions"][0], root, head, errors, selection=selection)
    assert not errors
    foreign = copy.deepcopy(bound)
    foreign["test_decisions"][0]["verification"]["evidence_path"] = (
        ".audit/entregar-issue/execution/" + proof.rsplit("/", 1)[-1])
    errors = []
    check_passed_test_evidence(foreign["test_decisions"][0], root, head, errors, selection=selection)
    assert any("execution prefix" in error for error in errors)
    with pytest.raises(ValueError, match="differs from exact committed"):
        revalidate_manifest_grounding(root, out, cert, head, foreign, None, selection=selection)
    with pytest.raises(ValueError, match="outside selected execution prefix"):
        grounding_result_paths(root, out, foreign, selection=selection)
    closure.unlink()
    with pytest.raises(ValueError, match="missing or unsafe"):
        revalidate_manifest_grounding(root, out, cert, head, bound, None, selection=selection)
