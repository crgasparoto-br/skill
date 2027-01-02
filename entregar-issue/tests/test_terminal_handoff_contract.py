from __future__ import annotations

import hashlib
import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "validate_terminal_handoff.py"
EVIDENCE_SHA = hashlib.sha256(b"canonical negative").hexdigest()


def _write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def _fixture(base: Path, material: str = "a" * 40, base_sha: str = "b" * 40):
    artifacts = base / "artifacts"
    artifacts.mkdir()
    names = {
        "specification_snapshot": "specification-snapshot.json",
        "requirement_closure": "requirement-closure.json",
        "requirement_attack_matrix": "requirement-attack-matrix.json",
        "risk_saturation": "risk-saturation.json",
        "inherited_controls": "inherited-controls.json",
    }
    artifact_entries = {}
    for key, name in names.items():
        path = artifacts / name
        if key == "specification_snapshot":
            _write_json(path, {
                "schema_version": 1,
                "repository": "owner/repo",
                "issue": 42,
                "primary_source_id": "SRC-ISSUE",
                "sources": [],
            })
        else:
            path.write_text("{}\n", encoding="utf-8")
        artifact_entries[key] = {"name": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    cert = base / "handoff-ready.json"
    allowed = [".audit/entregar-issue/handoff-ready.json"] + [
        f".audit/entregar-issue/{name}" for name in names.values()
    ]
    _write_json(cert, {
        "schema_version": 2,
        "status": "ready",
        "subject": {
            "repository": "owner/repo",
            "issue_number": 42,
            "pull_request_number": 99,
            "work_item_kind": "issue",
            "work_item_number": 42,
            "pull_request": 99,
            "base_ref": "develop",
            "head_ref": "feature/test",
        },
        "identity": {"head_sha": material, "material_head_sha": material, "base_sha": base_sha},
        "certificate_commit_policy": {"mode": "result-only-child", "allowed_paths": allowed},
        "contract_version": "2026-08-20.3",
        "producer": {"skill": "entregar-issue", "skill_sha256": "c" * 64},
        "artifacts": artifact_entries,
        "previous_independent_rejection": False,
    })
    return cert, artifacts, allowed


def _run(
    cert: Path, artifacts: Path, material: str, published: str, parent: str, paths: list[str],
    *, repository: str = "owner/repo", work_item_kind: str = "issue", work_item_number: int = 42,
    issue_number: int | None = None, pull_request: int | None = 99, material_parent_inherited: Path | None = None,
    material_parent_escape: Path | None = None, previous_inherited: Path | None = None,
    previous_escape: Path | None = None, current: str | None = None,
    current_parent: str | None = None, current_paths: list[str] | None = None,
    post_handoff_paths: list[str] | None = None, proof_out: Path | None = None,
    material_parent_repository: Path | None = None, base_sha: str = "b" * 40,
):
    cmd = [
        sys.executable, str(SCRIPT),
        "--certificate", str(cert),
        "--repository", repository,
        "--work-item-kind", work_item_kind,
        "--work-item-number", str(work_item_number),
        "--artifacts-dir", str(artifacts),
        "--material-head-sha", material,
        "--published-head-sha", published,
        "--published-parent-sha", parent,
        "--current-head-sha", current or published,
        "--current-parent-sha", current_parent or parent,
        "--base-sha", base_sha,
        "--base-ref", "develop",
        "--head-ref", "feature/test",
        "--contract-version", "2026-08-20.3",
    ]
    canonical_issue = issue_number if issue_number is not None else (work_item_number if work_item_kind == "issue" else None)
    if canonical_issue is not None:
        cmd += ["--issue-number", str(canonical_issue)]
    if pull_request is not None:
        cmd += ["--pull-request-number", str(pull_request)]
    if material_parent_inherited is not None:
        cmd += ["--material-parent-inherited-controls", str(material_parent_inherited)]
    if material_parent_escape is not None:
        cmd += ["--material-parent-audit-escape-closure", str(material_parent_escape)]
    if material_parent_repository is not None:
        cmd += ["--material-parent-repository", str(material_parent_repository)]
    if previous_inherited is not None:
        cmd += ["--previous-inherited-controls", str(previous_inherited)]
    if previous_escape is not None:
        cmd += ["--previous-audit-escape-closure", str(previous_escape)]
    if proof_out is not None:
        cmd += ["--proof-out", str(proof_out)]
    for path in paths:
        cmd += ["--published-changed-path", path]
    for path in (current_paths if current_paths is not None else paths):
        cmd += ["--current-changed-path", path]
    for path in (post_handoff_paths or []):
        cmd += ["--post-handoff-changed-path", path]
    return subprocess.run(cmd, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def test_terminal_guard_requires_actual_published_child() -> None:
    with tempfile.TemporaryDirectory() as td:
        material = "a" * 40
        cert, artifacts, _allowed = _fixture(Path(td), material)
        proc = _run(cert, artifacts, material, material, material, [".audit/entregar-issue/handoff-ready.json"])
        assert proc.returncode == 2
        assert "remote head is still the material head" in proc.stdout


def test_terminal_guard_rejects_material_path_in_handoff_child() -> None:
    with tempfile.TemporaryDirectory() as td:
        material = "a" * 40
        published = "d" * 40
        cert, artifacts, _allowed = _fixture(Path(td), material)
        proc = _run(cert, artifacts, material, published, material, [".audit/entregar-issue/handoff-ready.json", "server/app.ts"])
        assert proc.returncode == 2
        assert "non-handoff paths" in proc.stdout


def test_terminal_guard_accepts_direct_result_only_child() -> None:
    with tempfile.TemporaryDirectory() as td:
        material = "a" * 40
        published = "d" * 40
        cert, artifacts, _allowed = _fixture(Path(td), material)
        proc = _run(cert, artifacts, material, published, material, [".audit/entregar-issue/handoff-ready.json"])
        assert proc.returncode == 0, proc.stdout
        assert "owner/repo issue #42" in proc.stdout
        assert "READY: terminal handoff published" in proc.stdout


def test_terminal_guard_writes_machine_readable_ready_proof() -> None:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        material = "a" * 40
        published = "d" * 40
        cert, artifacts, _allowed = _fixture(base, material)
        proof = base / "terminal-handoff-proof.json"
        proc = _run(
            cert,
            artifacts,
            material,
            published,
            material,
            [".audit/entregar-issue/handoff-ready.json"],
            proof_out=proof,
        )
        assert proc.returncode == 0, proc.stdout
        payload = json.loads(proof.read_text(encoding="utf-8"))
        assert payload["status"] == "READY"
        assert payload["audit_transport"] == "certified-handoff"
        assert payload["material_head_sha"] == material
        assert payload["published_handoff_head_sha"] == published
        assert payload["current_head_sha"] == published
        assert payload["issue_number"] == 42
        assert payload["pull_request_number"] == 99


def test_terminal_guard_rejects_material_commit_after_valid_handoff() -> None:
    """Regression: material M -> handoff H -> later material commit P must refreeze."""
    with tempfile.TemporaryDirectory() as td:
        material = "a" * 40
        published_handoff = "d" * 40
        current_material = "e" * 40
        cert, artifacts, _allowed = _fixture(Path(td), material)
        proc = _run(
            cert, artifacts, material, published_handoff, material,
            [".audit/entregar-issue/handoff-ready.json"],
            current=current_material,
            current_parent=published_handoff,
            current_paths=["server/modules/example/new-regression.test.ts"],
            post_handoff_paths=["server/modules/example/new-regression.test.ts"],
        )
        assert proc.returncode == 2
        assert "current remote head moved after handoff publication" in proc.stdout
        assert "post-handoff material write detected" in proc.stdout
        assert "RECOVERY: post-write-refreeze" in proc.stdout


def test_terminal_guard_requires_full_post_handoff_compare_when_head_moved() -> None:
    with tempfile.TemporaryDirectory() as td:
        material = "a" * 40
        published_handoff = "d" * 40
        current = "e" * 40
        cert, artifacts, _allowed = _fixture(Path(td), material)
        proc = _run(
            cert, artifacts, material, published_handoff, material,
            [".audit/entregar-issue/handoff-ready.json"],
            current=current,
            current_parent=published_handoff,
            current_paths=[".audit/entregar-issue/handoff-ready.json"],
        )
        assert proc.returncode == 2
        assert "post-handoff comparison paths are required" in proc.stdout


def test_terminal_guard_rejects_stale_publication_observation_even_without_material_path() -> None:
    with tempfile.TemporaryDirectory() as td:
        material = "a" * 40
        published_handoff = "d" * 40
        current = "e" * 40
        cert, artifacts, _allowed = _fixture(Path(td), material)
        proc = _run(
            cert, artifacts, material, published_handoff, material,
            [".audit/entregar-issue/handoff-ready.json"],
            current=current,
            current_parent=published_handoff,
            current_paths=[".audit/entregar-issue/handoff-ready.json"],
            post_handoff_paths=[".audit/entregar-issue/handoff-ready.json"],
        )
        assert proc.returncode == 2
        assert "current remote head moved after handoff publication" in proc.stdout
        assert "RECOVERY: terminal-head-reconciliation-required" in proc.stdout


def test_terminal_guard_rejects_handoff_subject_from_another_work_item() -> None:
    with tempfile.TemporaryDirectory() as td:
        material = "a" * 40
        published = "d" * 40
        cert, artifacts, _allowed = _fixture(Path(td), material)
        proc = _run(cert, artifacts, material, published, material, [".audit/entregar-issue/handoff-ready.json"], work_item_number=43)
        assert proc.returncode == 2
        assert "certificate subject work_item_number differs" in proc.stdout
        assert "specification snapshot issue differs" in proc.stdout


def test_terminal_guard_rejects_forged_current_subject_with_stale_snapshot() -> None:
    with tempfile.TemporaryDirectory() as td:
        material = "a" * 40
        published = "d" * 40
        cert, artifacts, _allowed = _fixture(Path(td), material)
        payload = json.loads(cert.read_text(encoding="utf-8"))
        payload["subject"]["work_item_number"] = 43
        _write_json(cert, payload)
        proc = _run(cert, artifacts, material, published, material, [".audit/entregar-issue/handoff-ready.json"], work_item_number=43)
        assert proc.returncode == 2
        assert "specification snapshot issue differs" in proc.stdout


def test_pending_ci_delegates_before_terminal_handoff() -> None:
    terminal = (ROOT / "references" / "terminal-handoff.md").read_text(encoding="utf-8")
    remote = (ROOT / "references" / "remote-gate.md").read_text(encoding="utf-8")
    efficiency = (ROOT / "references" / "controller-execution-efficiency.md").read_text(encoding="utf-8")
    assert "handoff_required_before_return" not in terminal  # machine rule lives in ci-ownership.json
    assert "transferir ownership para `corrigir-ci`" in terminal
    assert "nao responder com pendencia remota" in remote
    assert "CI terminal verde" in efficiency


def test_terminal_systemic_reaudit_guard_requires_historical_snapshots() -> None:
    with tempfile.TemporaryDirectory() as td:
        material = "a" * 40
        published = "d" * 40
        cert, artifacts, _allowed = _fixture(Path(td), material)
        payload = json.loads(cert.read_text(encoding="utf-8"))
        payload["previous_independent_rejection"] = True
        payload["evidence_profile"] = "critical"
        payload["remediation_mode"] = "systemic-remediation"
        _write_json(cert, payload)
        proc = _run(cert, artifacts, material, published, material, [".audit/entregar-issue/handoff-ready.json"])
        assert proc.returncode == 2
        assert "systemic terminal re-audit handoff requires previous inherited-controls snapshot" in proc.stdout
        assert "requires previous snapshot or first-escape proof" in proc.stdout


def test_terminal_targeted_reaudit_does_not_require_previous_inherited_controls() -> None:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        material = "a" * 40
        published = "d" * 40
        cert, artifacts, _allowed = _fixture(base, material)
        previous_escape = base / "previous-audit-escape-closure.json"
        _write_json(previous_escape, {"schema_version": 1, "escapes": []})
        payload = json.loads(cert.read_text(encoding="utf-8"))
        payload["previous_independent_rejection"] = True
        payload["evidence_profile"] = "standard"
        payload["remediation_mode"] = "targeted-remediation"
        _write_json(cert, payload)
        proc = _run(
            cert, artifacts, material, published, material,
            [".audit/entregar-issue/handoff-ready.json"],
            previous_escape=previous_escape,
        )
        assert proc.returncode == 2
        assert "previous inherited-controls snapshot" not in proc.stdout


def test_terminal_guard_forwards_target_binding_for_previous_rejection_success() -> None:
    """Regression: the readiness subprocess needs --target-repository/--issue-number/--pull-request-number
    whenever the certificate carries previous_independent_rejection, or a legitimately
    target-bound audit-escape-closure is rejected as unbound and the terminal handoff
    for a post-rejection re-audit is always blocked."""
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        material = "a" * 40
        published = "d" * 40
        cert, artifacts, _allowed = _fixture(base, material)

        _write_json(artifacts / "requirement-closure.json", {
            "obligations": [{
                "id": "OBL-001",
                "disposition": "covered",
                "flags": ["structural", "canonical-path"],
            }],
            "structural_invariant_closures": {
                "status": "passed",
                "applicability_reason": "A specialized parser competes with a canonical parser.",
                "entries": [{
                    "id": "SIC-001",
                    "obligation_ids": ["OBL-001"],
                    "plausible_wrong_implementation": "The specialized parser drops semantic_field and a later handler masks it.",
                    "negative_control_evidence": ["EV-CANON-DIVERGENCE-001"],
                }],
                "unresolved_invariants": [],
            },
            "read_model_closures": {"status": "not-applicable", "applicability_reason": "No read model contract is exercised by this synthetic fixture."},
            "canonical_source_consistency": {"status": "not-applicable", "applicability_reason": "No competing data source is part of this synthetic fixture."},
            "documentation_consistency": {"status": "not-applicable", "applicability_reason": "No documentation contract transition is part of this synthetic fixture."},
            "scope_reduction_review": {"status": "passed", "matches": []},
            "pass_c": {"status": "passed"},
        })
        _write_json(artifacts / "requirement-attack-matrix.json", {
            "schema_version": 1,
            "head_sha": material,
            "requirements": [{
                "requirement_id": "REQ-001",
                "obligation_ids": ["OBL-001"],
                "risk_families": ["structural-contract"],
                "risk_surfaces": [{"risk_family": "structural-contract", "surface": "canonical-parser-path", "reason": "A specialized parser competes with the canonical parser path."}],
                "plausible_wrong_implementation": "The specialized parser bypasses the canonical parser and silently drops one semantic field.",
                "positive_control": {"id": "POS-001", "status": "passed", "head_sha": material, "evidence": "positive.log"},
                "negative_controls": [{
                    "id": "CANON-DIVERGENCE-001", "status": "passed", "head_sha": material,
                    "evidence_path": "negative.log", "evidence_sha256": EVIDENCE_SHA,
                    "risk_family": "structural-contract", "surface": "canonical-parser-path", "dimension": "canonical-precedence",
                    "failure_mode": "The specialized parser intercepts before the canonical parser and drops semantics.",
                    "plausible_wrong_implementation": "Keep a specialized parser that bypasses the canonical path while happy-path fixtures remain equivalent.",
                    "control_type": "scenario", "procedure": "Feed divergent semantic fields through specialized and canonical parser paths.",
                    "expected": "The canonical parser remains authoritative for every semantic field.",
                    "observed": "The divergence control preserved the canonical parser as authoritative.",
                    "sibling_cases": [{"id": "S1", "surface": "canonical-parser-path", "dimension": "semantic-field-parity", "status": "passed"}],
                }],
                "regression_controls": [{"id": "REG-001", "status": "passed", "head_sha": material, "evidence": "regression.log"}],
            }],
            "uncovered_requirements": [],
        })
        canonical_families = ["authorization", "tenant-isolation", "public-boundary", "reference-liveness", "temporal-consistency", "temporal-destination", "concurrency-atomicity", "idempotency", "rollback", "historical-immutability", "structural-contract", "documentation"]
        _write_json(artifacts / "risk-saturation.json", {
            "schema_version": 1, "head_sha": material,
            "families": [{
                "family": name,
                "applicable": name == "structural-contract",
                "reason": "Structural canonical path requirement." if name == "structural-contract" else "Not applicable to this fixture.",
                "control_ids": ["CANON-DIVERGENCE-001"] if name == "structural-contract" else [],
                "dimensions": [{"surface": "canonical-parser-path", "reason": "A specialized parser competes with the canonical parser path.", "control_ids": ["CANON-DIVERGENCE-001"], "status": "passed"}] if name == "structural-contract" else [],
                "status": "passed" if name == "structural-contract" else "not-applicable",
            } for name in canonical_families],
            "material_families_missing_controls": [],
        })
        _write_json(artifacts / "inherited-controls.json", {
            "schema_version": 1, "head_sha": material,
            "source_audits": ["audit-prior"],
            "controls": [{"id": "CANON-DIVERGENCE-001", "status": "passed", "head_sha": material, "subject_sha": material, "control_type": "scenario", "procedure": "Feed divergent semantic fields through specialized and canonical parser paths on the frozen candidate.", "expected": "The canonical parser remains authoritative for every semantic field.", "observed": "The divergent fixture preserved canonical precedence and semantic field parity.", "evidence": "negative.log", "evidence_sha256": EVIDENCE_SHA, "attack_control_id": "CANON-DIVERGENCE-001", "risk_family": "structural-contract", "surface": "canonical-parser-path", "dimension": "canonical-precedence"}],
            "unresolved_controls": [],
        })
        escape_payload = {
            "subject": {"repository": "owner/repo", "issue_number": 42, "pull_request_number": 99, "material_head_sha": material},
            "escape_id": "A-GENERIC-001",
            "escape_class": "canonical-path-divergence",
            "source_audit": {"rejection_id": "audit-rejection:synthetic-case", "finding_id": "A-GENERIC-001"},
            "plausible_wrong_implementation": "The specialized parser intercepts before the canonical path and drops semantics.",
            "status": "passed",
            "required_risk_families": ["structural-contract"],
            "required_attack_dimensions": [
                {"risk_family": "structural-contract", "surface": "canonical-parser-path", "dimension": "canonical-precedence"},
                {"risk_family": "structural-contract", "surface": "canonical-parser-path", "dimension": "semantic-field-parity"},
            ],
            "sibling_cases": [
                {"id": "S1", "surface": "canonical-parser-path", "dimension": "canonical-precedence", "status": "passed"},
                {"id": "S2", "surface": "canonical-parser-path", "dimension": "semantic-field-parity", "status": "passed"},
            ],
            "prevention_change": {"evidence": "structural gate"},
            "detection_change": {"evidence": "CANON-DIVERGENCE-001"},
            "revalidated_head_sha": material,
        }
        _write_json(artifacts / "audit-escape-closure.json", escape_payload)
        _write_json(artifacts / "learning-closure.json", {
            "schema_version": 1,
            "classification": "implementation-only",
            "source_event": {"kind": "independent-audit-rejection", "rejection_id": "audit-rejection:synthetic-case", "finding_ids": ["A-GENERIC-001"]},
            "generalized_learning": {"promotion_status": "not-required", "reason": "Targeted remediation only; no generic control change required."},
        })
        previous_escape = base / "previous-audit-escape-closure.json"
        _write_json(previous_escape, escape_payload)

        _write_json(artifacts / "audit-source-result.json", {"findings": [], "recommendations": []})
        source_sha256 = hashlib.sha256((artifacts / "audit-source-result.json").read_bytes()).hexdigest()
        _write_json(artifacts / "audit-remediation.json", {
            "schema_version": 1,
            "contract_version": "2026-08-20.3",
            "resolution_policy": "all-actionable-items",
            "source": {
                "rejection_id": "audit-rejection:synthetic-case",
                "audit_report_sha256": source_sha256,
                "audited_head_sha": material,
            },
            "candidate_head_sha": material,
            "remediation_mode": "targeted-remediation",
            "items": [],
            "status": "closed",
        })

        new_artifacts = {
            "requirement_attack_matrix": "requirement-attack-matrix.json",
            "risk_saturation": "risk-saturation.json",
            "inherited_controls": "inherited-controls.json",
            "audit_escape_closure": "audit-escape-closure.json",
            "learning_closure": "learning-closure.json",
            "audit_remediation": "audit-remediation.json",
            "audit_source_result": "audit-source-result.json",
        }
        payload = json.loads(cert.read_text(encoding="utf-8"))
        for key, name in new_artifacts.items():
            payload["artifacts"][key] = {"name": name, "sha256": hashlib.sha256((artifacts / name).read_bytes()).hexdigest()}
        payload["artifacts"]["requirement_closure"]["sha256"] = hashlib.sha256((artifacts / "requirement-closure.json").read_bytes()).hexdigest()
        payload["certificate_commit_policy"]["allowed_paths"] = sorted(set(payload["certificate_commit_policy"]["allowed_paths"]) | {f".audit/entregar-issue/{name}" for name in new_artifacts.values()})
        payload["previous_independent_rejection"] = True
        _write_json(cert, payload)

        proc = _run(
            cert, artifacts, material, published, material,
            [".audit/entregar-issue/handoff-ready.json"],
            previous_escape=previous_escape,
        )
        assert proc.returncode == 0, proc.stdout
        assert "READY: terminal handoff published" in proc.stdout


def _escape(escape_id: str) -> dict:
    return {
        "escape_id": escape_id,
        "escape_class": "generic-lineage-regression",
        "plausible_wrong_implementation": "Replace the cumulative ledger with only the newest remediation entry.",
        "literal_case": {"status": "passed", "procedure": "Exercise the historical escape."},
        "sibling_cases": [
            {"id": "s1", "status": "passed"},
            {"id": "s2", "status": "passed"},
        ],
        "prevention_change": {"evidence": "prevention.log"},
        "detection_change": {"evidence": "detection.log"},
        "status": "passed",
    }


def test_terminal_guard_requires_material_parent_snapshots_for_lineage_artifacts() -> None:
    with tempfile.TemporaryDirectory() as td:
        material = "a" * 40
        published = "d" * 40
        cert, artifacts, _allowed = _fixture(Path(td), material)
        payload = json.loads(cert.read_text(encoding="utf-8"))
        payload["certificate_commit_policy"]["allowed_paths"].extend([
            ".audit/entregar-issue/audit-escape-closure.json",
            ".audit/entregar-issue/inherited-controls.json",
        ])
        _write_json(cert, payload)
        proc = _run(cert, artifacts, material, published, material, [
            ".audit/entregar-issue/handoff-ready.json",
            ".audit/entregar-issue/audit-escape-closure.json",
            ".audit/entregar-issue/inherited-controls.json",
        ])
        assert proc.returncode == 2
        assert "changed inherited-controls.json without material-parent snapshot" in proc.stdout
        assert "changed audit-escape-closure.json without material-parent snapshot" in proc.stdout


def test_terminal_guard_rejects_escape_removed_between_material_parent_and_result_child() -> None:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        material = "a" * 40
        published = "d" * 40
        cert, artifacts, _allowed = _fixture(base, material)
        current_escape = artifacts / "audit-escape-closure.json"
        _write_json(current_escape, {"schema_version": 1, "escapes": [_escape("LATEST")]})
        payload = json.loads(cert.read_text(encoding="utf-8"))
        payload["artifacts"]["audit_escape_closure"] = {
            "name": current_escape.name,
            "sha256": hashlib.sha256(current_escape.read_bytes()).hexdigest(),
        }
        payload["certificate_commit_policy"]["allowed_paths"].append(
            ".audit/entregar-issue/audit-escape-closure.json"
        )
        _write_json(cert, payload)
        parent_escape = base / "material-parent-audit-escape-closure.json"
        _write_json(parent_escape, {"schema_version": 1, "escapes": [_escape("A-003")]})

        proc = _run(
            cert, artifacts, material, published, material,
            [
                ".audit/entregar-issue/handoff-ready.json",
                ".audit/entregar-issue/audit-escape-closure.json",
            ],
            material_parent_escape=parent_escape,
        )
        assert proc.returncode == 2
        assert "rejection history contradicts" in proc.stdout
        lineage = subprocess.run([sys.executable, str(ROOT / "scripts" / "validate_audit_escape_lineage.py"),
                                  "--closure", str(current_escape), "--previous-closure", str(parent_escape),
                                  "--require-previous"], capture_output=True, text=True, check=False)
        assert lineage.returncode == 2
        assert "previous escape ids disappeared: A-003" in lineage.stdout


@pytest.mark.parametrize("mutation,reason", [
    ("snapshot-missing", "without material-parent snapshot"),
    ("snapshot-tampered", "snapshot bytes differ"),
    ("snapshot-symlink", "snapshot bytes differ"),
    ("snapshot-parent-symlink", "snapshot bytes differ"),
    ("false-absence", "without material-parent snapshot"),
    ("absent-snapshot", "snapshot supplied for an absent"),
    ("missing-commit", "cannot verify material-parent"),
    ("missing-repository", "cannot verify material-parent"),
    ("parent-symlink", "unsafe Git type or symlink"),
    ("ancestor-symlink", "unsafe Git type or symlink"),
    ("parent-directory", "unsafe Git type or symlink"),
], ids=["snapshot-missing", "snapshot-tampered", "snapshot-symlink", "snapshot-parent-symlink", "false-absence", "absent-snapshot",
        "missing-commit", "missing-repository", "parent-symlink", "ancestor-symlink", "parent-directory"])
def test_terminal_parent_git_proof_rejects_untrusted_snapshots(tmp_path, mutation, reason):
    git = importlib.import_module("entregar-issue.tests.test_codebase_grounding").git
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "README.md").write_text("synthetic parent fixture\n", encoding="utf-8")
    relative = ".audit/entregar-issue/inherited-controls.json"
    parent = repo / relative
    parent.parent.mkdir(parents=True)
    raw = b'{"schema_version":1,"controls":[{"id":"historical-control"}]}\n'
    if mutation == "parent-directory":
        parent.mkdir()
        (parent / "entry.json").write_bytes(raw)
    elif mutation == "parent-symlink":
        parent.symlink_to("../../../README.md")
    elif mutation != "absent-snapshot":
        parent.write_bytes(raw)
    if mutation == "ancestor-symlink":
        (repo / ".audit").rename(repo / "elsewhere")
        (repo / ".audit").symlink_to("elsewhere", target_is_directory=True)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "material lineage")
    material = git(repo, "rev-parse", "HEAD")
    snapshot = tmp_path / "parent-inherited.json"
    snapshot.write_bytes(raw)
    if mutation in {"snapshot-missing", "false-absence"}:
        snapshot = None
    elif mutation == "snapshot-tampered":
        snapshot.write_text('{"controls":[]}', encoding="utf-8")
    elif mutation == "snapshot-symlink":
        snapshot.unlink()
        snapshot.symlink_to(parent)
    elif mutation == "snapshot-parent-symlink":
        (tmp_path / "snapshot-alias").symlink_to(repo, target_is_directory=True)
        snapshot = tmp_path / "snapshot-alias" / relative
    if mutation == "false-absence":
        git(repo, "rm", "-q", relative)
        git(repo, "commit", "-q", "-m", "later child removes lineage")
    if mutation == "missing-commit":
        material = "f" * 40
    cert, artifacts, _ = _fixture(tmp_path, material)
    result = _run(cert, artifacts, material, "d" * 40, material,
                  [".audit/entregar-issue/handoff-ready.json", relative],
                  material_parent_inherited=snapshot,
                  material_parent_repository=tmp_path / "unavailable" if mutation == "missing-repository" else repo)
    assert result.returncode == 2, result.stdout
    assert reason in result.stdout


def test_terminal_parent_git_proof_accepts_exact_snapshot(tmp_path):
    git = importlib.import_module("entregar-issue.tests.test_codebase_grounding").git
    repo = tmp_path / "repo"
    relative = ".audit/entregar-issue/inherited-controls.json"
    parent = repo / relative
    parent.parent.mkdir(parents=True)
    ledger = {"schema_version": 1, "head_sha": "a" * 40,
              "controls": [], "source_audits": [], "unresolved_controls": []}
    _write_json(parent, ledger)
    git(repo, "init", "-q")
    (repo / "README.md").write_text("base")
    git(repo, "add", "README.md")
    git(repo, "commit", "-q", "-m", "base")
    base_sha = git(repo, "rev-parse", "HEAD")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "material controls")
    material = git(repo, "rev-parse", "HEAD")
    snapshot = tmp_path / "material-inherited.json"
    snapshot.write_bytes(parent.read_bytes())
    cert, artifacts, _ = _fixture(tmp_path, material, base_sha)
    current = artifacts / "inherited-controls.json"
    _write_json(current, dict(ledger, head_sha=material))
    certificate = json.loads(cert.read_text(encoding="utf-8"))
    certificate["artifacts"]["inherited_controls"]["sha256"] = hashlib.sha256(current.read_bytes()).hexdigest()
    _write_json(cert, certificate)
    result = _run(cert, artifacts, material, "d" * 40, material,
                  [".audit/entregar-issue/handoff-ready.json", relative],
                  material_parent_inherited=snapshot, material_parent_repository=repo, base_sha=base_sha)
    assert result.returncode == 0, result.stdout

@pytest.mark.parametrize("case,expected", [
    ("unchanged-foreign", ""),
    ("same-target", "historical same-target global ledger exists"),
    ("same-issue-other-pr", "historical same-target global ledger exists"),
    ("other-issue-same-pr", "certificate lacks the published artifact"),
    ("other-repository", "historical ledger repository differs"),
    ("missing-subject", "rejection history"),
    ("malformed-subject", "previous ledger subject identity is malformed"),
    ("unknown-pr", "certificate lacks the published artifact"),
    ("malformed-ledger", "certificate lacks the published artifact"),
    ("without-repository-proof", "certificate lacks the published artifact"),
    ("tampered-snapshot", "snapshot bytes differ"),
    ("changed-without-snapshot", "without material-parent snapshot"),
    ("changed-without-artifact", "rejection history contradicts"),
    ("declared-without-artifact", "rejection history contradicts"),
])
def test_terminal_guard_distinguishes_unchanged_historical_escape(tmp_path, case, expected):
    repo = tmp_path / "repo"
    relative = ".audit/entregar-issue/audit-escape-closure.json"
    parent = repo / relative
    parent.parent.mkdir(parents=True)
    ledger = {"schema_version": 1, "escapes": [_escape("HISTORICAL")],
              "subject": {"repository": "owner/repo", "issue_number": 5,
                          "pull_request_number": 21, "material_head_sha": "c" * 40}}
    if case == "same-target":
        ledger["subject"].update(issue_number=42, pull_request_number=99)
    if case == "same-issue-other-pr":
        ledger["subject"]["issue_number"] = 42
    if case == "other-issue-same-pr":
        ledger["subject"]["pull_request_number"] = 99
    if case == "other-repository":
        ledger["subject"]["repository"] = "other/repo"
    if case == "missing-subject":
        del ledger["subject"]
    if case == "malformed-subject":
        ledger["subject"]["material_head_sha"] = "invalid"
    if case == "unknown-pr":
        ledger["subject"]["pull_request_number"] = None
    if case == "malformed-ledger":
        ledger["escapes"] = {}
    git = importlib.import_module("entregar-issue.tests.test_codebase_grounding").git
    git(repo, "init", "-q")
    (repo / "README.md").write_text("historical material")
    git(repo, "add", "README.md")
    git(repo, "commit", "-q", "-m", "historical material")
    historical_material = git(repo, "rev-parse", "HEAD")
    if case not in {"missing-subject", "malformed-subject"}:
        ledger["subject"]["material_head_sha"] = historical_material
    _write_json(parent, ledger)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "historical audit")
    base_sha = git(repo, "rev-parse", "HEAD")
    (repo / "README.md").write_text("new material")
    git(repo, "add", "README.md")
    git(repo, "commit", "-q", "-m", "material after history")
    material = git(repo, "rev-parse", "HEAD")
    snapshot = tmp_path / "material-parent-escape.json"
    snapshot.write_bytes(parent.read_bytes())
    cert, artifacts, _ = _fixture(tmp_path, material, base_sha)
    payload = json.loads(cert.read_text(encoding="utf-8"))
    paths = [".audit/entregar-issue/handoff-ready.json"]
    if case == "tampered-snapshot":
        snapshot.write_text('{"escapes":[]}', encoding="utf-8")
    if case.startswith("changed-"):
        paths.append(relative)
        payload["certificate_commit_policy"]["allowed_paths"].append(relative)
    if case == "changed-without-snapshot":
        snapshot = None
    if case == "declared-without-artifact":
        payload["artifacts"]["audit_escape_closure"] = {
            "name": "audit-escape-closure.json", "sha256": EVIDENCE_SHA,
        }
        payload["certificate_commit_policy"]["allowed_paths"].append(relative)
    _write_json(cert, payload)
    if case == "unchanged-foreign":
        (artifacts / "audit-escape-closure.json").write_bytes(parent.read_bytes())
    result = _run(cert, artifacts, material, "d" * 40, material, paths,
                  material_parent_escape=snapshot,
                  material_parent_repository=None if case == "without-repository-proof" else repo, base_sha=base_sha)
    if expected:
        assert result.returncode == 2, result.stdout
        assert expected in result.stdout, result.stdout
    else:
        assert result.returncode == 0, result.stdout
        assert "READY: terminal handoff published" in result.stdout
    assert json.loads(parent.read_text(encoding="utf-8")) == ledger
