"""Terminal handoff keeps the canonical rejection from the builder to the last barrier.

The terminal validator is the final gate before a handoff is declared ready. When
the certificate records a signed first rejection, it has to forward the verifiable
view and the trusted auditor registry to the lineage and readiness subprocesses;
without them those barriers only understand the legacy envelope and block every
canonical rejection. These tests drive the real CLIs, never the helpers.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(TESTS))

import ed25519_verify  # noqa: E402 - resolved by the skill script path
import rejection_identity  # noqa: E402 - resolved by the skill script path
from test_canonical_rejection_compatibility import (  # noqa: E402 - sibling test helpers
    ISSUE,
    PR,
    REPO,
    auditor,
    derive_view,
    git,
    proof,
    run_script,
    signature_proof,
    signed_rejection,
    target_repo,
)

TERMINAL = ROOT / "scripts" / "validate_terminal_handoff.py"
READINESS = ROOT / "scripts" / "validate_handoff_readiness.py"
REAUDIT = ROOT.parent / "auditar-issue" / "scripts" / "check_reaudit_readiness.py"
LINEAGE = ROOT / "scripts" / "validate_audit_escape_lineage.py"
CERT_REPO_PATH = ".audit/entregar-issue/handoff-ready.json"
ESCAPE_REPO_PATH = ".audit/entregar-issue/audit-escape-closure.json"


def _write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _escape(record: dict, material: str) -> dict:
    return {
        "subject": {"repository": REPO, "issue_number": ISSUE, "pull_request_number": PR,
                    "material_head_sha": material},
        "escape_id": "A-002",
        "escape_class": "control-propagation-gap",
        "source_audit": {"rejection_id": record["rejection_id"], "finding_id": "A-002"},
        "plausible_wrong_implementation": "Bootstrap isolation keeps validating the whole tree and rejects certificate paths.",
        "status": "passed",
        "sibling_cases": [
            {"id": "S1", "surface": "bootstrap-isolation", "dimension": "tree-scope", "status": "passed"},
            {"id": "S2", "surface": "bootstrap-isolation", "dimension": "path-allowlist", "status": "passed"},
        ],
        "required_risk_families": ["structural-contract"],
        "required_attack_dimensions": [
            {"risk_family": "structural-contract", "surface": "canonical-parser-path", "dimension": "canonical-precedence"},
            {"risk_family": "structural-contract", "surface": "canonical-parser-path", "dimension": "semantic-field-parity"},
        ],
        "prevention_change": {"evidence": "bootstrap scope gate"},
        "detection_change": {"evidence": "bootstrap-isolation.log#L20"},
        "revalidated_head_sha": material,
    }


def _published_child(repo: Path, material: str, closure: dict) -> str:
    """Add the handoff commit the way the result-only child policy allows."""
    target = repo / CERT_REPO_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    _write_json(target, {"schema_version": 2})
    _write_json(repo / ESCAPE_REPO_PATH, closure)
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "handoff")
    return git(repo, "rev-parse", "HEAD")


def _certificate(base: Path, material: str, bootstrap: dict, artifacts: dict) -> Path:
    entries = {}
    for key, path in artifacts.items():
        entries[key] = {"name": path.name, "sha256": _sha(path)}
    allowed = [CERT_REPO_PATH, ESCAPE_REPO_PATH]
    cert = base / "handoff-ready.json"
    _write_json(cert, {
        "schema_version": 2,
        "status": "ready",
        "subject": {"repository": REPO, "issue_number": ISSUE, "pull_request_number": PR,
                    "work_item_kind": "issue", "work_item_number": ISSUE, "pull_request": PR,
                    "base_ref": "develop", "head_ref": "feature/test"},
        "identity": {"head_sha": material, "material_head_sha": material, "base_sha": "b" * 40},
        "certificate_commit_policy": {"mode": "result-only-child", "allowed_paths": allowed},
        "contract_version": "2026-08-20.3",
        "producer": {"skill": "entregar-issue", "skill_sha256": "c" * 64},
        "artifacts": entries,
        "previous_independent_rejection": True,
        "first_escape_bootstrap": bootstrap,
    })
    return cert


def _remediation_evidence(artifacts: Path, material: str, record: dict) -> dict:
    """The remediation record a post-rejection handoff has to carry, unchanged from the contract fixture."""
    files = {
        "requirement_closure": artifacts / "requirement-closure.json",
        "requirement_attack_matrix": artifacts / "requirement-attack-matrix.json",
        "risk_saturation": artifacts / "risk-saturation.json",
        "inherited_controls": artifacts / "inherited-controls.json",
        "learning_closure": artifacts / "learning-closure.json",
        "audit_remediation": artifacts / "audit-remediation.json",
    }
    _write_json(files["requirement_closure"], {
        "obligations": [{"id": "OBL-001", "disposition": "covered", "flags": ["structural", "canonical-path"]}],
        "structural_invariant_closures": {
            "status": "passed",
            "applicability_reason": "A specialized parser competes with a canonical parser.",
            "entries": [{"id": "SIC-001", "obligation_ids": ["OBL-001"],
                         "plausible_wrong_implementation": "The specialized parser drops semantic_field and a later handler masks it.",
                         "negative_control_evidence": ["EV-CANON-DIVERGENCE-001"]}],
            "unresolved_invariants": [],
        },
        "read_model_closures": {"status": "not-applicable", "applicability_reason": "No read model contract in this fixture."},
        "canonical_source_consistency": {"status": "not-applicable", "applicability_reason": "No competing source in this fixture."},
        "documentation_consistency": {"status": "not-applicable", "applicability_reason": "No documentation transition in this fixture."},
        "scope_reduction_review": {"status": "passed", "matches": []},
        "pass_c": {"status": "passed"},
    })
    surface = {"risk_family": "structural-contract", "surface": "canonical-parser-path",
               "reason": "A specialized parser competes with the canonical parser path."}
    _write_json(files["requirement_attack_matrix"], {
        "schema_version": 1, "head_sha": material,
        "requirements": [{
            "requirement_id": "REQ-001", "obligation_ids": ["OBL-001"],
            "risk_families": ["structural-contract"], "risk_surfaces": [surface],
            "plausible_wrong_implementation": "The specialized parser bypasses the canonical parser and drops a semantic field.",
            "positive_control": {"id": "POS-001", "status": "passed", "head_sha": material, "evidence": "positive.log"},
            "negative_controls": [{
                "id": "CANON-DIVERGENCE-001", "status": "passed", "head_sha": material,
                "evidence_path": "negative.log", "evidence_sha256": "e" * 64,
                "risk_family": "structural-contract", "surface": "canonical-parser-path",
                "dimension": "canonical-precedence",
                "failure_mode": "The specialized parser intercepts before the canonical parser and drops semantics.",
                "plausible_wrong_implementation": "Keep a specialized parser that bypasses the canonical path while happy-path fixtures remain equivalent.",
                "control_type": "scenario", "procedure": "Feed divergent semantic fields through both parser paths.",
                "expected": "The canonical parser remains authoritative for every semantic field.",
                "observed": "The divergence control preserved the canonical parser as authoritative.",
                "sibling_cases": [{"id": "S1", "surface": "canonical-parser-path",
                                   "dimension": "semantic-field-parity", "status": "passed"}],
            }],
            "regression_controls": [{"id": "REG-001", "status": "passed", "head_sha": material, "evidence": "regression.log"}],
        }],
        "uncovered_requirements": [],
    })
    families = ["authorization", "tenant-isolation", "public-boundary", "reference-liveness", "temporal-consistency",
                "temporal-destination", "concurrency-atomicity", "idempotency", "rollback", "historical-immutability",
                "structural-contract", "documentation"]
    _write_json(files["risk_saturation"], {
        "schema_version": 1, "head_sha": material,
        "families": [{
            "family": name, "applicable": name == "structural-contract",
            "reason": "Structural canonical path requirement." if name == "structural-contract" else "Not applicable to this fixture.",
            "control_ids": ["CANON-DIVERGENCE-001"] if name == "structural-contract" else [],
            "dimensions": [{"surface": "canonical-parser-path",
                            "reason": "A specialized parser competes with the canonical parser path.",
                            "control_ids": ["CANON-DIVERGENCE-001"], "status": "passed"}]
            if name == "structural-contract" else [],
            "status": "passed" if name == "structural-contract" else "not-applicable",
        } for name in families],
        "material_families_missing_controls": [],
    })
    _write_json(files["inherited_controls"], {
        "schema_version": 1, "head_sha": material, "source_audits": ["audit-prior"],
        "controls": [{
            "id": "CANON-DIVERGENCE-001", "status": "passed", "head_sha": material, "subject_sha": material,
            "control_type": "scenario", "procedure": "Feed divergent semantic fields through both parser paths.",
            "expected": "The canonical parser remains authoritative for every semantic field.",
            "observed": "The divergent fixture preserved canonical precedence and semantic field parity.",
            "evidence": "negative.log", "evidence_sha256": "e" * 64,
            "attack_control_id": "CANON-DIVERGENCE-001", "risk_family": "structural-contract",
            "surface": "canonical-parser-path", "dimension": "canonical-precedence",
        }],
        "unresolved_controls": [],
    })
    _write_json(files["learning_closure"], {
        "schema_version": 1, "classification": "implementation-only",
        "source_event": {"kind": "independent-audit-rejection", "rejection_id": record["rejection_id"],
                         "finding_ids": ["A-002"]},
        "generalized_learning": {"promotion_status": "not-required",
                                 "reason": "Targeted remediation only; no generic control change required."},
    })
    _write_json(files["audit_remediation"], {
        "schema_version": 1, "contract_version": "2026-08-20.3", "resolution_policy": "all-actionable-items",
        "source": {"rejection_id": record["rejection_id"],
                   "audit_report_sha256": "0" * 64, "audited_head_sha": material},
        "candidate_head_sha": material, "remediation_mode": "targeted-remediation",
        "items": [], "status": "closed",
    })
    source_sha = hashlib.sha256((artifacts / "audit-source-result.json").read_bytes()).hexdigest()
    payload = json.loads(files["audit_remediation"].read_text(encoding="utf-8"))
    payload["source"]["audit_report_sha256"] = source_sha
    _write_json(files["audit_remediation"], payload)
    return files


def _scenario(base: Path) -> dict:
    """Signed rejection from the real emitter over a real two-commit target history."""
    target = target_repo(base)
    key = auditor(base)
    report = signed_rejection(target, key, base)
    view = derive_view(report, key, target)
    record = {"rejection_id": view["rejection_id"],
              "findings": view.get("findings") or [], "preserved_finding_ids": view.get("preserved_finding_ids") or []}
    material = target["material"]
    artifacts = base / "artifacts"
    artifacts.mkdir()
    files = {
        "specification_snapshot": artifacts / "specification-snapshot.json",
        "audit_escape_closure": artifacts / "audit-escape-closure.json",
        "audit_source_result": artifacts / "audit-source-result.json",
        "derived_rejection": artifacts / "derived-rejection.json",
        "trusted_auditors": artifacts / "trusted-auditors.json",
    }
    _write_json(files["specification_snapshot"], {
        "schema_version": 1, "repository": REPO, "issue": ISSUE,
        "primary_source_id": "SRC-ISSUE", "sources": [],
    })
    closure = _escape(record, material)
    _write_json(files["audit_escape_closure"], closure)
    files["audit_source_result"].write_bytes(report.read_bytes())
    _write_json(files["derived_rejection"], view)
    files["trusted_auditors"].write_bytes(key["registry_path"].read_bytes())
    files.update(_remediation_evidence(artifacts, material, record))
    published = _published_child(target["repo"], material, closure)
    bootstrap = proof(target, report, view, key=key)
    cert = _certificate(base, material, bootstrap, files)
    return {"target": target, "key": key, "report": report, "view": view, "files": files,
            "cert": cert, "published": published, "artifacts": artifacts}


def _terminal(scenario: dict, *, artifacts: Path | None = None) -> object:
    target = scenario["target"]
    return run_script(
        TERMINAL,
        "--certificate", str(scenario["cert"]), "--repository", REPO,
        "--work-item-kind", "issue", "--work-item-number", str(ISSUE),
        "--issue-number", str(ISSUE), "--pull-request-number", str(PR),
        "--artifacts-dir", str(artifacts or scenario["artifacts"]),
        "--material-head-sha", target["material"], "--published-head-sha", scenario["published"],
        "--published-parent-sha", target["material"], "--current-head-sha", scenario["published"],
        "--current-parent-sha", target["material"], "--base-sha", "b" * 40,
        "--base-ref", "develop", "--head-ref", "feature/test", "--contract-version", "2026-08-20.3",
        "--material-parent-repository", str(target["repo"]),
        "--published-changed-path", CERT_REPO_PATH, "--published-changed-path", ESCAPE_REPO_PATH,
        "--current-changed-path", CERT_REPO_PATH, "--current-changed-path", ESCAPE_REPO_PATH,
    )


def _lineage(scenario: dict, *, view: Path | None = None, registry: Path | None = None,
             audit_result: Path | None = None) -> object:
    target = scenario["target"]
    files = scenario["files"]
    args = [
        "--closure", str(files["audit_escape_closure"]), "--require-previous",
        "--first-escape-audited-sha", target["audited"],
        "--first-escape-repository", str(target["repo"]),
        "--first-escape-audit-result", str(audit_result or files["audit_source_result"]),
        "--target-repository", REPO, "--target-issue-number", str(ISSUE),
        "--target-pull-request-number", str(PR), "--head-sha", target["material"],
        "--derived-rejection", str(view or files["derived_rejection"]),
        "--trusted-auditors", str(registry or files["trusted_auditors"]),
    ]
    return run_script(LINEAGE, *args)


def test_lineage_cli_authenticates_the_signed_first_escape(tmp_path):
    scenario = _scenario(tmp_path)
    proc = _lineage(scenario)
    assert proc.returncode == 0, proc.stdout


def test_lineage_cli_blocks_a_rejection_signed_by_an_untrusted_auditor(tmp_path):
    scenario = _scenario(tmp_path)
    (tmp_path / "other").mkdir()
    other = auditor(tmp_path / "other")
    report = signed_rejection(scenario["target"], other, tmp_path / "other")
    view = tmp_path / "foreign-view.json"
    _write_json(view, derive_view(report, other, scenario["target"]))
    proc = _lineage(scenario, view=view, audit_result=report)
    assert proc.returncode == 2, proc.stdout
    assert "origin-unproven" in proc.stdout


def test_lineage_cli_blocks_a_view_of_bytes_that_changed_after_signing(tmp_path):
    scenario = _scenario(tmp_path)
    altered = json.loads(scenario["report"].read_text(encoding="utf-8"))
    altered["findings"][0]["severity"] = "low"
    altered_path = tmp_path / "altered.json"
    _write_json(altered_path, altered)
    proc = _lineage(scenario, audit_result=altered_path)
    assert proc.returncode == 2, proc.stdout
    assert "frontier=origin-unproven" in proc.stdout


def test_lineage_cli_reports_unknown_when_the_registry_is_unusable(tmp_path):
    scenario = _scenario(tmp_path)
    broken = tmp_path / "broken-registry.json"
    _write_json(broken, {"auditors": [{"key_id": "auditor-test-key", "enabled": True},
                                      {"key_id": "auditor-test-key", "enabled": True}]})
    proc = _lineage(scenario, registry=broken)
    assert proc.returncode == 3, proc.stdout
    assert "UNKNOWN" in proc.stdout


def test_terminal_handoff_forwards_the_canonical_rejection_to_every_barrier(tmp_path):
    scenario = _scenario(tmp_path)
    proc = _terminal(scenario)
    assert proc.returncode == 0, proc.stdout
    assert "READY: terminal handoff published" in proc.stdout


def test_terminal_handoff_blocks_a_forged_view_even_with_a_valid_registry(tmp_path):
    """The last barrier re-proves the signature instead of trusting the view's facts."""
    scenario = _scenario(tmp_path)
    forged = json.loads(scenario["files"]["derived_rejection"].read_text(encoding="utf-8"))
    forged["signature"]["signature_verified"] = True
    forged["signature"]["kind"] = "trusted-signed-auditor"
    forged["signature"]["payload_matches"] = True
    path = scenario["files"]["derived_rejection"]
    _write_json(path, forged)
    payload = json.loads(scenario["cert"].read_text(encoding="utf-8"))
    payload["artifacts"]["derived_rejection"]["sha256"] = _sha(path)
    _write_json(scenario["cert"], payload)
    proc = _terminal(scenario)
    assert proc.returncode == 2, proc.stdout
    assert "first-escape proof differs" in proc.stdout


def test_terminal_handoff_never_degrades_a_signed_rejection_to_the_legacy_envelope(tmp_path):
    """A certificate that forgot the view cannot fall back to the legacy reader."""
    scenario = _scenario(tmp_path)
    payload = json.loads(scenario["cert"].read_text(encoding="utf-8"))
    del payload["artifacts"]["derived_rejection"]
    del payload["artifacts"]["trusted_auditors"]
    _write_json(scenario["cert"], payload)
    proc = _terminal(scenario)
    assert proc.returncode == 2, proc.stdout
    assert "BLOCK" in proc.stdout


def _registry_entry(key_id: str = "auditor-test-key") -> dict:
    return {"key_id": key_id, "name": "Synthetic auditor", "enabled": True,
            "repositories": [REPO], "public_key_pem": "-----BEGIN PUBLIC KEY-----\nAA==\n-----END PUBLIC KEY-----",
            "public_key_sha256": "0" * 64}


def test_signature_proof_never_verifies_a_signature_with_another_algorithm():
    report = {"signature": {"algorithm": "rsa", "key_id": "auditor-test-key",
                            "signed_payload_sha256": "0" * 64}}
    facts = signature_proof.prove_signature(report, {"auditors": [_registry_entry()]})
    assert facts["signature_verified"] is False
    assert facts["kind"] == signature_proof.SIGNED_EXTERNAL
    assert any("algorithm" in error for error in facts["errors"])


def test_signature_proof_refuses_a_registry_with_duplicate_key_ids():
    report = {"signature": {"algorithm": "ed25519", "key_id": "auditor-test-key",
                            "signed_payload_sha256": "0" * 64}}
    registry = {"auditors": [_registry_entry(), _registry_entry()]}
    with pytest.raises(signature_proof.SignatureUnavailableError):
        signature_proof.prove_signature(report, registry)


def _readiness(scenario: dict, *, view: Path | None = None, registry: Path | None = None,
               with_inputs: bool = True) -> object:
    target = scenario["target"]
    files = scenario["files"]
    args = [
        "--requirement-closure", str(files["requirement_closure"]), "--evidence-profile", "critical",
        "--head-sha", target["material"], "--contract-version", "2026-08-20.3",
        "--audit-escape-closure", str(files["audit_escape_closure"]),
        "--target-repository", REPO, "--learning-closure", str(files["learning_closure"]),
        "--previous-independent-rejection", "--remediation-mode", "targeted-remediation",
        "--first-escape-audited-sha", target["audited"],
        "--first-escape-repository", str(target["repo"]),
        "--first-escape-audit-result", str(files["audit_source_result"]),
        "--issue-number", str(ISSUE), "--pull-request-number", str(PR),
        "--attack-matrix", str(files["requirement_attack_matrix"]),
        "--risk-saturation", str(files["risk_saturation"]),
        "--inherited-controls", str(files["inherited_controls"]),
    ]
    if with_inputs:
        args.extend(["--derived-rejection", str(view or files["derived_rejection"]),
                     "--trusted-auditors", str(registry or files["trusted_auditors"])])
    return run_script(READINESS, *args)


def _reaudit(scenario: dict, *, registry: Path | None = None, view: Path | None = None,
             audit_result: Path | None = None) -> object:
    target = scenario["target"]
    files = scenario["files"]
    return run_script(
        REAUDIT, "--closure", str(files["audit_escape_closure"]),
        "--learning-closure", str(files["learning_closure"]),
        "--inherited-controls", str(files["inherited_controls"]), "--head-sha", target["material"],
        "--first-escape-audited-sha", target["audited"],
        "--first-escape-repository", str(target["repo"]),
        "--first-escape-audit-result", str(audit_result or files["audit_source_result"]),
        "--derived-rejection", str(view or files["derived_rejection"]),
        "--trusted-auditors", str(registry or files["trusted_auditors"]),
        "--target-repository", REPO, "--target-issue-number", str(ISSUE),
        "--target-pull-request-number", str(PR),
        "--previous-inherited-controls", str(files["inherited_controls"]),
    )


def test_readiness_cli_closes_with_the_canonical_rejection(tmp_path):
    scenario = _scenario(tmp_path)
    proc = _readiness(scenario)
    assert proc.returncode == 0, proc.stdout


def test_readiness_cli_without_the_view_falls_back_and_blocks(tmp_path):
    """The builder forwards the flags; without them the legacy reader refuses the signed report."""
    scenario = _scenario(tmp_path)
    proc = _readiness(scenario, with_inputs=False)
    assert proc.returncode == 2, proc.stdout
    assert "origin-unproven" in proc.stdout


def test_readiness_cli_blocks_a_rejection_signed_by_an_untrusted_auditor(tmp_path):
    scenario = _scenario(tmp_path)
    (tmp_path / "other").mkdir()
    other = auditor(tmp_path / "other")
    report = signed_rejection(scenario["target"], other, tmp_path / "other")
    view = tmp_path / "foreign-view.json"
    _write_json(view, derive_view(report, other, scenario["target"]))
    proc = _readiness(scenario, view=view)
    assert proc.returncode == 2, proc.stdout
    assert "frontier=" in proc.stdout


def test_reaudit_cli_accepts_the_canonical_rejection(tmp_path):
    scenario = _scenario(tmp_path)
    proc = _reaudit(scenario)
    assert proc.returncode == 0, proc.stdout


def test_reaudit_cli_blocks_a_view_of_a_report_that_was_not_rejected(tmp_path):
    """A signed approval cannot be turned into a fabricated first rejection."""
    scenario = _scenario(tmp_path)
    approved = json.loads(scenario["report"].read_text(encoding="utf-8"))
    approved["verdict"] = "approved"
    approved["rejection_id"] = None
    approved["findings"] = []
    approved["recommendations"] = []
    approved_path = tmp_path / "approved.json"
    _write_json(approved_path, approved)
    sign = run_script(
        ROOT.parent / "auditar-issue" / "scripts" / "sign_external_audit_report.py", str(approved_path),
        "--private-key", str(scenario["key"]["private"]), "--key-id", "auditor-test-key",
    )
    assert sign.returncode == 0, sign.stderr
    signed = json.loads(approved_path.read_text(encoding="utf-8"))
    forged = json.loads(scenario["files"]["derived_rejection"].read_text(encoding="utf-8"))
    forged.update({
        "source_sha256": hashlib.sha256(approved_path.read_bytes()).hexdigest(),
        "payload_sha256": signature_proof.payload_sha256(signed),
        "signature": {
            "key_id": signed["signature"]["key_id"],
            "signed_payload_sha256": signed["signature"]["signed_payload_sha256"],
            "signature_value_sha256": hashlib.sha256(
                str(signed["signature"]["value_base64"]).encode("ascii")).hexdigest(),
        },
        "rejection_id": None, "findings": [], "findings_digest": rejection_identity.findings_digest([]),
    })
    view = tmp_path / "forged-approved-view.json"
    _write_json(view, forged)
    proc = _reaudit(scenario, view=view, audit_result=approved_path)
    assert proc.returncode == 2, proc.stdout
    assert "format-incompatible" in proc.stdout


def test_ed25519_verify_refuses_an_identity_key_and_nonce():
    """RFC 8032 5.1.7: an identity key with an identity nonce must not verify anything."""
    identity_point = b"\x01" + bytes(31)
    assert ed25519_verify.verify_signature(identity_point, b"payload", identity_point + bytes(32)) is False
