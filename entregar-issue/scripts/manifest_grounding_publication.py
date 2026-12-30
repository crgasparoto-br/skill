#!/usr/bin/env python3
"""Revalidate exact committed manifest grounding without invoking candidate code."""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath


def revalidate_manifest_grounding(source: Path, bundle: Path, cert: dict, head: str,
                                  report: dict, context: dict | None, *,
                                  read_head, resolve_artifact, selection=None) -> None:
    """Rebuild from committed reviewed inputs and exact original execution, without writing."""
    from bind_grounding_execution import bind_grounding_execution, manifest_control_entries, sha256
    from produce_actions_handoff_evidence import bind_identity, collect_exact_tests, read_json, validate_test_bindings
    from reviewed_audit_history import committed_report_bytes
    from reviewed_dossier_path import select_reviewed_dossier_by_identity

    for item in report.get("test_decisions", []):
        if (PurePosixPath(item["path"]).name == "package.json" and item["operation"] in {"added", "modified"}
                and item.get("verification", {}).get("status") == "passed"
                and manifest_control_entries(item) is None):
            raise ValueError("package.json needs explicit reviewed manifest controls")
    if not any(manifest_control_entries(item) is not None for item in report.get("test_decisions", [])):
        return
    subject = cert["subject"]
    start = cert["scope"]["work_item_start_sha"]
    dossier = select_reviewed_dossier_by_identity(
        source, repository=subject["repository"], issue=subject["issue_number"],
        pr=subject["pull_request_number"], base_ref=subject["base_ref"], head_ref=subject["head_ref"])
    manifest = read_json(dossier / "manifest.json")
    if manifest.get("review_state") not in (None, "approved") or manifest.get("work_item_start_sha") != start:
        raise ValueError("manifest grounding dossier review or starting SHA differs")
    if read_head(source) != head:
        raise ValueError("manifest grounding source checkout differs from live material SHA")
    reviewed = bind_identity(json.loads(committed_report_bytes(
        source, dossier, "codebase-grounding.json", manifest["artifact_sha256"], head)), head, start)
    for item in reviewed["test_decisions"]:
        if manifest_control_entries(item) is not None and item["verification"] != {
                "status": "unknown", "reason": "awaiting-exact-SHA-JUnit"}:
            raise ValueError("manifest grounding must be bound from pending committed review")
    tests, index = collect_exact_tests(bundle, head, root=source, authenticated_runner_context=context)
    closure_artifact = cert["artifacts"]["requirement_closure"]
    closure_path = resolve_artifact(bundle, closure_artifact["name"])
    if sha256(closure_path.read_bytes()) != closure_artifact["sha256"]:
        raise ValueError("manifest grounding requirement closure digest differs")
    validate_test_bindings(manifest.get("test_bindings"), read_json(closure_path), tests)
    rebound = bind_grounding_execution(
        source, bundle, reviewed, manifest.get("grounding_test_bindings"), head, index,
        authenticated_runner_context=context, obligation_bindings=manifest.get("test_bindings"), write=False, selection=selection)
    if rebound != report:
        raise ValueError("manifest grounding differs from exact committed reviewed inputs and original execution")
