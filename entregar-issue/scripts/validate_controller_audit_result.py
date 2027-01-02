#!/usr/bin/env python3
"""Validate the strict audit report used by Entregar Issue v5."""

from __future__ import annotations

import argparse
import hashlib
import sys
from datetime import datetime
from pathlib import Path

import jsonschema
from audit_artifact_io import strict_json_loads


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_audit_metadata(report):
    started = datetime.fromisoformat(report["started_at"])
    finished = datetime.fromisoformat(report["finished_at"])
    if finished < started:
        raise ValueError("finished_at precedes started_at")

    expected_scope = "independent-release-gate" if report["mode"] == "independent" else "internal-only"
    if report["approval_scope"] != expected_scope:
        raise ValueError("approval_scope is inconsistent with audit mode")
    packet = report["neutral_packet"]
    if packet["implementation_conclusions_included"] or packet["implementation_narrative_included"]:
        raise ValueError("neutral packet contains implementation conclusions or narrative")


CRITERION_STATUS = {
    "verified": {"Implementado"},
    "partial": {"Parcial"},
    "failed": {"Nao implementado", "Incorreto"},
    "inconclusive": {"Nao verificavel"},
    "not-applicable": {"Fora do escopo"},
}


def validate_criterion_binding(criterion, requirement):
    """Bind a decision to its own atomic requirement and positive evidence."""
    identifier = criterion["id"]
    if (requirement.get("origin") != criterion["source_id"]
            or requirement.get("statement") != criterion["text"]
            or any(requirement.get(key) != criterion[key]
                   for key in ("source_locator", "source_sha256", "source_line"))
            or type(requirement.get("source_line")) is not int):
        raise ValueError(f"{identifier} requirement source binding mismatch")
    decision = criterion["decision"]
    if decision == "verified":
        if not criterion["evidence"] or not set(criterion["evidence"]).issubset(requirement.get("evidence", [])):
            raise ValueError(f"{identifier} verified criterion lacks bound requirement evidence")
        if criterion["proposed_checkbox_state"] != "checked":
            raise ValueError(f"{identifier} verified criterion must propose checked")
    else:
        expected = "unchanged" if criterion["initial_checkbox_state"] == "not-present" else "unchecked"
        if criterion["proposed_checkbox_state"] != expected:
            raise ValueError(f"{identifier} unverified criterion must remain open")
    if requirement["status"] not in CRITERION_STATUS[decision]:
        raise ValueError(f"{identifier} criterion decision conflicts with requirement status")
    if decision == "not-applicable" and not str(requirement.get("scope_basis") or "").strip():
        raise ValueError(f"{identifier} not-applicable criterion lacks canonical scope basis")


def validate_criteria(report):
    requirement_ids = [item["id"] for item in report["requirements"]]
    if len(requirement_ids) != len(set(requirement_ids)):
        raise ValueError("requirement ids must be unique")
    requirements_by_id = {item["id"]: item for item in report["requirements"]}
    criterion_ids = [item["id"] for item in report["acceptance_criteria"]]
    if len(criterion_ids) != len(set(criterion_ids)):
        raise ValueError("acceptance criterion ids must be unique")
    criterion_sources = []
    linked_requirements = set()
    for criterion in report["acceptance_criteria"]:
        source = (
            criterion["source_locator"],
            criterion["source_line"],
        )
        criterion_sources.append(source)
        requirement = requirements_by_id.get(criterion["requirement_id"])
        if requirement is None:
            raise ValueError(
                f"{criterion['id']} references unknown requirement "
                f"{criterion['requirement_id']}"
            )
        source_hash_matches_issue = (
            criterion["source_sha256"]
            == report["identity"]["issue_snapshot_sha256"]
        )
        if criterion["origin"] == "issue-body" and (
            criterion["source_locator"] != "issue-body" or not source_hash_matches_issue
        ):
            raise ValueError(
                f"{criterion['id']} issue-body source identity is inconsistent"
            )
        if criterion["requirement_id"] in linked_requirements:
            raise ValueError("acceptance criteria require distinct atomic requirements")
        linked_requirements.add(criterion["requirement_id"])
        validate_criterion_binding(criterion, requirement)
    if len(criterion_sources) != len(set(criterion_sources)):
        raise ValueError("acceptance criterion source locations must be unique")


def verify_requirements_verdict(report):
    finding_ids = [item["id"] for item in report["findings"]]
    for item in report["findings"]:
        if item.get("status") == "open" and item.get("remediation_mode") not in {"targeted-remediation", "systemic-remediation"}:
            raise ValueError("open finding requires remediation_mode")
    if len(finding_ids) != len(set(finding_ids)):
        raise ValueError("finding ids must be unique")

    open_blocking = [
        item for item in report["findings"]
        if item["status"] == "open" and item["disposition"] == "blocking"
    ]
    unresolved = [
        item for item in report["requirements"]
        if item["status"] not in {"Implementado", "Fora do escopo"}
        or (item["status"] == "Fora do escopo" and not item.get("scope_basis"))
    ]
    material_limits = [item for item in report["limitations"] if item["material"]]
    failed_gates = [item for item in report["gates"] if item["status"] != "passed"]
    unresolved_criteria = any(item["decision"] not in {"verified", "not-applicable"}
                              for item in report["acceptance_criteria"])
    approval = report["verdict"] in {"Aprovado", "Aprovado com ressalvas"}
    if approval and (open_blocking or unresolved or failed_gates or unresolved_criteria):
        raise ValueError("Approval is inconsistent with findings, requirements, criteria or gates")
    if report["verdict"] == "Aprovado" and material_limits:
        raise ValueError("Aprovado is inconsistent with material limitations")
    if report["mode"] == "independent" and report["verdict"] == "Reprovado":
        rejection_id = str(report.get("rejection_id") or "").strip()
        if not rejection_id.startswith("audit-rejection:") or len(rejection_id) < 24:
            raise ValueError("independent Reprovado requires stable rejection_id")
    return open_blocking


def collect_negative_controls(report, report_path):
    input_parser_controls = []
    for requirement in report["requirements"]:
        if requirement["status"] == "Implementado":
            if not requirement["evidence"] or not requirement["negative_controls"] or not requirement["regression_evidence"]:
                raise ValueError(f"{requirement['id']} lacks positive, negative or regression evidence")
            evidence_by_id = {item["id"]: item for item in requirement["negative_control_evidence"]}
            if set(evidence_by_id) != set(requirement["negative_controls"]):
                raise ValueError(f"{requirement['id']} negative control ids and evidence do not match exactly")
            for control_id in requirement["negative_controls"]:
                control = evidence_by_id[control_id]
                if control["status"] != "passed":
                    raise ValueError(f"{requirement['id']}/{control_id} negative control did not pass")
                if control["head_sha"] != report["identity"]["head_sha"]:
                    raise ValueError(f"{requirement['id']}/{control_id} targets a different head SHA")
                evidence_path = Path(control["evidence_path"])
                if not evidence_path.is_absolute():
                    evidence_path = report_path.parent / evidence_path
                if not evidence_path.is_file():
                    raise ValueError(f"{requirement['id']}/{control_id} evidence file does not exist")
                if file_sha256(evidence_path) != control["evidence_sha256"]:
                    raise ValueError(f"{requirement['id']}/{control_id} evidence hash mismatch")
                if control.get("risk_family") == "input-parser":
                    input_parser_controls.append(control)
    return input_parser_controls


def validate_parser_control_matrix(input_parser_controls):
    if input_parser_controls:
        required_control_ids = {
            "IP-RAW-001",
            "IP-MODE-001",
            "IP-SCOPE-001",
            "IP-INACTIVE-001",
            "IP-EFFECT-001",
        }
        required_dimensions = {
            "raw-boundary-preservation",
            "validation-order-error-precedence",
            "syntax-mode-invariant-matrix",
        }
        control_ids = {item.get("id") for item in input_parser_controls}
        dimensions = {item.get("dimension") for item in input_parser_controls}
        parser_errors = []
        missing_ids = sorted(required_control_ids - control_ids)
        if missing_ids:
            parser_errors.append(f"stable control ids: {missing_ids}")
        missing_dimensions = sorted(required_dimensions - dimensions)
        if missing_dimensions:
            parser_errors.append(f"mandatory dimensions: {missing_dimensions}")
        if parser_errors:
            raise ValueError("input-parser controls miss " + "; ".join(parser_errors))
        for control in input_parser_controls:
            siblings = {
                item.strip() for item in control.get("sibling_cases", [])
                if isinstance(item, str) and item.strip()
            }
            if len(siblings) < 2:
                raise ValueError(
                    f"{control.get('id')} input-parser control requires at least two sibling cases"
                )


def validate_escapes(report, open_blocking):
    prior = report["prior_internal_approval"]
    escapes = report["audit_escapes"]
    if report["mode"] != "independent" and escapes:
        raise ValueError("audit escapes can only be declared by an independent audit")
    if report["mode"] == "independent" and prior and prior["head_sha"] == report["identity"]["head_sha"] and open_blocking:
        by_finding = {item["finding_id"]: item for item in escapes}
        for finding in open_blocking:
            escape = by_finding.get(finding["id"])
            if escape is None:
                raise ValueError(f"{finding['id']} must be recorded as an audit escape")
            if escape["fingerprint"] != finding["fingerprint"]:
                raise ValueError(f"{finding['id']} audit escape fingerprint mismatch")
            if escape["affected_head_sha"] != report["identity"]["head_sha"]:
                raise ValueError(f"{finding['id']} audit escape SHA mismatch")
            if escape["prior_internal_report_sha256"] != prior["report_sha256"]:
                raise ValueError(f"{finding['id']} audit escape prior report mismatch")


def validate_report_data(report: dict, report_path: Path) -> None:
    validate_audit_metadata(report)
    validate_criteria(report)
    open_blocking = verify_requirements_verdict(report)
    controls = collect_negative_controls(report, report_path)
    validate_parser_control_matrix(controls)
    validate_escapes(report, open_blocking)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    schema_path = Path(__file__).resolve().parents[1] / "schemas" / "controller-audit-result.schema.json"
    try:
        report = strict_json_loads(args.report.read_text(encoding="utf-8"))
        schema = strict_json_loads(schema_path.read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(report)
        validate_report_data(report, args.report)
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print("PASS: audit result accepted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
