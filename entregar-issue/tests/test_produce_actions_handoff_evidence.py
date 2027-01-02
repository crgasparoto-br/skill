"""GitHub Actions reviewed-evidence producer: provenance, fail-closed, exact SHA."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("produce_actions_handoff_evidence",
                                               SCRIPTS / "produce_actions_handoff_evidence.py")
assert spec and spec.loader
producer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(producer)


def put(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj), encoding="utf-8")


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                          text=True, check=True).stdout.strip()


def fixture(tmp_path: Path, *, dossier=True, skipped=False, location="legacy", baseline_files=None):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-b", "develop")
    git(root, "config", "user.email", "ci@example.invalid")
    git(root, "config", "user.name", "CI Test")
    (root / "README.md").write_text("baseline\n")
    for name, content in (baseline_files or {}).items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    git(root, "add", ".")
    git(root, "commit", "-m", "baseline")
    start = git(root, "rev-parse", "HEAD")

    source = root / ".github" / "handoff-evidence" / "issue-112"
    if dossier:
        source.mkdir(parents=True)
        reviewed = {
            "schema_version": 1,
            "obligations": {"c" * 64: {
                "disposition": "covered", "requirement_ids": ["REQ-1"],
                "inventory_ids": [], "assertion_ids": [],
                "scope_decision": None, "rationale": "Inspected positive and negative behavior.",
            }},
            "controls": {"pass_c": {"status": "passed"}},
        }
        put(source / "reviewed-closure.json", reviewed)
        hashes = {"reviewed-closure.json": hashlib.sha256(
            (source / "reviewed-closure.json").read_bytes()).hexdigest()}
        put(source / "manifest.json", {
            "schema_version": 1, "repository": "team/skill", "issue_number": 112,
            "pull_request_number": 113, "base_ref": "develop",
            "head_ref": "feat/112-producer", "work_item_start_sha": start,
            "evidence_profile": "light", "audit_history": "verified-no-rejection",
            "risk_justification": "Reviewed delivery impacts and assessed its evidence profile.",
            "audit_history_evidence": "Reviewed the issue and PR audit history as of this delivery.",
            "artifact_sha256": hashes,
            "test_bindings": {"REQ-1": {
                "positive": ["suite::positive"], "negative": ["suite::negative"],
                "regression": ["suite::regression"],
            }},
        })
    if dossier and location in {"scoped", "wrong-scoped", "linked-scoped"}:
        current = source / "pr-113"
        if location == "linked-scoped":
            current.symlink_to(".", target_is_directory=True)
        else:
            current.mkdir()
            for name in ("manifest.json", "reviewed-closure.json"):
                shutil.copyfile(source / name, current / name)
            if location == "wrong-scoped":
                wrong = json.loads((current / "manifest.json").read_text())
                put(current / "manifest.json", {**wrong, "pull_request_number": 114})
    if dossier and location in {"scoped", "historical-only"}:
        historical = json.loads((source / "manifest.json").read_text())
        put(source / "manifest.json", {**historical, "pull_request_number": 100,
                                      "head_ref": "feat/historical"})
    change = root / "docs" / "change.md"
    change.parent.mkdir()
    change.write_text("Changed contract text\n")
    git(root, "add", ".")
    git(root, "commit", "-m", "material candidate")
    head = git(root, "rev-parse", "HEAD")
    out = tmp_path / "out"
    audit = out / ".audit" / "entregar-issue"
    audit.mkdir(parents=True)
    put(audit / "requirement-closure.json", {
        "schema_version": 3, "specification_snapshot": {},
        "primary_issue_source_id": "SRC-ISSUE-112",
        "source_coverage": [],
        "obligations": [{"id": "OBL-001", "candidate_key": "c" * 64,
                         "source_text": "Must have positive and negative controls.",
                         "disposition": "pending", "requirement_ids": [],
                         "inventory_ids": [], "assertion_ids": [],
                         "scope_decision": None, "rationale": ""}],
        "pass_c": {"status": "pending"},
    })
    ev = tmp_path / "event.json"
    put(ev, {"repository": {"full_name": "team/skill"}, "pull_request": {
        "number": 113, "title": "feat: policy (#112)", "body": "",
        "head": {"ref": "feat/112-producer", "sha": head,
                 "repo": {"full_name": "team/skill"}},
        "base": {"ref": "develop", "sha": start},
    }})
    put(out / "handoff-preflight.json", {"identity": {
        "repository": "team/skill", "issue_number": 112, "pull_request_number": 113,
        "material_head_sha": head, "base_sha": start,
    }})
    canonical_issue_body = "After technical handoff, an independent auditor must approve the exact SHA.\n"
    (out / "issue-body.md").write_text(canonical_issue_body, encoding="utf-8")
    preflight = json.loads((out / "handoff-preflight.json").read_text(encoding="utf-8"))
    preflight["source"] = {
        "issue_body_sha256": hashlib.sha256(canonical_issue_body.encode("utf-8")).hexdigest(),
        "uri": "https://github.com/team/skill/issues/112",
        "issue_state": "open",
    }
    put(out / "handoff-preflight.json", preflight)
    log = b"3 passed\n"
    junit = (b"<testsuite><testcase classname='suite' name='positive'>"
             + (b"<skipped/>" if skipped else b"")
             + b"</testcase><testcase classname='suite' name='negative'/>"
             + b"<testcase classname='suite' name='regression'/></testsuite>")
    (out / "pytest-exact-head.log").write_bytes(log)
    (out / "pytest-exact-head.xml").write_bytes(junit)
    put(out / "test-execution-facts.json", {
        "subject_sha": head, "execution": {"exit_code": 0,
                                          "log_sha256": hashlib.sha256(log).hexdigest()},
    })
    index_spec = importlib.util.spec_from_file_location(
        "build_test_candidate_index", SCRIPTS / "build_test_candidate_index.py"
    )
    assert index_spec and index_spec.loader
    indexer = importlib.util.module_from_spec(index_spec)
    index_spec.loader.exec_module(indexer)
    put(out / "test-candidate-index.json",
        indexer.collect(out / "pytest-exact-head.xml", head))
    return root, out, ev, source, head


def test_stages_reviewed_light_bundle_without_declaring_certificate(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    root, out, event, _, head = fixture(tmp_path)
    producer.produce(root, out, event, "develop")
    result = json.loads((out / "certification-inputs.json").read_text())
    assert result["subject_sha"] == head
    assert result["evidence_profile"] == "light"
    assert json.loads((out / "handoff-producer-status.json").read_text())["status"] == \
        "staged-for-independent-validation"
    assert json.loads((out / ".audit/entregar-issue/requirement-closure.json").read_text())[
        "obligations"][0]["disposition"] == "covered"
    assert not (out / ".audit/entregar-issue/handoff-ready.json").exists()


def test_scoped_dossier_preserves_historical_legacy_and_reports_selected_path(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    root, out, event, legacy, head = fixture(tmp_path, location="scoped")
    original = (legacy / "manifest.json").read_bytes()
    producer.produce(root, out, event, "develop")
    scoped = ".github/handoff-evidence/issue-112/pr-113"
    assert json.loads((out / "evidence-review-worklist.json").read_text())["reviewed_dossier_path"] == scoped
    assert json.loads((out / "handoff-producer-status.json").read_text())["source"] == scoped
    assert json.loads((out / "certification-inputs.json").read_text())["subject_sha"] == head
    assert (legacy / "manifest.json").read_bytes() == original
    assert not (out / ".audit/entregar-issue/handoff-ready.json").exists()


def test_foreign_legacy_reports_missing_current_dossier(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    root, out, event, legacy, _ = fixture(tmp_path, location="historical-only")
    original = (legacy / "manifest.json").read_bytes()
    with pytest.raises(producer.MissingReviewedEvidenceError, match="pr-113"):
        producer.produce(root, out, event, "develop")
    worklist = json.loads((out / "evidence-review-worklist.json").read_text())
    assert worklist["reviewed_dossier_path"].endswith("issue-112/pr-113")
    assert (legacy / "manifest.json").read_bytes() == original
    assert not (out / "certification-inputs.json").exists()


@pytest.mark.parametrize(("location", "expected"), [
    ("wrong-scoped", "targets a different PR"),
    ("linked-scoped", "unsafe reviewed dossier directory"),
])
def test_invalid_scoped_dossier_does_not_fallback_to_matching_legacy(tmp_path, monkeypatch, location, expected):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    root, out, event, _, _ = fixture(tmp_path, location=location)
    with pytest.raises(ValueError, match=expected):
        producer.produce(root, out, event, "develop")
    assert not (out / "certification-inputs.json").exists()


@pytest.mark.parametrize(("location", "failure"), [
    pytest.param("scoped", None, id="current-dossier"),
    pytest.param("wrong-scoped", "targets a different PR", id="reject-foreign-scoped-dossier"),
    pytest.param("historical-only", "pr-113", id="preserve-legacy-and-report-missing"),
])
def test_dossier_collection_preserves_policy_and_consumer_boundary(tmp_path, monkeypatch, location, failure):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    sentinel_files = {
        ".github/workflows/fixture.yml": b"name: synthetic workflow fixture\n",
        ".github/session-review-policy.json": b'{"synthetic": true}\n',
        "config/consumer-pin.fixture": b"synthetic consumer pin\n",
    }
    root, out, event, legacy, head = fixture(tmp_path, location=location, baseline_files=sentinel_files)
    paths = [*sentinel_files, (legacy / "manifest.json").relative_to(root).as_posix()]
    before = {name: (root / name).read_bytes() for name in paths}
    if failure is None:
        producer.produce(root, out, event, "develop")
        assert json.loads((out / "certification-inputs.json").read_text())["subject_sha"] == head
    else:
        expected = producer.MissingReviewedEvidenceError if location == "historical-only" else ValueError
        with pytest.raises(expected, match=failure):
            producer.produce(root, out, event, "develop")
        assert not (out / "certification-inputs.json").exists()
    assert git(root, "rev-parse", "HEAD") == head
    assert git(root, "status", "--porcelain") == ""
    assert {name: (root / name).read_bytes() for name in paths} == before
    assert not (out / ".audit/entregar-issue/handoff-ready.json").exists()


def test_missing_reviewed_evidence_is_blocked_with_candidate_inventory(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    root, out, event, _, _ = fixture(tmp_path, dossier=False)
    with pytest.raises(ValueError, match="reviewed semantic evidence not supplied"):
        producer.produce(root, out, event, "develop")
    inventory = json.loads((out / "semantic-evidence-candidates.json").read_text())
    assert inventory["mapping"] == "UNKNOWN"
    assert inventory["obligations"][0]["candidate_key"] == "c" * 64
    assert not (out / "certification-inputs.json").exists()


def test_missing_review_is_factual_collection_success_not_certification(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    root, out, event, _, head = fixture(tmp_path, dossier=False)
    monkeypatch.setattr(sys, "argv", [
        "producer", "--root", str(root), "--out", str(out),
        "--event", str(event), "--base-ref", "develop",
    ])
    assert producer.main() == 0
    receipt = json.loads((out / "handoff-producer-status.json").read_text())
    worklist = json.loads((out / "evidence-review-worklist.json").read_text())
    assert receipt["status"] == "awaiting-reviewed-evidence"
    assert worklist["subject_sha"] == head
    assert worklist["semantic_control_mapping"] == "UNKNOWN"
    assert worklist["pending_obligations"][0]["disposition"] == "pending-review"
    delta = json.loads((out / "material-change-index.json").read_text())
    assert delta["subject_sha"] == head
    assert "docs/change.md" in delta["changed_paths"]
    assert delta["semantic_test_impact"] == "UNKNOWN"
    assert not (out / "certification-inputs.json").exists()


def test_invalid_reviewed_inputs_fail_collection_not_just_certification(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    root, out, event, source, _ = fixture(tmp_path)
    put(source / "reviewed-closure.json", {"schema_version": 1})
    monkeypatch.setattr(sys, "argv", [
        "producer", "--root", str(root), "--out", str(out),
        "--event", str(event), "--base-ref", "develop",
    ])
    assert producer.main() == 2
    assert json.loads((out / "handoff-producer-status.json").read_text())[
        "status"] == "blocked-invalid-input"


def test_draft_code_growth_is_measured_by_official_exact_diff(tmp_path):
    root, out, _, source, head = fixture(tmp_path)
    report = producer.stage_draft_code_growth(root, out, source, head)
    assert report["status"] == "passed"
    assert report["exit_code"] == 0
    actual = json.loads(
        (out / ".audit/entregar-issue/code-growth.json").read_text())
    assert actual["control_id"] == "CODE-GROWTH-001"
    assert actual["subject_sha"] == head
    assert actual["comparison_base_sha"] == json.loads((source / "manifest.json").read_text())["work_item_start_sha"]
    manifest = json.loads((source / "manifest.json").read_text())
    manifest["work_item_start_sha"] = "fake"
    put(source / "manifest.json", manifest)
    with pytest.raises(ValueError, match="valid work-item start"):
        producer.stage_draft_code_growth(root, out, source, head)


def test_incomplete_review_validates_keys_without_claiming_approval(tmp_path):
    _, out, _, source, _ = fixture(tmp_path)
    starter = json.loads(
        (out / ".audit/entregar-issue/requirement-closure.json").read_text())
    manifest = json.loads((source / "manifest.json").read_text())
    manifest.update(review_state="incomplete", artifact_sha256={}, test_bindings={})
    put(source / "manifest.json", manifest)
    record = json.loads((source / "reviewed-closure.json").read_text())
    record["obligations"]["c" * 64]["disposition"] = "pending"
    put(source / "reviewed-closure.json", record)
    result = producer.validate_incomplete_review(source, starter)
    assert result["pending_obligations"] == 1
    assert result["canonical_candidate_keys_verified"] is True
    record["obligations"]["c" * 64]["disposition"] = "covered"
    put(source / "reviewed-closure.json", record)
    with pytest.raises(ValueError, match="draft test bindings require exact-head"):
        producer.validate_incomplete_review(source, starter)
    record["obligations"] = {"d" * 64: record["obligations"].pop("c" * 64)}
    put(source / "reviewed-closure.json", record)
    with pytest.raises(ValueError, match="differs from canonical"):
        producer.validate_incomplete_review(source, starter)



def test_progressive_review_requires_passing_exact_head_controls(tmp_path):
    _, out, _, source, _ = fixture(tmp_path)
    starter = json.loads((out / ".audit/entregar-issue/requirement-closure.json").read_text())
    manifest = json.loads((source / "manifest.json").read_text())
    manifest.update(review_state="incomplete", artifact_sha256={})
    put(source / "manifest.json", manifest)
    tests = {"suite::positive": "passed", "suite::negative": "passed",
             "suite::regression": "passed"}
    result = producer.validate_incomplete_review(source, starter, tests)
    assert result["provisional_obligations"] == 1
    assert result["pending_obligations"] == 0
    assert result["semantic_certification"] == "NOT_ASSERTED"
    with pytest.raises(ValueError, match="nonpassing negative"):
        producer.validate_incomplete_review(source, starter, {
            **tests, "suite::negative": "skipped"})
    with pytest.raises(ValueError, match="reviewed artifact hashes"):
        manifest["artifact_sha256"] = {"reviewed-closure.json": "f" * 64}
        put(source / "manifest.json", manifest)
        producer.validate_incomplete_review(source, starter, tests)



def test_draft_inventory_identifies_exact_missing_reports_and_controls(tmp_path):
    root, out, _, source, head = fixture(tmp_path)
    manifest = json.loads((source / "manifest.json").read_text())
    manifest.update(review_state="incomplete", artifact_sha256={},
                    evidence_profile="critical", audit_history="previous-rejection")
    put(source / "manifest.json", manifest)
    draft = json.loads((source / "reviewed-closure.json").read_text())
    draft["controls"]["pass_c"] = {"status": "pending"}
    put(source / "reviewed-closure.json", draft)
    starter = json.loads((out / ".audit/entregar-issue/requirement-closure.json").read_text())
    tests = {"suite::positive": "passed", "suite::negative": "passed",
             "suite::regression": "passed"}

    producer.stage_draft_review(root, out, source, starter, tests, head, head)

    inventory = json.loads((out / "reviewed-dossier-inventory.json").read_text())
    required = {"reviewed-closure.json", "requirement-attack-matrix.json",
                "risk-saturation.json", "inherited-controls.json",
                "audit-remediation.json", "audit-source-result.json",
                "learning-closure.json", "audit-escape-closure.json",
                "previous-audit-escape-closure.json"}
    assert set(inventory["required_reports"]) == required
    assert set(inventory["missing_reports"]) == required - {"reviewed-closure.json"}
    assert set(inventory["unhashed_reports"]) == required
    assert inventory["pending_review_controls"] == ["pass_c"]
    assert inventory["semantic_certification"] == "NOT_ASSERTED"
    assert inventory["subject_sha"] == head
    assert not (out / "certification-inputs.json").exists()



def test_deferred_obligation_cannot_claim_certification_without_partial_handoff():
    obligation = {"id": "OBL-044", "disposition": "deferred",
                  "rationale": "Independent review occurs after certified handoff.",
                  "scope_decision": {"decision_source_id": "SRC-ISSUE-112",
                                     "decision_source_sha256": "a" * 64,
                                     "decision_locator": "OBL-044 canonical contract",
                                     "target_issue": 120,
                                     "parent_issue_must_remain_open": True}}
    closure = {"obligations": [obligation], "source_coverage": [{
        "source_id": "SRC-ISSUE-112", "source_sha256": "a" * 64}]}
    with pytest.raises(producer.MissingReviewedEvidenceError,
                       match="deferred obligations need verified partial handoff"):
        producer.require_complete_semantic_review(closure)
    obligation["disposition"] = "pending"
    with pytest.raises(producer.MissingReviewedEvidenceError,
                       match="closure incomplete"):
        producer.require_complete_semantic_review(closure)


def test_phase_deferred_requires_canonical_open_parent_and_locator():
    body = "After technical handoff, an independent auditor approves the exact SHA."
    phase_decision = {
        "decision_source_id": "SRC-ISSUE-112",
        "decision_source_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "decision_locator": body,
        "target_issue": 112,
        "parent_issue_must_remain_open": True,
    }
    obligation = {
        "id": "OBL-040", "disposition": "deferred",
        "source_text": body,
        "scope_decision": phase_decision,
        "rationale": "Independent read-only audit must occur after certified preparation.",
    }
    closure = {"primary_issue_source_id": "SRC-ISSUE-112",
               "obligations": [{"id": "OBL-001", "disposition": "covered"},
                               obligation]}
    kwargs = {"issue_number": 112, "canonical_issue_body": body,
              "parent_issue_open": True}
    assert producer.require_complete_semantic_review(closure, **kwargs) == ["OBL-040"]
    for name, wrong in (
        ("target_issue", 113), ("decision_source_sha256", "a" * 64),
        ("decision_locator", "not in canonical source"),
        ("parent_issue_must_remain_open", False),
    ):
        invalid = dict(phase_decision)
        invalid[name] = wrong
        obligation["scope_decision"] = invalid
        with pytest.raises(producer.MissingReviewedEvidenceError, match="canonical phase decision"):
            producer.require_complete_semantic_review(closure, **kwargs)
    obligation["scope_decision"] = phase_decision
    with pytest.raises(producer.MissingReviewedEvidenceError, match="open parent"):
        producer.require_complete_semantic_review(closure, **{**kwargs, "parent_issue_open": False})
    obligation["disposition"] = "pending"
    with pytest.raises(producer.MissingReviewedEvidenceError, match="closure incomplete"):
        producer.require_complete_semantic_review(closure, **kwargs)



def test_mixed_deferred_requires_pre_handoff_evidence_and_exact_junit():
    body = "Documentation and CI are consistent at final SHA; independent approval follows handoff."
    locator = "independent approval follows handoff."
    decision = {
        "decision_source_id": "SRC-ISSUE-112",
        "decision_source_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "decision_locator": locator, "target_issue": 112,
        "parent_issue_must_remain_open": True,
    }
    obligation = {
        "id": "OBL-044", "disposition": "deferred", "source_text": "- [ ] " + body,
        "requirement_ids": ["REQ-112-044"],
        "rationale": "Independent approval must occur after the certified handoff.",
        "scope_decision": decision,
    }
    closure = {"primary_issue_source_id": "SRC-ISSUE-112", "obligations": [obligation]}
    kwargs = {"issue_number": 112, "canonical_issue_body": body, "parent_issue_open": True}
    with pytest.raises(producer.MissingReviewedEvidenceError, match="canonical phase decision"):
        producer.require_complete_semantic_review(closure, **kwargs)
    decision["pre_handoff_coverage"] = {
        "covered_text": "Documentation and CI are consistent at final SHA",
        "rationale": "The full pre-handoff clause must be evidenced on the final material SHA.",
    }
    assert producer.require_complete_semantic_review(closure, **kwargs) == ["OBL-044"]
    bindings = {"REQ-112-044": {
        "positive": ["suite::positive"], "negative": ["suite::negative"],
        "regression": ["suite::regression"],
    }}
    tests = dict.fromkeys(["suite::positive", "suite::negative", "suite::regression"], "passed")
    producer.validate_test_bindings(bindings, closure, tests)
    with pytest.raises(ValueError, match="account for every covered"):
        producer.validate_test_bindings({}, closure, tests)
    with pytest.raises(ValueError, match="nonpassing negative"):
        producer.validate_test_bindings(bindings, closure, {**tests, "suite::negative": "skipped"})
    decision["pre_handoff_coverage"]["covered_text"] = "Only documentation is consistent"
    with pytest.raises(producer.MissingReviewedEvidenceError, match="canonical phase decision"):
        producer.require_complete_semantic_review(closure, **kwargs)


def test_incomplete_review_manifest_is_not_mistaken_for_certified_evidence(tmp_path, monkeypatch):
    root, _, event, source, head = fixture(tmp_path)
    manifest = json.loads((source / "manifest.json").read_text())
    manifest["review_state"] = "incomplete"
    put(source / "manifest.json", manifest)
    # The material source is committed in CI. Isolate review-state semantics here.
    actual_git = producer.git
    monkeypatch.setattr(producer, "git",
                        lambda path, *args: "" if args[:2] == ("status", "--porcelain")
                        else actual_git(path, *args))
    target = {"repository": "team/skill", "issue_number": 112,
              "pull_request_number": 113, "base_ref": "develop", "head_sha": head}
    with pytest.raises(producer.MissingReviewedEvidenceError, match="explicitly incomplete"):
        producer.load_reviewed_manifest(root, source, event, target)
    manifest["review_state"] = "invalid-approval"
    put(source / "manifest.json", manifest)
    with pytest.raises(ValueError, match="unrecognized reviewed evidence state"):
        producer.load_reviewed_manifest(root, source, event, target)


def test_skipped_test_is_not_a_control(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    root, out, event, _, _ = fixture(tmp_path, skipped=True)
    with pytest.raises(ValueError, match="nonpassing positive"):
        producer.produce(root, out, event, "develop")
    assert not (out / "certification-inputs.json").exists()


def test_tampered_reviewed_digest_fails_closed(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    root, out, event, source, _ = fixture(tmp_path)
    put(source / "reviewed-closure.json", {"schema_version": 1})
    with pytest.raises(ValueError, match="clean material HEAD"):
        producer.produce(root, out, event, "develop")


def test_verified_source_also_checks_declared_digest(tmp_path):
    root, _, _, source, _ = fixture(tmp_path)
    manifest = json.loads((source / "manifest.json").read_text())
    put(source / "reviewed-closure.json", {"schema_version": 1})
    with pytest.raises(ValueError, match="digest mismatch"):
        producer.verified_source(root, source, "reviewed-closure.json", manifest["artifact_sha256"])


def test_tampered_runner_provenance_is_rejected(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    root, out, event, _, _ = fixture(tmp_path)
    (out / "pytest-exact-head.log").write_bytes(b"fake passing text")
    with pytest.raises(ValueError, match="attestation failed"):
        producer.produce(root, out, event, "develop")


def test_forged_candidate_index_is_rejected(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    root, out, event, _, _ = fixture(tmp_path)
    index_file = out / "test-candidate-index.json"
    index = json.loads(index_file.read_text())
    index["tests"][0]["status"] = "passed" if index["tests"][0]["status"] != "passed" else "skipped"
    put(index_file, index)
    with pytest.raises(ValueError, match="differs from exact-head JUnit"):
        producer.produce(root, out, event, "develop")


def test_immutable_obligation_identity_cannot_be_rewritten():
    starter = {"schema_version": 3, "specification_snapshot": {},
               "primary_issue_source_id": "SRC-ISSUE",
               "source_coverage": [], "obligations": [
                   {"id": "OBL-001", "candidate_key": "c" * 64, "disposition": "pending"}],
               "pass_c": {}}
    with pytest.raises(ValueError, match="inventory incomplete"):
        producer.merge_closure(starter, {"schema_version": 1, "obligations": {}, "controls": {"pass_c": {}}})
    with pytest.raises(ValueError, match="fields invalid"):
        producer.merge_closure(starter, {"schema_version": 1, "obligations": {
            "c" * 64: {"id": "OBL-999"}}, "controls": {"pass_c": {}}})


def test_identity_substitution_is_scoped_to_identity_fields():
    assert producer.bind_identity({"head_sha": "__MATERIAL_HEAD_SHA__",
                                   "candidate_head_sha": "__MATERIAL_HEAD_SHA__",
                                   "revalidated_head_sha": "__MATERIAL_HEAD_SHA__",
                                   "historical_head_sha": "c" * 40,
                                   "nested": [{"base_sha": "__WORK_ITEM_START_SHA__"}]},
                                  "a" * 40, "b" * 40) == {
        "head_sha": "a" * 40, "candidate_head_sha": "a" * 40,
        "revalidated_head_sha": "a" * 40, "historical_head_sha": "c" * 40,
        "nested": [{"base_sha": "b" * 40}]}
    for field in ("control_evidence", "historical_head_sha", "audited_head_sha", "evidence_sha256"):
        with pytest.raises(ValueError, match="outside a declared identity"):
            producer.bind_identity({field: "__MATERIAL_HEAD_SHA__"}, "a" * 40, "b" * 40)


@pytest.mark.parametrize("reviewed_binding", [True, False], ids=["reviewed", "missing-binding"])
def test_producer_binds_grounding_from_committed_review_and_real_run(tmp_path, monkeypatch, reviewed_binding):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    from types import SimpleNamespace

    from build_test_candidate_index import collect
    from prepare_actions_handoff import record_tests

    root, out, event, source, _ = fixture(tmp_path)
    path = "tests/test_controls.py"
    (root / "tests").mkdir()
    (root / path).write_text(
        "def test_positive():\n    assert 2 + 2 == 4\n"
        "def test_negative():\n    assert 2 + 2 != 5\n"
        "def test_regression():\n    assert 1 + 1 == 2\n")
    grounding = {"head_sha": "__MATERIAL_HEAD_SHA__", "test_decisions": [
        {"path": path, "operation": "added", "decision": "create",
         "verification": {"status": "unknown", "reason": "awaiting-exact-SHA-JUnit"}}]}
    put(source / "codebase-grounding.json", grounding)
    manifest = json.loads((source / "manifest.json").read_text())
    manifest["artifact_sha256"]["codebase-grounding.json"] = producer.digest((source / "codebase-grounding.json").read_bytes())
    manifest["test_bindings"]["REQ-1"] = {
        kind: [f"tests.test_controls::test_{kind}"] for kind in ("positive", "negative", "regression")}
    if reviewed_binding:
        manifest["grounding_test_bindings"] = {path: [
            {"case": path + "::test_positive", "test_case_id": "tests.test_controls::test_positive"}]}
    put(source / "manifest.json", manifest)
    git(root, "add", ".")
    git(root, "commit", "-m", "reviewed pending execution binding")
    head = git(root, "rev-parse", "HEAD")
    payload = json.loads(event.read_text())
    payload["pull_request"]["head"]["sha"] = head
    put(event, payload)
    preflight = json.loads((out / "handoff-preflight.json").read_text())
    preflight["identity"]["material_head_sha"] = head
    put(out / "handoff-preflight.json", preflight)
    junit = out / "pytest-exact-head.xml"
    result = subprocess.run([sys.executable, "-m", "pytest", "-vv", "--color=no", f"--junitxml={junit}"],
                            cwd=root, capture_output=True, check=False, timeout=20)
    assert result.returncode == 0, result.stdout.decode()
    (out / "pytest-exact-head.log").write_bytes(result.stdout + result.stderr)
    record_tests(SimpleNamespace(root=root, out=out, exit_code=result.returncode,
                                 test_command=f"python -m pytest -vv --color=no --junitxml={junit}"))
    put(out / "test-candidate-index.json", collect(junit, head))
    if not reviewed_binding:
        with pytest.raises(ValueError, match="exactly the pending"):
            producer.produce(root, out, event, "develop")
        assert not (out / "certification-inputs.json").exists()
        return
    producer.produce(root, out, event, "develop")
    staged = json.loads((out / ".audit/entregar-issue/codebase-grounding.json").read_text())
    proof = staged["test_decisions"][0]["verification"]
    assert proof["status"] == "passed" and proof["subject_sha"] == head
    assert (root / proof["evidence_path"]).read_bytes() == (out / proof["evidence_path"]).read_bytes()
    assert json.loads((source / "codebase-grounding.json").read_text()) == grounding
    assert not (out / ".audit/entregar-issue/handoff-ready.json").exists()


@pytest.mark.parametrize("comparison_precedes_start", [True, False], ids=["remediation-start", "descendant-pr-base"])
def test_code_growth_comparison_preserves_recorded_start_and_real_ancestry(tmp_path, comparison_precedes_start):
    root, out, _, source, previous_head = fixture(tmp_path)
    pr_base = json.loads((source / "manifest.json").read_text())["work_item_start_sha"]
    (root / "service.py").write_text("def answer():\n    return 42\n")
    git(root, "add", "service.py")
    git(root, "commit", "-m", "remediation material")
    head = git(root, "rev-parse", "HEAD")
    start, comparison = (previous_head, pr_base) if comparison_precedes_start else (pr_base, previous_head)
    report_path = out / "code-growth.json"
    command = producer.code_growth_command(root, start, head, comparison, report_path, source)
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(report_path.read_text())
    assert report["base_sha"] == start  # The trusted policy anchor never moves.
    assert report["comparison_base_sha"] == previous_head
    assert report["subject_sha"] == head
    assert report["files"] == [{"path": "service.py", "lines_before": None, "lines_after": 2}]


def test_approved_review_cannot_stage_pending_obligations():
    closure = {"obligations": [
        {"id": "OBL-001", "disposition": "covered"},
        {"id": "OBL-002", "disposition": "pending"},
        {"id": "OBL-003", "disposition": "blocked"},
    ]}
    with pytest.raises(producer.MissingReviewedEvidenceError,
                       match=r"2 unresolved obligations .*OBL-002, OBL-003"):
        producer.require_complete_semantic_review(closure)


def test_approved_review_can_explicitly_exclude_nonapplicable_obligation():
    producer.require_complete_semantic_review({"obligations": [
        {"id": "OBL-001", "disposition": "covered"},
        {"id": "OBL-002", "disposition": "not-applicable",
         "rationale": "The archived behavior has no active consumer or required contract."},
    ]})


@pytest.mark.parametrize("rationale", ["", "   ", None])
def test_approved_review_rejects_unjustified_nonapplicable_obligation(rationale):
    closure = {"obligations": [
        {"id": "OBL-001", "disposition": "covered"},
        {"id": "OBL-002", "disposition": "not-applicable", "rationale": rationale},
    ]}
    with pytest.raises(producer.MissingReviewedEvidenceError,
                       match=r"unjustified not-applicable.*OBL-002"):
        producer.require_complete_semantic_review(closure)


@pytest.mark.parametrize(
    ("changed", "requires_grounding", "touches_code"),
    [
        (["features/checkout.feature"], True, False),
        (["acceptance/payment.robot"], True, False),
        (["spec/dynamic_case"], True, False),
        (["configuration/pytest.ini"], True, False),
        (["src/checkout.ts"], True, True),
        (["docs/usage.md"], False, False),
    ],
)
def test_required_reviewed_reports_reuses_canonical_test_scope_classifier(
    changed, requires_grounding, touches_code
):
    """A test-only diff cannot bypass GROUND-TEST-001 via file naming."""
    manifest = {"evidence_profile": "light", "audit_history": "verified-no-rejection"}
    reports, code = producer.required_reviewed_reports(manifest, changed)
    assert ("codebase-grounding.json" in reports) is requires_grounding
    assert code is touches_code


def reviewed_rejection_case(tmp_path, variant):
    """Real synthetic Git objects; the producer stages but does not certify."""
    from audit_artifact_io import pack_json_artifact
    from build_test_candidate_index import collect

    root, out, event, source, audited = fixture(tmp_path)
    target = {"repository": "team/skill", "issue_number": 112, "pull_request_number": 113}
    ledger_path = root / ".audit/entregar-issue/audit-escape-closure.json"
    prior = {"subject": {**target, "material_head_sha": audited},
             "escapes": [{"escape_id": "EARLIER", "status": "passed"}]}
    raw = json.dumps(prior, separators=(",", ":")).encode()
    if variant in {"present", "omitted", "modified", "deleted", "sharded", "older", "foreign"}:
        ledger_path.parent.mkdir(parents=True)
        if variant == "foreign":
            prior["subject"]["issue_number"] = 777
        ledger_path.write_bytes(json.dumps(prior, separators=(",", ":")).encode())
        if variant == "sharded":
            pack_json_artifact(ledger_path, force=True)
        git(root, "add", ".")
        git(root, "commit", "-qm", "historical ledger")
        audited = git(root, "rev-parse", "HEAD")
        if variant in {"deleted", "older"}:
            if variant == "older":
                prior["escapes"].append({"escape_id": "LATER", "status": "passed"})
                ledger_path.write_text(json.dumps(prior))
            else:
                ledger_path.unlink()
            git(root, "add", ".")
            git(root, "commit", "-qm", "historical transition before rejection")
            audited = git(root, "rev-parse", "HEAD")
    report = {"status": "rejected", "head_sha": audited,
              "identity": {**target, "head_sha": audited},
              "rejection_id": "audit-rejection:synthetic-history", "mode": "independent"}
    if variant == "unknown-sha":
        report["head_sha"] = report["identity"]["head_sha"] = "f" * 40
    if variant == "mutable-ref":
        git(root, "branch", "audited-fixture", audited)
        ref = "refs/heads/audited-fixture"
        assert git(root, "rev-parse", ref) == audited
        report["head_sha"] = report["identity"]["head_sha"] = ref
    if variant == "wrong-target":
        report["identity"]["issue_number"] = 999
    original = json.dumps(report, ensure_ascii=False, separators=(",", ":")).encode()
    manifest = json.loads((source / "manifest.json").read_bytes())
    manifest.update(evidence_profile="critical", audit_history="previous-rejection",
                    remediation_mode="targeted-remediation")
    for name in ("audit-remediation.json", "learning-closure.json", "audit-escape-closure.json",
                 "requirement-attack-matrix.json", "risk-saturation.json", "inherited-controls.json"):
        # This fixture tests staging only; full semantic validation is covered by the certificate tests.
        put(source / name, {"head_sha": "__MATERIAL_HEAD_SHA__"})
    if variant != "missing-source":
        (source / "audit-source-result.json").write_bytes(original)
    if variant in {"present", "modified", "sharded", "older", "fake", "forged-after-audit", "undeclared"}:
        previous = source / "previous-audit-escape-closure.json"
        previous.write_bytes(raw if variant != "modified" else raw + b"\n")
    if variant == "forged-after-audit":
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        ledger_path.write_bytes(raw)
    if variant == "systemic-no-controls":
        manifest["remediation_mode"] = "systemic-remediation"
    hashes = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
              for path in source.glob("*.json") if path.name != "manifest.json"}
    if variant == "undeclared":
        hashes.pop("previous-audit-escape-closure.json")
    if variant == "bad-digest":
        hashes["audit-source-result.json"] = "0" * 64
    manifest["artifact_sha256"] = hashes
    put(source / "manifest.json", manifest)
    git(root, "add", ".")
    git(root, "commit", "-qm", "reviewed remediation dossier")
    head = git(root, "rev-parse", "HEAD")
    if variant == "shallow":
        (root / ".git/shallow").write_text(manifest["work_item_start_sha"] + "\n")
    if variant == "stale-stage":
        (out / ".audit/entregar-issue/previous-audit-escape-closure.json").write_bytes(raw)
    payload = json.loads(event.read_bytes())
    payload["pull_request"]["head"]["sha"] = head
    put(event, payload)
    preflight = json.loads((out / "handoff-preflight.json").read_bytes())
    preflight["identity"]["material_head_sha"] = head
    put(out / "handoff-preflight.json", preflight)
    facts = json.loads((out / "test-execution-facts.json").read_bytes())
    facts["subject_sha"] = head
    put(out / "test-execution-facts.json", facts)
    put(out / "test-candidate-index.json", collect(out / "pytest-exact-head.xml", head))
    return root, out, event, source, head, original


@pytest.mark.parametrize("variant,status", [("first", "absent-proved-on-target"),
    ("foreign", "absent-proved-on-target"), ("present", "previous-ledger-present"),
    ("sharded", "previous-ledger-present")])
def test_reviewed_rejection_stages_only_git_proven_history(tmp_path, variant, status):
    root, out, event, source, head, original = reviewed_rejection_case(tmp_path, variant)
    producer.produce(root, out, event, "develop")
    audit = out / ".audit/entregar-issue"
    receipt = json.loads((out / "handoff-producer-status.json").read_bytes())
    assert receipt["previous_escape_source"]["status"] == status
    assert (audit / "audit-source-result.json").read_bytes() == original
    previous = audit / "previous-audit-escape-closure.json"
    if status == "previous-ledger-present":
        assert previous.read_bytes() == (source / previous.name).read_bytes()
    else:
        assert not previous.exists()
    assert json.loads((out / "certification-inputs.json").read_bytes())["subject_sha"] == head
    assert not (audit / "handoff-ready.json").exists()


@pytest.mark.parametrize("variant,reason", [
    ("omitted", "snapshot required"), ("modified", "no exact authenticated Git source"),
    ("deleted", "snapshot required"), ("older", "omits historical escape IDs"),
    ("fake", "no exact authenticated Git source"),
    ("forged-after-audit", "no exact authenticated Git source"),
    ("undeclared", "present but not declared"), ("missing-source", "missing SHA-256"),
    ("bad-digest", "digest mismatch"), ("wrong-target", "subject mismatch"),
    ("shallow", "complete Git history"), ("stale-stage", "stale staged"),
    ("systemic-no-controls", "previous-inherited-controls.json"),
    ("mutable-ref", "requires exact audited and material SHA"),
])
def test_reviewed_rejection_rejects_unproven_or_erased_history(tmp_path, variant, reason):
    root, out, event, source, head, _ = reviewed_rejection_case(tmp_path, variant)
    refs = git(root, "for-each-ref", "--format=%(refname) %(objectname)")
    history_ids = {"omitted": {"EARLIER"}, "modified": {"EARLIER"},
                   "older": {"EARLIER", "LATER"}}.get(variant)
    if history_ids:
        ledger_path = ".audit/entregar-issue/audit-escape-closure.json"
        historical_ref = json.loads((source / "audit-source-result.json").read_bytes())["head_sha"]
        blob_ref = f"{historical_ref}:{ledger_path}"
        original_blob = git(root, "rev-parse", blob_ref)
        original_bytes = (root / ledger_path).read_bytes()
        assert original_bytes == subprocess.check_output(["git", "-C", str(root), "show", blob_ref])
        assert {entry["escape_id"] for entry in json.loads(original_bytes)["escapes"]} == history_ids
    with pytest.raises(ValueError, match=reason):
        producer.produce(root, out, event, "develop")
    assert not (out / "certification-inputs.json").exists()
    assert not (out / ".audit/entregar-issue/handoff-ready.json").exists()
    assert git(root, "rev-parse", "HEAD") == head
    assert git(root, "for-each-ref", "--format=%(refname) %(objectname)") == refs
    if history_ids:
        assert git(root, "rev-parse", blob_ref) == original_blob
        after = (root / ledger_path).read_bytes()
        assert after == original_bytes
        assert subprocess.check_output(["git", "-C", str(root), "show", blob_ref]) == original_bytes
        assert {entry["escape_id"] for entry in json.loads(after)["escapes"]} == history_ids


def test_reviewed_rejection_unknown_commit_is_not_absence(tmp_path):
    root, out, event, _, _, _ = reviewed_rejection_case(tmp_path, "unknown-sha")
    with pytest.raises(subprocess.CalledProcessError):
        producer.produce(root, out, event, "develop")
    assert not (out / "certification-inputs.json").exists()


@pytest.mark.parametrize("history_variant", ["hash", "file", "duplicate-manifest"])
def test_reviewed_no_rejection_claim_cannot_hide_positive_evidence(tmp_path, history_variant):
    from audit_artifact_io import strict_json_loads
    from handoff_rejection_inputs import check_reviewed_history_claim

    manifest = {"audit_history": "verified-no-rejection", "repository": "owner/repo",
                "issue_number": 42, "artifact_sha256": {}}
    check_reviewed_history_claim(manifest, tmp_path)
    if history_variant == "hash":
        manifest["artifact_sha256"]["audit-source-result.json"] = "a" * 64
    elif history_variant == "file":
        (tmp_path / "audit-source-result.json").write_text(json.dumps({
            "rejection_id": "fixture-rejection", "identity": {"repository": "owner/repo", "issue_number": 42}}))
    else:
        with pytest.raises(ValueError, match="duplicate JSON object key"):
            strict_json_loads('{"audit_history":"previous-rejection","audit_history":"verified-no-rejection"}')
        return
    with pytest.raises(ValueError, match="rejection history"):
        check_reviewed_history_claim(manifest, tmp_path)
