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

from audit_artifact_io import strict_json_loads
from verify_first_audit_escape import load_derived_rejection, load_trusted_auditors

VIEW_ARTIFACT = "derived_rejection"
REGISTRY_ARTIFACT = "trusted_auditors"


# Positive evidence cannot be switched off by an optional flag. The absence
# of these repository-scoped signals is *not* proof of no external rejection.
REJECTION_ARTIFACTS = frozenset({
    "audit_source_result", "audit_remediation", "learning_closure", "audit_escape_closure",
    "previous_audit_escape_closure", "derived_rejection", "trusted_auditors",
})


def _history_marker(value: object) -> bool:
    if not isinstance(value, str):
        return False
    name = value.replace("\\", "/").rsplit("/", 1)[-1].casefold().removesuffix(".json")
    compact = name.replace("-", "").replace("_", "")
    return compact in {key.replace("_", "") for key in REJECTION_ARTIFACTS}


def _artifact_markers(artifacts: dict) -> bool:
    if not isinstance(artifacts, dict):
        raise ValueError("history artifacts must be an object")
    return any(_history_marker(key) or (isinstance(meta, dict) and _history_marker(meta.get("name")))
               for key, meta in artifacts.items())


def check_rejection_claim(declared: object, *, artifacts: dict | None = None,
                          paths: tuple | list = (), markers: tuple | list = ()) -> None:
    """Refuse contradictory positive evidence before any branch selection."""
    if declared is not None and type(declared) is not bool:
        raise ValueError("previous_independent_rejection must be an explicit boolean")
    if declared is True:
        return
    if (_artifact_markers(artifacts if artifacts is not None else {})
            or any(_history_marker(path) for path in paths)
            or any(value is not None and value is not False for value in markers)):
        raise ValueError("rejection history contradicts absent/false previous_independent_rejection; recertification required")


def _verified_inherited_foreign_file(path: Path, root: Path, material: str, base: str,
                                     repository: str, issue: int, pr: int) -> bool:
    """A byte-identical, trusted-base foreign publication is not current evidence."""
    from git_tree_snapshot import git_run, material_parent_blob
    from verify_first_audit_escape import ROOT_CERTIFICATE, ROOT_LEDGER, verified_git_ledger

    if path.is_symlink() or not path.is_file() or path.name not in {
        key.replace("_", "-") + ".json" for key in REJECTION_ARTIFACTS
    }:
        return False
    relative = ".audit/entregar-issue/" + path.name
    raw = path.read_bytes()
    if (raw != material_parent_blob(root, base, relative)
            or raw != material_parent_blob(root, material, relative)):
        return False
    original = material_parent_blob(root, base, ROOT_LEDGER)
    if original is None or original != material_parent_blob(root, material, ROOT_LEDGER):
        return False
    _, ledger = verified_git_ledger(root, base, original, ROOT_LEDGER, trusted_base_sha=base)
    subject = ledger["subject"]
    if (not isinstance(ledger.get("escapes"), list) or subject.get("repository") != repository
            or subject.get("issue_number") == issue or type(subject.get("pull_request_number")) is not int
            or subject.get("pull_request_number") == pr):
        return False
    git_run(root, "cat-file", "-e", subject["material_head_sha"] + "^{commit}")
    git_run(root, "merge-base", "--is-ancestor", subject["material_head_sha"], base)
    if relative == ROOT_LEDGER:
        return True
    # Additional foreign records must also be covered by the authenticated
    # historical certificate, not merely a self-declared foreign subject.
    certificate_raw = material_parent_blob(root, base, ROOT_CERTIFICATE)
    certificate = strict_json_loads(certificate_raw) if certificate_raw is not None else {}
    declared_subject = certificate.get("subject") or {}
    if any(declared_subject.get(key) != subject.get(key) for key in ("repository", "issue_number", "pull_request_number")):
        return False
    from audit_artifact_io import sha256_bytes

    return any(isinstance(descriptor, dict) and descriptor.get("name") == path.name
               and descriptor.get("sha256") == sha256_bytes(raw)
               for descriptor in (certificate.get("artifacts") or {}).values())


def check_history_directory(declared: object, directory: Path | None, *,
                            repository: str | None, issue: int | None, pr: int | None = None,
                            root: Path | None = None, material: str | None = None,
                            base: str | None = None) -> None:
    if declared is True or directory is None or not directory.exists():
        return
    # An unlisted source is not made foreign by its own metadata. Exclude
    # only byte-verified unchanged historical foreign material from trusted Git.
    for path in directory.iterdir():
        if not _history_marker(path.name):
            continue
        if (root is not None and isinstance(material, str) and isinstance(base, str)
                and isinstance(repository, str) and type(issue) is int and type(pr) is int
                and _verified_inherited_foreign_file(path, root, material, base, repository, issue, pr)):
            continue
        raise ValueError(f"rejection history artifact present without recertification: {path.name}")


def check_reviewed_history_claim(manifest: dict, directory: Path | None = None) -> None:
    history = manifest.get("audit_history")
    if history not in {"verified-no-rejection", "previous-rejection"}:
        raise ValueError("reviewed audit history is absent or UNKNOWN")
    declared = history == "previous-rejection"
    if "previous_independent_rejection" in manifest and manifest["previous_independent_rejection"] is not declared:
        raise ValueError("reviewed rejection history fields contradict each other")
    check_rejection_claim(declared, artifacts=manifest.get("artifact_sha256") or {},
                         markers=(manifest.get("remediation_mode"), manifest.get("rejection_id")))
    check_history_directory(declared, directory, repository=manifest.get("repository"),
                            issue=manifest.get("issue_number"))


def _check_foreign_ledger_ancestry(root: Path, material: str, base: str) -> None:
    from audit_artifact_io import sha256_bytes
    from verify_first_audit_escape import ROOT_LEDGER, ledger_history

    inherited = {sha256_bytes(raw) for _, raw in ledger_history(root, base, ROOT_LEDGER)}
    if any(sha256_bytes(raw) not in inherited for _, raw in ledger_history(root, material, ROOT_LEDGER)):
        raise ValueError("foreign rejection ledger is not inherited from the trusted base")


def _check_global_rejection_sources(root: Path, material: str, base: str, repository: str, issue: int) -> None:
    from audit_artifact_io import sha256_bytes
    from git_tree_snapshot import material_parent_blob
    from rejection_identity import normalize_identity
    from verify_first_audit_escape import ROOT_LEDGER, ledger_history, verified_global_subject

    # A foreign claim in candidate-introduced metadata cannot erase history.
    # Only source blobs already reachable from the independently trusted base
    # may be classified foreign, and a matching historical ledger must support it.
    for filename in ("audit-source-result.json", "audit-remediation.json"):
        path = ".audit/entregar-issue/" + filename
        base_records = {sha256_bytes(raw): sha for sha, raw in ledger_history(root, base, path)}
        for _revision, raw in ledger_history(root, material, path):
            record = strict_json_loads(raw)
            if not isinstance(record, dict):
                raise ValueError("historical rejection record is malformed")
            identity = record.get("subject") or normalize_identity(record)
            if isinstance(identity, dict) and identity.get("repository") == repository and identity.get("issue_number") == issue:
                raise ValueError("historical same-target rejection source exists; recertification required")
            anchor = base_records.get(sha256_bytes(raw))
            published_ledger = material_parent_blob(root, anchor, ROOT_LEDGER) if anchor else None
            if published_ledger is not None:
                subject = verified_global_subject(root, anchor, published_ledger, trusted_base_sha=base)
                if (subject.get("repository") == repository and subject.get("issue_number") != issue
                        and (not identity.get("issue_number") or subject.get("issue_number") == identity.get("issue_number"))):
                    continue
            raise ValueError("historical rejection source origin is ambiguous; recertification required")


def _check_scoped_rejection_history(root: Path, material: str, issue: int) -> None:
    from git_tree_snapshot import git_run, material_parent_blob

    # Reviewed dossiers and namespaced published handoffs belong to this issue;
    # inspect reachable changes including creation followed by deletion.
    prefixes = (f".github/handoff-evidence/issue-{issue}", f".audit/entregar-issue/handoffs/issue-{issue}")
    revisions = git_run(root, "log", "--full-history", "--format=%H", material, "--", *prefixes).decode("ascii").splitlines()
    if len(revisions) > 2000:
        raise ValueError("rejection history exceeds proof budget")
    for sha in dict.fromkeys([material, *revisions]):
        names = git_run(root, "ls-tree", "-r", "--name-only", "-z", sha, "--", *prefixes).decode("utf-8").split("\0")
        if any(_history_marker(name) for name in names):
            raise ValueError("historical same-target rejection artifact exists; recertification required")
        for name in names:
            if name.endswith("/manifest.json"):
                raw = material_parent_blob(root, sha, name)
                manifest = strict_json_loads(raw)
                if not isinstance(manifest, dict):
                    raise ValueError("historical reviewed manifest is malformed")
                if manifest.get("audit_history") == "previous-rejection":
                    raise ValueError("historical reviewed rejection exists; recertification required")
                check_rejection_claim(False, artifacts=manifest.get("artifact_sha256") or {},
                                      markers=(manifest.get("remediation_mode"), manifest.get("rejection_id"),
                                               manifest.get("previous_independent_rejection")))



def check_git_history_claim(declared: object, root: Path | None, *, material: str | None,
                            base: str | None, repository: str | None, issue: int | None,
                            pr: int | None) -> None:
    """Check known same-target Git evidence, not an external audit inventory."""
    if declared is True or root is None or not isinstance(repository, str) or type(issue) is not int:
        return
    import re

    from git_tree_snapshot import git_run
    from verify_first_audit_escape import ensure_no_historical_ledger

    if any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value) for value in (material, base)):
        raise ValueError("rejection history cannot be checked without exact material and base")
    for sha in (material, base):
        git_run(root, "cat-file", "-e", sha + "^{commit}")
    if git_run(root, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("rejection history requires complete Git data")
    issue_path = f".audit/entregar-issue/issue-{issue}/audit-escape-closure.json"
    ensure_no_historical_ledger(root, material, issue_path, repository, issue,
                                trusted_base_sha=base, pull_request_number=pr)
    _check_foreign_ledger_ancestry(root, material, base)
    _check_global_rejection_sources(root, material, base, repository, issue)
    _check_scoped_rejection_history(root, material, issue)


def check_certificate_history(cert: dict, *, directory: Path | None = None,
                              manifest_artifacts: dict | None = None,
                              external_history: dict | None = None,
                              extra_paths: tuple | list = (), root: Path | None = None,
                              repository: str | None = None, issue: int | None = None,
                              pr: int | None = None, base: str | None = None,
                              material: str | None = None) -> None:
    if any(key != "previous_independent_rejection" and key.casefold().replace("_", "").replace("-", "") == "previousindependentrejection" for key in cert):
        raise ValueError("ambiguous rejection history field; use canonical previous_independent_rejection")
    declared = cert.get("previous_independent_rejection")
    policy = cert.get("certificate_commit_policy") or {}
    check_rejection_claim(declared, artifacts=cert.get("artifacts") or {},
                          paths=policy.get("allowed_paths") or [],
                          markers=(cert.get("remediation_mode"), cert.get("first_escape_bootstrap"),
                                   cert.get("postcondition_proof"), cert.get("rejection_id"),
                                   cert.get("audit_history") == "previous-rejection"))
    external_history = external_history or {}
    if "previous_independent_rejection" in external_history and external_history["previous_independent_rejection"] is not bool(declared):
        raise ValueError("external rejection history contradicts certificate declaration")
    check_rejection_claim(declared, artifacts=manifest_artifacts, paths=extra_paths,
                          markers=(external_history.get("postcondition"), external_history.get("rejection_id"),
                                   external_history.get("audit_history") == "previous-rejection"))
    check_history_directory(declared, directory, repository=repository, issue=issue, pr=pr,
                            root=root, material=material, base=base)
    check_git_history_claim(declared, root, material=material, base=base,
                            repository=repository, issue=issue, pr=pr)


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
