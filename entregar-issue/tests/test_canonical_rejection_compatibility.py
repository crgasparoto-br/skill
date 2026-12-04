"""Canonical authenticated rejection: emitter -> reader -> terminal validator.

The emitter is the real audit CLI (init + sign), never a hand-written envelope;
the reader is ``prove_first_audit_escape``; the terminal check re-proves the
signature and re-derives the view from the same bytes. Every negative keeps the
rejection and its findings preserved while blocking the gate.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
AUDIT_SCRIPTS = ROOT.parent / "auditar-issue" / "scripts"
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(AUDIT_SCRIPTS))

import audit_signature  # noqa: E402 - scripts are resolved by their own search path
import canonical_rejection  # noqa: E402 - scripts are resolved by their own search path
import ed25519_verify  # noqa: E402 - scripts are resolved by their own search path
import rejection_identity as rejection  # noqa: E402 - scripts are resolved by their own search path
import rejection_view  # noqa: E402 - scripts are resolved by their own search path
import signature_proof  # noqa: E402 - scripts are resolved by their own search path
from verify_first_audit_escape import diagnose_audit_source, prove_first_audit_escape  # noqa: E402 - scripts are resolved by their own search path

REPO = "owner/repo"
ISSUE = 42
PR = 99
BASE = "a" * 40
PREVIEW = "b" * 40
REGISTRY_KEY_ID = "auditor-test-key"
COMPLETE_EVIDENCE = {
    "audit-remediation": True, "learning-closure": True,
    "audit-escape-closure": True, "previous-audit-escape-closure": True,
}


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def commit(repo: Path, content: str) -> str:
    (repo / "README.md").write_text(content, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", content)
    return git(repo, "rev-parse", "HEAD")


def run_script(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(path), *args], capture_output=True, text=True, check=False)


def target_repo(tmp_path: Path) -> dict:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "user.name", "Test")
    audited = commit(repo, "audited")
    material = commit(repo, "remediated")
    return {"repo": repo, "audited": audited, "material": material}


def auditor(tmp_path: Path) -> dict:
    key = Ed25519PrivateKey.generate()
    private_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    )
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    private_path = tmp_path / "auditor-private.pem"
    private_path.write_bytes(private_pem)
    registry = {
        "schema_version": 1,
        "auditors": [{
            "key_id": REGISTRY_KEY_ID,
            "name": "Synthetic auditor",
            "enabled": True,
            "repositories": [REPO],
            "public_key_pem": public_pem,
            "public_key_sha256": __import__("hashlib").sha256(public_pem.encode("utf-8")).hexdigest(),
        }],
    }
    registry_path = tmp_path / "trusted-auditors.json"
    registry_path.write_text(json.dumps(registry), encoding="utf-8")
    return {"private": private_path, "registry": registry, "registry_path": registry_path}


def finding() -> dict:
    return {
        "id": "A-002",
        "severity": "high",
        "description": "Bootstrap isolation validates the entire HEAD tree and rejects certificate-authorized paths.",
        "evidence": ["bootstrap-isolation.log#L20"],
        "escape_category": "control-propagation-gap",
        "required_gate": "F28",
        "literal_case": "publish a result-only child over an audited material head",
        "sibling_cases": ["same-tree-with-shard", "same-tree-with-symlink"],
        "audit_escape": False,
        "reusable_control_requirement": None,
        "remediation_mode": "targeted-remediation",
    }


def signed_rejection(target: dict, key: dict, tmp_path: Path) -> Path:
    report = tmp_path / "external-audit.json"
    init = run_script(
        AUDIT_SCRIPTS / "init_external_audit_report.py",
        "--repository", REPO, "--issue", str(ISSUE), "--base-ref", "develop",
        "--head-sha", target["audited"], "--base-sha", BASE, "--merge-preview-sha", PREVIEW,
        "--orchestration-cycle", "1", "--implementation-context-id", "implementation-context-0001",
        "--audit-context-id", "audit-context-0001", "--context-proof-kind", "agent-run-id",
        "--context-proof-value", "audit-context-0001", "--context-proof-issuer", "manus",
        "--origin", "agent-run:audit-context-0001", "--out", str(report),
    )
    assert init.returncode == 0, init.stderr
    envelope = json.loads(report.read_text(encoding="utf-8"))
    envelope.update({
        "head_sha_after": target["audited"], "base_sha_after": BASE, "merge_preview_sha_after": PREVIEW,
        "verdict": "rejected", "findings": [finding()], "recommendations": [], "limitations": [],
        "evidence": [{
            "id": "E-001", "claim": "the bootstrap gate rejected the material head",
            "source": "audit-run:synthetic", "observed_at": "2026-12-04T00:00:00+00:00",
        }],
    })
    report.write_text(json.dumps(envelope, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sign = run_script(
        AUDIT_SCRIPTS / "sign_external_audit_report.py", str(report),
        "--private-key", str(key["private"]), "--key-id", REGISTRY_KEY_ID,
    )
    assert sign.returncode == 0, sign.stderr
    return report


def expected_target(target: dict) -> dict:
    return {"repository": REPO, "issue_number": ISSUE, "pull_request_number": PR, "head_sha": target["audited"]}


def derive_view(report: Path, key: dict, target: dict, *, evidence: dict | None = None) -> dict:
    record = canonical_rejection.authenticate(
        report.read_bytes(), trusted_auditors=key["registry"], expected=expected_target(target),
        evidence_present=evidence or COMPLETE_EVIDENCE,
    )
    return canonical_rejection.derive(report.read_bytes(), record, pull_request_number=PR)


def proof(target: dict, report: Path, view: dict | None = None, *, key: dict | None = None) -> dict:
    return prove_first_audit_escape(
        target["repo"], audited_sha=target["audited"], material_sha=target["material"],
        repository_name=REPO, issue_number=ISSUE, pull_request_number=PR,
        audit_result=report, derived_rejection=view,
        trusted_auditors=key["registry"] if key else None,
    )


def forged_view(report: dict, raw: bytes) -> dict:
    """Build a view with the public functions, the way a forged producer would.

    It is exactly the attack the gate must refuse: the classifier receives the
    signature facts as an argument, so the attacker can declare any origin.
    """
    facts = {
        "kind": "trusted-signed-auditor", "signature_verified": True, "payload_matches": True,
        "key_id": (report.get("signature") or {}).get("key_id"), "public_key_sha256": None,
    }
    record = rejection.classify_rejection(report, raw=raw, signature=facts)
    return rejection_view.derive_view(record, report, raw, pull_request_number=PR)


def test_emitter_reader_and_terminal_validator_share_one_canonical_rejection(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    validate = run_script(
        AUDIT_SCRIPTS / "validate_external_audit_report.py", str(report),
        "--trusted-auditors", str(key["registry_path"]),
    )
    assert validate.returncode == 0, validate.stderr
    derived = run_script(
        AUDIT_SCRIPTS / "derive_canonical_rejection.py", str(report),
        "--trusted-auditors", str(key["registry_path"]), "--repository", REPO,
        "--issue", str(ISSUE), "--pull-request", str(PR), "--head-sha", target["audited"],
        "--evidence-present", "learning-closure=true", "--out", str(tmp_path / "derived.json"),
    )
    assert derived.returncode == 0, derived.stderr
    view = json.loads((tmp_path / "derived.json").read_text(encoding="utf-8"))
    receipt = proof(target, report, view, key=key)
    assert receipt["status"] == "absent-proved-on-target"
    rejection_record = receipt["rejection"]
    assert rejection_record["route"] == "derived-view"
    assert rejection_record["format"] == "external-audit-v3"
    assert rejection_record["origin"] == "trusted-signed-auditor"
    assert rejection_record["origin_detail"]["signature_verified"] is True
    assert rejection_record["origin_detail"]["key_id"] == REGISTRY_KEY_ID
    assert rejection_record["identity"] == expected_target(target)
    assert rejection_record["preserved_finding_ids"] == ["A-002"]
    assert rejection_record["source_sha256"] == rejection.sha256_bytes(report.read_bytes())
    terminal = canonical_rejection.verify_authenticated(
        report.read_bytes(), view, trusted_auditors=key["registry"], expected=expected_target(target),
    )
    assert terminal["identity"] == expected_target(target)
    assert terminal["findings_digest"] == rejection_record["findings_digest"]


def test_derived_view_preserves_the_signed_payload_digest_of_the_emitter(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    view = derive_view(report, key, target)
    envelope = json.loads(report.read_text(encoding="utf-8"))
    signed = audit_signature.sha256_bytes(audit_signature.canonical_report_bytes(envelope))
    assert view["payload_sha256"] == signed
    assert view["signature"]["signed_payload_sha256"] == signed


@pytest.mark.parametrize("expected_change", [
    {"repository": "other/repo"}, {"issue_number": 41}, {"head_sha": "0" * 40},
])
def test_reader_refuses_repository_issue_or_commit_divergence(tmp_path, expected_change):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    expected = expected_target(target) | expected_change
    with pytest.raises(ValueError, match="frontier=target-mismatch"):
        canonical_rejection.authenticate(
            report.read_bytes(), trusted_auditors=key["registry"], expected=expected,
        )


def test_reader_refuses_pull_request_divergence_on_the_authenticated_transport(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    view = derive_view(report, key, target)
    with pytest.raises(ValueError, match="frontier=target-mismatch"):
        proof(target, report, view | {"transport": {"pull_request_number": PR + 1}}, key=key)


def test_reader_refuses_missing_or_untrusted_origin(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    envelope = json.loads(report.read_text(encoding="utf-8"))
    envelope.pop("signature")
    unsigned = tmp_path / "unsigned.json"
    unsigned.write_text(json.dumps(envelope), encoding="utf-8")
    with pytest.raises(ValueError, match="frontier=origin-unproven"):
        canonical_rejection.authenticate(
            unsigned.read_bytes(), trusted_auditors=key["registry"], expected=expected_target(target),
        )
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    other = auditor(other_dir)
    with pytest.raises(ValueError, match="frontier=origin-unproven"):
        canonical_rejection.authenticate(
            report.read_bytes(), trusted_auditors=other["registry"], expected=expected_target(target),
        )


def test_reader_refuses_bytes_altered_after_signing(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    envelope = json.loads(report.read_text(encoding="utf-8"))
    envelope["findings"][0]["description"] = "Altered after the auditor signed the canonical rejection envelope."
    altered = tmp_path / "altered.json"
    altered.write_text(json.dumps(envelope), encoding="utf-8")
    with pytest.raises(ValueError, match="frontier=bytes-mismatch"):
        canonical_rejection.authenticate(
            altered.read_bytes(), trusted_auditors=key["registry"], expected=expected_target(target),
        )
    with pytest.raises(ValueError, match="frontier=bytes-mismatch"):
        canonical_rejection.verify_authenticated(
            altered.read_bytes(), derive_view(report, key, target),
            trusted_auditors=key["registry"], expected=expected_target(target),
        )


def test_reader_refuses_a_derived_view_that_omits_an_actionable_finding(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    view = derive_view(report, key, target)
    envelope = json.loads(report.read_text(encoding="utf-8"))
    without_finding = view | {"findings": [], "preserved_finding_ids": []}
    with pytest.raises(ValueError, match="omitted or invented"):
        rejection_view.verify_view(without_finding, envelope, report.read_bytes(),
                                   expected=expected_target(target), trusted_auditors=key["registry"])
    with pytest.raises(ValueError, match="omitted or altered"):
        proof(target, report, view | {"findings_digest": "0" * 64}, key=key)


def test_derived_view_cannot_be_forged_over_other_bytes(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    view = derive_view(report, key, target)
    forged = view | {"source_sha256": "f" * 64}
    with pytest.raises(ValueError, match="frontier=bytes-mismatch"):
        proof(target, report, forged, key=key)


def test_partial_collection_keeps_the_rejection_and_names_the_missing_component(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    with pytest.raises(ValueError) as error:
        canonical_rejection.authenticate(
            report.read_bytes(), trusted_auditors=key["registry"], expected=expected_target(target),
            evidence_present={**COMPLETE_EVIDENCE, "learning-closure": False},
        )
    message = str(error.value)
    assert "frontier=partial-collection" in message
    assert "unavailable evidence: learning-closure" in message
    assert "preserved findings: A-002" in message
    with pytest.raises(ValueError) as transient:
        canonical_rejection.authenticate(
            report.read_bytes(), trusted_auditors=key["registry"], expected=expected_target(target),
            evidence_present={**COMPLETE_EVIDENCE, "learning-closure": None},
        )
    assert "frontier=partial-collection" in str(transient.value)
    legacy = {
        "status": "rejected", "head_sha": target["audited"],
        "identity": {"head_sha": target["audited"], "repository": REPO,
                     "issue_number": ISSUE, "pull_request_number": PR},
        "rejection_id": "audit-rejection:legacy-002",
        "findings": [{"id": "A-002", "disposition": "blocking"}],
    }
    diagnosis = diagnose_audit_source(
        legacy, expected_repository=REPO, expected_issue_number=ISSUE,
        expected_pull_request_number=PR, expected_head_sha=target["audited"],
        evidence_present={**COMPLETE_EVIDENCE, "learning-closure": None},
    )
    assert diagnosis["first_frontier"] == "partial-collection"
    assert diagnosis["preserved_finding_ids"] == ["A-002"]
    assert diagnosis["unavailable_components"] == ["learning-closure"]


def test_unreadable_source_is_unknown_and_never_a_new_rejection(tmp_path):
    with pytest.raises(rejection.RejectionUnavailableError, match="unavailable"):
        rejection.read_source_bytes(tmp_path / "missing.json")
    invalid = tmp_path / "invalid.json"
    invalid.write_text("not-json", encoding="utf-8")
    with pytest.raises(rejection.RejectionUnavailableError, match="not a JSON object"):
        rejection.load_report(invalid.read_bytes())


def test_legacy_envelope_keeps_its_previous_behaviour_without_a_view(tmp_path):
    target = target_repo(tmp_path)
    source = tmp_path / "audit-source-result.json"
    source.write_text(json.dumps({
        "status": "rejected", "head_sha": target["audited"],
        "identity": {"head_sha": target["audited"], "repository": REPO,
                     "issue_number": ISSUE, "pull_request_number": PR},
        "rejection_id": "audit-rejection:legacy-001",
    }), encoding="utf-8")
    receipt = proof(target, source)
    assert receipt["status"] == "absent-proved-on-target"
    assert "rejection" not in receipt


def test_diagnosis_trace_names_the_first_frontier_hypothesis_and_control(tmp_path):
    report = {
        "schema_version": 1,
        "identity": {"repository": REPO, "head_sha": "c" * 40},
        "verdict": "REPROVADA",
        "findings": [{"id": "A-002", "disposition": "blocking"}],
        "rejection_id": "audit-rejection:synthetic-legacy-002",
    }
    diagnosis = diagnose_audit_source(report)
    trace = diagnosis["trace"]
    assert diagnosis["first_frontier"] == "format-incompatible"
    assert trace["cause"] == "schema-incompatibility"
    assert trace["expected_format"] == "legacy-canonical"
    assert trace["observed_format"] == "legacy-verdict"
    assert trace["identity"] == {"repository": REPO, "head_sha": "c" * 40}
    assert trace["origin"] == "unsigned-legacy"
    assert trace["hypothesis"] and trace["discriminating_control"] and trace["impact"]


def test_ledger_keeps_the_rejection_and_every_actionable_finding(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    record = rejection_view.verify_view(derive_view(report, key, target),
                                   json.loads(report.read_text(encoding="utf-8")),
                                   report.read_bytes(), expected=expected_target(target),
                                   trusted_auditors=key["registry"])
    ledger = {"subject": {"repository": REPO, "issue_number": ISSUE,
                          "pull_request_number": PR, "material_head_sha": target["material"]},
              "escapes": [{"escape_id": "A-002",
                           "source_audit": {"rejection_id": record["rejection_id"], "finding_id": "A-002"}}]}
    coverage = rejection_view.verify_ledger_coverage(ledger, record)
    assert coverage == {"rejection_id": record["rejection_id"], "covered_finding_ids": ["A-002"]}
    without_finding = {"escapes": [{"escape_id": "A-002", "source_audit": {"rejection_id": record["rejection_id"]}}]}
    with pytest.raises(ValueError, match="actionable finding omitted"):
        rejection_view.verify_ledger_coverage(without_finding, record)
    other_rejection = {"escapes": [{"source_audit": {"rejection_id": "audit-rejection:other-001", "finding_id": "A-002"}}]}
    with pytest.raises(ValueError, match="not bound to the escape ledger"):
        rejection_view.verify_ledger_coverage(other_rejection, record)


def test_gate_refuses_a_fabricated_signature_block(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    envelope = json.loads(report.read_text(encoding="utf-8"))
    envelope["signature"] = {
        "algorithm": "ed25519", "key_id": "made-up-key",
        "signed_payload_sha256": rejection.payload_sha256(envelope),
        "value_base64": __import__("base64").b64encode(bytes(64)).decode("ascii"),
        "signed_at": "2026-12-04T00:00:00+00:00",
    }
    fabricated = tmp_path / "fabricated.json"
    fabricated.write_text(json.dumps(envelope), encoding="utf-8")
    view = forged_view(envelope, fabricated.read_bytes())
    with pytest.raises(ValueError, match="frontier=origin-unproven"):
        proof(target, fabricated, view, key=key)


def test_gate_refuses_bytes_altered_after_signing_with_a_recomputed_view(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    envelope = json.loads(report.read_text(encoding="utf-8"))
    envelope["findings"][0]["severity"] = "low"
    altered = tmp_path / "altered.json"
    altered.write_text(json.dumps(envelope), encoding="utf-8")
    with pytest.raises(ValueError, match="frontier=origin-unproven"):
        proof(target, altered, forged_view(envelope, altered.read_bytes()), key=key)


def test_gate_refuses_a_signed_finding_dropped_from_the_report(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    envelope = json.loads(report.read_text(encoding="utf-8"))
    second = dict(envelope["findings"][0], id="A-001")
    envelope["findings"] = [second, envelope["findings"][0]]
    report.write_text(json.dumps(envelope, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sign = run_script(
        AUDIT_SCRIPTS / "sign_external_audit_report.py", str(report),
        "--private-key", str(key["private"]), "--key-id", REGISTRY_KEY_ID,
    )
    assert sign.returncode == 0, sign.stderr
    trimmed = json.loads(report.read_text(encoding="utf-8"))
    trimmed["findings"] = [item for item in trimmed["findings"] if item["id"] != "A-001"]
    trimmed_path = tmp_path / "trimmed.json"
    trimmed_path.write_text(json.dumps(trimmed), encoding="utf-8")
    with pytest.raises(ValueError, match="frontier=origin-unproven"):
        proof(target, trimmed_path, forged_view(trimmed, trimmed_path.read_bytes()), key=key)


def test_gate_refuses_a_disabled_or_unregistered_auditor_key(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    view = derive_view(report, key, target)
    disabled = json.loads(json.dumps(key["registry"]))
    disabled["auditors"][0]["enabled"] = False
    with pytest.raises(ValueError, match="frontier=origin-unproven"):
        proof(target, report, view, key={"registry": disabled})
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    with pytest.raises(ValueError, match="frontier=origin-unproven"):
        proof(target, report, view, key=auditor(other_dir))


def test_gate_refuses_a_view_without_the_trusted_registry(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    view = derive_view(report, key, target)
    with pytest.raises(ValueError, match="frontier=origin-unproven"):
        proof(target, report, view)


def test_signature_proof_agrees_with_the_reference_verifier(tmp_path):
    target, key = target_repo(tmp_path), auditor(tmp_path)
    report = signed_rejection(target, key, tmp_path)
    envelope = json.loads(report.read_text(encoding="utf-8"))
    facts = signature_proof.prove_signature(envelope, key["registry"])
    assert facts["signature_verified"] is True
    assert facts["payload_matches"] is True
    assert facts["key_id"] == REGISTRY_KEY_ID
    assert audit_signature.verify_report(envelope, key["registry"]) == []
    altered = dict(envelope, verdict="approved")
    assert signature_proof.prove_signature(altered, key["registry"])["signature_verified"] is False
    assert audit_signature.verify_report(altered, key["registry"]) != []


def test_ed25519_verification_matches_rfc_8032_vectors():
    vectors = [
        ("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
         "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
        ("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
         "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
        ("fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025", "af82",
         "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a"),
    ]
    for public_hex, message_hex, signature_hex in vectors:
        public, message, signature = bytes.fromhex(public_hex), bytes.fromhex(message_hex), bytes.fromhex(signature_hex)
        assert ed25519_verify.verify_signature(public, message, signature)
        assert not ed25519_verify.verify_signature(public, message + b"x", signature)
        tampered = bytearray(signature)
        tampered[0] ^= 1
        assert not ed25519_verify.verify_signature(public, message, bytes(tampered))
