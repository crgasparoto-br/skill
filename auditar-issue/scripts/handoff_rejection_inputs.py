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


def rejection_inputs(cert: dict, artifacts_dir: Path | None) -> tuple[dict | None, dict | None]:
    """Loaded view and registry, for the callers that prove the rejection in-process."""
    from verify_first_audit_escape import load_derived_rejection, load_trusted_auditors

    view = artifact_path(cert, artifacts_dir, VIEW_ARTIFACT)
    registry = artifact_path(cert, artifacts_dir, REGISTRY_ARTIFACT)
    return (
        load_derived_rejection(str(view)) if view is not None else None,
        load_trusted_auditors(str(registry)) if registry is not None else None,
    )
