"""Adversarial bootstrap for the first rejected review without a prior same-target ledger."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.append(str(ROOT.parent / "auditar-issue" / "scripts"))
from audit_artifact_io import pack_json_artifact  # noqa: E402 - CLI test loads script modules via their own search path
from verify_first_audit_escape import diagnose_audit_source, prove_first_audit_escape  # noqa: E402 - CLI test loads script modules via their own search path

REPO = "owner/repo"


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def commit(repo: Path, content: str) -> str:
    (repo / "README.md").write_text(content, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", content)
    return git(repo, "rev-parse", "HEAD")


def fixture_repo(tmp_path: Path, *, old_root: dict | None = None,
                 issue_ledger: bool = False, shard: bool = False) -> dict:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "user.name", "Test")
    root = repo / ".audit/entregar-issue"
    root.mkdir(parents=True)
    if old_root is not None:
        file = root / "audit-escape-closure.json"
        file.write_text(json.dumps(old_root), encoding="utf-8")
        if shard:
            pack_json_artifact(file, force=True)
    if issue_ledger:
        scoped = root / "issue-42/audit-escape-closure.json"
        scoped.parent.mkdir()
        scoped.write_text('{"escapes": [{"escape_id": "EARLIER"}]}', encoding="utf-8")
    audited = commit(repo, "audited")
    material = commit(repo, "fixed")
    source = tmp_path / "audit-source-result.json"
    source.write_text(json.dumps({
        "status": "rejected", "head_sha": audited,
        "identity": {"head_sha": audited, "repository": REPO,
                     "issue_number": 42, "pull_request_number": 99},
        "rejection_id": "audit-rejection:first-001",
    }), encoding="utf-8")
    return {"repo": repo, "audited": audited, "material": material, "source": source}


def proof(case: dict, **overrides):
    args = {
        "repository": case["repo"], "audited_sha": case["audited"],
        "material_sha": case["material"], "repository_name": REPO,
        "issue_number": 42, "pull_request_number": 99, "audit_result": case["source"],
    }
    return prove_first_audit_escape(**(args | overrides))


def test_first_rejection_without_ledger_is_proven_by_git(tmp_path):
    case = fixture_repo(tmp_path)
    receipt = proof(case)
    assert receipt["status"] == "absent-proved-on-target"
    assert receipt["reference_sha"] == case["audited"]
    assert set(receipt["absent_paths"]) == {
        ".audit/entregar-issue/audit-escape-closure.json",
        ".audit/entregar-issue/issue-42/audit-escape-closure.json",
    }


def test_sharded_global_ledger_for_another_target_cannot_be_reused(tmp_path):
    foreign = {"subject": {"repository": REPO, "issue_number": 40,
                            "pull_request_number": 80, "material_head_sha": "a" * 40},
               "escapes": [{"escape_id": "FOREIGN"}]}
    case = fixture_repo(tmp_path, old_root=foreign, shard=True)
    receipt = proof(case)
    assert receipt["foreign_target_paths"] == [".audit/entregar-issue/audit-escape-closure.json"]
    assert receipt["absent_paths"] == [".audit/entregar-issue/issue-42/audit-escape-closure.json"]


@pytest.mark.parametrize("subject", [
    {"repository": REPO, "issue_number": 42, "pull_request_number": 99},
    {"repository": REPO, "issue_number": 42, "pull_request_number": 100},
    {"repository": "forged/repo", "issue_number": 40, "pull_request_number": 80},
    {},
])
def test_existing_or_unverifiable_root_ledger_rejects_bootstrap(tmp_path, subject):
    case = fixture_repo(tmp_path, old_root={"subject": subject, "escapes": []})
    with pytest.raises(ValueError):
        proof(case)


def test_existing_issue_ledger_must_be_preserved_not_bootstrapped(tmp_path):
    case = fixture_repo(tmp_path, issue_ledger=True)
    with pytest.raises(ValueError, match="snapshot required"):
        proof(case)


@pytest.mark.parametrize("field,value", [
    ("head_sha", "b" * 40), ("status", "approved"),
    ("rejection_id", ""),
])
def test_audit_source_cannot_be_substituted(tmp_path, field, value):
    case = fixture_repo(tmp_path)
    source = json.loads(case["source"].read_text())
    source[field] = value
    case["source"].write_text(json.dumps(source))
    with pytest.raises(ValueError):
        proof(case)


@pytest.mark.parametrize("target", [
    {"repository_name": "forged/repo"}, {"issue_number": 41},
    {"pull_request_number": 100}, {"audited_sha": "0" * 40},
    {"material_sha": "0" * 40},
])
def test_wrong_identity_or_unknown_git_object_never_proves_absence(tmp_path, target):
    case = fixture_repo(tmp_path)
    with pytest.raises((ValueError, subprocess.CalledProcessError)):
        proof(case, **target)


def test_removed_issue_ledger_after_audit_is_not_absence(tmp_path):
    case = fixture_repo(tmp_path)
    current = case["repo"] / ".audit/entregar-issue/issue-42/audit-escape-closure.json"
    current.parent.mkdir(parents=True, exist_ok=True)
    current.write_text('{"escapes": [{"escape_id":"HISTORY"}]}')
    case["material"] = commit(case["repo"], "added-ledger")
    with pytest.raises(ValueError, match="snapshot required"):
        proof(case)


def test_missing_checkout_or_source_does_not_become_false_negative(tmp_path):
    case = fixture_repo(tmp_path)
    with pytest.raises(ValueError, match="requires Git checkout"):
        proof(case, repository=tmp_path / "missing")
    with pytest.raises(ValueError, match="requires Git checkout"):
        proof(case, audit_result=tmp_path / "missing.json")


def test_intermediate_issue_ledger_created_then_deleted_still_blocks(tmp_path):
    case = fixture_repo(tmp_path)
    ledger = case["repo"] / ".audit/entregar-issue/issue-42/audit-escape-closure.json"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text('{"escapes": [{"escape_id":"HISTORY"}]}')
    commit(case["repo"], "history-created")
    ledger.unlink()
    case["material"] = commit(case["repo"], "history-deleted")
    with pytest.raises(ValueError, match="snapshot required"):
        proof(case)


def test_intermediate_root_ledger_created_then_deleted_still_blocks(tmp_path):
    case = fixture_repo(tmp_path)
    root = case["repo"] / ".audit/entregar-issue/audit-escape-closure.json"
    root.write_text(json.dumps({
        "subject": {"repository": REPO, "issue_number": 42,
                    "pull_request_number": 99, "material_head_sha": "a" * 40},
        "escapes": [{"escape_id": "HISTORY"}],
    }))
    commit(case["repo"], "root-created")
    root.unlink()
    case["material"] = commit(case["repo"], "root-deleted")
    with pytest.raises(ValueError, match="snapshot required"):
        proof(case)


def test_parent_git_symlink_fails_closed(tmp_path):
    case = fixture_repo(tmp_path)
    path = case["repo"] / ".audit/entregar-issue/issue-42/audit-escape-closure.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to("/tmp/untrusted")
    case["material"] = commit(case["repo"], "symlink")
    with pytest.raises(ValueError, match="unsafe Git type"):
        proof(case)


def test_same_target_ledger_deleted_before_audited_commit_is_not_first_escape(tmp_path):
    case = fixture_repo(tmp_path, issue_ledger=True)
    ledger = case["repo"] / ".audit/entregar-issue/issue-42/audit-escape-closure.json"
    ledger.unlink()
    case["audited"] = commit(case["repo"], "ledger-erased-before-rejection")
    case["material"] = commit(case["repo"], "later-material")
    source = json.loads(case["source"].read_text())
    source["head_sha"] = source["identity"]["head_sha"] = case["audited"]
    case["source"].write_text(json.dumps(source))
    with pytest.raises(ValueError, match="snapshot required"):
        proof(case)


@pytest.mark.parametrize("field,value", [("issue_number", "40"), ("issue_number", False),
    ("pull_request_number", "80"), ("material_head_sha", "develop")])
def test_malformed_foreign_subject_is_unknown_not_absent(tmp_path, field, value):
    subject = {"repository": REPO, "issue_number": 40, "pull_request_number": 80,
               "material_head_sha": "a" * 40}
    subject[field] = value
    case = fixture_repo(tmp_path, old_root={"subject": subject, "escapes": [{"escape_id": "FOREIGN"}]})
    with pytest.raises(ValueError, match="subject identity is malformed"):
        proof(case)

@pytest.mark.parametrize(("shape", "expected"), [
    ("missing-top", r"audit-source envelope missing: head_sha, status"),
    ("missing-scope", r"audit-source envelope missing: identity.issue_number, identity.pull_request_number"),
    ("wrong-container", r"audit-source identity must be an object"),
    ("wrong-value", r"audit-source values do not match the expected target or rejection"),
])
def test_rejected_source_explains_first_incompatible_envelope_without_echoing_values(tmp_path, shape, expected):
    case = fixture_repo(tmp_path)
    report = json.loads(case["source"].read_text(encoding="utf-8"))
    if shape == "missing-top":
        report["verdict"] = report.pop("status")
        report.pop("head_sha")
    elif shape == "missing-scope":
        report["identity"].pop("issue_number")
        report["identity"].pop("pull_request_number")
    elif shape == "wrong-container":
        report["identity"] = "private.example/sentinel"
    else:
        report["identity"]["repository"] = "private.example/sentinel"
    case["source"].write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match=expected) as error:
        proof(case)
    assert "private.example/sentinel" not in str(error.value)


def test_diagnose_legacy_canonical_is_ok_and_does_not_rewrite_report(tmp_path):
    case = fixture_repo(tmp_path)
    report = json.loads(case["source"].read_text(encoding="utf-8"))
    before = json.loads(case["source"].read_text(encoding="utf-8"))
    diagnosis = diagnose_audit_source(report, source_sha256="f" * 64)
    assert diagnosis["format"] == "legacy-canonical"
    assert diagnosis["first_frontier"] == "ok"
    assert diagnosis["missing_fields"] == []
    assert diagnosis["preserved_finding_ids"] == []
    assert diagnosis["rejection_id"] == "audit-rejection:first-001"
    assert diagnosis["target"] == {
        "repository": REPO, "head_sha": case["audited"],
        "issue_number": 42, "pull_request_number": 99,
    }
    assert diagnosis["origin"] == "unsigned-legacy"
    assert diagnosis["next_action"] == "prove-first-escape-in-git"
    assert diagnosis["source_sha256"] == "f" * 64
    assert report == before


def test_diagnose_legacy_verdict_issue_127_style_blocks_with_status_missing(tmp_path):
    case = fixture_repo(tmp_path)
    report = {
        "schema_version": 1,
        "head_sha": case["audited"],
        "identity": {
            "repository": REPO, "base_sha": "a" * 40, "head_sha": case["audited"],
            "pull_request_number": 99, "issue_number": 42,
        },
        "verdict": "REPROVADA",
        "coverage": "comprehensive",
        "findings": [{"id": "A-001", "status": "open", "disposition": "blocking"}],
        "rejection_id": "audit-rejection:synthetic-127-001",
    }
    diagnosis = diagnose_audit_source(report)
    assert diagnosis["format"] == "legacy-verdict"
    assert diagnosis["first_frontier"] == "format-incompatible"
    assert diagnosis["missing_fields"] == ["status"]
    assert diagnosis["preserved_finding_ids"] == ["A-001"]
    assert diagnosis["origin"] == "unsigned-legacy"
    assert diagnosis["next_action"] == "reissue-canonical-audit-in-separate-context"
    case["source"].write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="frontier=format-incompatible"):
        proof(case)


def test_diagnose_garmin_style_rejection_lists_exact_missing_fields_and_stays_blocked(tmp_path):
    case = fixture_repo(tmp_path)
    report = {
        "schema_version": 1,
        "identity": {
            "repository": REPO,
            "base_sha": "b" * 40,
            "head_sha": case["audited"],
            "published_handoff_head_sha": case["material"],
            "material_merge_preview_sha": "c" * 40,
            "published_merge_preview_sha": "d" * 40,
        },
        "verdict": "REPROVADA",
        "coverage": "comprehensive",
        "findings": [{
            "id": "A-002",
            "disposition": "blocking",
            "remediation_mode": "targeted-remediation",
            "root_cause": "Bootstrap isolation test validates the entire HEAD tree and rejects the certificate-authorized result-only paths on publication.",
        }],
        "blocking_ids": ["A-002"],
        "release_gate_satisfied": False,
        "mode": "independent",
        "contract_version": "2026-08-20.3",
        "rejection_id": "audit-rejection:synthetic-first-002",
    }
    diagnosis = diagnose_audit_source(report)
    assert diagnosis["format"] == "legacy-verdict"
    assert diagnosis["first_frontier"] == "format-incompatible"
    assert diagnosis["missing_fields"] == [
        "head_sha", "identity.issue_number", "identity.pull_request_number", "status",
    ]
    assert diagnosis["preserved_finding_ids"] == ["A-002"]
    assert diagnosis["origin"] == "unsigned-legacy"
    assert diagnosis["rejection_id"] == "audit-rejection:synthetic-first-002"
    assert diagnosis["target"] == {"repository": REPO, "head_sha": case["audited"]}
    assert diagnosis["next_action"] == "reissue-canonical-audit-in-separate-context"
    case["source"].write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match=r"audit-source envelope missing: head_sha, identity\.issue_number, identity\.pull_request_number, status; frontier=format-incompatible"):
        proof(case)


def test_diagnose_signed_external_audit_v3_is_origin_unproven_without_registry(tmp_path):
    from audit_signature import sign_report
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    case = fixture_repo(tmp_path)
    report = {
        "schema_version": 3,
        "report_id": "00000000-0000-0000-0000-000000000000",
        "generated_by": "auditar-issue",
        "repository": REPO,
        "issue": 42,
        "head_sha": case["audited"],
        "base_sha": "a" * 40,
        "verdict": "rejected",
        "findings": [{"id": "A-002", "severity": "high", "description": "synthetic"}],
        "recommendations": [],
        "rejection_id": "audit-rejection:synthetic-v3-001",
        "independent": True,
    }
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    sign_report(report, pem, None, "test-auditor", "2026-12-04T00:00:00+00:00")
    diagnosis = diagnose_audit_source(report)
    assert diagnosis["format"] == "external-audit-v3"
    assert diagnosis["first_frontier"] == "origin-unproven"
    assert diagnosis["origin"] == "signed-external"
    assert diagnosis["missing_fields"] == ["identity", "status"]
    assert diagnosis["preserved_finding_ids"] == ["A-002"]
    # The normalized identity now also names the issue carried by the external envelope.
    assert diagnosis["target"] == {"repository": REPO, "issue_number": 42, "head_sha": case["audited"]}
    assert diagnosis["next_action"] == "reissue-canonical-audit-in-separate-context"
    case["source"].write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="frontier=origin-unproven"):
        proof(case)


def test_diagnose_controller_audit_shape_is_format_incompatible(tmp_path):
    case = fixture_repo(tmp_path)
    report = {
        "schema_version": 3,
        "mode": "controller-adversarial",
        "verdict": "Reprovado",
        "head_sha": case["audited"],
        "identity": {
            "repository": REPO, "head_sha": case["audited"],
            "issue_number": 42, "pull_request_number": 99,
        },
        "findings": [{"id": "A-003", "disposition": "blocking"}],
        "rejection_id": "audit-rejection:synthetic-ctrl-001",
    }
    diagnosis = diagnose_audit_source(report)
    assert diagnosis["format"] == "controller-audit-v5"
    assert diagnosis["first_frontier"] == "format-incompatible"
    assert diagnosis["missing_fields"] == ["status"]
    assert diagnosis["preserved_finding_ids"] == ["A-003"]
    assert diagnosis["origin"] == "unknown"


def test_diagnose_ok_envelope_with_missing_certification_evidence_is_partial_collection(tmp_path):
    case = fixture_repo(tmp_path)
    report = json.loads(case["source"].read_text(encoding="utf-8"))
    complete = diagnose_audit_source(report, evidence_present={
        "audit-remediation": True, "learning-closure": True,
        "audit-escape-closure": True, "previous-audit-escape-closure": True,
    })
    assert complete["format"] == "legacy-canonical"
    assert complete["first_frontier"] == "ok"
    partial = diagnose_audit_source(report, evidence_present={
        "audit-remediation": True, "learning-closure": False,
        "audit-escape-closure": True, "previous-audit-escape-closure": True,
    })
    assert partial["format"] == "legacy-canonical"
    assert partial["first_frontier"] == "partial-collection"
    assert partial["next_action"] == "supply-missing-mandatory-evidence"
    # An ok envelope is not a certification: the missing evidence still has to
    # be supplied and validated by the certification chain; this diagnosis
    # only names the frontier, it does not unblock prepare_actions_handoff.
    assert partial["missing_fields"] == []


def test_diagnose_unknown_envelope_never_becomes_approval():
    diagnosis = diagnose_audit_source({"note": "not an audit report"})
    assert diagnosis["format"] == "unknown"
    assert diagnosis["first_frontier"] == "format-incompatible"
    assert diagnosis["origin"] == "unknown"
    assert diagnosis["missing_fields"] == ["head_sha", "identity", "rejection_id", "status"]
    assert diagnosis["preserved_finding_ids"] == []
    assert diagnosis["rejection_id"] is None
    assert diagnosis["target"] == {}
    assert diagnosis["next_action"] == "reissue-canonical-audit-in-separate-context"


def test_anchor_reports_target_mismatch_frontier_for_divergent_identity(tmp_path):
    case = fixture_repo(tmp_path)
    report = json.loads(case["source"].read_text(encoding="utf-8"))
    report["identity"]["repository"] = "other/repo"
    case["source"].write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match=r"audit-source values do not match the expected target or rejection; frontier=target-mismatch"):
        proof(case)


def _mutate_legacy_identity(value, corruption, repo, history_tree, historical_base, start, issue, ledger):
    if corruption == "missing-base":
        value["identity"].pop("base_sha")
    elif corruption == "missing-base-object":
        value["identity"]["base_sha"] = "f" * 40
    elif corruption == "non-ancestral-base":
        value["identity"]["base_sha"] = git(repo, "commit-tree", history_tree, "-m", "unrelated root")
    elif corruption == "preview-parents":
        wrong_preview = git(repo, "commit-tree", history_tree, "-p", start, "-p", historical_base, "-m", "reversed")
        value["identity"].update(merge_preview_sha=wrong_preview, material_merge_preview_sha=wrong_preview)
    elif corruption == "preview-tree":
        base_tree = git(repo, "rev-parse", historical_base + "^{tree}")
        wrong_preview = git(repo, "commit-tree", base_tree, "-p", historical_base, "-p", start, "-m", "different tree")
        value["identity"].update(merge_preview_sha=wrong_preview, material_merge_preview_sha=wrong_preview)
    elif corruption == "preview-missing":
        value["identity"].update(merge_preview_sha="f" * 40, material_merge_preview_sha="f" * 40)
    elif corruption == "preview-conflict":
        value["identity"]["merge_preview_sha"] = "f" * 40
    elif corruption == "authority-zero":
        value["release_authority"] = 0
    elif corruption == "authority-one":
        value["release_authority"] = 1
    elif corruption == "authority-null":
        value["release_authority"] = None
    elif corruption == "authority-false":
        value["release_authority"] = False
    elif corruption == "phase-null":
        value["phase"] = None
    elif corruption == "scope-start":
        value["scope"]["work_item_start_sha"] = "f" * 40
    elif corruption == "scope-digest":
        value["scope"]["issue_delta_sha256"] = "f" * 64
    elif corruption == "scope-path":
        value["scope"]["issue_changed_paths"] = ["fake.txt"]
    elif corruption == "identity-conflict":
        value["identity"].update(repository="another/repo", issue_number=42, pull_request_number=99)
    elif corruption == "top-identity-conflict":
        value["repository"] = "another/repo"
    elif corruption == "subject-type":
        value["subject"]["work_item_number"] = str(issue)
    elif corruption == "ref-malformed":
        value["subject"]["base_ref"] = "../main"
    elif corruption == "ref-conflict":
        value["subject"]["head_ref"] = value["subject"]["base_ref"]
    elif corruption == "policy-path":
        value["certificate_commit_policy"]["allowed_paths"].append(".audit/entregar-issue/../README.md")
    elif corruption == "policy-duplicate":
        value["certificate_commit_policy"]["allowed_paths"].append(str(ledger.relative_to(repo)))
    elif corruption == "contract":
        value["contract_version"] = "wrong"
    elif corruption == "compound":
        value["identity"]["base_sha"] = "f" * 40
        value["release_authority"] = 0
        value["scope"]["issue_delta_sha256"] = "f" * 64
    else:
        raise AssertionError("unknown synthetic corruption")


def legacy_publication(tmp_path: Path, *, issue=40, pr=80, repo_name=REPO,
                       corruption=None, candidate_only=False):
    """Synthetic historical result child, independently anchored in a pre-candidate base."""
    import hashlib

    case = fixture_repo(tmp_path)
    repo = case["repo"]
    start = case["material"]
    historical_base = case["audited"]
    history_tree = git(repo, "rev-parse", start + "^{tree}")
    preview = git(repo, "commit-tree", history_tree, "-p", historical_base, "-p", start, "-m", "historical preview")
    scope_paths = git(repo, "diff", "--name-only", historical_base, start).splitlines()
    scope_payload = {"work_item_start_sha": historical_base, "material_head_sha": start,
                     "issue_changed_paths": sorted(set(scope_paths))}
    scope_digest = hashlib.sha256(json.dumps(scope_payload, ensure_ascii=False, sort_keys=True,
                                             separators=(",", ":")).encode()).hexdigest()
    root = repo / ".audit/entregar-issue"
    old = {"schema_version": 1, "contract_version": "2026-08-20.3",
           "head_sha": start, "escapes": [{"escape_id": "LEGACY-001"}]}
    old_raw = json.dumps(old).encode()
    spec = {"schema_version": 1, "repository": repo_name, "issue": issue}
    spec_raw = json.dumps(spec).encode()

    def desc(name, data):
        h = hashlib.sha256(data).hexdigest()
        return {"name": name, "sha256": h, "logical_sha256": h, "logical_size": len(data)}

    root.mkdir(parents=True, exist_ok=True)
    ledger, cert, snapshot = (root / name for name in ("audit-escape-closure.json", "handoff-ready.json",
                                                        "specification-snapshot.json"))
    ledger.write_bytes(old_raw)
    snapshot.write_bytes(spec_raw)
    value = {"schema_version": 2, "status": "ready",
             "identity": {"head_sha": start, "material_head_sha": start},
             "subject": {"repository": repo_name, "issue_number": issue, "pull_request_number": pr,
                         "work_item_kind": "issue", "work_item_number": issue, "pull_request": pr,
                         "base_ref": "main", "head_ref": "feature/historical"},
             "scope": {"schema_version": 1, **scope_payload, "issue_delta_sha256": scope_digest},
             "certificate_commit_policy": {"mode": "result-only-child",
                 "allowed_paths": [str(path.relative_to(repo)) for path in (ledger, cert, snapshot)]},
             "artifacts": {"audit_escape_closure": desc(ledger.name, old_raw),
                           "specification_snapshot": desc(snapshot.name, spec_raw)}}
    value["contract_version"] = "2026-08-20.3"
    # setdefault preserves the original auditor's injected contradictory base.
    value["identity"].setdefault("base_sha", historical_base)
    value["identity"]["merge_preview_sha"] = preview
    value["identity"]["material_merge_preview_sha"] = preview
    if corruption == "descriptor":
        value["artifacts"]["audit_escape_closure"]["sha256"] = "0" * 64
    elif corruption == "spec":
        value["subject"]["issue_number"] = issue + 1
    elif corruption == "material":
        value["identity"]["material_head_sha"] = "1" * 40
    elif corruption == "unpublished":
        value["status"] = "prepared"
    elif corruption == "prepared-marker":
        # A status string must not grant final authority to a preparation.
        value["prepared_artifacts"] = {}
    elif corruption == "bytes":
        ledger.write_bytes(old_raw + b"\n")
    elif corruption == "non-result":
        (repo / "source.txt").write_text("material change")
    elif corruption is not None:
        _mutate_legacy_identity(value, corruption, repo, history_tree, historical_base, start, issue, ledger)
    cert.write_text(json.dumps(value))
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "historical result publication")
    historical = git(repo, "rev-parse", "HEAD")
    case["audited"] = commit(repo, "new-target-audited")
    case["material"] = commit(repo, "new-target-fixed")
    source = json.loads(case["source"].read_text())
    source["identity"]["head_sha"] = source["head_sha"] = case["audited"]
    case["source"].write_text(json.dumps(source))
    case["base"] = start if candidate_only else historical
    case["legacy_raw"] = ledger.read_bytes()
    case["ledger"] = ledger
    return case


def test_legacy_foreign_ledger_proved_on_trusted_base_without_changing_bytes(tmp_path):
    case = legacy_publication(tmp_path)
    receipt = proof(case, trusted_base_sha=case["base"])
    assert receipt["foreign_target_paths"] == [".audit/entregar-issue/audit-escape-closure.json"]
    assert case["ledger"].read_bytes() == case["legacy_raw"]
    assert "subject" not in json.loads(case["legacy_raw"])
    provenance = receipt["legacy_foreign_proofs"][0]["legacy_provenance"]
    parents = git(case["repo"], "rev-list", "--parents", "-n", "1", provenance["historical_preview_sha"]).split()
    assert parents == [provenance["historical_preview_sha"], provenance["historical_base_sha"],
                       json.loads(case["legacy_raw"])["head_sha"]]


@pytest.mark.parametrize("kwargs", [
    {"issue": 42}, {"pr": 99}, {"repo_name": "foreign/repo"},
    {"corruption": "descriptor"}, {"corruption": "spec"}, {"corruption": "material"},
    {"corruption": "unpublished"}, {"corruption": "prepared-marker"}, {"corruption": "bytes"}, {"corruption": "non-result"},
    {"candidate_only": True},
    *({"corruption": variant} for variant in (
        "missing-base", "missing-base-object", "non-ancestral-base", "preview-parents", "preview-tree",
        "preview-missing", "preview-conflict", "authority-zero", "authority-one", "authority-null",
        "authority-false", "phase-null", "scope-start", "scope-digest", "scope-path",
        "identity-conflict", "top-identity-conflict", "subject-type", "ref-malformed", "ref-conflict", "policy-path", "policy-duplicate", "contract", "compound",
    )),
])
def test_legacy_origin_missing_conflicting_or_candidate_only_blocks(tmp_path, kwargs):
    case = legacy_publication(tmp_path, **kwargs)
    with pytest.raises((ValueError, subprocess.CalledProcessError)):
        proof(case, trusted_base_sha=case["base"])


def test_legacy_ledger_without_independent_trusted_base_remains_blocked(tmp_path):
    case = legacy_publication(tmp_path)
    with pytest.raises(ValueError, match="lacks subject"):
        proof(case)


def test_legacy_history_shallow_never_establishes_absence(tmp_path):
    case = legacy_publication(tmp_path)
    (case["repo"] / ".git/shallow").write_text(case["base"] + "\n")
    with pytest.raises(ValueError, match="complete Git history"):
        proof(case, trusted_base_sha=case["base"])


def test_legacy_same_target_deleted_still_blocks(tmp_path):
    case = legacy_publication(tmp_path, issue=42)
    case["ledger"].unlink()
    case["material"] = commit(case["repo"], "erased ledger")
    with pytest.raises(ValueError, match="snapshot required"):
        proof(case, trusted_base_sha=case["base"])


def test_legacy_conflicting_historical_publications_are_ambiguous(tmp_path):
    import hashlib

    case = legacy_publication(tmp_path)
    repo, root = case["repo"], case["ledger"].parent
    first = case["base"]
    first_certificate = json.loads((root / "handoff-ready.json").read_bytes())
    old_raw = case["legacy_raw"]
    parent = first_certificate["identity"]["material_head_sha"]
    git(repo, "checkout", "-qb", "alternate-history", parent)
    root.mkdir(parents=True, exist_ok=True)
    (root / "audit-escape-closure.json").write_bytes(old_raw)
    spec = json.dumps({"schema_version": 1, "repository": REPO, "issue": 41}).encode()
    (root / "specification-snapshot.json").write_bytes(spec)
    first_certificate["subject"].update(issue_number=41, work_item_number=41, pull_request=81, pull_request_number=81)
    digest = hashlib.sha256(spec).hexdigest()
    first_certificate["artifacts"]["specification_snapshot"].update(sha256=digest, logical_sha256=digest, logical_size=len(spec))
    (root / "handoff-ready.json").write_text(json.dumps(first_certificate))
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "conflicting result publication")
    alternate = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "--detach", first)
    git(repo, "merge", "-s", "ours", "--no-ff", "-m", "both historical publications", alternate)
    case["base"] = git(repo, "rev-parse", "HEAD")
    case["audited"] = commit(repo, "new rejected")
    case["material"] = commit(repo, "new corrected")
    source = json.loads(case["source"].read_text())
    source["head_sha"] = source["identity"]["head_sha"] = case["audited"]
    case["source"].write_text(json.dumps(source))
    with pytest.raises(ValueError, match="ambiguous"):
        proof(case, trusted_base_sha=case["base"])

def test_existing_explicit_foreign_subject_compatibility_and_untrusted_derived_marker(tmp_path):
    foreign = {"subject": {"repository": REPO, "issue_number": 40, "pull_request_number": 99,
                           "material_head_sha": "a" * 40,
                           "legacy_provenance": {"publication_sha": "f" * 40}},
               "escapes": [{"escape_id": "FOREIGN"}]}
    receipt = proof(fixture_repo(tmp_path, old_root=foreign))
    assert receipt["foreign_target_paths"] == [".audit/entregar-issue/audit-escape-closure.json"]
    assert "legacy_foreign_proofs" not in receipt
