#!/usr/bin/env python3
"""Producer-side terminal guard for a published result-only handoff child.

This validator intentionally requires a *published* child commit. It complements
validate_handoff_certificate.py, which can also validate the material head before
publication. Delivery must run this guard with freshly re-read remote metadata
immediately before returning or inviting an independent audit.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from action_handoff_selection import check_scoped_artifacts
from action_handoff_selection import scoped_path as resolve_scoped_path
from audit_artifact_io import load_json_artifact, strict_json_loads
from git_tree_snapshot import material_parent_blob
from handoff_postcondition import require_final_phase
from handoff_rejection_inputs import rejection_cli_args
from verify_first_audit_escape import verified_git_ledger

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CERT_REPO_PATH = ".audit/entregar-issue/handoff-ready.json"
INHERITED_CONTROLS_REPO_PATH = ".audit/entregar-issue/inherited-controls.json"
AUDIT_ESCAPE_CLOSURE_REPO_PATH = ".audit/entregar-issue/audit-escape-closure.json"


def load(path: Path) -> dict:
    value = load_json_artifact(path)
    if not isinstance(value, dict):
        raise ValueError("expected object")
    return value


def verify_material_parent_snapshots(repository: str | None, material: str, changed: set[str],
                                     snapshots: dict[str, str | None], errors: list[str]) -> set[str]:
    """An omitted snapshot is valid only when Git proves the material path absent."""
    absent = set()
    for relative, snapshot in snapshots.items():
        if relative not in changed and not snapshot:
            continue
        missing = f"result-only child changed {Path(relative).name} without material-parent snapshot"
        if repository is None:
            if not snapshot:
                errors.append(missing)
            continue
        try:
            raw = material_parent_blob(Path(repository), material, relative)
            if raw is None:
                if snapshot:
                    raise ValueError("snapshot supplied for an absent material-parent path")
                absent.add(relative)
            elif not snapshot:
                raise ValueError(missing)
            elif (any(path.is_symlink() for path in (Path(snapshot), *Path(snapshot).parents))
                  or not Path(snapshot).is_file() or Path(snapshot).read_bytes() != raw):
                raise ValueError("material-parent snapshot bytes differ from the exact Git blob or are unsafe")
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            errors.append(f"cannot verify material-parent {relative}: {exc}")
    return absent



def verified_foreign_global_escape(repository: str | None, material: str, relative: str,
                                   snapshot: str | None, target_repository: str,
                                   issue_number: int | None, pull_request_number: int | None) -> bool:
    """Only an authenticated, fully identified other issue/PR is historical here."""
    if (not repository or not snapshot or relative != AUDIT_ESCAPE_CLOSURE_REPO_PATH
            or type(issue_number) is not int or issue_number <= 0
            or type(pull_request_number) is not int or pull_request_number <= 0):
        return False
    try:
        repo = Path(repository)
        raw = material_parent_blob(repo, material, relative)
        if raw is None or raw != Path(snapshot).read_bytes():
            return False
        _, ledger = verified_git_ledger(repo, material, raw, relative)
    except (OSError, ValueError, subprocess.CalledProcessError):
        return False
    subject = ledger["subject"]
    return (isinstance(ledger.get("escapes"), list)
            and subject["repository"] == target_repository
            and subject["issue_number"] != issue_number
            and type(subject["pull_request_number"]) is int
            and subject["pull_request_number"] != pull_request_number)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--certificate", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--issue-number", type=int)
    parser.add_argument("--work-item-kind", choices=("issue", "pr"), required=True)
    parser.add_argument("--work-item-number", required=True, type=int)
    parser.add_argument("--pull-request", type=int, help="Legacy alias for --pull-request-number")
    parser.add_argument("--pull-request-number", type=int)
    parser.add_argument("--base-ref")
    parser.add_argument("--head-ref")
    parser.add_argument("--artifacts-dir", required=True)
    parser.add_argument("--material-head-sha", required=True)
    parser.add_argument("--published-head-sha", required=True, help="Result-only handoff child SHA produced by this delivery")
    parser.add_argument("--published-parent-sha", required=True)
    parser.add_argument("--published-changed-path", action="append", default=[])
    parser.add_argument(
        "--current-head-sha", required=True,
        help="Freshly re-read remote HEAD after the last repository write; must equal the published handoff child",
    )
    parser.add_argument("--current-parent-sha", required=True)
    parser.add_argument("--current-changed-path", action="append", default=[])
    parser.add_argument(
        "--post-handoff-changed-path", action="append", default=[],
        help="Paths changed across published handoff head..current remote head; required when the head moved",
    )
    parser.add_argument("--base-sha", required=True)
    parser.add_argument("--contract-version")
    parser.add_argument("--certificate-repo-path", default=DEFAULT_CERT_REPO_PATH)
    parser.add_argument("--scoped-issue-delivery", action="store_true")
    parser.add_argument("--previous-inherited-controls")
    parser.add_argument("--previous-audit-escape-closure")
    parser.add_argument("--material-parent-inherited-controls")
    parser.add_argument("--material-parent-audit-escape-closure")
    parser.add_argument("--material-parent-repository", help="Git data used to authenticate snapshots or prove exact-material absence")
    parser.add_argument("--proof-out", help="Write a machine-readable READY proof after all terminal guards pass")
    args = parser.parse_args()

    errors: list[str] = []
    cert_path = Path(args.certificate).resolve()
    try:
        if args.scoped_issue_delivery:
            if (args.work_item_kind != "issue" or not (args.issue_number and args.issue_number > 0)
                    or not (args.pull_request_number and args.pull_request_number > 0)
                    or not args.material_parent_repository):
                raise ValueError("scoped terminal handoff requires trusted issue, PR and source root")
            root = Path(args.material_parent_repository).absolute()
            prefix = (f".audit/entregar-issue/handoffs/issue-{args.issue_number}/"
                      f"pr-{args.pull_request_number}")
            selected = resolve_scoped_path(root, prefix, prefix + "/handoff-ready.json")
            if (Path(args.certificate).absolute() != selected
                    or Path(args.artifacts_dir).absolute() != selected.parent):
                raise ValueError("scoped terminal certificate or artifacts directory differs from selection")
            cert_path = selected
            cert = strict_json_loads(cert_path.read_bytes())
            check_scoped_artifacts(root, prefix, cert)
        else:
            cert = load(cert_path)
    except Exception as exc:
        print(f"BLOCK: invalid handoff certificate: {exc}")
        return 2

    try:
        require_final_phase(cert)
    except ValueError as exc:
        print(f"BLOCK: {exc}")
        return 2
    identity = cert.get("identity") or {}
    material = identity.get("material_head_sha") or identity.get("head_sha")
    policy = cert.get("certificate_commit_policy") or {}
    evidence_profile = str(cert.get("evidence_profile") or "critical").strip() or "critical"
    remediation_mode = str(cert.get("remediation_mode") or "targeted-remediation").strip() or "targeted-remediation"
    previous_rejection = bool(cert.get("previous_independent_rejection"))
    systemic_reaudit = previous_rejection and remediation_mode in {"systemic-remediation", "mixed-remediation"}

    subject = cert.get("subject")
    expected_issue_number = args.issue_number if args.issue_number is not None else (args.work_item_number if args.work_item_kind == "issue" else None)
    expected_pull_request = args.pull_request_number if args.pull_request_number is not None else args.pull_request
    if args.work_item_kind == "pr":
        expected_pull_request = args.work_item_number if expected_pull_request is None else expected_pull_request
        if expected_issue_number is None:
            errors.append("terminal PR target requires canonical issue-number")
    if not isinstance(subject, dict):
        errors.append("handoff certificate lacks semantic subject binding")
        subject = {}
    if subject.get("repository") != args.repository:
        errors.append("certificate subject repository differs from terminal target")
    if subject.get("work_item_kind") != args.work_item_kind:
        errors.append("certificate subject work_item_kind differs from terminal target")
    if subject.get("work_item_number") != args.work_item_number:
        errors.append("certificate subject work_item_number differs from terminal target")
    if subject.get("pull_request") != expected_pull_request:
        errors.append("certificate subject pull_request differs from terminal target")
    if "issue_number" in subject and subject.get("issue_number") != expected_issue_number:
        errors.append("certificate subject issue_number differs from terminal target")
    if "pull_request_number" in subject and subject.get("pull_request_number") != expected_pull_request:
        errors.append("certificate subject pull_request_number differs from terminal target")
    if args.base_ref is not None and subject.get("base_ref") != args.base_ref:
        errors.append("certificate subject base_ref differs from terminal target")
    if args.head_ref is not None and subject.get("head_ref") != args.head_ref:
        errors.append("certificate subject head_ref differs from terminal target")

    artifacts_dir = Path(args.artifacts_dir).resolve()
    snapshot_item = (cert.get("artifacts") or {}).get("specification_snapshot")
    snapshot = {}
    if not isinstance(snapshot_item, dict) or not snapshot_item.get("name"):
        errors.append("handoff certificate lacks specification snapshot artifact")
    else:
        snapshot_path = artifacts_dir / str(snapshot_item.get("name"))
        try:
            snapshot = load(snapshot_path)
        except Exception as exc:
            errors.append(f"cannot read specification snapshot for terminal subject validation: {exc}")
    if snapshot:
        if snapshot.get("repository") != args.repository:
            errors.append("specification snapshot repository differs from terminal target")
        if expected_issue_number is not None and snapshot.get("issue") != expected_issue_number:
            errors.append("specification snapshot issue differs from terminal target")

    if material != args.material_head_sha:
        errors.append("certificate material_head_sha differs from terminal material head")
    if policy.get("mode") != "result-only-child":
        errors.append("terminal handoff requires result-only-child policy")

    # The published handoff identity and the *current* remote identity are intentionally
    # separate. A caller must perform a fresh remote read after the last repository
    # write instead of reusing the response that created the handoff commit. This
    # closes the sequence M -> H(result-only) -> P(material), where H was once valid
    # but P became the real branch head before the delivery returned.
    current_changed = {
        str(path).replace("\\", "/").strip()
        for path in args.current_changed_path
        if str(path).strip()
    }
    if args.current_head_sha != args.published_head_sha:
        errors.append("current remote head moved after handoff publication")
        try:
            allowed_now = {
                str(path).replace("\\", "/").strip()
                for path in policy.get("allowed_paths") or []
                if str(path).strip()
            }
        except Exception:
            allowed_now = set()
        post_handoff_changed = {
            str(path).replace("\\", "/").strip()
            for path in args.post_handoff_changed_path
            if str(path).strip()
        }
        if not post_handoff_changed:
            errors.append("post-handoff comparison paths are required after remote head movement")
        material_paths = sorted(post_handoff_changed - allowed_now)
        if material_paths:
            errors.append(
                "post-handoff material write detected: " + ", ".join(material_paths)
            )
            errors.append("RECOVERY: post-write-refreeze")
        else:
            errors.append("RECOVERY: terminal-head-reconciliation-required")
    elif args.current_parent_sha != args.published_parent_sha:
        errors.append("fresh current parent differs from published handoff parent")
    elif current_changed != {
        str(path).replace("\\", "/").strip()
        for path in args.published_changed_path
        if str(path).strip()
    }:
        errors.append("fresh current changed paths differ from published handoff changed paths")
    if args.published_head_sha == args.material_head_sha:
        errors.append("handoff child was not published; remote head is still the material head")
    if args.published_parent_sha != args.material_head_sha:
        errors.append("published handoff head is not a direct child of the material head")
    changed = {str(path).replace("\\", "/").strip() for path in args.published_changed_path if str(path).strip()}
    inherited_repo_path = INHERITED_CONTROLS_REPO_PATH
    escape_repo_path = AUDIT_ESCAPE_CLOSURE_REPO_PATH
    if args.scoped_issue_delivery:
        scoped_path = (f".audit/entregar-issue/handoffs/issue-{expected_issue_number}/"
                       f"pr-{expected_pull_request}/handoff-ready.json")
        if (args.certificate_repo_path != scoped_path or args.work_item_kind != "issue"
                or not expected_issue_number or not expected_pull_request
                or previous_rejection or "postcondition_proof" in cert or "first_escape_bootstrap" in cert):
            errors.append("unsupported scoped terminal handoff")
        scoped_dir = str(Path(scoped_path).parent)
        inherited_repo_path = scoped_dir + "/inherited-controls.json"
        escape_repo_path = scoped_dir + "/audit-escape-closure.json"
    if args.certificate_repo_path not in changed:
        errors.append("published handoff commit does not contain handoff-ready.json")

    absent = verify_material_parent_snapshots(args.material_parent_repository, args.material_head_sha, changed, {
        inherited_repo_path: args.material_parent_inherited_controls,
        escape_repo_path: args.material_parent_audit_escape_closure,
    }, errors)

    bootstrap = cert.get("first_escape_bootstrap")
    if bootstrap and args.previous_audit_escape_closure:
        errors.append("terminal cannot combine previous snapshot and first-escape bootstrap")
    if previous_rejection:
        if not args.previous_audit_escape_closure and not bootstrap:
            errors.append("terminal re-audit handoff requires previous snapshot or first-escape proof")
        if systemic_reaudit and not args.previous_inherited_controls:
            errors.append("systemic terminal re-audit handoff requires previous inherited-controls snapshot")

    if errors:
        for error in errors:
            print(f"BLOCK: {error}")
        return 2

    cmd = [
        sys.executable, str(ROOT / "scripts" / "validate_handoff_certificate.py"),
        "--certificate", str(cert_path),
        "--artifacts-dir", str(artifacts_dir),
        "--head-sha", args.published_head_sha,
        "--base-sha", args.base_sha,
        "--candidate-parent-sha", args.published_parent_sha,
    ]
    for path in sorted(changed):
        cmd.extend(["--candidate-changed-path", path])
    if args.contract_version:
        cmd.extend(["--contract-version", args.contract_version])
    if args.material_parent_repository:
        cmd.extend(["--source-repository-root", args.material_parent_repository])
    registry = (cert.get("artifacts") or {}).get("trusted_auditors") or {}
    if registry.get("name"):
        # The certificate carries the operator's registry as a declared copy; the
        # validator only proves the origin against a registry passed explicitly.
        cmd.extend(["--trusted-auditors", str(artifacts_dir / str(registry["name"]))])
    proc = subprocess.run(cmd, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if proc.returncode != 0:
        print(proc.stdout.strip() or "BLOCK: handoff certificate validation failed")
        return 2

    artifacts = cert.get("artifacts") or {}

    def artifact_path(key: str) -> Path:
        item = artifacts.get(key) or {}
        return artifacts_dir / str(item.get("name") or "")

    # Keep authenticating every supplied parent snapshot. Only a positively
    # identified foreign global ledger, unchanged and undeclared by this
    # non-rejection certificate, is outside its current lineage.
    foreign_escape = (
        escape_repo_path not in changed and "audit_escape_closure" not in artifacts
        and not previous_rejection
        and verified_foreign_global_escape(
            args.material_parent_repository, args.material_head_sha, escape_repo_path,
            args.material_parent_audit_escape_closure, args.repository,
            expected_issue_number, expected_pull_request,
        )
    )
    if not foreign_escape and (args.material_parent_audit_escape_closure or escape_repo_path in absent):
        current_escape = artifact_path("audit_escape_closure")
        if not current_escape.is_file():
            print("BLOCK: result-only child changed audit-escape-closure.json but certificate lacks the published artifact")
            return 2
        escape_cmd = [
            sys.executable, str(ROOT / "scripts" / "validate_audit_escape_lineage.py"),
            "--closure", str(current_escape),
        ]
        if args.material_parent_audit_escape_closure and not bootstrap:
            escape_cmd.extend(["--previous-closure", str(Path(args.material_parent_audit_escape_closure).resolve()),
                               "--require-previous"])
        if bootstrap:
            # Foreign-target ledgers belong to another PR: authenticate them in
            # prove_first_audit_escape, but never demand their IDs in this PR.
            escape_cmd.extend([
                "--require-previous", "--first-escape-audited-sha", str(bootstrap.get("reference_sha")),
                "--first-escape-repository", str(args.material_parent_repository),
                "--base-sha", args.base_sha,
                "--first-escape-audit-result", str(artifact_path("audit_source_result")),
                "--target-repository", args.repository,
                "--target-issue-number", str(expected_issue_number),
                "--target-pull-request-number", str(expected_pull_request),
                "--head-sha", args.material_head_sha,
            ])
            escape_cmd.extend(rejection_cli_args(cert, artifacts_dir))
        proc = subprocess.run(escape_cmd, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if proc.returncode != 0:
            print(proc.stdout.strip() or "BLOCK: result-only child audit escape lineage regressed from material parent")
            return 2

    if args.material_parent_inherited_controls or inherited_repo_path in absent:
        current_inherited = artifact_path("inherited_controls")
        current_attack = artifact_path("requirement_attack_matrix")
        current_closure = artifact_path("requirement_closure")
        if not current_inherited.is_file():
            print("BLOCK: result-only child changed inherited-controls.json but certificate lacks the published artifact")
            return 2
        inherited_cmd = [
            sys.executable, str(ROOT / "scripts" / "validate_inherited_controls.py"),
            "--inherited-controls", str(current_inherited),
            "--head-sha", args.material_head_sha,
        ]
        if args.material_parent_inherited_controls:
            inherited_cmd.extend(["--previous-inherited-controls", str(Path(args.material_parent_inherited_controls).resolve())])
        if current_attack.is_file():
            inherited_cmd.extend(["--attack-matrix", str(current_attack)])
        if current_closure.is_file():
            inherited_cmd.extend(["--requirement-closure", str(current_closure)])
        proc = subprocess.run(inherited_cmd, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if proc.returncode != 0:
            print(proc.stdout.strip() or "BLOCK: result-only child inherited control lineage regressed from material parent")
            return 2

    if previous_rejection:
        readiness = [
            sys.executable, str(ROOT / "scripts" / "validate_handoff_readiness.py"),
            "--requirement-closure", str(artifact_path("requirement_closure")),
            "--evidence-profile", evidence_profile,
            "--head-sha", str(args.material_head_sha),
            "--contract-version", str(cert.get("contract_version") or args.contract_version or "2026-08-20.3"),
            "--audit-escape-closure", str(artifact_path("audit_escape_closure")),
            "--target-repository", args.repository,
            "--learning-closure", str(artifact_path("learning_closure")),
            "--previous-independent-rejection",
            "--remediation-mode", remediation_mode,
        ]
        if args.previous_audit_escape_closure:
            readiness.extend(["--previous-audit-escape-closure", str(Path(args.previous_audit_escape_closure).resolve())])
        elif bootstrap:
            readiness.extend([
                "--first-escape-audited-sha", str(bootstrap.get("reference_sha")),
                "--first-escape-repository", str(args.material_parent_repository),
                "--base-sha", args.base_sha,
                "--first-escape-audit-result", str(artifact_path("audit_source_result")),
                *rejection_cli_args(cert, artifacts_dir),
            ])
        if expected_issue_number is not None:
            readiness.extend(["--issue-number", str(expected_issue_number)])
        if expected_pull_request is not None:
            readiness.extend(["--pull-request-number", str(expected_pull_request)])
        if evidence_profile == "standard":
            readiness.extend(["--standard-evidence", str(artifact_path("standard_evidence"))])
        elif evidence_profile == "critical":
            readiness.extend([
                "--attack-matrix", str(artifact_path("requirement_attack_matrix")),
                "--risk-saturation", str(artifact_path("risk_saturation")),
                "--inherited-controls", str(artifact_path("inherited_controls")),
            ])
        if systemic_reaudit:
            readiness.extend([
                "--previous-inherited-controls", str(Path(args.previous_inherited_controls).resolve()),
            ])
        if args.material_parent_inherited_controls:
            readiness.extend([
                "--historical-inherited-controls",
                str(Path(args.material_parent_inherited_controls).resolve()),
            ])
        provenance = artifacts.get("evidence_provenance")
        if isinstance(provenance, dict) and provenance.get("name"):
            readiness.extend(["--evidence-provenance", str(artifact_path("evidence_provenance"))])
        proc = subprocess.run(readiness, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if proc.returncode != 0:
            print(proc.stdout.strip() or "BLOCK: published re-audit handoff semantic validation failed")
            return 2

    proof = {
        "schema_version": 1,
        "status": "READY",
        "audit_transport": "certified-handoff",
        "repository": args.repository,
        "issue_number": expected_issue_number,
        "pull_request_number": expected_pull_request,
        "work_item_kind": args.work_item_kind,
        "work_item_number": args.work_item_number,
        "base_ref": args.base_ref,
        "head_ref": args.head_ref,
        "base_sha": args.base_sha,
        "material_head_sha": args.material_head_sha,
        "published_handoff_head_sha": args.published_head_sha,
        "published_parent_sha": args.published_parent_sha,
        "current_head_sha": args.current_head_sha,
        "current_parent_sha": args.current_parent_sha,
        "published_changed_paths": sorted(changed),
        "current_changed_paths": sorted(current_changed),
        "material_parent_absent_paths": sorted(absent),
    }
    if bootstrap:
        proof["first_escape_bootstrap"] = bootstrap
    if args.proof_out:
        proof_out = Path(args.proof_out).resolve()
        proof_out.parent.mkdir(parents=True, exist_ok=True)
        proof_out.write_text(json.dumps(proof, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        "READY: terminal handoff published "
        f"{args.published_head_sha} for {args.repository} {args.work_item_kind} #{args.work_item_number} "
        f"material head {args.material_head_sha}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
