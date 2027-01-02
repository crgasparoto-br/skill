"""Prove the first rejection has no SAME-TARGET escape ledger in trusted Git.

The repository must be supplied by the delivery's authenticated GitHub bundle /
trusted connector checkout. A JSON absence claim is not a substitute for Git.
"""
from __future__ import annotations

import hashlib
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
ROOT_CERTIFICATE = ".audit/entregar-issue/handoff-ready.json"
ROOT_SPECIFICATION = ".audit/entregar-issue/specification-snapshot.json"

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
                        ledger_path: str = ROOT_LEDGER, *, trusted_base_sha: str | None = None) -> tuple[bytes, dict]:
    """Read canonical logical bytes from authenticated Git, including every shard."""
    physical = raw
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
        if isinstance(data, dict) and "subject" not in data and trusted_base_sha and ledger_path == ROOT_LEDGER:
            # A historical subject is a derived read-only view; never rewrite the legacy bytes.
            subject = legacy_global_subject(repository, source_sha, physical, raw, _historical_object(raw), trusted_base_sha)
            data = {**data, "subject": subject}
        elif isinstance(data, dict) and isinstance(data.get("subject"), dict) and "legacy_provenance" in data["subject"]:
            # A reserved proof is produced only by the trusted history reader, never by ledger metadata.
            data = {**data, "subject": {k: v for k, v in data["subject"].items() if k != "legacy_provenance"}}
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


def _unique_object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate historical JSON field")
        result[key] = value
    return result


def _historical_object(raw: bytes) -> dict:
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    if not isinstance(value, dict):
        raise ValueError("historical evidence is not an object")
    return value


def _exact_descriptor(descriptor: dict, name: str, physical: bytes, logical: bytes) -> bool:
    return (isinstance(descriptor, dict) and descriptor.get("name") == name
            and descriptor.get("sha256") == hashlib.sha256(physical).hexdigest()
            and descriptor.get("logical_sha256") == hashlib.sha256(logical).hexdigest()
            and descriptor.get("logical_size") == len(logical))


def _historical_sha(value: object, field: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError(f"historical certificate {field} must be an exact Git SHA")
    return value


def _historical_scope(repo: Path, scope: object, material: str, base: str) -> None:
    from validate_handoff_certificate import issue_scope_digest, normalize_repo_path

    if (not isinstance(scope, dict) or type(scope.get("schema_version")) is not int
            or scope["schema_version"] != 1 or scope.get("material_head_sha") != material):
        raise ValueError("historical certificate scope identity is malformed")
    start = _historical_sha(scope.get("work_item_start_sha"), "work-item start")
    git_run(repo, "cat-file", "-e", start + "^{commit}")
    git_run(repo, "merge-base", "--is-ancestor", start, base)
    git_run(repo, "merge-base", "--is-ancestor", start, material)
    paths = scope.get("issue_changed_paths")
    if (not isinstance(paths, list) or any(not isinstance(p, str) or normalize_repo_path(p) != p for p in paths)
            or len(paths) != len(set(paths))):
        raise ValueError("historical certificate scope paths are malformed")
    actual = git_run(repo, "diff", "--name-only", "-z", start, material).decode().rstrip("\0")
    if sorted(paths) != sorted(actual.split("\0") if actual else []):
        raise ValueError("historical certificate scope differs from exact Git delta")
    if scope.get("issue_delta_sha256") != issue_scope_digest(start, material, paths):
        raise ValueError("historical certificate scope digest mismatch")


def _verified_historical_identity(repo: Path, cert: dict, material: str) -> tuple[str, str]:
    identity = cert["identity"]
    base = _historical_sha(identity.get("base_sha"), "base")
    preview = _historical_sha(identity.get("material_merge_preview_sha"), "material preview")
    if (base == material or preview in (base, material) or identity.get("merge_preview_sha") != preview
            or identity.get("head_sha") != material):
        raise ValueError("historical certificate base/material/preview identities conflict")
    try:
        for sha in (base, material, preview):
            git_run(repo, "cat-file", "-e", sha + "^{commit}")
        git_run(repo, "merge-base", "--is-ancestor", base, material)
    except subprocess.CalledProcessError as exc:
        raise ValueError("historical certificate base/material/preview objects or ancestry are not proven") from exc
    if git_run(repo, "rev-list", "--parents", "-n", "1", preview).decode().split() != [preview, base, material]:
        raise ValueError("historical certificate merge preview has wrong ordered parents")
    if git_run(repo, "rev-parse", preview + "^{tree}") != git_run(repo, "rev-parse", material + "^{tree}"):
        raise ValueError("historical certificate preview differs from exact material tree")
    _historical_scope(repo, cert.get("scope"), material, base)
    return base, preview


def _historical_subject(repo: Path, cert: dict, specification: dict) -> dict:
    subject = cert.get("subject")
    if not isinstance(subject, dict):
        raise ValueError("historical ledger certificate subject is missing")
    repo_name, issue, pr = (subject.get(k) for k in ("repository", "issue_number", "pull_request_number"))
    if (not isinstance(repo_name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo_name)
            or type(issue) is not int or issue <= 0 or type(pr) is not int or pr <= 0
            or subject.get("work_item_kind") != "issue" or type(subject.get("work_item_number")) is not int
            or subject["work_item_number"] != issue or type(subject.get("pull_request")) is not int
            or subject["pull_request"] != pr):
        raise ValueError("historical ledger certificate subject identity is malformed")
    if (type(specification.get("schema_version")) is not int or specification["schema_version"] != 1
            or specification.get("repository") != repo_name or type(specification.get("issue")) is not int
            or specification["issue"] != issue):
        raise ValueError("historical ledger certificate and specification subject disagree")
    identity = cert["identity"]
    for field, expected in (("repository", repo_name), ("issue_number", issue), ("pull_request_number", pr)):
        for carrier in (identity, cert):
            if field in carrier and (type(carrier[field]) is not type(expected) or carrier[field] != expected):
                raise ValueError("historical certificate identity and subject conflict")
    for field in ("base_ref", "head_ref"):
        ref = subject.get(field)
        if not isinstance(ref, str) or not ref or ref.strip() != ref:
            raise ValueError("historical certificate ref identity is malformed")
        git_run(repo, "check-ref-format", "refs/heads/" + ref)
    if subject["base_ref"] == subject["head_ref"]:
        raise ValueError("historical certificate base and head refs conflict")
    return subject


def _verified_historical_policy(repo: Path, commit: str, material: str, policy: object) -> None:
    from validate_handoff_certificate import normalize_repo_path

    if not isinstance(policy, dict) or policy.get("mode") != "result-only-child":
        raise ValueError("historical ledger certificate is not an exact result-only publication")
    allowed = policy.get("allowed_paths")
    changed = set(git_run(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z",
                          material, commit).decode().rstrip("\0").split("\0"))
    if (not isinstance(allowed, list)
            or any(not isinstance(path, str) or normalize_repo_path(path) != path
                   or not path.startswith(".audit/entregar-issue/") for path in allowed)
            or len(allowed) != len(set(allowed))
            or not {ROOT_CERTIFICATE, ROOT_LEDGER} <= changed or not changed <= set(allowed)):
        raise ValueError("historical ledger certificate is not an exact result-only publication")


def _verified_historical_child(repo: Path, commit: str, cert: dict, old: dict) -> tuple[str, str, str]:
    from handoff_postcondition import require_final_phase

    require_final_phase(cert)
    # Old certificates legitimately omit phase/authority. Present values must
    # be exact final/boolean true, never truthy integers or null.
    if (("release_authority" in cert and cert["release_authority"] is not True)
            or ("phase" in cert and cert["phase"] != "final")):
        raise ValueError("historical ledger certificate has invalid final authority")
    identity = cert.get("identity")
    if (not isinstance(identity, dict) or type(cert.get("schema_version")) is not int
            or cert["schema_version"] != 2 or cert.get("status") != "ready"
            or type(old.get("schema_version")) is not int or old["schema_version"] != 1
            or not isinstance(old.get("contract_version"), str) or not old["contract_version"]
            or old["contract_version"] != cert.get("contract_version")):
        raise ValueError("historical ledger certificate envelope is malformed")
    material = _historical_sha(identity.get("material_head_sha"), "material head")
    if (old.get("head_sha") != material
            or git_run(repo, "rev-list", "--parents", "-n", "1", commit).decode().split() != [commit, material]):
        raise ValueError("historical ledger certificate is not bound to its material result child")
    base, preview = _verified_historical_identity(repo, cert, material)
    _verified_historical_policy(repo, commit, material, cert.get("certificate_commit_policy"))
    return material, base, preview


def _candidate_historical_subject(repo: Path, commit: str, cert: dict, physical: bytes,
                                  logical: bytes, old: dict) -> dict | None:
    """Only an exact historical result child in the trusted base can establish a legacy identity."""
    artifact = (cert.get("artifacts") or {}).get("audit_escape_closure")
    if not isinstance(artifact, dict) or artifact.get("logical_sha256") != hashlib.sha256(logical).hexdigest():
        return None
    if not _exact_descriptor(artifact, Path(ROOT_LEDGER).name, physical, logical):
        raise ValueError("historical ledger certificate descriptor mismatch")
    if material_parent_blob(repo, commit, ROOT_LEDGER) != physical:
        raise ValueError("historical certificate ledger bytes differ")
    material, historical_base, historical_preview = _verified_historical_child(repo, commit, cert, old)
    specification = material_parent_blob(repo, commit, ROOT_SPECIFICATION)
    if specification is None or not _exact_descriptor(
            (cert.get("artifacts") or {}).get("specification_snapshot"),
            Path(ROOT_SPECIFICATION).name, specification, specification):
        raise ValueError("historical ledger specification descriptor mismatch")
    subject = _historical_subject(repo, cert, _historical_object(specification))
    # Sharded legacy provenance is not supported until all physical descriptors can be independently bound.
    if physical != logical:
        raise ValueError("legacy sharded ledger requires complete historical shard provenance")
    return {key: subject.get(key) for key in ("repository", "issue_number", "pull_request_number")} | {
        "material_head_sha": material, "legacy_provenance": {
            "publication_sha": commit, "historical_base_sha": historical_base,
            "historical_preview_sha": historical_preview,
            "ledger_sha256": hashlib.sha256(logical).hexdigest(),
            "specification_sha256": hashlib.sha256(specification).hexdigest(),
        }}


def legacy_global_subject(repo: Path, source_sha: str, physical: bytes, logical: bytes,
                          old: dict, trusted_base_sha: str) -> dict:
    """Recover only from a previously published exact certificate on the independently supplied base."""
    if (not re.fullmatch(r"[0-9a-f]{40}", trusted_base_sha)
            or git_run(repo, "rev-parse", "--is-shallow-repository").strip() != b"false"):
        raise ValueError("legacy ledger subject requires complete Git history and trusted base")
    entries = old.get("escapes")
    if not isinstance(entries, list) or not entries:
        raise ValueError("legacy ledger must preserve actual entries")
    ids = [entry.get("escape_id") if isinstance(entry, dict) else None for entry in entries]
    if any(not isinstance(item, str) or not item for item in ids) or len(set(ids)) != len(ids):
        raise ValueError("legacy ledger contains missing or duplicate escape IDs")
    git_run(repo, "cat-file", "-e", trusted_base_sha + "^{commit}")
    if material_parent_blob(repo, source_sha, ROOT_LEDGER) != physical:
        raise ValueError("legacy ledger differs from historical Git blob")
    # The trusted base, not the rejected/corrected candidate or its report, selects evidence.
    commits = git_run(repo, "log", "--full-history", "--format=%H", trusted_base_sha,
                      "--", ROOT_CERTIFICATE).decode("ascii").splitlines()
    if len(commits) > 2000:
        raise ValueError("legacy ledger certificate history exceeds proof budget")
    found = []
    for commit in commits:
        raw = material_parent_blob(repo, commit, ROOT_CERTIFICATE)
        if raw is None:
            continue
        cert = _historical_object(raw)
        # A merge may carry a previously published certificate unchanged. Only the
        # original publication (certificate changed vs its sole parent) is evidence.
        parents = git_run(repo, "rev-list", "--parents", "-n", "1", commit).decode().split()[1:]
        if any(material_parent_blob(repo, parent, ROOT_CERTIFICATE) == raw for parent in parents):
            continue
        subject = _candidate_historical_subject(repo, commit, cert, physical, logical, old)
        if subject is not None:
            subject["legacy_provenance"]["certificate_sha256"] = hashlib.sha256(raw).hexdigest()
            subject["legacy_provenance"]["trusted_base_sha"] = trusted_base_sha
            found.append(subject)
    if not found:
        raise ValueError("previous global ledger lacks subject and exact trusted historical publication")
    if len(found) != 1:
        raise ValueError("legacy ledger historical publication is ambiguous")
    return found[0]


def verified_global_subject(repository: Path, source_sha: str, raw: bytes, *, trusted_base_sha: str | None = None) -> dict:
    return verified_git_ledger(repository, source_sha, raw, trusted_base_sha=trusted_base_sha)[1]["subject"]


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
    repository_name: str, issue_number: int, *, trusted_base_sha: str | None = None,
    pull_request_number: int | None = None,
) -> list[dict]:
    """Reject ledger creation/deletion anywhere in the reachable target history."""
    proofs = []
    for path in (issue_path, ROOT_LEDGER):
        for commit_sha, raw in ledger_history(repository, material_sha, path):
            if path == issue_path:
                raise ValueError("historical same-target audit escape exists; snapshot required")
            subject = verified_global_subject(repository, commit_sha, raw, trusted_base_sha=trusted_base_sha)
            if subject.get("repository") != repository_name:
                raise ValueError("historical ledger repository differs from trusted target")
            if subject.get("issue_number") == issue_number:
                raise ValueError("historical same-target global ledger exists; snapshot required")
            if subject.get("legacy_provenance"):
                if subject.get("pull_request_number") == pull_request_number:
                    raise ValueError("historical legacy ledger PR conflicts with claimed issue")
                if subject not in proofs:
                    proofs.append(subject)
    return proofs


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
    trusted_auditors: dict | None = None, trusted_base_sha: str | None = None,
) -> dict:
    """Reject unknown provenance, malformed foreign history, or erased same-target history."""
    record = verify_rejection_anchor(
        repository, audited_sha=audited_sha, material_sha=material_sha,
        repository_name=repository_name, issue_number=issue_number,
        pull_request_number=pull_request_number, audit_result=audit_result,
        derived_rejection=derived_rejection, trusted_auditors=trusted_auditors,
    )
    if trusted_base_sha:
        if not re.fullmatch(r"[0-9a-f]{40}", trusted_base_sha):
            raise ValueError("legacy ledger trusted base must be an exact SHA")
        try:
            git_run(repository, "merge-base", "--is-ancestor", trusted_base_sha, audited_sha)
        except subprocess.CalledProcessError:
            # The explicit-subject route remains unchanged; legacy recovery is unavailable.
            trusted_base_sha = None
    # The names are derived from the canonical subject, never from caller input.
    issue_path = f".audit/entregar-issue/issue-{issue_number}/audit-escape-closure.json"
    absent: set[str] = set()
    foreign: set[str] = set()
    legacy_proofs: list[dict] = []
    for source_sha in (audited_sha, material_sha):
        for path in (issue_path, ROOT_LEDGER):
            raw = material_parent_blob(repository, source_sha, path)
            if raw is None:
                absent.add(path)
                continue
            if path == issue_path:
                raise ValueError("prior same-target issue-scoped audit escape exists; snapshot required")
            subject = verified_global_subject(repository, source_sha, raw, trusted_base_sha=trusted_base_sha)
            if (subject.get("legacy_provenance") and subject.get("pull_request_number") == pull_request_number
                    and subject.get("issue_number") != issue_number):
                raise ValueError("previous global ledger PR conflicts with claimed issue")
            if subject.get("repository") != repository_name:
                raise ValueError("previous global ledger repository differs from claimed repository")
            if subject.get("issue_number") == issue_number:
                raise ValueError("previous same-target global ledger exists; snapshot required")
            foreign.add(path)
            if subject.get("legacy_provenance") and subject not in legacy_proofs:
                legacy_proofs.append(subject)

    # A prior ledger cannot be hidden by deleting it before either endpoint.
    historical = ensure_no_historical_ledger(repository, material_sha, issue_path, repository_name, issue_number,
                                              trusted_base_sha=trusted_base_sha, pull_request_number=pull_request_number)
    for subject in historical:
        if subject not in legacy_proofs:
            legacy_proofs.append(subject)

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
    if legacy_proofs:
        receipt["legacy_foreign_proofs"] = sorted(legacy_proofs, key=lambda evidence: evidence["legacy_provenance"]["publication_sha"])
    if derived_rejection is not None:
        receipt["rejection"] = rejection_receipt(record)
    return receipt
