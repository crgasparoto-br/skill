#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

import rejection_view
from audit_artifact_io import load_json_artifact, read_logical_bytes
from handoff_postcondition_records import escape_key, validated_preparation_plan
from handoff_semantic_guards import conflicting_current_sha_claims
from verify_first_audit_escape import prove_first_audit_escape


def load(path: Path) -> dict:
    value = load_json_artifact(path)
    if not isinstance(value, dict):
        raise ValueError(f"expected object: {path}")
    return value


def entries(data: dict) -> list[dict]:
    raw = data.get("escapes") if isinstance(data.get("escapes"), list) else [data]
    return [item for item in raw if isinstance(item, dict)]


def by_id(data: dict) -> dict[str, dict]:
    result: dict[str, dict] = {}
    for index, item in enumerate(entries(data)):
        eid = str(item.get("escape_id") or "").strip()
        if not eid:
            eid = f"__missing_{index}"
        result[eid] = item
    return result


def validate_entry(item: dict, index: int, errors: list[str], head_sha: str | None = None, *, preparation: bool = False) -> None:
    eid = str(item.get("escape_id") or index)
    if not str(item.get("escape_id") or "").strip():
        errors.append(f"audit escape entry {index} lacks escape_id")
    if not preparation and item.get("status") != "passed":
        errors.append(f"audit escape {eid} is not passed")
    if not str(item.get("escape_class") or "").strip():
        errors.append(f"audit escape {eid} lacks escape_class")
    if len(str(item.get("plausible_wrong_implementation") or "").strip()) < 20:
        errors.append(f"audit escape {eid} lacks plausible wrong implementation")
    siblings = item.get("sibling_cases") or []
    if len(siblings) < 2:
        errors.append(f"audit escape {eid} has fewer than two sibling cases")
    if any(not isinstance(case, dict) or case.get("status") != "passed" for case in siblings):
        errors.append(f"audit escape {eid} has sibling cases not passed")
    for key in ("prevention_change", "detection_change"):
        if not isinstance(item.get(key), dict) or not item[key].get("evidence"):
            errors.append(f"audit escape {eid} lacks {key} evidence")
    if head_sha:
        if item.get("revalidated_head_sha") != head_sha:
            errors.append(f"audit escape {eid} revalidated_head_sha differs from candidate")
        literal = item.get("literal_case") or {}
        if isinstance(literal, dict):
            conflicts = conflicting_current_sha_claims(literal.get("observed"), head_sha)
            if conflicts:
                errors.append(
                    f"audit escape {eid} literal_case.observed asserts non-current SHA(s) as current/exact-head: {conflicts}"
                )


def validate_previous_source(args: argparse.Namespace, errors: list[str]) -> None:
    """Keep snapshot monotonicity separate from the one-time authenticated bootstrap."""
    if args.previous_closure and args.first_escape_audited_sha:
        errors.append("previous snapshot and first-escape absence proof are mutually exclusive")
    if args.require_previous and not args.previous_closure and not args.first_escape_audited_sha:
        errors.append("re-audit remediation requires previous snapshot or authenticated first-escape proof")
    if args.first_escape_audited_sha:
        try:
            prove_first_audit_escape(
                args.first_escape_repository, audited_sha=args.first_escape_audited_sha,
                material_sha=args.head_sha, repository_name=args.target_repository,
                issue_number=args.target_issue_number,
                pull_request_number=args.target_pull_request_number,
                audit_result=args.first_escape_audit_result,
            )
        except Exception as exc:
            errors.append(f"first-escape Git absence proof failed: {exc}")


def validate_authenticated_rejection(args: argparse.Namespace, closure: dict, errors: list[str]) -> None:
    """Keep the rejection, its actionable findings and its lineage in the existing ledger."""
    if args.derived_rejection is None:
        return
    if args.first_escape_audit_result is None:
        errors.append("derived rejection requires the original audit source bytes")
        return
    try:
        view = json.loads(args.derived_rejection.read_text(encoding="utf-8"))
        raw, _ = read_logical_bytes(args.first_escape_audit_result)
        report = load_json_artifact(args.first_escape_audit_result)
        if not isinstance(report, dict):
            raise ValueError("audit source is not an object")
        record = rejection_view.verify_view(view, report, raw, expected={
            "repository": args.target_repository,
            "issue_number": args.target_issue_number,
            "pull_request_number": args.target_pull_request_number,
            "head_sha": args.first_escape_audited_sha,
        })
        rejection_view.verify_ledger_coverage(closure, record)
    except Exception as exc:
        errors.append(f"authenticated rejection coverage failed: {exc}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--closure", required=True)
    parser.add_argument("--previous-closure")
    parser.add_argument("--head-sha")
    parser.add_argument("--require-previous", action="store_true")
    parser.add_argument("--first-escape-audited-sha")
    parser.add_argument("--first-escape-repository", type=Path)
    parser.add_argument("--first-escape-audit-result", type=Path)
    parser.add_argument("--derived-rejection", type=Path, help="Verifiable view of the canonical authenticated rejection")
    parser.add_argument("--target-repository")
    parser.add_argument("--target-issue-number", type=int)
    parser.add_argument("--target-pull-request-number", type=int)
    parser.add_argument("--phase", choices=("final", "preparation"), default="final")
    parser.add_argument("--postcondition-plan", type=Path)
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--audit-result", type=Path)
    parser.add_argument("--audit-remediation", type=Path)
    parser.add_argument("--base-sha")
    args = parser.parse_args()

    current_path = Path(args.closure)
    if not current_path.is_file():
        print("BLOCK: audit-escape-closure.json is missing")
        return 2
    try:
        current = load(current_path)
        plan = validated_preparation_plan(
            phase=args.phase, plan_path=args.postcondition_plan, audit_result=args.audit_result,
            ledger_path=args.audit_remediation, repository=args.repository, head_sha=args.head_sha,
            base_sha=args.base_sha,
            escape_closure=current,
        )
    except Exception as exc:
        print(f"BLOCK: invalid audit escape closure: {exc}")
        return 2

    errors: list[str] = []
    current_entries = entries(current)
    if not current_entries:
        errors.append("audit escape closure has no entries")
    current_ids: set[str] = set()
    for index, item in enumerate(current_entries):
        validate_entry(item, index, errors, args.head_sha, preparation=plan is not None and escape_key(item, plan) is not None)
        eid = str(item.get("escape_id") or "").strip()
        if eid:
            if eid in current_ids:
                errors.append(f"audit escape {eid} is duplicated")
            current_ids.add(eid)

    validate_previous_source(args, errors)
    validate_authenticated_rejection(args, current, errors)
    if args.previous_closure:
        previous_path = Path(args.previous_closure)
        if not previous_path.is_file():
            errors.append("previous audit-escape-closure snapshot is missing")
        else:
            try:
                previous = load(previous_path)
            except Exception as exc:
                errors.append(f"invalid previous audit escape closure: {exc}")
            else:
                if args.target_repository and args.target_issue_number and args.target_pull_request_number:
                    subject = previous.get("subject")
                    if not isinstance(subject, dict) or (
                        subject.get("repository") != args.target_repository
                        or subject.get("issue_number") != args.target_issue_number
                        or subject.get("pull_request_number") != args.target_pull_request_number
                    ):
                        errors.append("previous audit escape snapshot belongs to a different target")
                previous_ids = set(by_id(previous))
                missing = sorted(eid for eid in previous_ids if not eid.startswith("__missing_") and eid not in current_ids)
                if missing:
                    errors.append("audit escape closure is not cumulative; previous escape ids disappeared: " + ", ".join(missing))

    if errors:
        for error in errors:
            print(f"BLOCK: {error}")
        return 2
    if plan is not None:
        print("PREPARED: audit escape lineage is monotonic; recognized certificate postconditions remain blocked")
    else:
        print("READY: audit escape closure is complete and monotonic")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
