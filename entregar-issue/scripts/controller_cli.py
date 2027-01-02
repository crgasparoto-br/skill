#!/usr/bin/env python3
"""Canonical controller utilities for the issue engineering skill ecosystem."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
import tempfile
import uuid
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from controller_contract_runtime import CONTRACT_VERSION, METRIC_NAMES, validate_controller_context
from delivery_target_binding import classify_delivery_target

ROOT = Path(__file__).resolve().parents[1]
MATERIAL_IDENTITY_FIELDS = {"head_sha", "base_sha", "merge_preview_sha"}
IDENTITY_PATCH_FIELDS = MATERIAL_IDENTITY_FIELDS | {"captured_at", "observed_at"}


def now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def load_array_or_key(path: Path, key: str) -> list[Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(value, dict):
        value = value.get(key)
    if not isinstance(value, list):
        raise ValueError(f"expected JSON array or object containing {key}: {path}")
    return value


def save(path: Path, value: dict[str, Any]) -> None:
    if sys.platform != "linux":
        # Keep the established in-place write on unverified platforms.
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return
    list_xattrs = getattr(os, "listxattr", None)
    if list_xattrs is None:
        raise OSError("cannot verify controller context extended metadata on Linux")
    serialized = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        previous = path.lstat()
    except FileNotFoundError:
        previous = None
    if previous is not None:
        if not stat.S_ISREG(previous.st_mode) or previous.st_nlink != 1:
            raise ValueError(f"controller context must be a regular file with one link: {path}")
        # Do not let directory write permission replace a file the caller cannot write.
        flags = os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        descriptor = os.open(path, flags)
        try:
            if list_xattrs(descriptor):
                raise ValueError(f"controller context has extended metadata: {path}")
        finally:
            os.close(descriptor)
    # Callers resolve the path first. Stage privately alongside that target, on the
    # same filesystem. This does not serialize writers or guarantee crash durability.
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=f".{path.name}.") as local:
        staged = Path(local) / "context.json"
        with staged.open("x", encoding="utf-8") as stream:
            if list_xattrs(stream.fileno()):
                raise ValueError(f"staged controller context has extended metadata: {path}")
            if previous is not None:
                created = os.fstat(stream.fileno())
                if (created.st_uid, created.st_gid) != (previous.st_uid, previous.st_gid):
                    raise ValueError(f"controller context replacement would change ownership: {path}")
            stream.write(serialized)
            stream.flush()
            if previous is not None:
                staged.chmod(stat.S_IMODE(previous.st_mode))
            os.fsync(stream.fileno())
        staged.replace(path)


def validate_context(payload: dict[str, Any]) -> None:
    validate_controller_context(payload)


def semantic_snapshot(payload: dict[str, Any]) -> dict[str, Any]:
    snapshot = deepcopy(payload)
    for field in ("metrics", "controller_revision", "created_at", "updated_at"):
        snapshot.pop(field, None)
    identity = snapshot.get("identity")
    if isinstance(identity, dict):
        identity.pop("observed_at", None)
    return snapshot


def init_context(args: argparse.Namespace) -> int:
    timestamp = now()
    work_item_kind = args.work_item_kind
    work_item_number = args.work_item_number or args.issue
    artifact_reuse = classify_delivery_target(
        audit_dir=Path(args.repository_path).resolve() / ".audit" / "entregar-issue",
        repository=args.repository,
        issue_number=args.issue,
        work_item_kind=work_item_kind,
        work_item_number=work_item_number,
        pull_request=args.pull_request,
        base_ref=args.base_ref,
        head_ref=args.branch,
        repository_path=Path(args.repository_path).resolve(),
        base_sha=args.base_sha,
    )
    payload = {
        "schema_version": 1,
        "contract_version": CONTRACT_VERSION,
        "controller_context_id": args.controller_context_id or f"delivery-{uuid.uuid4()}",
        "controller_revision": 1,
        "controller_cycle": args.controller_cycle,
        "controller_cycle_limit": args.controller_cycle_limit,
        "repository": args.repository,
        "repository_path": str(Path(args.repository_path).resolve()),
        "issue": args.issue,
        "work_item_start_sha": args.work_item_start_sha or args.head_sha,
        "base_ref": args.base_ref,
        "branch": args.branch,
        "pull_request": args.pull_request,
        "identity": {
            "head_sha": args.head_sha,
            "base_sha": args.base_sha,
            "merge_preview_sha": args.merge_preview_sha,
            "captured_at": timestamp,
            "observed_at": timestamp,
        },
        "permissions": {
            "may_write_code": True,
            "may_update_issue": False,
            "may_merge": False,
            "may_execute_destructive_actions": False,
        },
        "workflow_policy": {
            "workflow_change_authorized": args.allow_workflow_changes,
            "manual_approval_workflow_authorized": False,
            "remote_action_mode": "observe-only",
            "publish_policy": "single-final-candidate",
        },
        "workflow_inventory": [],
        "baseline": {},
        "source_manifest": {},
        "artifact_reuse": artifact_reuse,
        "metrics": dict.fromkeys(METRIC_NAMES, 0),
        "created_at": timestamp,
        "updated_at": timestamp,
    }
    validate_context(payload)
    save(Path(args.out).resolve(), payload)
    print(f"{Path(args.out).resolve()} artifact-reuse={artifact_reuse['status']} fresh-handoff-required={str(artifact_reuse['requires_fresh_handoff']).lower()}")
    return 0


def record_metric(args: argparse.Namespace) -> int:
    path = Path(args.context).resolve()
    payload = load(path)
    validate_context(payload)
    if args.metric not in METRIC_NAMES:
        raise ValueError(f"unsupported metric: {args.metric}")
    if args.amount < 0 and payload["metrics"][args.metric] + args.amount < 0:
        raise ValueError("metric value cannot become negative")
    payload["metrics"][args.metric] += args.amount
    # Telemetry is deliberately non-semantic. It must not invalidate stage fingerprints.
    payload["updated_at"] = now()
    validate_context(payload)
    save(path, payload)
    print(path)
    return 0


def parse_metric_spec(spec: str) -> tuple[str, int]:
    name, separator, amount_text = spec.partition("=")
    name = name.strip()
    amount = int(amount_text) if separator else 1
    if name not in METRIC_NAMES:
        raise ValueError(f"unsupported metric: {name}")
    return name, amount


def apply_metric(payload: dict[str, Any], name: str, amount: int) -> None:
    current = payload["metrics"][name]
    if amount < 0 and current + amount < 0:
        raise ValueError("metric value cannot become negative")
    payload["metrics"][name] = current + amount


def refresh_identity(
    payload: dict[str, Any], before: dict[str, Any], patch: dict[str, Any] | None
) -> None:
    """Invalidate carried-forward identities on target or material changes."""
    identity = payload["identity"]
    old_identity = before["identity"]
    fields = patch if patch is not None else {}
    unknown = set(fields) - IDENTITY_PATCH_FIELDS
    if unknown:
        raise ValueError(f"unsupported identity fields: {', '.join(sorted(unknown))}")

    base_target_changed = payload["base_ref"] != before["base_ref"]
    head_target_changed = any(payload.get(key) != before.get(key) for key in ("branch", "pull_request"))
    if base_target_changed and "base_sha" not in fields:
        identity["base_sha"] = None
    if head_target_changed and "head_sha" not in fields:
        identity["head_sha"] = None
    for field in MATERIAL_IDENTITY_FIELDS & fields.keys():
        identity[field] = fields[field]

    material_parent_changed = any(
        identity.get(key) != old_identity.get(key) or (key in fields and fields[key] is None)
        for key in ("head_sha", "base_sha")
    )
    if "merge_preview_sha" not in fields and (
        base_target_changed or head_target_changed or material_parent_changed
    ):
        identity["merge_preview_sha"] = None

    # Local invalidation alone is not a new observation of the remote material.
    if patch is not None:
        observed_at = patch.get("observed_at") or now()
        identity["observed_at"] = observed_at
        if any(identity.get(key) != old_identity.get(key) for key in MATERIAL_IDENTITY_FIELDS):
            identity["captured_at"] = patch.get("captured_at") or observed_at


def refresh_context(args: argparse.Namespace) -> int:
    path = Path(args.context).resolve()
    payload = load(path)
    validate_context(payload)
    before_payload = deepcopy(payload)
    before_semantic = semantic_snapshot(payload)

    if args.base_ref is not None:
        payload["base_ref"] = args.base_ref
    if args.branch is not None:
        payload["branch"] = args.branch
    if args.pull_request is not None:
        payload["pull_request"] = args.pull_request

    identity_patch = load(Path(args.identity_file).resolve()) if args.identity_file else None
    refresh_identity(payload, before_payload, identity_patch)
    # Validate even a target-only refresh before using its identity for classification.
    validate_context(payload)

    previous_binding = payload.get("artifact_reuse") if isinstance(payload.get("artifact_reuse"), dict) else {}
    previous_subject = previous_binding.get("expected_subject") if isinstance(previous_binding, dict) else {}
    if not isinstance(previous_subject, dict):
        previous_subject = {}
    payload["artifact_reuse"] = classify_delivery_target(
        audit_dir=Path(payload["repository_path"]).resolve() / ".audit" / "entregar-issue",
        repository=payload["repository"],
        issue_number=int(payload["issue"]),
        work_item_kind=str(previous_subject.get("work_item_kind") or "issue"),
        work_item_number=int(previous_subject.get("work_item_number") or payload["issue"]),
        pull_request=payload.get("pull_request"),
        base_ref=payload.get("base_ref"),
        head_ref=payload.get("branch"),
        repository_path=Path(payload["repository_path"]).resolve(),
        base_sha=payload.get("identity", {}).get("base_sha"),
    )

    if args.workflow_inventory_file:
        payload["workflow_inventory"] = load_array_or_key(
            Path(args.workflow_inventory_file).resolve(), "workflow_inventory"
        )
    if args.baseline_file:
        payload["baseline"] = load(Path(args.baseline_file).resolve())
    if args.source_manifest_file:
        payload["source_manifest"] = load(Path(args.source_manifest_file).resolve())
    for spec in args.metric:
        name, amount = parse_metric_spec(spec)
        apply_metric(payload, name, amount)

    semantic_changed = semantic_snapshot(payload) != before_semantic
    payload_changed = payload != before_payload
    binding_status = payload["artifact_reuse"]["status"]
    if semantic_changed:
        payload["controller_revision"] += 1
        payload["updated_at"] = now()
        validate_context(payload)
        save(path, payload)
        print(f"context-updated {path} artifact-reuse={binding_status}")
    elif payload_changed:
        payload["updated_at"] = now()
        validate_context(payload)
        save(path, payload)
        print(f"context-observed {path} artifact-reuse={binding_status}")
    else:
        print(f"context-unchanged {path} artifact-reuse={binding_status}")
    return 0


def advance_cycle(args: argparse.Namespace) -> int:
    path = Path(args.context).resolve()
    payload = load(path)
    validate_context(payload)
    current = int(payload["controller_cycle"])
    limit = int(payload["controller_cycle_limit"])
    if current >= limit:
        raise ValueError("controller cycle limit reached")
    payload["controller_cycle"] = current + 1
    payload["controller_revision"] += 1
    payload["updated_at"] = now()
    validate_context(payload)
    save(path, payload)
    print(path)
    return 0


# A standalone installed Skill has no catalog checkout. These are the current
# packaged contract scopes, including the two deliberately narrower packages.
FULL_CONTRACT_SKILLS = {
    "auditar-issue", "design-interface", "documentacao-repositorio",
    "entregar-issue", "fluxos-conversacionais", "revisar-issue",
}
FULL_CONTRACT_FILES = {
    "ci-ownership.json", "controller-context.schema.json", "gate-registry.json",
    "github-actions-policy.md", "stage-dependencies.json", "subskill-result.schema.json",
}
NARROW_CONTRACT_SKILLS = {
    "corrigir-ci": {"ci-ownership.json"},
    "higienizar-repositorio": {"subskill-result.schema.json"},
}


def check_contract_file(path: Path, expected: str, label: str, failures: list[str]) -> None:
    if not path.is_file():
        failures.append(f"{label} missing")
    elif hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        failures.append(f"{label} drift")


def check_installed_contracts(
    skill_dir: Path, expected: dict[str, str], failures: list[str]
) -> None:
    contracts = skill_dir / "contracts"
    label = skill_dir.name
    version_path = contracts / "version.json"
    if not version_path.is_file():
        failures.append(f"{label}: contract version missing")
    elif load(version_path).get("contract_version") != CONTRACT_VERSION:
        failures.append(f"{label}: contract version mismatch")
    manifest_path = contracts / "manifest.json"
    if not manifest_path.is_file():
        failures.append(f"{label}: contract manifest missing")
    else:
        installed = load(manifest_path)
        if installed.get("contract_version") != CONTRACT_VERSION or installed.get("files") != expected:
            failures.append(f"{label}: contract manifest drift")
    for name, digest in expected.items():
        check_contract_file(contracts / name, digest, f"{label}: packaged {name}", failures)
    if "subskill-result.schema.json" in expected:
        check_contract_file(
            skill_dir / "schemas" / "subskill-result.schema.json",
            expected["subskill-result.schema.json"],
            f"{label}: subskill schema",
            failures,
        )


def validate_contracts(args: argparse.Namespace) -> int:
    skills_root = Path(args.skills_root).resolve()
    canonical = load(ROOT / "contracts" / "manifest.json")
    files = canonical.get("files")
    if (
        canonical.get("contract_version") != CONTRACT_VERSION
        or not isinstance(files, dict)
        or set(files) != FULL_CONTRACT_FILES
    ):
        print("error: canonical contract manifest scope or version mismatch")
        return 1
    failures: list[str] = []
    recognized = 0
    for skill_dir in sorted(p for p in skills_root.iterdir() if p.is_dir()):
        if skill_dir.name in FULL_CONTRACT_SKILLS:
            expected = files
        elif skill_dir.name in NARROW_CONTRACT_SKILLS:
            expected = {name: files[name] for name in NARROW_CONTRACT_SKILLS[skill_dir.name]}
        else:
            # Preserve the previous compatibility checks for other versioned directories.
            version_path = skill_dir / "contracts" / "version.json"
            if version_path.is_file():
                if load(version_path).get("contract_version") != CONTRACT_VERSION:
                    failures.append(f"{skill_dir.name}: contract version mismatch")
                for folder in ("schemas", "contracts"):
                    path = skill_dir / folder / "subskill-result.schema.json"
                    if path.is_file():
                        check_contract_file(
                            path, files["subskill-result.schema.json"],
                            f"{skill_dir.name}: {folder} subskill schema", failures,
                        )
            continue
        recognized += 1
        check_installed_contracts(skill_dir, expected, failures)
    if not recognized:
        failures.append("no recognized installed Skill contracts")
    if failures:
        for failure in failures:
            print(f"error: {failure}")
        return 1
    print("contracts-valid")
    return 0


def inspect_stage_view(args: argparse.Namespace) -> int:
    # Lazy import keeps existing controller commands on their existing path.
    from plan_execution import inspect_stage

    context = load(Path(args.context).resolve())
    plan = load(Path(args.plan).resolve())
    view = inspect_stage(context, plan, args.stage)
    print(json.dumps(view, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init-context")
    init.add_argument("--repository", required=True)
    init.add_argument("--repository-path", required=True)
    init.add_argument("--issue", type=int, required=True)
    init.add_argument("--work-item-kind", choices=("issue", "pr"), default="issue")
    init.add_argument("--work-item-number", type=int)
    init.add_argument("--base-ref", required=True)
    init.add_argument("--branch", required=True)
    init.add_argument("--pull-request", type=int)
    init.add_argument("--head-sha")
    init.add_argument("--work-item-start-sha", help="Immutable head observed before the current issue starts; defaults to --head-sha")
    init.add_argument("--base-sha")
    init.add_argument("--merge-preview-sha")
    init.add_argument("--controller-context-id")
    init.add_argument("--controller-cycle", type=int, default=1, choices=range(1, 11))
    init.add_argument("--controller-cycle-limit", type=int, default=10, choices=range(1, 11))
    init.add_argument("--allow-workflow-changes", action="store_true")
    init.add_argument("--out", required=True)
    init.set_defaults(func=init_context)

    metric = sub.add_parser("record-metric")
    metric.add_argument("--context", required=True)
    metric.add_argument("--metric", required=True)
    metric.add_argument("--amount", type=int, default=1)
    metric.set_defaults(func=record_metric)

    refresh = sub.add_parser("refresh-context")
    refresh.add_argument("--context", required=True)
    refresh.add_argument("--base-ref")
    refresh.add_argument("--branch")
    refresh.add_argument("--pull-request", type=int)
    refresh.add_argument("--identity-file")
    refresh.add_argument("--workflow-inventory-file")
    refresh.add_argument("--baseline-file")
    refresh.add_argument("--source-manifest-file")
    refresh.add_argument("--metric", action="append", default=[], help="metric or metric=amount")
    refresh.set_defaults(func=refresh_context)

    cycle = sub.add_parser("advance-cycle")
    cycle.add_argument("--context", required=True)
    cycle.set_defaults(func=advance_cycle)

    contracts = sub.add_parser("validate-contracts")
    contracts.add_argument("--skills-root", required=True)
    contracts.set_defaults(func=validate_contracts)
    view = sub.add_parser("inspect-stage", help="Read a stage's local plan declarations; no execution authority")
    view.add_argument("--context", required=True)
    view.add_argument("--plan", required=True)
    view.add_argument("--stage", required=True)
    view.set_defaults(func=inspect_stage_view)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return int(args.func(args))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
