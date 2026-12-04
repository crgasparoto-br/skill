"""The candidate never anchors its own auditor registry, and no declared view is dropped."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(TESTS))

import handoff_rejection_inputs  # noqa: E402 - resolved by the skill script path
from test_canonical_rejection_terminal import (  # noqa: E402 - sibling scenario helpers
    _reaudit,
    _scenario,
    _terminal,
    _write_json,
)

NAMES = {"derived_rejection": "derived-rejection.json", "trusted_auditors": "trusted-auditors.json"}


def _cert(names: list[str]) -> dict:
    return {"artifacts": {name: {"name": NAMES[name]} for name in names}}


def test_anchored_inputs_refuse_a_registry_the_candidate_supplies_alone(tmp_path):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    _write_json(artifacts / "derived-rejection.json", {"rejection_id": "rej"})
    cert = _cert(["derived_rejection", "trusted_auditors"])
    with pytest.raises(ValueError, match="cannot anchor its own origin"):
        handoff_rejection_inputs.anchored_inputs(cert, artifacts, None)


def test_anchored_inputs_refuse_a_candidate_registry_that_differs_from_the_operator(tmp_path):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    _write_json(artifacts / "derived-rejection.json", {"rejection_id": "rej"})
    (artifacts / "trusted-auditors.json").write_text('{"auditors": []}\n', encoding="utf-8")
    operator = tmp_path / "operator-registry.json"
    operator.write_text('{"auditors": [{"key_id": "k", "enabled": true}]}\n', encoding="utf-8")
    cert = _cert(["derived_rejection", "trusted_auditors"])
    with pytest.raises(ValueError, match="differs from the operator registry"):
        handoff_rejection_inputs.anchored_inputs(cert, artifacts, operator)


def test_anchored_inputs_accept_the_operator_registry_and_ignore_the_candidate_copy(tmp_path):
    scenario = _scenario(tmp_path)
    artifacts = scenario["artifacts"]
    operator = tmp_path / "operator-registry.json"
    operator.write_bytes(scenario["files"]["trusted_auditors"].read_bytes())
    cert = _cert(["derived_rejection", "trusted_auditors"])
    view, registry = handoff_rejection_inputs.anchored_inputs(cert, artifacts, operator)
    assert view["rejection_id"] == scenario["view"]["rejection_id"]
    assert registry == json.loads(operator.read_text(encoding="utf-8"))
    assert handoff_rejection_inputs.anchored_cli_args(cert, artifacts, operator) == [
        "--derived-rejection", str(artifacts / "derived-rejection.json"),
        "--trusted-auditors", str(operator.resolve()),
    ]


def test_reaudit_cli_blocks_a_view_without_the_first_escape_proof(tmp_path):
    scenario = _scenario(tmp_path)
    target = scenario["target"]
    files = scenario["files"]
    from test_canonical_rejection_compatibility import ISSUE, PR, REPO, run_script
    proc = run_script(
        ROOT.parent / "auditar-issue" / "scripts" / "check_reaudit_readiness.py",
        "--closure", str(files["audit_escape_closure"]),
        "--learning-closure", str(files["learning_closure"]),
        "--inherited-controls", str(files["inherited_controls"]), "--head-sha", target["material"],
        "--previous-closure", str(files["audit_escape_closure"]),
        "--previous-inherited-controls", str(files["inherited_controls"]),
        "--derived-rejection", str(files["derived_rejection"]),
        "--trusted-auditors", str(files["trusted_auditors"]),
        "--target-repository", REPO, "--target-issue-number", str(ISSUE),
        "--target-pull-request-number", str(PR),
    )
    assert proc.returncode == 2, proc.stdout
    assert "requires the authenticated first-escape proof" in proc.stdout


def test_reaudit_cli_blocks_a_rejection_id_the_ledger_does_not_close(tmp_path):
    scenario = _scenario(tmp_path)
    closure = json.loads(scenario["files"]["audit_escape_closure"].read_text(encoding="utf-8"))
    closure["source_audit"]["rejection_id"] = "rej-forged"
    _write_json(scenario["files"]["audit_escape_closure"], closure)
    proc = _reaudit(scenario)
    assert proc.returncode == 2, proc.stdout
    assert "authenticated rejection coverage failed" in proc.stdout


def test_terminal_handoff_blocks_a_declared_view_without_the_bootstrap_proof(tmp_path):
    scenario = _scenario(tmp_path)
    cert = json.loads(scenario["cert"].read_text(encoding="utf-8"))
    cert.pop("first_escape_bootstrap")
    _write_json(scenario["cert"], cert)
    proc = _terminal(scenario)
    assert proc.returncode == 2, proc.stdout
    assert "requires previous snapshot or first-escape proof" in proc.stdout


def test_certificate_cli_blocks_a_declared_view_without_the_bootstrap_proof(tmp_path):
    scenario = _scenario(tmp_path)
    cert = json.loads(scenario["cert"].read_text(encoding="utf-8"))
    cert.pop("first_escape_bootstrap")
    _write_json(scenario["cert"], cert)
    from test_canonical_rejection_compatibility import ISSUE, PR, REPO, run_script
    proc = run_script(
        ROOT / "scripts" / "validate_handoff_certificate.py",
        "--certificate", str(scenario["cert"]), "--artifacts-dir", str(scenario["artifacts"]),
        "--head-sha", scenario["target"]["material"], "--base-sha", "b" * 40,
        "--contract-version", "2026-08-20.3", "--repository", REPO,
        "--work-item-kind", "issue", "--work-item-number", str(ISSUE),
        "--issue-number", str(ISSUE), "--pull-request-number", str(PR),
        "--source-repository-root", str(scenario["target"]["repo"]),
    )
    assert proc.returncode == 2, proc.stdout
    assert "authenticated rejection view requires the first-escape proof" in proc.stdout


def test_derive_cli_reports_unknown_for_a_registry_with_duplicate_key_ids(tmp_path):
    scenario = _scenario(tmp_path)
    registry = json.loads(scenario["files"]["trusted_auditors"].read_text(encoding="utf-8"))
    duplicate = tmp_path / "duplicate-registry.json"
    _write_json(duplicate, {"auditors": [registry["auditors"][0], registry["auditors"][0]]})
    from test_canonical_rejection_compatibility import run_script
    proc = run_script(
        ROOT.parent / "auditar-issue" / "scripts" / "derive_canonical_rejection.py",
        str(scenario["report"]), "--trusted-auditors", str(duplicate),
        "--out", str(tmp_path / "view.json"),
    )
    assert proc.returncode == 3, proc.stderr
    assert "duplicate key IDs" in proc.stderr


def _certificate_cli(scenario: dict, *extra: str) -> object:
    from test_canonical_rejection_compatibility import ISSUE, PR, REPO, run_script
    return run_script(
        ROOT / "scripts" / "validate_handoff_certificate.py",
        "--certificate", str(scenario["cert"]), "--artifacts-dir", str(scenario["artifacts"]),
        "--head-sha", scenario["target"]["material"], "--base-sha", "b" * 40,
        "--contract-version", "2026-08-20.3", "--repository", REPO,
        "--work-item-kind", "issue", "--work-item-number", str(ISSUE),
        "--issue-number", str(ISSUE), "--pull-request-number", str(PR),
        "--source-repository-root", str(scenario["target"]["repo"]), *extra,
    )


def test_certificate_cli_refuses_a_candidate_registry_without_the_operator_registry(tmp_path):
    scenario = _scenario(tmp_path)
    proc = _certificate_cli(scenario)
    assert proc.returncode == 2, proc.stdout
    assert "auditor must supply the trusted registry" in proc.stdout


def test_certificate_cli_accepts_the_operator_registry(tmp_path):
    scenario = _scenario(tmp_path)
    proc = _certificate_cli(scenario, "--trusted-auditors", str(scenario["files"]["trusted_auditors"]))
    assert proc.returncode == 0, proc.stdout


def test_delivery_preflight_refuses_a_candidate_registry_without_the_operator_registry(tmp_path):
    scenario = _scenario(tmp_path)
    from test_canonical_rejection_compatibility import ISSUE, REPO, run_script
    proc = run_script(
        ROOT.parent / "auditar-issue" / "scripts" / "check_delivery_preflight.py",
        "--certificate", str(scenario["cert"]), "--artifacts-dir", str(scenario["artifacts"]),
        "--head-sha", scenario["target"]["material"], "--base-sha", "b" * 40,
        "--repository", REPO, "--work-item-kind", "issue", "--work-item-number", str(ISSUE),
        "--contract-version", "2026-08-20.3",
    )
    assert proc.returncode == 2, proc.stdout
    assert "auditor must supply the trusted registry" in proc.stdout


def test_readiness_cli_blocks_a_view_without_the_first_escape_proof(tmp_path):
    scenario = _scenario(tmp_path)
    target = scenario["target"]
    files = scenario["files"]
    from test_canonical_rejection_compatibility import ISSUE, PR, REPO, run_script
    proc = run_script(
        ROOT / "scripts" / "validate_handoff_readiness.py",
        "--requirement-closure", str(files["requirement_closure"]), "--evidence-profile", "critical",
        "--head-sha", target["material"], "--contract-version", "2026-08-20.3",
        "--audit-escape-closure", str(files["audit_escape_closure"]),
        "--target-repository", REPO, "--learning-closure", str(files["learning_closure"]),
        "--previous-independent-rejection", "--remediation-mode", "targeted-remediation",
        "--previous-audit-escape-closure", str(files["audit_escape_closure"]),
        "--issue-number", str(ISSUE), "--pull-request-number", str(PR),
        "--attack-matrix", str(files["requirement_attack_matrix"]),
        "--risk-saturation", str(files["risk_saturation"]),
        "--inherited-controls", str(files["inherited_controls"]),
        "--derived-rejection", str(files["derived_rejection"]),
        "--trusted-auditors", str(files["trusted_auditors"]),
    )
    assert proc.returncode == 2, proc.stdout
    assert "derived rejection requires the authenticated first-escape proof" in proc.stdout
