"""Adversarial controls for the runner receipt reconciliation boundary."""
from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import subprocess
from xml.etree import ElementTree as ET
from zipfile import ZipFile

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

def _fixture_git_api(root, path):
    """Mock transport over real temporary Git objects, never mock blob verification."""
    prefix = "/repos/example/consumer/git/"
    if not path.startswith(prefix):
        raise AssertionError(path)
    relative = path[len(prefix):]
    if relative.startswith("commits/"):
        sha = relative.split("/")[-1]
        return {"sha": sha, "tree": {"sha": git(root, "rev-parse", sha + "^{tree}")}}
    if relative.startswith("trees/"):
        sha = relative.split("/")[-1].split("?")[0]
        raw = subprocess.check_output(["git", "ls-tree", "-r", "-t", "-l", "-z", sha], cwd=root)
        rows = []
        for item in raw.rstrip(b"\0").split(b"\0"):
            metadata, name = item.split(b"\t", 1)
            mode, kind, oid, size = metadata.decode().split()
            row = {"path": name.decode(), "mode": mode, "type": kind, "sha": oid}
            if kind == "blob":
                row["size"] = int(size)
            rows.append(row)
        return {"sha": sha, "truncated": False, "tree": rows}
    if relative.startswith("blobs/"):
        sha = relative.split("/")[-1]
        raw = subprocess.check_output(["git", "cat-file", "blob", sha], cwd=root)
        return {"sha": sha, "size": len(raw), "encoding": "base64",
                "content": base64.b64encode(raw).decode()}
    raise AssertionError(path)


def _zip_fixture(directory):
    result = io.BytesIO()
    with ZipFile(result, "w") as archive:
        for file in sorted(directory.rglob("*")):
            if file.is_file():
                archive.writestr(file.relative_to(directory).as_posix(), file.read_bytes())
    return result.getvalue()


def _protected_gate_fixture(evidence):
    from runner_grounding_provenance import COLLECTOR_COMMAND, PRODUCER_COMMAND

    root, out, receipt, identity, plan, _ = evidence
    for shard in receipt["shards"]:
        shard["workspace"] = "/work/repo"
        plan[shard["shard"]]["workspace"] = "/work/repo"
        for key in ("junit", "companion", "log"):
            path = out / shard[key]["path"]
            raw = path.read_bytes().replace(b"/workspace/", b"/work/repo/")
            path.write_bytes(raw)
            shard[key]["sha256"] = hashlib.sha256(raw).hexdigest()
    tooling = "example/tooling"
    pin = identity["tooling_sha"]
    caller_path = ".github/workflows/handoff.yml"
    caller = json.dumps({"jobs": {"collect": {
        "uses": f"{tooling}/.github/workflows/reusable-handoff.yml@{pin}",
        "with": {"tooling-repository": tooling, "test-command": COLLECTOR_COMMAND,
                 "evidence-command": PRODUCER_COMMAND, "install-command": ""},
    }}}).encode()
    policy = {"schema_version": 1, "tooling_repository": tooling, "tooling_sha": pin,
              "caller_path": caller_path, "caller_sha256": hashlib.sha256(caller).hexdigest(),
              "collector_contract": "isolated-native-runner-v1", "shards": plan,
              "runtime": {"node_image": "example/node@sha256:" + "c" * 64,
                          "package_manager": "none", "package_manager_version": "",
                          "environment": {}, "pytest_selectors": ["tests"],
                          "invocations": {key: {"selectors": ["tests"], "partition": None}
                                          for key in plan}}}
    (root / ".github/workflows").mkdir(parents=True)
    (root / caller_path).write_bytes(caller)
    (root / ".github/runner-grounding-policy.json").write_text(json.dumps(policy), encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "protected base policy and reusable caller")
    base = git(root, "rev-parse", "HEAD")
    (root / "third.test.mjs").write_text("// new material fixture\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "material candidate")
    head = git(root, "rev-parse", "HEAD")
    identity["subject_sha"] = head
    receipt["identity"] = copy.deepcopy(identity)
    _, _, _, _, _, index, _ = binding_fixture(evidence)
    (out / "test-candidate-index.json").write_text(json.dumps(index), encoding="utf-8")
    return root, out, receipt, identity, policy, caller_path, base, head


def _gate_api_fixture(root, out, identity, policy, base, head):
    from runner_grounding_provenance import CERTIFICATION_PREDECESSOR_STEPS
    repo, run_id, attempt = identity["repository"], identity["run_id"], identity["run_attempt"]
    run = {"id": run_id, "run_attempt": attempt, "head_sha": head, "event": "pull_request",
           "status": "in_progress", "conclusion": None, "path": policy["caller_path"],
           "repository": {"full_name": repo, "id": 29},
           "pull_requests": [{"number": 1, "base": {"sha": base}, "head": {"sha": head}}],
           "referenced_workflows": [{"path": policy["tooling_repository"] +
                                     "/.github/workflows/reusable-handoff.yml@" + policy["tooling_sha"],
                                     "sha": policy["tooling_sha"]}]}
    common = {"run_id": run_id, "run_attempt": attempt, "head_sha": head}
    upstream = {**common, "id": 31, "name": "collect / Collect exact-SHA technical evidence",
                "status": "completed", "conclusion": "success", "completed_at": "2026-01-01T00:00:01Z",
                "steps": [{"name": name, "status": "completed", "conclusion": "success"}
                          for name in sorted(CERTIFICATION_PREDECESSOR_STEPS)]}
    gate = {**common, "id": 32, "name": "collect / Require certified semantic handoff (exact SHA)",
            "status": "in_progress", "conclusion": None, "started_at": "2026-01-01T00:00:02Z"}
    jobs = {"jobs": [upstream, gate], "total_count": 2}
    raw = _zip_fixture(out)
    name = f"handoff-evidence-1-{head}"
    artifact = {"id": 35, "name": name, "expired": False,
                "workflow_run": {"id": run_id, "head_sha": head, "repository_id": 29,
                                 "head_repository_id": 29},
                "size_in_bytes": len(raw), "digest": "sha256:" + hashlib.sha256(raw).hexdigest()}
    artifacts = {"total_count": 1, "artifacts": [artifact]}
    endpoint = f"/repos/{repo}"
    def api(path):
        if path == f"{endpoint}/actions/runs/{run_id}":
            return run
        if path == f"{endpoint}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100":
            return jobs
        if path == f"{endpoint}/actions/runs/{run_id}/artifacts?name={name}&per_page=100":
            return artifacts
        return _fixture_git_api(root, path)
    def download(path, limit):
        assert path == f"{endpoint}/actions/artifacts/35/zip"
        assert 0 < len(raw) <= limit
        return raw
    return api, download, run, jobs, artifacts, artifact


def skip_node_control(evidence, *, passing_sibling):
    """Mutate both synthetic original reports, preserving exact reporter agreement."""
    _, out, receipt, _, _, _ = evidence
    node = receipt["shards"][-1]
    xml_path, jsonl_path = out / node["junit"]["path"], out / node["companion"]["path"]
    xml = ET.parse(xml_path)
    case = next(xml.iter("testcase"))
    ET.SubElement(case, "skipped")
    row = json.loads(jsonl_path.read_text())
    row["status"] = "skipped"
    rows = [row]
    if passing_sibling:
        sibling_name = "passing sibling"
        ET.SubElement(xml.getroot(), "testcase", {**case.attrib, "name": sibling_name})
        rows.append({**row, "name": sibling_name, "status": "passed"})
    xml.write(xml_path, encoding="utf-8")
    jsonl_path.write_text("".join(json.dumps(item) + "\n" for item in rows))
    for key, path in (("junit", xml_path), ("companion", jsonl_path)):
        node[key]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()


def test_skipped_only_shard_refused_before_binding(evidence):
    skip_node_control(evidence, passing_sibling=False)
    with pytest.raises(ValueError, match="runner shard has no passing original case"):
        binding_fixture(evidence)


@pytest.mark.parametrize("mutation", [
    "none", "wrong-ref", "wrong-job-env", "wrong-attempt", "wrong-base", "missing-upload-id", "wrong-upload-id",
    "wrong-pin", "terminal-run", "upstream-failed", "step-skipped", "job-duplicate",
    "gate-not-live", "chronology", "artifact-foreign", "artifact-digest", "artifact-duplicate", "artifact-id-drift",
    "unbundled-change", "index-tamper", "stale-receipt", "downgrade", "skipped-control", "semantic-blocked",
])
def test_current_certificate_mixed_gate_authenticates_full_original_index(evidence, monkeypatch, mutation):
    import require_actions_handoff_certificate as gate

    root, out, receipt, identity, policy, caller_path, base, head = _protected_gate_fixture(evidence)
    preview = "c" * 40
    event = {"repository": {"full_name": identity["repository"]}, "pull_request": {
        "number": 1, "merge_commit_sha": preview,
        "head": {"sha": head, "repo": {"full_name": identity["repository"]}},
        "base": {"sha": base, "ref": "develop"}}}
    event_path = root.parent / "protected-gate-event.json"
    event_path.write_text(json.dumps(event))
    (out / "handoff-preflight.json").write_text(json.dumps({"identity": {
        "repository": identity["repository"], "pull_request_number": 1, "issue_number": 6,
        "material_head_sha": head, "merge_preview_sha": preview}}))
    (out / "handoff-certification-status.json").write_text(json.dumps({
        "status": "blocked" if mutation == "semantic-blocked" else "certificate-generated",
        "material_head_sha": head, "terminal_ready": False, "certificate_published": False}))
    audit = out / ".audit/entregar-issue"
    audit.mkdir(parents=True)
    (audit / "handoff-ready.json").write_text(json.dumps({
        "schema_version": 2, "status": "ready",
        "identity": {"material_head_sha": head, "merge_preview_sha": preview,
                     "material_merge_preview_sha": preview},
        "subject": {"repository": identity["repository"], "issue_number": 6,
                    "pull_request_number": 1, "base_ref": "develop"},
        "certificate_commit_policy": {"mode": "result-only-child"}}))
    (audit / "requirement-closure.json").write_text(json.dumps({"obligations": []}))
    monkeypatch.delenv("SOLVERIT_REQUIRE_LIVE_MERGE_PREVIEW", raising=False)
    env = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": identity["repository"],
           "GITHUB_EVENT_NAME": "pull_request", "GITHUB_JOB": "certification",
           "GITHUB_RUN_ID": str(identity["run_id"]), "GITHUB_RUN_ATTEMPT": str(identity["run_attempt"]),
           "PREDECESSOR_ARTIFACT_ID": "35",
           "GITHUB_WORKFLOW_REF": f"{identity['repository']}/{caller_path}@refs/pull/1/merge"}
    if mutation == "wrong-ref":
        env["GITHUB_WORKFLOW_REF"] = policy["tooling_repository"] + "/.github/workflows/reusable-handoff.yml@refs/heads/main"
    elif mutation == "wrong-job-env":
        env["GITHUB_JOB"] = "evidence"
    elif mutation == "missing-upload-id":
        env.pop("PREDECESSOR_ARTIFACT_ID")
        monkeypatch.delenv("PREDECESSOR_ARTIFACT_ID", raising=False)
    elif mutation == "wrong-upload-id":
        env["PREDECESSOR_ARTIFACT_ID"] = "36"
    elif mutation == "index-tamper":
        path = out / "test-candidate-index.json"
        value = json.loads(path.read_text())
        value["tests"][0]["binding_eligible"] = not value["tests"][0]["binding_eligible"]
        path.write_text(json.dumps(value))
    elif mutation == "stale-receipt":
        receipt["identity"]["run_attempt"] = 1
        (out / "runner-execution-receipt.json").write_text(json.dumps(receipt))
    elif mutation == "skipped-control":
        skip_node_control(evidence, passing_sibling=True)
        _, _, _, _, _, index, _ = binding_fixture(evidence)
        assert index["counts"]["skipped"] == 1
        node_cases = {row["id"]: row for row in index["tests"] if row.get("runner") == "node:test"}
        skipped_id = canonical_case_id("node:test", "third.test.mjs", "nested", "same", 1)
        sibling_id = canonical_case_id("node:test", "third.test.mjs", "nested", "passing sibling", 1)
        assert node_cases[skipped_id]["status"] == "skipped"
        assert node_cases[skipped_id]["binding_eligible"] is False
        assert node_cases[sibling_id]["status"] == "passed"
        assert node_cases[sibling_id]["binding_eligible"] is True
        (out / "test-candidate-index.json").write_text(json.dumps(index))
    elif mutation == "downgrade":
        (out / "runner-execution-receipt.json").unlink()
        (out / "test-candidate-index.json").write_text(json.dumps(collect(out / "pytest-exact-head.xml", head)))
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    api, download, run, jobs, artifacts, artifact = _gate_api_fixture(root, out, identity, policy, base, head)
    if mutation == "wrong-attempt":
        run["run_attempt"] = 1
    elif mutation == "wrong-base":
        run["pull_requests"][0]["base"]["sha"] = "a" * 40
    elif mutation == "wrong-pin":
        run["referenced_workflows"][0]["sha"] = "a" * 40
    elif mutation == "terminal-run":
        run.update(status="completed", conclusion="success")
    elif mutation == "upstream-failed":
        jobs["jobs"][0]["conclusion"] = "failure"
    elif mutation == "step-skipped":
        jobs["jobs"][0]["steps"][0]["conclusion"] = "skipped"
    elif mutation == "job-duplicate":
        jobs["jobs"].append(copy.deepcopy(jobs["jobs"][0]))
        jobs["total_count"] = 3
    elif mutation == "gate-not-live":
        jobs["jobs"][1].update(status="completed", conclusion="success")
    elif mutation == "chronology":
        jobs["jobs"][0]["completed_at"] = "2026-01-01T00:00:03Z"
    elif mutation == "artifact-foreign":
        artifact["workflow_run"]["head_repository_id"] = 999
    elif mutation == "artifact-digest":
        artifact["digest"] = "sha256:" + "a" * 64
    elif mutation == "artifact-id-drift":
        artifact["id"] = 36
    elif mutation == "artifact-duplicate":
        artifacts["artifacts"].append(copy.deepcopy(artifact))
        artifacts["total_count"] = 2
    elif mutation == "unbundled-change":
        (out / "pytest-exact-head.log").write_bytes(b"foreign bytes")
    monkeypatch.setattr(gate, "trusted_runner_api", api)
    monkeypatch.setattr(gate, "trusted_runner_download", download)
    if mutation == "none":
        gate.verify(out, event_path, "develop", root=root)
    elif mutation == "skipped-control":
        with pytest.raises(ValueError, match="mixed runner certificate has failed, errored or skipped original controls"):
            gate.verify(out, event_path, "develop", root=root)
    else:
        with pytest.raises(ValueError):
            gate.verify(out, event_path, "develop", root=root)
    # Test only trust and index binding; no actual API/run, certificate or write.
    assert not (root / ".audit").exists()
