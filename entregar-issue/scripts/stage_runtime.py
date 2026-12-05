#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

# Etapa -> (phase, fontes obrigatorias adicionais, gates, acao sugerida).
STAGES: dict[str, dict[str, Any]] = {
    "preflight": {"phase": "preflight", "sources": (), "gates": ("runtime-resource-preflight",), "action": "classify-capability-and-preflight"},
    "readiness": {"phase": "contract", "sources": ("closure",), "gates": ("requirement-closure", "attack-matrix"), "action": "derive-requirements-and-attack-matrix"},
    "plan": {"phase": "contract", "sources": (), "gates": ("plan-fingerprint",), "action": "calculate-plan-once"},
    "implementation": {"phase": "implementation", "sources": (), "gates": ("design-interface:guidance",), "action": "implement-work-items"},
    "hygiene": {"phase": "hygiene", "sources": (), "gates": ("codebase-grounding", "code-growth"), "action": "apply-bounded-hygiene"},
    "specialties": {"phase": "domain-validation", "sources": (), "gates": ("design-interface:internal-verification",), "action": "delegate-conditional-skills"},
    "gate-final": {"phase": "final-gate", "sources": ("closure", "saturation"), "gates": ("final-gate", "internal-adversarial-gate"), "action": "run-attested-gate-and-freeze"},
    "remediation": {"phase": "final-gate", "sources": ("closure", "saturation"), "gates": ("audit-escape-closure", "inherited-controls"), "action": "close-escape-class-and-refreeze"},
    "remote": {"phase": "remote-gate", "sources": ("handoff",), "gates": ("remote-gate", "terminal-handoff"), "action": "publish-observe-ci-and-resolve-transport"},
}

ALIASES = {
    "0": "preflight",
    "1": "readiness",
    "2": "plan",
    "3": "implementation",
    "4": "hygiene",
    "5": "specialties",
    "6": "gate-final",
    "7": "remediation",
    "8": "remote",
    "final-gate": "gate-final",
    "finalize-after-ci": "remote",
}

SOURCE_OPTIONS = {"closure": "closure", "saturation": "saturation", "handoff": "handoff"}


class ContractError(ValueError):
    pass


def load_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ContractError(f"{path} must contain a JSON object")
    return value


def canonical_sha256(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def resolve_stage(raw: str | None, context: dict[str, Any], plan: dict[str, Any]) -> str:
    candidate = raw or context.get("next_stage") or plan.get("next_stage")
    if not candidate:
        checkpoint = context.get("checkpoint") or {}
        candidate = checkpoint.get("next_stage") or "preflight"
    name = str(candidate)
    name = ALIASES.get(name, name)
    if name not in STAGES:
        raise ContractError(f"unknown stage: {candidate}")
    return name


def contract_version(contracts_dir: Path) -> str | None:
    version_file = contracts_dir / "version.json"
    if not version_file.exists():
        return None
    return str(load_object(version_file).get("contract_version") or "") or None


def identity_of(context: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    identity = context.get("identity") or {}
    pull_request = context.get("pull_request")
    return {
        "repository": context.get("repository"),
        "issue_number": context.get("issue"),
        "pull_request_number": pull_request if pull_request is not None else plan.get("pull_request"),
        "branch": context.get("branch"),
        "base_ref": context.get("base_ref"),
        "material_head_sha": identity.get("head_sha"),
        "work_item_start_sha": context.get("work_item_start_sha"),
    }


def fingerprint_block(context: dict[str, Any], plan: dict[str, Any], extra: dict[str, Any]) -> dict[str, str]:
    policy = plan.get("profile") or {}
    closure = extra.get("closure") or {}
    return {
        "plan": str(plan.get("plan_fingerprint") or canonical_sha256(plan.get("stages") or {})),
        "closure": str(closure.get("closure_fingerprint") or (canonical_sha256(closure) if closure else "absent")),
        "policy": canonical_sha256(policy),
        "context": canonical_sha256(context.get("context_fingerprints") or {}),
    }


def policy_of(plan: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    profile = plan.get("profile")
    if isinstance(profile, dict):
        evidence_profile = profile.get("evidence_profile") or profile.get("name")
        policy = dict(profile)
    else:
        evidence_profile = profile
        policy = {"profile": profile}
    handoff = extra.get("handoff") or {}
    policy["evidence_profile"] = evidence_profile or "standard"
    policy["ci_mode"] = policy.get("ci_mode") or "delivery-snapshot"
    policy["audit_transport"] = handoff.get("audit_transport") or policy.get("audit_transport")
    return policy


def divergence_reasons(context: dict[str, Any], plan: dict[str, Any], version: str | None) -> list[str]:
    reasons: list[str] = []
    if plan.get("controller_context_id") != context.get("controller_context_id"):
        reasons.append("controller_context_id-diverges")
    if plan.get("controller_revision") != context.get("controller_revision"):
        reasons.append("controller_revision-diverges")
    if plan.get("controller_cycle") != context.get("controller_cycle"):
        reasons.append("controller_cycle-diverges")
    if version and context.get("contract_version") != version:
        reasons.append("contract_version-diverges")
    if plan.get("contract_version") and context.get("contract_version") and plan.get("contract_version") != context.get("contract_version"):
        reasons.append("plan-contract_version-diverges")
    return reasons


def build_context(stage: str, context: dict[str, Any], plan: dict[str, Any], extra: dict[str, Any], version: str | None) -> dict[str, Any]:
    spec = STAGES[stage]
    reasons = divergence_reasons(context, plan, version)
    missing = [name for name in spec["sources"] if extra.get(name) is None]
    if reasons:
        status = "BLOCK"
        reason = ";".join(reasons)
        next_action = "reclassify-identity-and-refingerprint"
    elif missing:
        status = "UNKNOWN"
        reason = "missing-required-source:" + ",".join(missing)
        next_action = "obtain-required-source:" + ",".join(missing)
    else:
        status = "READY"
        reason = "plan-identity-and-contract-consistent"
        next_action = spec["action"]
    checkpoint = context.get("checkpoint") or {}
    assert status in ("READY", "BLOCK", "UNKNOWN")
    return {
        "schema_version": 1,
        "stage": stage,
        "phase": spec["phase"],
        "controller_cycle": context.get("controller_cycle"),
        "identity": identity_of(context, plan),
        "fingerprints": fingerprint_block(context, plan, extra),
        "policy": policy_of(plan, extra),
        "contract_version": context.get("contract_version"),
        "checkpoint": {
            "last_terminal_stage": checkpoint.get("last_terminal_stage"),
            "freeze_sha": checkpoint.get("freeze_sha"),
            "material_dirty_since_freeze": bool(checkpoint.get("material_dirty_since_freeze", False)),
        },
        "required_sources": list(spec["sources"]),
        "gates": list(spec["gates"]),
        "write_owner": "entregar-issue",
        "action": spec["action"],
        "status": status,
        "reason": reason,
        "next_action": next_action,
    }


def requirements_summary(closure: dict[str, Any] | None) -> dict[str, Any]:
    if not closure:
        return {"total": 0, "closed": 0, "open": 0, "blocked": 0, "items": []}
    items = closure.get("requirements") or closure.get("obligations") or []
    closed = open_items = blocked = 0
    summary = []
    for item in items if isinstance(items, list) else []:
        status = str(item.get("status") or "pending") if isinstance(item, dict) else "pending"
        if status in ("passed", "closed", "not-applicable"):
            closed += 1
        elif status in ("blocked", "blocked-external"):
            blocked += 1
        else:
            open_items += 1
        summary.append({"id": item.get("id") if isinstance(item, dict) else None, "status": status})
    return {"total": len(summary), "closed": closed, "open": open_items, "blocked": blocked, "items": summary}


def build_result(stage_context: dict[str, Any], plan: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    requirements = requirements_summary(extra.get("closure"))
    handoff = extra.get("handoff") or {}
    terminal_ready = bool(handoff.get("terminal_handoff") == "READY" or handoff.get("terminal_native_audit_ready") == "READY")
    gates = list(stage_context.get("gates") or [])
    if requirements["open"] or requirements["blocked"]:
        state = "bloqueado-por-impedimento-real"
        next_gate = "requirement-closure"
    elif not terminal_ready:
        state = "aprovado-internamente-pendente-auditoria-independente"
        next_gate = "terminal-handoff"
    else:
        state = "aprovado-internamente-pendente-auditoria-independente"
        next_gate = "auditar-issue-independent"
    libera = bool(state == "aprovado-internamente-pendente-auditoria-independente" and terminal_ready and stage_context.get("status") == "READY")
    stages = plan.get("stages") or []
    files = sorted({str(path) for stage in stages if isinstance(stage, dict) for path in stage.get("paths") or []})
    return {
        "schema_version": 1,
        "state": state,
        "stage": stage_context.get("stage"),
        "stage_status": stage_context.get("status"),
        "identity": stage_context.get("identity"),
        "requirements": requirements,
        "files": files,
        "commands": list(gates),
        "evidence": {"plan_fingerprint": stage_context["fingerprints"]["plan"], "closure": stage_context["fingerprints"]["closure"]},
        "findings": handoff.get("findings") or [],
        "frozen_sha": stage_context["checkpoint"].get("freeze_sha") or stage_context["identity"].get("material_head_sha"),
        "remote_state": {"audit_transport": stage_context["policy"].get("audit_transport"), "ci_mode": stage_context["policy"].get("ci_mode")},
        "next_gate": next_gate,
        "libera_auditoria": libera,
    }


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)

    derive = sub.add_parser("derive-context")
    derive.add_argument("--controller-context", required=True)
    derive.add_argument("--plan", required=True)
    derive.add_argument("--stage")
    derive.add_argument("--closure")
    derive.add_argument("--saturation")
    derive.add_argument("--handoff")
    derive.add_argument("--contracts-dir", default=str(Path(__file__).resolve().parents[1] / "contracts"))
    derive.add_argument("--out", required=True)

    result = sub.add_parser("emit-result")
    result.add_argument("--controller-context", required=True)
    result.add_argument("--plan", required=True)
    result.add_argument("--stage")
    result.add_argument("--closure")
    result.add_argument("--saturation")
    result.add_argument("--handoff")
    result.add_argument("--contracts-dir", default=str(Path(__file__).resolve().parents[1] / "contracts"))
    result.add_argument("--out", required=True)

    args = parser.parse_args()

    try:
        context = load_object(Path(args.controller_context))
        plan = load_object(Path(args.plan))
        extra = {name: load_object(Path(getattr(args, option))) for name, option in SOURCE_OPTIONS.items() if getattr(args, option)}
        version = contract_version(Path(args.contracts_dir))
        stage = resolve_stage(args.stage, context, plan)
        stage_context = build_context(stage, context, plan, extra, version)
    except Exception as exc:
        print(f"BLOCK: {exc}")
        return 2

    if args.command == "derive-context":
        write_json(Path(args.out), stage_context)
    else:
        write_json(Path(args.out), build_result(stage_context, plan, extra))

    print(stage_context["status"])
    return 0 if stage_context["status"] == "READY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
