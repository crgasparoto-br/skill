"""Fail-closed native evidence gateway; no positive result is an independent review."""
from __future__ import annotations

import hashlib
import importlib
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
native = importlib.import_module("validate_native_actions_evidence")


BASE, HEAD, PREVIEW = "b" * 40, "a" * 40, "c" * 40
BODY = "## Critérios de aceite\n- [ ] Validar contrato\n"


def write(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value) + "\n", encoding="utf-8")


@pytest.fixture
def proof(tmp_path, monkeypatch):
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    event = tmp_path / "event.json"
    write(event, {"repository": {"full_name": "owner/repository"},
                  "pull_request": {"number": 199, "title": "feat #198", "body": "Refs #198",
                                   "head": {"sha": HEAD, "repo": {"full_name": "owner/repository"}},
                                   "base": {"ref": "develop", "sha": BASE},
                                   "merge_commit_sha": PREVIEW}})
    monkeypatch.setattr(native, "read_event", lambda *_: ("owner/repository", 199, 198, HEAD, BASE))
    transport = {"mode": "native-github-audit", "legacy_handoff_required": False}
    monkeypatch.setattr(native, "resolve", lambda *_: transport)
    monkeypatch.setattr(native, "issue_body", lambda *_: BODY)
    monkeypatch.setattr(native, "require_event_merge_preview", lambda *_: PREVIEW)
    monkeypatch.setattr(native, "read_live_pr", lambda *_: {"title": "feat #198", "body": "Refs #198"})
    previews = []
    monkeypatch.setattr(native, "require_equivalent_merge_previews", lambda *args:
                        previews.append(args))
    write(evidence / "audit-transport.json", transport)
    (evidence / "issue-body.md").write_text(BODY, encoding="utf-8")
    write(evidence / "handoff-preflight.json", {
        "identity": {"repository": "owner/repository", "issue_number": 198,
                     "pull_request_number": 199, "material_head_sha": HEAD,
                     "base_sha": BASE, "merge_preview_sha": PREVIEW},
        "base_ref": "develop",
        "source": {"issue_body_sha256": hashlib.sha256(BODY.encode()).hexdigest()}})
    source = json.loads(event.read_text())["pull_request"]
    write(evidence / "certification-event.json", {
        "repository": {"full_name": "owner/repository"},
        "pull_request": {"number": 199, "title": source["title"], "body": source["body"],
                         "head": {"sha": HEAD, "repo": {"full_name": "owner/repository"}},
                         "base": {"ref": "develop", "sha": BASE},
                         "merge_commit_sha": PREVIEW}})
    log = evidence / "pytest-exact-head.log"
    log.write_text("1 passed\n", encoding="utf-8")
    write(evidence / "test-execution-facts.json", {
        "subject_sha": HEAD, "verification": "passed",
        "execution": {"command": "python -m pytest", "exit_code": 0,
                      "log_path": log.name, "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest()}})
    junit = evidence / "pytest-exact-head.xml"
    junit.write_text('<testsuite><testcase classname="tests.unit" name="test_good"/></testsuite>',
                     encoding="utf-8")
    write(evidence / "test-candidate-index.json", native.collect(junit, HEAD))
    return tmp_path, evidence, event, previews


def test_exact_sha_native_proof_does_not_self_approve(proof):
    root, evidence, event, previews = proof
    receipt = native.verify(root, evidence, event, "develop")
    assert receipt["status"] == "verified-technical-evidence"
    assert receipt["material_head_sha"] == HEAD
    assert receipt["test_count"] == 1
    assert receipt["semantic_certification"] == "NOT_ASSERTED"
    assert receipt["independent_review"] == "NOT_ASSERTED"
    assert len(previews) == 1


def test_native_gate_reconstructs_exact_readonly_opt_in_from_git(proof, monkeypatch):
    # Keep the existing synthetic remote identity/evidence fixture. Replace
    # only the mocked transport with the actual trusted Git resolver.
    from resolve_trusted_audit_transport import resolve
    resolver_tests = importlib.import_module("entregar-issue.tests.test_resolve_trusted_audit_transport")

    root, evidence, event, _ = proof
    repo, base = resolver_tests.repository(root, resolver_tests.policy(
        trusted_anchor="pull_request.base.sha",
        technical_audit_evidence="github-evidence-readonly-v1"))
    head = resolver_tests.commit_file(repo, "feature.txt", "new feature\n")

    def rebind(value):
        if isinstance(value, dict):
            return {k: rebind(v) for k, v in value.items()}
        if isinstance(value, list):
            return [rebind(v) for v in value]
        return base if value == BASE else head if value == HEAD else value

    for path in (event, evidence / "certification-event.json",
                 evidence / "handoff-preflight.json", evidence / "test-execution-facts.json"):
        write(path, rebind(json.loads(path.read_text(encoding="utf-8"))))
    write(evidence / "test-candidate-index.json",
          native.collect(evidence / "pytest-exact-head.xml", head))
    monkeypatch.setattr(native, "read_event",
                        lambda *_: ("owner/repository", 199, 198, head, base))
    monkeypatch.setattr(native, "resolve", resolve)
    transport = resolve(repo, "owner/repository", "develop", base, head)
    assert transport["contract"]["technical_audit_evidence"] == "github-evidence-readonly-v1"
    assert "technical_audit_evidence" not in transport
    write(evidence / "audit-transport.json", transport)
    receipt = native.verify(repo, evidence, event, "develop")
    assert receipt["status"] == "verified-technical-evidence"
    assert receipt["material_head_sha"] == head
    assert receipt["base_sha"] == base
    assert receipt["semantic_certification"] == receipt["independent_review"] == "NOT_ASSERTED"

    # Neither an omitted base opt-in nor a self-asserted profile can replace
    # the exact reconstructed transport record.
    altered = json.loads(json.dumps(transport))
    altered["contract"].pop("technical_audit_evidence")
    write(evidence / "audit-transport.json", altered)
    with pytest.raises(ValueError, match="differs from authenticated base contract"):
        native.verify(repo, evidence, event, "develop")
    altered = {**transport, "technical_audit_evidence": "github-evidence-readonly-v1"}
    write(evidence / "audit-transport.json", altered)
    with pytest.raises(ValueError, match="differs from authenticated base contract"):
        native.verify(repo, evidence, event, "develop")


def test_legacy_mode_cannot_claim_native_readiness(proof, monkeypatch):
    root, evidence, event, _ = proof
    monkeypatch.setattr(native, "resolve", lambda *_: {"mode": "certified-handoff"})
    with pytest.raises(ValueError, match="cannot replace required legacy"):
        native.verify(root, evidence, event, "develop")


@pytest.mark.parametrize("name,field,value", [
    ("audit-transport.json", "mode", "certified-handoff"),
    ("handoff-preflight.json", "base_ref", "main"),
    ("test-execution-facts.json", "subject_sha", "f" * 40),
    ("test-candidate-index.json", "requirement_mapping", "APPROVED"),
])
def test_tampered_record_does_not_validate(proof, name, field, value):
    root, evidence, event, _ = proof
    path = evidence / name
    data = json.loads(path.read_text())
    data[field] = value
    write(path, data)
    with pytest.raises(ValueError):
        native.verify(root, evidence, event, "develop")


@pytest.mark.parametrize("name,field,value", [
    ("handoff-preflight.json", "issue_number", 123),
    ("handoff-preflight.json", "material_head_sha", "f" * 40),
    ("handoff-preflight.json", "base_sha", "f" * 40),
    ("handoff-preflight.json", "merge_preview_sha", "f" * 40),
])
def test_tampered_preflight_identity_does_not_validate(proof, name, field, value):
    root, evidence, event, _ = proof
    path = evidence / name
    data = json.loads(path.read_text())
    data["identity"][field] = value
    write(path, data)
    with pytest.raises(ValueError):
        native.verify(root, evidence, event, "develop")


@pytest.mark.parametrize("field", ["repository", "pull_request"])
def test_tampered_recorded_event_does_not_validate(proof, field):
    root, evidence, event, _ = proof
    path = evidence / "certification-event.json"
    data = json.loads(path.read_text())
    data[field] = {"spoof": "malicious"}
    write(path, data)
    with pytest.raises(ValueError):
        native.verify(root, evidence, event, "develop")


def test_changed_live_issue_blocks_old_technical_evidence(proof, monkeypatch):
    root, evidence, event, _ = proof
    monkeypatch.setattr(native, "issue_body", lambda *_: BODY + "modified")
    with pytest.raises(ValueError, match="canonical GitHub issue body"):
        native.verify(root, evidence, event, "develop")


@pytest.mark.parametrize("tamper", ["badlog", "failed", "command", "skipped", "doctype", "xmlchanged"])
def test_invalid_test_or_junit_evidence_is_rejected(proof, tamper):
    root, evidence, event, _ = proof
    facts = evidence / "test-execution-facts.json"
    log = evidence / "pytest-exact-head.log"
    junit = evidence / "pytest-exact-head.xml"
    if tamper == "badlog":
        log.write_text("not the tested output")
    if tamper == "failed":
        data = json.loads(facts.read_text())
        data["execution"]["exit_code"] = 1
        write(facts, data)
    if tamper == "command":
        data = json.loads(facts.read_text())
        data["execution"]["command"] = ""
        write(facts, data)
    if tamper == "skipped":
        junit.write_text('<testsuite><testcase classname="tests.unit" name="test_good"><skipped/></testcase></testsuite>')
    if tamper == "doctype":
        junit.write_text('<!DOCTYPE foo><testsuite><testcase classname="tests.unit" name="test_good"/></testsuite>')
    if tamper == "xmlchanged":
        junit.write_text('<testsuite><testcase classname="tests.unit" name="test_bad"/></testsuite>')
    with pytest.raises(ValueError):
        native.verify(root, evidence, event, "develop")


def test_symlinked_evidence_cannot_be_verified(proof):
    root, evidence, event, _ = proof
    index = evidence / "test-candidate-index.json"
    target = evidence / "payload.json"
    index.rename(target)
    index.symlink_to(target)
    with pytest.raises(ValueError, match="missing"):
        native.verify(root, evidence, event, "develop")

@pytest.mark.parametrize("field", ["title", "body"])
def test_changed_live_pr_identity_blocks_stale_native_evidence(proof, monkeypatch, field):
    root, evidence, event, _ = proof
    payload = {"title": "feat #198", "body": "Refs #198"}
    payload[field] = "modified after CI"
    monkeypatch.setattr(native, "read_live_pr", lambda *_: payload)
    with pytest.raises(ValueError, match="live GitHub PR title/body changed"):
        native.verify(root, evidence, event, "develop")


def test_duplicate_json_fields_are_not_accepted_as_native_evidence(proof):
    root, evidence, event, _ = proof
    path = evidence / "test-execution-facts.json"
    data = path.read_text(encoding="utf-8")
    path.write_text('{"subject_sha":"a","subject_sha":"b","execution":{}}', encoding="utf-8")
    assert data != path.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate native evidence JSON"):
        native.verify(root, evidence, event, "develop")


@pytest.mark.parametrize("passed", [True, False])
def test_main_native_workflow_validator_cli(proof, monkeypatch, capsys, passed):
    root, evidence, event, _ = proof
    for path in (event, evidence / "certification-event.json"):
        value = json.loads(path.read_text(encoding="utf-8"))
        value["pull_request"]["base"]["ref"] = "main"
        write(path, value)
    preflight = evidence / "handoff-preflight.json"
    value = json.loads(preflight.read_text(encoding="utf-8"))
    value["base_ref"] = "main" if passed else "develop"
    write(preflight, value)
    monkeypatch.setattr(sys, "argv", ["validate_native_actions_evidence.py",
                                      "--root", str(root), "--evidence-dir", str(evidence),
                                      "--event", str(event), "--base-ref", "main"])
    assert native.main() == (0 if passed else 2)
    captured = capsys.readouterr()
    if passed:
        receipt = json.loads(captured.out)
        assert receipt["test_count"] == 1
        assert receipt["independent_review"] == receipt["semantic_certification"] == "NOT_ASSERTED"
    else:
        assert "technical preflight identity" in captured.err and not captured.out


def mixed_probe(proof):
    root, evidence, event, _ = proof
    write(evidence / "test-candidate-index.json", {"schema_version": 2})
    write(evidence / "runner-execution-receipt.json", {"schema_version": 1})
    return root, evidence, event


@pytest.mark.parametrize("case,error", [
    ("missing-plan", "installed protected collection caller"),
    ("wrong-caller", "was not downloaded in its protected same-run caller"),
    ("main", "intact native develop collection"),
    ("non-pr", "intact native develop collection"),
    ("missing-context", "protected same-run runner execution context missing"),
])
def test_mixed_native_index_requires_authentic_collection_context(proof, monkeypatch, case, error):
    root, evidence, event = mixed_probe(proof)
    provenance = importlib.import_module("runner_grounding_provenance")
    producer = importlib.import_module("collect_runner_grounding_execution")
    repository, number = "owner/repository", 199
    path = ".github/workflows/handoff.yml"
    policy = None if case == "missing-plan" else {"caller_path": path}
    workflow_ref = f"{repository}/{path}@refs/pull/{number}/merge"
    if case == "wrong-caller":
        workflow_ref = f"{repository}/.github/workflows/other.yml@refs/pull/{number}/merge"
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch" if case == "non-pr" else "pull_request")
    monkeypatch.setenv("GITHUB_WORKFLOW_REF", workflow_ref)
    monkeypatch.setattr(provenance, "protected_runner_policy", lambda *_: policy)
    monkeypatch.setattr(producer, "actions_runner_context", lambda *_: None)

    with pytest.raises(ValueError, match=error):
        native.reconstruct_technical_index(
            evidence, HEAD, root=root, event=event,
            base_ref="main" if case == "main" else "develop",
            repository=repository, number=number, base=BASE,
        )


def test_mixed_native_index_never_downgrades_unexpected_receipt(proof):
    root, evidence, event, _ = proof
    write(evidence / "runner-execution-receipt.json", {"schema_version": 1})
    with pytest.raises(ValueError, match="intact native develop collection"):
        native.reconstruct_technical_index(
            evidence, HEAD, root=root, event=event, base_ref="develop",
            repository="owner/repository", number=199, base=BASE,
        )

