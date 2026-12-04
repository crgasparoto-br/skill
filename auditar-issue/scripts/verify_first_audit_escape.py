"""Prove the first rejection has no SAME-TARGET escape ledger in trusted Git.

The repository must be supplied by the delivery's authenticated GitHub bundle /
trusted connector checkout. A JSON absence claim is not a substitute for Git.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import rejection_identity as rejection
import rejection_view
from audit_artifact_io import load_json_artifact, read_logical_bytes
from git_tree_snapshot import git_run, material_parent_blob

ROOT_LEDGER = ".audit/entregar-issue/audit-escape-closure.json"

def diagnose_audit_source(
    report: dict,
    *,
    source_sha256: str | None = None,
    expected_repository: str | None = None,
    expected_issue_number: int | None = None,
    expected_pull_request_number: int | None = None,
    expected_head_sha: str | None = None,
    evidence_present: dict[str, bool | None] | None = None,
) -> dict:
    """Classify one audit-source envelope without reading, rewriting or trusting it.

    Pure and deterministic: the input dict is only read, never mutated, and no
    network or Git access happens here. The normalized identity comes from
    :mod:`rejection_identity`, so the producer, this reader and the terminal
    validator name the same target fields. A verdict such as ``REPROVADA`` maps
    to a rejected status only inside this diagnosis; the original bytes are
    never rewritten, and filling a missing field by inference is not possible
    here: ``target`` carries only fields present in the report. Absence of proof
    never becomes approval, and a report this reader cannot consume stays
    blocked: only a complete legacy-canonical envelope reaches
    ``first_frontier == "ok"``, and even then the Git first-escape proof in
    :func:`prove_first_audit_escape` is still required. A signed external
    audit is ``origin-unproven`` here because this reader receives no trusted
    auditor registry; signature verification and the derived view belong to the
    separate audit context. ``evidence_present`` names mandatory certification
    evidence (``audit-remediation``, ``learning-closure``,
    ``audit-escape-closure``, ``previous-audit-escape-closure``) with ``True``
    supplied, ``False`` absent and ``None`` unavailable; anything but ``True``
    keeps the frontier at ``partial-collection``. A missing file or invalid
    JSON cannot produce a diagnosis at all and stays UNKNOWN upstream: it is
    never a new rejection of the code. ``trace`` records the first divergent
    frontier with the expected and observed format, identity, origin, digest,
    hypothesis, discriminating control and impact.
    """
    expected = {
        "repository": expected_repository,
        "issue_number": expected_issue_number,
        "pull_request_number": expected_pull_request_number,
        "head_sha": expected_head_sha,
    }
    if not isinstance(report, dict):
        report = {}
    return rejection.classify_rejection(
        report,
        source_sha256=source_sha256,
        expected=expected,
        evidence_present=evidence_present,
    )


def verified_git_ledger(repository: Path, source_sha: str, raw: bytes,
                        ledger_path: str = ROOT_LEDGER) -> tuple[bytes, dict]:
    """Read canonical logical bytes from authenticated Git, including every shard."""
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("previous ledger must be a JSON object")
        if data.get("artifact_format") == "base64-shards-v1":
            with TemporaryDirectory() as directory:
                target = Path(directory) / "audit-escape-closure.json"
                target.write_bytes(raw)
                for part in data.get("parts", []):
                    if not isinstance(part, dict) or not isinstance(part.get("path"), str):
                        raise ValueError("malformed previous ledger shard")
                    relative = part["path"]
                    if not re.fullmatch(r"audit-escape-closure\.parts/part-[0-9]{3}\.b64", relative):
                        raise ValueError("unsafe previous ledger shard path")
                    blob = material_parent_blob(repository, source_sha, str(Path(ledger_path).parent / relative))
                    if blob is None:
                        raise ValueError("previous global ledger shard missing")
                    output = Path(directory) / relative
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output.write_bytes(blob)
                raw, _ = read_logical_bytes(target)
                data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("subject"), dict):
            raise ValueError("previous global ledger lacks subject")
        subject = data["subject"]
        issue, pr = subject.get("issue_number"), subject.get("pull_request_number")
        if (not isinstance(subject.get("repository"), str)
                or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", subject["repository"])
                or type(issue) is not int or issue <= 0
                or "pull_request_number" not in subject
                or (pr is not None and (type(pr) is not int or pr <= 0))
                or not isinstance(subject.get("material_head_sha"), str)
                or not re.fullmatch(r"[0-9a-f]{40}", subject["material_head_sha"])):
            raise ValueError("previous ledger subject identity is malformed")
        return raw, data
    except (UnicodeError, json.JSONDecodeError, TypeError, KeyError) as exc:
        raise ValueError("previous global ledger cannot be validated") from exc


def verified_global_subject(repository: Path, source_sha: str, raw: bytes) -> dict:
    return verified_git_ledger(repository, source_sha, raw)[1]["subject"]


def ledger_history(repository: Path, material_sha: str, path: str):
    """Read reachable historical versions, not just endpoint presence or changed files."""
    shards = str(Path(path).with_suffix(".parts"))
    changes = git_run(repository, "log", "--full-history", "--format=%H",
                      material_sha, "--", path, shards).decode("ascii").splitlines()
    if len(changes) > 2000:
        raise ValueError("audit escape history exceeds proof budget")
    for sha in dict.fromkeys([material_sha, *changes]):
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("audit escape history returned malformed commit")
        raw = material_parent_blob(repository, sha, path)
        if raw is not None:
            yield sha, raw


def ensure_no_historical_ledger(
    repository: Path, material_sha: str, issue_path: str,
    repository_name: str, issue_number: int,
) -> None:
    """Reject ledger creation/deletion anywhere in the reachable target history."""
    for path in (issue_path, ROOT_LEDGER):
        for commit_sha, raw in ledger_history(repository, material_sha, path):
            if path == issue_path:
                raise ValueError("historical same-target audit escape exists; snapshot required")
            subject = verified_global_subject(repository, commit_sha, raw)
            if subject.get("repository") != repository_name:
                raise ValueError("historical ledger repository differs from trusted target")
            if subject.get("issue_number") == issue_number:
                raise ValueError("historical same-target global ledger exists; snapshot required")


def load_derived_rejection(path: str | None) -> dict | None:
    """Read the verifiable view; a malformed view blocks instead of degrading to legacy."""
    if path is None:
        return None
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("derived rejection view must be a JSON object")
    return value


def load_trusted_auditors(path: str | None) -> dict | None:
    """Read the trusted auditor registry; a declared path that is unusable blocks the proof."""
    if path is None:
        return None
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict) or not isinstance(value.get("auditors"), list):
        raise ValueError("trusted auditor registry must be an object with an auditor list")
    return value


def _legacy_anchor_errors(report: dict, *, audited_sha: str, repository_name: str,
                          issue_number: int, pull_request_number: int | None) -> None:
    """Keep the historical envelope path byte-compatible with the previous reader."""
    identity = report.get("identity")
    if isinstance(identity, dict) and (
        report.get("head_sha") == audited_sha
        and identity.get("head_sha") == audited_sha
        and identity.get("repository") == repository_name
        and identity.get("issue_number") == issue_number
        and identity.get("pull_request_number") == pull_request_number
        and report.get("status") == "rejected"
        and str(report.get("rejection_id") or "").startswith("audit-rejection:")
    ):
        return
    prefix = "first-escape proof audited SHA, rejection or subject mismatch"
    diagnosis = diagnose_audit_source(
        report,
        expected_repository=repository_name,
        expected_issue_number=issue_number,
        expected_pull_request_number=pull_request_number,
        expected_head_sha=audited_sha,
    )
    frontier = diagnosis["first_frontier"]
    required = {"head_sha", "status", "rejection_id", "identity"}
    missing = required.difference(report)
    identity_required = {"head_sha", "repository", "issue_number", "pull_request_number"}
    if isinstance(identity, dict):
        missing.update(f"identity.{field}" for field in identity_required.difference(identity))
    if missing:
        fields = ", ".join(sorted(missing))
        raise ValueError(f"{prefix}; audit-source envelope missing: {fields}; frontier={frontier}")
    if not isinstance(identity, dict):
        raise ValueError(f"{prefix}; audit-source identity must be an object; frontier={frontier}")
    raise ValueError(
        f"{prefix}; audit-source values do not match the expected target or rejection; frontier={frontier}"
    )


def verify_rejection_anchor(
    repository: Path, *, audited_sha: str, material_sha: str,
    repository_name: str, issue_number: int, pull_request_number: int | None,
    audit_result: Path, derived_rejection: dict | None = None,
    trusted_auditors: dict | None = None,
) -> dict:
    """Bind a rejected audit to a complete, ancestral Git history of this target.

    ``derived_rejection`` is the verifiable view of a canonical authenticated
    rejection: it is compared against the original bytes, the normalized
    identity and the expected target before any Git fact is read. Without it
    the historical legacy-canonical envelope keeps exactly the previous checks,
    so no existing rule, permission or independence criterion is relaxed.
    """
    if not all(re.fullmatch(r"[0-9a-f]{40}", value or "") for value in (audited_sha, material_sha)):
        raise ValueError("first-escape proof requires exact audited and material SHA")
    if not (isinstance(issue_number, int) and not isinstance(issue_number, bool) and issue_number > 0
            and isinstance(pull_request_number, int) and not isinstance(pull_request_number, bool)
            and pull_request_number > 0):
        raise ValueError("first-escape proof requires canonical issue and PR numbers")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository_name):
        raise ValueError("first-escape proof requires repository owner/name")
    if not repository.is_dir() or not audit_result.is_file():
        raise ValueError("first-escape proof requires Git checkout and original audit source")
    raw, _ = read_logical_bytes(audit_result)
    report = load_json_artifact(audit_result, require_object=True)
    expected = {
        "repository": repository_name, "issue_number": issue_number,
        "pull_request_number": pull_request_number, "head_sha": audited_sha,
    }
    record: dict
    if derived_rejection is not None:
        record = rejection_view.verify_view(
            derived_rejection, report, raw, expected=expected, trusted_auditors=trusted_auditors,
        )
    else:
        _legacy_anchor_errors(
            report, audited_sha=audited_sha, repository_name=repository_name,
            issue_number=issue_number, pull_request_number=pull_request_number,
        )
        record = {
            "route": "legacy-envelope",
            "format": rejection.classify_format(report),
            "identity": rejection.normalize_identity(report),
            "rejection_id": report.get("rejection_id"),
        }
    git_run(repository, "cat-file", "-e", audited_sha + "^{commit}")
    git_run(repository, "cat-file", "-e", material_sha + "^{commit}")
    if git_run(repository, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("first-escape absence requires complete Git history")
    try:
        git_run(repository, "merge-base", "--is-ancestor", audited_sha, material_sha)
    except subprocess.CalledProcessError as exc:
        raise ValueError("audited commit is not an ancestor of the material head") from exc
    return record


def rejection_receipt(record: dict) -> dict:
    """One deterministic first record: identity, origin, digest and preserved findings."""
    return {
        "route": record["route"],
        "format": record["format"],
        "origin": record["origin"],
        "origin_detail": record["origin_detail"],
        "identity": record["identity"],
        "rejection_id": record["rejection_id"],
        "preserved_finding_ids": record["preserved_finding_ids"],
        "findings_digest": record["findings_digest"],
        "source_sha256": record["source_sha256"],
        "payload_sha256": record["payload_sha256"],
        "view_sha256": record.get("view_sha256"),
        "first_frontier": record["first_frontier"],
    }


def prove_first_audit_escape(
    repository: Path, *, audited_sha: str, material_sha: str,
    repository_name: str, issue_number: int, pull_request_number: int | None,
    audit_result: Path, derived_rejection: dict | None = None,
    trusted_auditors: dict | None = None,
) -> dict:
    """Reject unknown provenance, malformed foreign history, or erased same-target history."""
    record = verify_rejection_anchor(
        repository, audited_sha=audited_sha, material_sha=material_sha,
        repository_name=repository_name, issue_number=issue_number,
        pull_request_number=pull_request_number, audit_result=audit_result,
        derived_rejection=derived_rejection, trusted_auditors=trusted_auditors,
    )
    # The names are derived from the canonical subject, never from caller input.
    issue_path = f".audit/entregar-issue/issue-{issue_number}/audit-escape-closure.json"
    absent: set[str] = set()
    foreign: set[str] = set()
    for source_sha in (audited_sha, material_sha):
        for path in (issue_path, ROOT_LEDGER):
            raw = material_parent_blob(repository, source_sha, path)
            if raw is None:
                absent.add(path)
                continue
            if path == issue_path:
                raise ValueError("prior same-target issue-scoped audit escape exists; snapshot required")
            subject = verified_global_subject(repository, source_sha, raw)
            if subject.get("repository") != repository_name:
                raise ValueError("previous global ledger repository differs from claimed repository")
            if subject.get("issue_number") == issue_number:
                raise ValueError("previous same-target global ledger exists; snapshot required")
            foreign.add(path)

    # A prior ledger cannot be hidden by deleting it before either endpoint.
    ensure_no_historical_ledger(repository, material_sha, issue_path, repository_name, issue_number)

    receipt = {
        "status": "absent-proved-on-target",
        "reference_sha": audited_sha,
        "material_head_sha": material_sha,
        "repository": repository_name,
        "issue_number": issue_number,
        "pull_request_number": pull_request_number,
        "absent_paths": sorted(absent),
        "foreign_target_paths": sorted(foreign),
    }
    if derived_rejection is not None:
        receipt["rejection"] = rejection_receipt(record)
    return receipt
