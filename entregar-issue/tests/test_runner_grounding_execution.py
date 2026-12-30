"""Adversarial controls for the runner receipt reconciliation boundary."""
from __future__ import annotations

import copy
import hashlib
import json
import subprocess
from xml.etree import ElementTree as ET

import pytest
from bind_grounding_execution import PENDING_REASON, bind_grounding_execution
from build_test_candidate_index import collect, collect_with_runner_execution, passed_case_ids
from collect_runner_grounding_execution import node_dockerfile
from produce_actions_handoff_evidence import collect_exact_tests
from publish_actions_handoff import verify_published_runner_index
from runner_grounding_execution import (
    canonical_case_id,
    load_runner_execution,
    reconcile_runner_shards,
    require_runner_binding,
    verify_runner_proof,
)


@pytest.mark.parametrize(("manager", "version", "install"), [
    ("npm", "10.9.2", "npm ci --ignore-scripts"),
    ("pnpm", "10.0.0", "pnpm install --frozen-lockfile --ignore-scripts"),
])
def test_node_dockerfile_grants_sandbox_user_writable_dependency_workspace(manager, version, install):
    recipe = node_dockerfile({
        "node_image": "node@sha256:" + "a" * 64,
        "package_manager": manager,
        "package_manager_version": version,
    }).splitlines()
    workspace = recipe.index("WORKDIR /source")
    owner = recipe.index("RUN chown 65534:65534 /source")
    copy = recipe.index("COPY --chown=65534:65534 source /source/")
    sandbox = recipe.index("USER 65534:65534")
    dependency_install = next(index for index, line in enumerate(recipe) if install in line)
    assert workspace < owner < copy < sandbox < dependency_install
    assert [line for line in recipe[sandbox:] if line.startswith("USER ")] == ["USER 65534:65534"]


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
    (root / "tests").mkdir()
    (root / "tests/test_example.py").write_text("def test_example(): pass\n", encoding="utf-8")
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


def binding_fixture(evidence):
    root, out, receipt, identity, plan, _ = evidence
    head = identity["subject_sha"]
    receipt_bytes = json.dumps(receipt).encode()
    (out / "runner-execution-receipt.json").write_bytes(receipt_bytes)
    context = {"identity": copy.deepcopy(identity), "shards": copy.deepcopy(plan),
               "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest()}
    # Synthetic legacy envelope for the binding unit test; native runner
    # execution is exercised separately by the reporter integration controls.
    junit = out / "pytest-exact-head.xml"
    junit.write_text('<testsuite><testcase classname="tests.test_example"'
                     ' name="test_example"/></testsuite>', encoding="utf-8")
    log = b"tests/test_example.py::test_example PASSED\n"
    (out / "pytest-exact-head.log").write_bytes(log)
    (out / "test-execution-facts.json").write_text(json.dumps({
        "subject_sha": head, "verification": "passed", "execution": {
            "command": "synthetic combined runner", "exit_code": 0,
            "log_sha256": hashlib.sha256(log).hexdigest(),
        },
    }), encoding="utf-8")
    paths = ("second.test.ts", "third.test.mjs")
    cases = (canonical_case_id("vitest", paths[0], paths[0], "same", 1),
             canonical_case_id("node:test", paths[1], "nested", "same", 1))
    report = {"subject_sha": head, "test_decisions": [
        {"path": path, "operation": "modified", "decision": "extend",
         "scenario": "reviewed scenario", "verification": {
             "status": "unknown", "reason": PENDING_REASON}} for path in paths
    ]}
    bindings = {path: [{"case": path + "::" + case, "test_case_id": case}]
                for path, case in zip(paths, cases, strict=True)}
    index = collect_with_runner_execution(junit, head, root=root,
                                          authenticated_runner_context=context)
    return root, out, report, bindings, head, index, context


def test_binder_requires_external_context_and_preserves_reviewed_fields(evidence):
    root, out, report, bindings, head, index, context = binding_fixture(evidence)
    before = copy.deepcopy(report)
    with pytest.raises(ValueError, match="externally authenticated collection context"):
        bind_grounding_execution(root, out, report, bindings, head, index)
    assert not (root / ".audit").exists()
    result = bind_grounding_execution(root, out, report, bindings, head, index,
                                      authenticated_runner_context=context)
    assert report == before
    for actual, original in zip(result["test_decisions"], before["test_decisions"], strict=True):
        proof = actual.pop("verification")
        assert proof["status"] == "passed"
        assert proof["reached_tests"] == [bindings[actual["path"]][0]["case"]]
        artifact = out / proof["evidence_path"]
        raw = artifact.read_bytes()
        assert raw == (root / proof["evidence_path"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == proof["evidence_sha256"]
        assert b"RUNNER_EXECUTION: 17:2:" in raw
        assert ("JUNIT: " + bindings[actual["path"]][0]["test_case_id"]).encode() in raw
        assert ("SOURCE_SHA256: runner-execution-receipt.json " +
                context["receipt_sha256"]).encode() in raw
        assert actual == {k: v for k, v in original.items() if k != "verification"}


@pytest.mark.parametrize("mutation", ["receipt", "receipt-symlink", "run", "attempt",
                                      "head", "plan", "digest", "binding", "omitted"])
def test_binder_blocks_before_writing_any_proof_when_runner_context_fails(evidence, mutation):
    root, out, report, bindings, head, index, context = binding_fixture(evidence)
    receipt = out / "runner-execution-receipt.json"
    if mutation == "receipt":
        receipt.write_bytes(receipt.read_bytes() + b" ")
    elif mutation == "receipt-symlink":
        other = out / "other.json"
        receipt.rename(other)
        receipt.symlink_to(other)
    elif mutation in {"run", "attempt", "head"}:
        field = {"run": "run_id", "attempt": "run_attempt", "head": "subject_sha"}[mutation]
        context["identity"][field] = "stale"
    elif mutation == "plan":
        context["shards"].pop("node")
    elif mutation == "digest":
        context["receipt_sha256"] = "a" * 64
    elif mutation == "binding":
        bindings["third.test.mjs"][0]["case"] += "alias"
    else:
        bindings.pop("third.test.mjs")
    with pytest.raises(ValueError):
        bind_grounding_execution(root, out, report, bindings, head, index,
                                 authenticated_runner_context=context)
    assert not (root / ".audit").exists()
    assert not (out / ".audit").exists()
    assert all(item["verification"]["status"] == "unknown" for item in report["test_decisions"])


@pytest.mark.parametrize("mutation", ["none", "source-marker", "runner-marker", "junit-id",
                                      "duplicate-reached", "duplicate-block", "alias", "wrong-path"])
def test_trusted_proof_revalidation_uses_original_runner_inventory(evidence, mutation):
    root, out, report, bindings, head, index, context = binding_fixture(evidence)
    result = bind_grounding_execution(root, out, report, bindings, head, index,
                                      authenticated_runner_context=context)
    item = result["test_decisions"][0]
    proof = item["verification"]
    raw = (out / proof["evidence_path"]).read_bytes()
    inventory, markers = load_runner_execution(root, out, head, context)
    identity = bindings[item["path"]][0]["test_case_id"]
    reached = proof["reached_tests"][0]
    if mutation == "source-marker":
        raw = raw.replace(context["receipt_sha256"].encode(), b"a" * 64)
    elif mutation == "runner-marker":
        raw += b"RUNNER_EXECUTION: 17:2:fake\n"
    elif mutation == "junit-id":
        raw = raw.replace(("JUNIT: " + identity).encode(), b"JUNIT: unrelated")
    elif mutation == "duplicate-reached":
        proof["reached_tests"].append(reached)
    elif mutation == "duplicate-block":
        raw += (f"REACHED: {reached}\nJUNIT: {identity}\nRESULT: PASSED\n").encode()
    elif mutation == "alias":
        proof["reached_tests"][0] = item["path"] + "::same"
    elif mutation == "wrong-path":
        item["path"] = "first.test.ts"
    if mutation == "none":
        verify_runner_proof(inventory, markers, item, raw)
    else:
        with pytest.raises(ValueError):
            verify_runner_proof(inventory, markers, item, raw)


def test_mixed_index_preserves_raw_identity_without_promoting_ambiguous_occurrences(evidence):
    _, _, _, _, _, index, _ = binding_fixture(evidence)
    passed = passed_case_ids(index)
    assert index["schema_version"] == 2
    assert index["counts"]["passed"] == 5
    assert len(passed) == 3
    assert "tests.test_example::test_example" in passed
    assert canonical_case_id("node:test", "third.test.mjs", "nested", "same", 1) in passed
    assert canonical_case_id("vitest", "second.test.ts", "second.test.ts", "same", 1) in passed
    assert not any("first.test.ts" in identity for identity in passed)


def test_mixed_index_rejects_legacy_merged_alias(evidence):
    root, out, _, _, head, _, context = binding_fixture(evidence)
    junit = out / "pytest-exact-head.xml"
    xml = ET.parse(junit)
    ET.SubElement(xml.getroot(), "testcase", classname="first.test.ts", name="same")
    xml.write(junit, encoding="utf-8")
    assert collect(junit, head)["counts"]["passed"] == 2
    with pytest.raises(ValueError, match="not rewritten runner aliases"):
        collect_with_runner_execution(junit, head, root=root,
                                      authenticated_runner_context=context)


def test_binder_refuses_tampered_index_even_when_original_sources_pass(evidence):
    root, out, report, bindings, head, index, context = binding_fixture(evidence)
    row = next(row for row in index["tests"] if row.get("path") == "first.test.ts")
    row["binding_eligible"] = True
    with pytest.raises(ValueError, match="reconstructed original runner index"):
        bind_grounding_execution(root, out, report, bindings, head, index,
                                 authenticated_runner_context=context)
    assert not (root / ".audit").exists()


@pytest.mark.parametrize("mutation", ["none", "context-missing", "receipt-digest",
                                      "index-eligible", "log-digest", "legacy-index"])
def test_producer_and_publisher_use_the_same_authenticated_index(evidence, mutation):
    root, out, _, _, head, index, context = binding_fixture(evidence)
    if mutation == "context-missing":
        context = None
    elif mutation == "receipt-digest":
        context["receipt_sha256"] = "b" * 64
    elif mutation == "index-eligible":
        next(row for row in index["tests"] if row.get("path") == "first.test.ts")["binding_eligible"] = True
    elif mutation == "log-digest":
        log = out / "pytest-exact-head.log"
        log.write_bytes(log.read_bytes() + b"tampered\n")
    elif mutation == "legacy-index":
        index = collect(out / "pytest-exact-head.xml", head)
    (out / "test-candidate-index.json").write_text(json.dumps(index), encoding="utf-8")
    if mutation == "none":
        passed, reconstructed = collect_exact_tests(out, head, root=root,
                                                    authenticated_runner_context=context)
        assert reconstructed == index
        assert set(passed) == passed_case_ids(index)
        verify_published_runner_index(root, out, head, context)
    else:
        with pytest.raises(ValueError):
            collect_exact_tests(out, head, root=root, authenticated_runner_context=context)
        with pytest.raises(ValueError):
            verify_published_runner_index(root, out, head, context)


def test_vitest_manifest_controls_compose_with_publisher_under_external_context_fixture(evidence):
    """Paired-report integration contract, NOT a real Vitest process or GitHub attestation."""
    from bind_grounding_execution import sha256
    from publish_actions_handoff import revalidate_manifest_grounding
    from validate_codebase_grounding import check_manifest_controls, check_passed_test_evidence

    root, out, receipt, identity, _plan, shard_factory = evidence
    path = "second.test.ts"
    roles = ("positive", "negative", "regression")
    # Reuse the existing original-report fixture; prove composition/identity,
    # not module semantics (the real Node test exercises that independently).
    receipt["shards"][1] = shard_factory("two", path, list(roles))
    (root / path).write_text(
        "import {test, expect} from 'vitest';\n"
        "const pin = (value: string) => value === 'pnpm@10.0.0';\n"
        "test('positive', () => expect(pin('pnpm@10.0.0')).toBe(true));\n"
        "test('negative', () => expect(pin('pnpm@latest')).toBe(false));\n"
        "test('regression', () => expect(pin('pnpm@9.0.0')).toBe(false));\n",
        encoding="utf-8")
    (root / "package.json").write_text('{"packageManager":"pnpm@9.0.0"}', encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "existing manifest and reviewed test")
    base = git(root, "rev-parse", "HEAD")
    (root / "package.json").write_text('{"packageManager":"pnpm@10.0.0"}', encoding="utf-8")
    controls = {role: {"case": path + "::" + canonical_case_id("vitest", path, path, role, 1),
                       "test_case_id": canonical_case_id("vitest", path, path, role, 1)}
                for role in roles}
    report = {"subject_sha": "__MATERIAL_HEAD_SHA__", "base_sha": base, "test_decisions": [
        {"path": "package.json", "operation": "modified", "decision": "covered-by-existing",
         "requirement": "OBL-001", "manifest_test_controls": {"toolchain": controls},
         "verification": {"status": "unknown", "reason": PENDING_REASON}}]}
    bindings = {"package.json": list(controls.values())}
    obligations = {"OBL-001": {role: [controls[role]["test_case_id"]] for role in roles}}
    dossier = root / ".github/handoff-evidence/issue-1/pr-1"
    dossier.mkdir(parents=True)
    (dossier / "codebase-grounding.json").write_text(json.dumps(report), encoding="utf-8")
    subject = {"repository": identity["repository"], "issue_number": 1, "pull_request_number": 1,
               "base_ref": "develop", "head_ref": "fix/example"}
    manifest = {"schema_version": 1, **subject, "work_item_start_sha": base, "review_state": "approved",
                "test_bindings": obligations, "grounding_test_bindings": bindings,
                "artifact_sha256": {"codebase-grounding.json": sha256((dossier / "codebase-grounding.json").read_bytes())}}
    (dossier / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "modified manifest")
    identity["subject_sha"] = git(root, "rev-parse", "HEAD")
    receipt["identity"] = copy.deepcopy(identity)
    root, out, _, _, head, index, context = binding_fixture(evidence)
    (out / "test-candidate-index.json").write_text(json.dumps(index), encoding="utf-8")
    closure = out / ".audit/entregar-issue/requirement-closure.json"
    closure.parent.mkdir(parents=True)
    closure.write_text(json.dumps({"obligations": [{"disposition": "covered", "requirement_ids": ["OBL-001"]}]}),
                       encoding="utf-8")
    cert = {"subject": subject, "scope": {"work_item_start_sha": base}, "artifacts": {"requirement_closure": {
        "name": closure.name, "sha256": sha256(closure.read_bytes())}}}
    report["subject_sha"] = head
    bound = bind_grounding_execution(root, out, report, bindings, head, index,
                                     authenticated_runner_context=context, obligation_bindings=obligations)
    assert set(bound["test_decisions"][0]["verification"]["reached_tests"]) == {
        entry["case"] for entry in controls.values()}
    errors = []
    check_manifest_controls(bound["test_decisions"][0], root, base, head, errors)
    check_passed_test_evidence(bound["test_decisions"][0], root, head, errors)
    assert not errors
    revalidate_manifest_grounding(root, out, cert, head, bound, context)
    with pytest.raises(ValueError):
        revalidate_manifest_grounding(root, out, cert, head, bound, None)
    wrong = copy.deepcopy(bound)
    wrong["test_decisions"][0]["manifest_test_controls"]["toolchain"]["regression"] = controls["positive"]
    with pytest.raises(ValueError):
        revalidate_manifest_grounding(root, out, cert, head, wrong, context)
