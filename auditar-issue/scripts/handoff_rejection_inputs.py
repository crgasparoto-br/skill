"""Resolve the rejection view and the trusted registry shipped with a handoff certificate.

A certificate whose first rejection came from a signed external audit cannot be
re-checked by a later barrier without the same two inputs the builder used: the
verifiable view and the trusted auditor registry. Both travel as ordinary
handoff artifacts, so every post-write barrier reads them from the certificate
instead of re-deriving them or silently falling back to the legacy envelope.
An artifact declared without its file is not an input: the caller keeps the
legacy path only when the certificate never declared one.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import argparse

from verify_first_audit_escape import load_derived_rejection, load_trusted_auditors

VIEW_ARTIFACT = "derived_rejection"
REGISTRY_ARTIFACT = "trusted_auditors"


def artifact_path(cert: dict, artifacts_dir: Path | None, key: str) -> Path | None:
    """Path of a declared artifact that is actually present in the artifacts directory."""
    if artifacts_dir is None or not isinstance(cert, dict):
        return None
    item = (cert.get("artifacts") or {}).get(key)
    if not isinstance(item, dict) or not isinstance(item.get("name"), str):
        return None
    path = Path(artifacts_dir) / item["name"]
    return path if path.is_file() else None


def rejection_cli_args(cert: dict, artifacts_dir: Path | None) -> list[str]:
    """Command-line inputs for the validators that accept a derived rejection."""
    result: list[str] = []
    view = artifact_path(cert, artifacts_dir, VIEW_ARTIFACT)
    registry = artifact_path(cert, artifacts_dir, REGISTRY_ARTIFACT)
    if view is not None:
        result.extend(["--derived-rejection", str(view)])
    if registry is not None:
        result.extend(["--trusted-auditors", str(registry)])
    return result


def register_artifacts(files: dict, *, first_escape_audited_sha: str | None,
                       derived_rejection: str | None, trusted_auditors: str | None) -> None:
    """Record the view and the registry as certificate artifacts of a first-escape handoff."""
    if not first_escape_audited_sha:
        return
    if derived_rejection:
        files[VIEW_ARTIFACT] = Path(derived_rejection).resolve()
    if trusted_auditors:
        files[REGISTRY_ARTIFACT] = Path(trusted_auditors).resolve()


def argument_flags(derived_rejection: str | None, trusted_auditors: str | None) -> list[str]:
    """Command-line inputs a builder forwards to the readiness and lineage validators."""
    result: list[str] = []
    if derived_rejection:
        result.extend(["--derived-rejection", str(Path(derived_rejection).resolve())])
    if trusted_auditors:
        result.extend(["--trusted-auditors", str(Path(trusted_auditors).resolve())])
    return result


def loaded_inputs(args: argparse.Namespace) -> tuple[dict | None, dict | None]:
    """Loaded view and registry of a validator CLI; an unusable registry raises."""
    import signature_proof
    from verify_first_audit_escape import load_derived_rejection, load_trusted_auditors

    view = load_derived_rejection(str(args.derived_rejection) if args.derived_rejection else None)
    registry = load_trusted_auditors(str(args.trusted_auditors) if args.trusted_auditors else None)
    if registry is not None:
        signature_proof.load_registry(registry)
    return view, registry


def prove_first_escape(args: argparse.Namespace, *, issue_number: int | None,
                       pull_request_number: int | None) -> dict:
    """First-escape proof with the declared inputs; the builder never re-derives them."""
    from verify_first_audit_escape import prove_first_audit_escape

    view, registry = loaded_inputs(args)
    return prove_first_audit_escape(
        Path(args.source_repository_root) if args.source_repository_root else None,
        audited_sha=args.first_escape_audited_sha, material_sha=args.head_sha,
        repository_name=args.repository, issue_number=issue_number,
        pull_request_number=pull_request_number,
        audit_result=Path(args.audit_source_result) if args.audit_source_result else None,
        derived_rejection=view, trusted_auditors=registry, trusted_base_sha=args.base_sha,
    )


def ledger_errors(args: argparse.Namespace, closure: dict, trusted_auditors: dict | None,
                  expected: dict) -> list[str]:
    """Lineage errors of a declared view; the caller keeps its own reporting format."""
    from audit_escape_lineage_gate import authenticated_rejection_errors

    return authenticated_rejection_errors(
        view_path=args.derived_rejection, audit_result_path=args.first_escape_audit_result,
        closure=closure, trusted_auditors=trusted_auditors, expected=expected,
    )


def anchored_inputs(cert: dict, artifacts_dir: Path | None,
                    operator_registry: Path | None) -> tuple[dict | None, dict | None]:
    """Auditor-side inputs: the registry comes from the operator, never from the candidate.

    The candidate can declare a copy of the registry as a handoff artifact, but that
    copy is only a convenience: it proves nothing about who wrote it. A declared view
    therefore needs the operator's registry, and a declared copy must be byte-identical
    to it. With nothing declared and no operator registry the legacy path is unchanged.
    """
    view = artifact_path(cert, artifacts_dir, VIEW_ARTIFACT)
    declared = artifact_path(cert, artifacts_dir, REGISTRY_ARTIFACT)
    if operator_registry is None:
        if view is not None or declared is not None:
            raise ValueError("auditor must supply the trusted registry; the candidate cannot anchor its own origin")
        return None, None
    operator = load_trusted_auditors(str(operator_registry))
    if declared is not None and declared.read_bytes() != Path(operator_registry).read_bytes():
        raise ValueError("certificate trusted registry differs from the operator registry")
    return load_derived_rejection(str(view) if view is not None else None), operator


def anchored_cli_args(cert: dict, artifacts_dir: Path | None,
                      operator_registry: Path | None) -> list[str]:
    """Flags for the validators a barrier runs: the view from the certificate, the operator registry."""
    view, _ = anchored_inputs(cert, artifacts_dir, operator_registry)
    if view is None:
        return []
    return ["--derived-rejection", str(artifact_path(cert, artifacts_dir, VIEW_ARTIFACT)),
            "--trusted-auditors", str(Path(operator_registry).resolve())]
