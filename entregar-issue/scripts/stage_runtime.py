#!/usr/bin/env python3
"""Deriva o contexto operacional por etapa e emite o resultado compacto da entrega.

A vista e derivada de controller-context, execution-plan, requirement-closure,
risk-saturation, handoff certificado e preflight de capacidades. Ela nunca
concede autoridade, nunca substitui fonte obrigatoria e nunca converte ausencia
em sucesso: fonte ausente ou versao nao suportada produzem UNKNOWN/BLOCK.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from preflight_capabilities import (
    PreflightError,
    canonical_stage,
    derive_required,
    overall,
)

SUPPORTED_SCHEMA_VERSIONS: dict[str, frozenset[int]] = {
    "controller-context": frozenset({1}),
    "execution-plan": frozenset({1, 2}),
    "closure": frozenset({1, 3}),
    "saturation": frozenset({1}),
    "handoff": frozenset({1}),
}
DEFAULT_CAPABILITIES = Path(__file__).resolve().parents[2] / "config/capabilities.json"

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
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def bare_digest(value: str) -> str:
    return value.removeprefix("sha256:")


def plan_digest(plan: dict[str, Any]) -> str:
    stable = {key: value for key, value in plan.items() if key not in ("plan_fingerprint", "generated_at")}
    return hashlib.sha256(json.dumps(stable, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def schema_reasons(payload: dict[str, Any] | None, label: str) -> list[str]:
    if not isinstance(payload, dict) or "schema_version" not in payload:
        return []
    version = payload.get("schema_version")
    supported = SUPPORTED_SCHEMA_VERSIONS.get(label, frozenset({1}))
    if type(version) is not int or version not in supported:
        return [f"unsupported-schema-version:{label}:{version}"]
    return []


def digest_value(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def semantic_identity(identity: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in identity.items() if key not in ("captured_at", "observed_at")}


def resolve_stage(raw: str | None, context: dict[str, Any], plan: dict[str, Any]) -> str:
    checkpoint = context.get("checkpoint") or {}
    candidate = raw or context.get("next_stage") or plan.get("next_stage") or checkpoint.get("next_stage") or checkpoint.get("last_terminal_stage") or "preflight"
    name = ALIASES.get(str(candidate), str(candidate))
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
    plan_identity = plan.get("identity") or {}
    pull_request = context.get("pull_request")
    return {
        "repository": context.get("repository") or plan.get("repository"),
        "issue_number": context.get("issue") or plan.get("issue"),
        "pull_request_number": pull_request if pull_request is not None else plan.get("pull_request"),
        "branch": context.get("branch") or plan.get("branch"),
        "base_ref": context.get("base_ref") or plan.get("base_ref"),
        "material_head_sha": identity.get("head_sha") or plan_identity.get("head_sha") or plan.get("material_head_sha"),
        "work_item_start_sha": context.get("work_item_start_sha"),
    }


def identity_reasons(context: dict[str, Any], plan: dict[str, Any]) -> list[str]:
    identity = context.get("identity") or {}
    if not isinstance(identity, dict) or not identity.get("head_sha"):
        return ["identity-missing"]
    plan_identity = plan.get("identity") or {}
    pairs = (
        ("repository", context.get("repository"), plan.get("repository")),
        ("issue_number", context.get("issue"), plan.get("issue")),
        ("pull_request_number", context.get("pull_request"), plan.get("pull_request")),
        ("branch", context.get("branch"), plan.get("branch")),
        ("base_ref", context.get("base_ref"), plan.get("base_ref")),
        ("material_head_sha", identity.get("head_sha"), plan_identity.get("head_sha") or plan.get("material_head_sha")),
    )
    reasons = []
    for label, left, right in pairs:
        if left is not None and right is not None and str(left) != str(right):
            reasons.append(f"{label}-diverges")
    return reasons


def fingerprint_block(context: dict[str, Any], plan: dict[str, Any], extra: dict[str, Any]) -> dict[str, str]:
    policy = plan.get("profile") or {}
    closure = extra.get("closure") or {}
    return {
        "plan": str(plan.get("plan_fingerprint") or canonical_sha256(plan.get("stages") or {})),
        "closure": str(closure.get("closure_fingerprint") or (canonical_sha256(closure) if closure else "absent")),
        "policy": canonical_sha256(policy),
        "context": canonical_sha256(context.get("context_fingerprints") or {}),
        "sources": canonical_sha256({name: extra[name] for name in sorted(extra)}),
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


def divergence_reasons(context: dict[str, Any], plan: dict[str, Any], version: str | None, extra: dict[str, Any] | None = None) -> list[str]:
    extra = extra or {}
    reasons = _controller_reasons(context, plan, version)
    reasons.extend(_plan_fingerprint_reasons(context, plan, extra))
    context_policy = context.get("policy")
    plan_profile = plan.get("profile")
    if isinstance(context_policy, dict) and isinstance(plan_profile, dict) and canonical_sha256(context_policy) != canonical_sha256(plan_profile):
        reasons.append("policy-diverges")
    if any(owner is not None and owner != "entregar-issue" for owner in (context.get("write_owner"), plan.get("write_owner"))):
        reasons.append("write_owner-diverges")
    return reasons


def _controller_reasons(context: dict[str, Any], plan: dict[str, Any], version: str | None) -> list[str]:
    reasons = [f"{field}-diverges" for field in ("controller_context_id", "controller_revision", "controller_cycle")
               if plan.get(field) != context.get(field)]
    if version and context.get("contract_version") != version:
        reasons.append("contract_version-diverges")
    plan_version = plan.get("contract_version")
    if plan_version and context.get("contract_version") and plan_version != context.get("contract_version"):
        reasons.append("plan-contract_version-diverges")
    reasons.extend(identity_reasons(context, plan))
    return reasons


def _plan_fingerprint_reasons(context: dict[str, Any], plan: dict[str, Any], extra: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    declared = plan.get("plan_fingerprint")
    if declared and bare_digest(str(declared)) != plan_digest(plan):
        reasons.append("plan-fingerprint-invalid")
    plan_fingerprints = plan.get("context_fingerprints") or {}
    if isinstance(plan_fingerprints, dict):
        current_inputs = {
            "identity": semantic_identity(context.get("identity") or {}),
            "sources": context.get("source_manifest"),
            "policy": context.get("workflow_policy"),
            "permissions": context.get("permissions"),
        }
        for label, value in current_inputs.items():
            fingerprint = plan_fingerprints.get(label)
            if fingerprint and bare_digest(str(fingerprint)) != digest_value(value):
                reasons.append(f"{label}-fingerprint-diverges")
    reasons.extend(_context_fingerprint_reasons(context, plan, extra, declared))
    return reasons


def _context_fingerprint_reasons(context: dict[str, Any], plan: dict[str, Any], extra: dict[str, Any], declared: Any) -> list[str]:
    reasons: list[str] = []
    context_fingerprints = context.get("context_fingerprints") or {}
    closure_fingerprint = (extra.get("closure") or {}).get("closure_fingerprint")
    if declared and context_fingerprints.get("plan") and bare_digest(str(context_fingerprints["plan"])) != bare_digest(str(declared)):
        reasons.append("context-plan-fingerprint-diverges")
    if closure_fingerprint and context_fingerprints.get("closure") and bare_digest(str(context_fingerprints["closure"])) != bare_digest(str(closure_fingerprint)):
        reasons.append("closure-fingerprint-diverges")
    if context_fingerprints.get("sources"):
        current = fingerprint_block(context, plan, extra)["sources"]
        if bare_digest(str(context_fingerprints["sources"])) != bare_digest(current):
            reasons.append("sources-fingerprint-diverges")
    return reasons


WORK_ITEM_FIELDS = ("requirement", "acceptance", "owner", "scope")
WORK_ITEM_OPTIONAL_FIELDS = ("components", "commands", "expected", "exit_condition")


def work_item_reasons(plan: dict[str, Any]) -> list[str]:
    """Rejeita lacunas, dependencia nao resolvida e interfaces contraditorias na vista derivada."""
    items = [item for item in plan.get("work_item_details") or [] if isinstance(item, dict)]
    items += [item for item in plan.get("work_items") or [] if isinstance(item, dict)]
    reasons: list[str] = []
    ids = {str(item.get("id")) for item in items if item.get("id")}
    produced: dict[str, str] = {}
    consumed: dict[str, str] = {}
    for item in items:
        item_id = str(item.get("id") or "work-item")
        reasons.extend(_work_item_gap_reasons(item, item_id))
        reasons.extend(f"dependency-unresolved:{item_id}:{dependency}"
                       for dependency in item.get("depends_on") or [] if str(dependency) not in ids)
        reasons.extend(_interface_reasons(item, item_id, produced, consumed))
    reasons.extend(f"interface-contradiction:{name}" for name, contract in consumed.items()
                   if name in produced and produced[name] != contract)
    return sorted(set(reasons))


def _work_item_gap_reasons(item: dict[str, Any], item_id: str) -> list[str]:
    missing = [field for field in WORK_ITEM_FIELDS if not item.get(field)]
    missing += [field for field in WORK_ITEM_OPTIONAL_FIELDS if field in item and not item.get(field)]
    return [f"work-item-gap:{item_id}:{','.join(missing)}"] if missing else []


def _interface_reasons(item: dict[str, Any], item_id: str, produced: dict[str, str], consumed: dict[str, str]) -> list[str]:
    reasons: list[str] = []
    for interface in item.get("interfaces") or []:
        if not isinstance(interface, dict) or not interface.get("name"):
            reasons.append(f"interface-gap:{item_id}")
            continue
        name, contract = str(interface["name"]), str(interface.get("contract") or "")
        target = produced if interface.get("role") == "produces" else consumed
        if name in target and target[name] != contract:
            reasons.append(f"interface-contradiction:{name}")
        target[name] = contract
    return reasons


def _preflight_rows(preflight: dict[str, Any], stage: str, floor: set[str]) -> dict[str, dict[str, Any]]:
    if type(preflight.get("schema_version")) is not int or preflight["schema_version"] != 1:
        raise PreflightError("invalid preflight schema")
    if preflight.get("stage") != stage:
        raise PreflightError("preflight stage does not match")
    required, rows = preflight.get("required"), preflight.get("results")
    if not isinstance(required, list) or not all(isinstance(name, str) and name for name in required):
        raise PreflightError("invalid preflight required set")
    if len(set(required)) != len(required) or not floor <= set(required) or not isinstance(rows, list):
        raise PreflightError("invalid preflight capability inventory")
    indexed = {}
    for row in rows:
        name = row.get("capability") if isinstance(row, dict) else None
        if not isinstance(name, str) or not name or name in indexed:
            raise PreflightError("invalid or duplicate preflight row")
        indexed[name] = row
    if set(indexed) != set(required):
        raise PreflightError("preflight rows differ from required inventory")
    return indexed


def _validated_capability(name: str, row: dict[str, Any]) -> dict[str, Any]:
    state, evidence = row.get("state"), row.get("evidence")
    if state not in ("PASS", "FAIL", "UNKNOWN") or (state == "PASS" and (
        not isinstance(evidence, str) or not evidence.strip()
    )):
        state = "UNKNOWN"
    return {
        "capability": name, "state": state, "evidence": evidence if isinstance(evidence, str) else "",
        "impact": row.get("impact") or "", "fallback": row.get("fallback"), "source": "preflight",
    }


def _unobserved_capabilities(floor: set[str]) -> list[dict[str, Any]]:
    return [{"capability": name, "state": "UNKNOWN", "evidence": "", "impact": "",
             "fallback": None, "source": "declared"} for name in sorted(floor)]


def capability_block(stage: str, config: dict[str, Any] | None, plan: dict[str, Any],
                     preflight: dict[str, Any] | None, *,
                     identity: dict[str, Any] | None = None,
                     adapter: str | None = None) -> dict[str, Any]:
    floor = set()
    source = "preflight" if preflight is not None else "declared"
    try:
        stage = canonical_stage(stage)
        floor = set(derive_required(stage, config or {}, plan, identity, adapter))
        if preflight is None:
            return {"status": "UNKNOWN", "source": source, "required": sorted(floor), "results": _unobserved_capabilities(floor)}
        rows = _preflight_rows(preflight, stage, floor)
        results = [_validated_capability(name, rows[name]) for name in sorted(rows)]
        status = overall(results)
        if status != "BLOCK" and preflight.get("status") != status:
            status = "UNKNOWN"
        return {"status": status, "source": source, "required": sorted(rows), "results": results}
    except PreflightError:
        return {"status": "UNKNOWN", "source": source, "required": sorted(floor), "results": _unobserved_capabilities(floor)}


def requirements_of(closure: dict[str, Any] | None, stage: str) -> dict[str, Any]:
    if not closure:
        return {"applicable": [], "open": 0, "blocked": 0}
    items = closure.get("requirements") or closure.get("obligations") or []
    applicable = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        if item.get("stage") not in (None, stage):
            continue
        applicable.append({"id": item.get("id"), "status": str(item.get("status") or "pending")})
    return {
        "applicable": applicable,
        "open": sum(1 for item in applicable if item["status"] not in ("passed", "closed", "not-applicable", "blocked", "blocked-external")),
        "blocked": sum(1 for item in applicable if item["status"] in ("blocked", "blocked-external")),
    }


def _checkpoint_reasons(stage: str, checkpoint: dict[str, Any], head: Any) -> list[str]:
    reasons = []
    freeze = checkpoint.get("freeze_sha")
    if freeze and head and str(freeze) != str(head):
        reasons.append("checkpoint-freeze-diverges")
    if checkpoint.get("material_dirty_since_freeze") and stage in ("gate-final", "remediation", "remote"):
        reasons.append("material-dirty-since-freeze")
    if stage == "remote" and checkpoint.get("last_terminal_stage") not in ("gate-final", "remediation"):
        reasons.append("remote-requires-terminal-checkpoint")
    return reasons


def build_context(stage: str, context: dict[str, Any], plan: dict[str, Any], extra: dict[str, Any], version: str | None,
                  capabilities_config: dict[str, Any] | None = None, preflight: dict[str, Any] | None = None,
                  adapter: str | None = None) -> dict[str, Any]:
    spec = STAGES[stage]
    reasons = schema_reasons(context, "controller-context") + schema_reasons(plan, "execution-plan")
    for name, payload in extra.items():
        reasons.extend(schema_reasons(payload, name))
    reasons.extend(divergence_reasons(context, plan, version, extra))
    order = plan.get("execution_order")
    if stage != "preflight" and isinstance(order, list) and order and spec["phase"] not in order:
        reasons.append(f"stage-phase-not-planned:{spec['phase']}")
    reasons.extend(work_item_reasons(plan))
    checkpoint = context.get("checkpoint") or {}
    head = identity_of(context, plan).get("material_head_sha")
    reasons.extend(_checkpoint_reasons(stage, checkpoint, head))
    missing = [name for name in spec["sources"] if extra.get(name) is None]
    # Compute the PR capability floor from the controller/plan, never from the report.
    scope = {"pull_request": identity_of(context, plan).get("pull_request_number")}
    capabilities = capability_block(stage, capabilities_config, plan, preflight, identity=scope, adapter=adapter)
    if reasons:
        status = "BLOCK"
        reason = ";".join(reasons)
        next_action = "reclassify-identity-and-refingerprint"
    elif missing:
        status = "UNKNOWN"
        reason = "missing-required-source:" + ",".join(missing)
        next_action = "obtain-required-source:" + ",".join(missing)
    elif stage != "preflight" and preflight is not None and adapter is None and capabilities["status"] != "BLOCK":
        status = "UNKNOWN"
        reason = "capability-preflight-adapter-unclassified"
        next_action = "classify-runtime-adapter-from-preflight:" + stage
    elif stage != "preflight" and capabilities["status"] != "READY":
        status = "UNKNOWN" if capabilities["status"] != "BLOCK" else "BLOCK"
        reason = "capability-preflight-absent" if capabilities["source"] == "declared" else "capability-preflight-" + capabilities["status"].lower()
        next_action = "run-capability-preflight:" + stage
    else:
        status = "READY"
        reason = "plan-identity-and-contract-consistent"
        next_action = spec["action"]
    gates = list(spec["gates"])
    for gate in plan.get("required_gates") or []:
        if isinstance(gate, str) and gate not in gates:
            gates.append(gate)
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
        "requirements": requirements_of(extra.get("closure"), stage),
        "capabilities": capabilities,
        "gates": gates,
        "missing_plan_gates": sorted(set(plan.get("required_gates") or []) - set(spec["gates"])),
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


POSITIVE_RESULTS = {"READY", "PASS", "present", "closed", "advance", "audit-release", "available"}


def diagnostic(identity: dict[str, Any], component: str, origin: str, result: str, cause: str, evidence: Any,
               scope: str, missing: list[str], impact: str, next_action: str,
               frontier: str | None = None, hypothesis: str | None = None, control: str | None = None,
               cause_status: str | None = None, minimal_correction: str | None = None) -> dict[str, Any]:
    positive = str(result) in POSITIVE_RESULTS
    return {
        "identity": identity,
        "component": component,
        "origin": origin,
        "result": result,
        "cause": cause,
        "evidence": evidence,
        "scope": scope,
        "missing": missing,
        "impact": impact,
        "next_action": next_action,
        "frontier": frontier or f"{origin}:{scope}",
        "hypothesis": hypothesis if hypothesis is not None else (None if positive else str(cause)),
        "control": control if control is not None else (None if positive else f"compare:{origin}:{scope}"),
        "cause_status": cause_status or ("proven" if positive else "hypothesis"),
        "minimal_correction": minimal_correction if minimal_correction is not None else (None if positive else next_action),
    }


def decide_state(closure: dict[str, Any] | None, requirements: dict[str, Any], capabilities: dict[str, Any], terminal_ready: bool,
                 stage_status: str | None = None, stage_reason: str | None = None, stage_next: str | None = None) -> tuple[str, str, str]:
    if stage_status is not None and stage_status != "READY":
        return "bloqueado-por-impedimento-real", stage_next or "resolve-stage", stage_reason or "stage-not-ready"
    if closure is None:
        return "bloqueado-por-impedimento-real", "requirement-closure", "requirement-closure-absent"
    if requirements["total"] == 0:
        return "bloqueado-por-impedimento-real", "requirement-closure", "requirement-closure-empty"
    if requirements["open"] or requirements["blocked"]:
        return "bloqueado-por-impedimento-real", "requirement-closure", "requirement-open-or-blocked"
    if capabilities["status"] != "READY":
        return "bloqueado-por-impedimento-real", "capability-preflight", "capability-preflight-not-ready"
    if not terminal_ready:
        return "aprovado-internamente-pendente-auditoria-independente", "terminal-handoff", "terminal-handoff-pending"
    return "aprovado-internamente-pendente-auditoria-independente", "auditar-issue-independent", "ready-for-independent-audit"


def base_diagnostics(identity: dict[str, Any], stage_context: dict[str, Any], closure: dict[str, Any] | None,
                     requirements: dict[str, Any], terminal_ready: bool, reason: str, next_gate: str, libera: bool,
                     plan: dict[str, Any]) -> list[dict[str, Any]]:
    status = stage_context.get("status")
    head = identity.get("material_head_sha")
    closure_result = "present" if closure is not None else "absent"
    if closure is not None and (requirements["open"] or requirements["blocked"]):
        closure_result = reason
    plan_missing = [item for item in str(stage_context.get("reason") or "").split(";") if item.startswith(("work-item-", "dependency-", "interface-"))]
    return [
        diagnostic(identity, "identity", "controller-context", status, stage_context.get("reason"),
                   {"material_head_sha": head}, "material-head", [] if head else ["material_head_sha"],
                   "no-advance" if status != "READY" else "advance", stage_context.get("next_action")),
        diagnostic(identity, "requirement-closure", "requirement-closure.json", closure_result,
                   reason if closure is None or requirements["open"] or requirements["blocked"] else "closed",
                   {"total": requirements["total"], "open": requirements["open"], "blocked": requirements["blocked"]},
                   "all-requirements", [] if closure is not None else ["requirement-closure"],
                   "no-audit-release" if not libera else "audit-release", "close-requirements" if not libera else next_gate),
        diagnostic(identity, "handoff", "handoff", "READY" if terminal_ready else "PENDING",
                   "terminal-handoff" if terminal_ready else "terminal-handoff-missing",
                   {"audit_transport": stage_context.get("policy", {}).get("audit_transport")}, "remote-material",
                   [] if terminal_ready else ["terminal_handoff"], "no-audit-release" if not terminal_ready else "audit-release", next_gate),
        diagnostic(identity, "plan", "execution-plan", "BLOCK" if plan_missing else "present",
                   "work-item-validation" if plan_missing else "work-items-consistent",
                   {"work_items": len(plan.get("work_items") or []), "required_gates": plan.get("required_gates") or []},
                   "canonical-plan", plan_missing, "no-advance" if plan_missing else "advance",
                   "repair-work-items" if plan_missing else next_gate),
    ]


def capability_diagnostics(identity: dict[str, Any], stage_context: dict[str, Any], capabilities: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for row in capabilities["results"]:
        state = row.get("state")
        rows.append(diagnostic(identity, "capability:" + str(row.get("capability")), capabilities["source"], state,
                               row.get("impact") or "observed", row.get("evidence"), stage_context.get("stage"),
                               [] if state == "PASS" else [str(row.get("capability"))],
                               "blocked" if state in ("FAIL", "UNKNOWN") else "available",
                               "resolve-capability:" + str(row.get("capability"))))
    return rows


def build_result(stage_context: dict[str, Any], plan: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    identity = stage_context.get("identity") or {}
    closure = extra.get("closure")
    requirements = requirements_summary(closure)
    handoff = extra.get("handoff") or {}
    capabilities = stage_context.get("capabilities") or {"status": "UNKNOWN", "results": []}
    terminal_ready = bool(handoff.get("terminal_handoff") == "READY" or handoff.get("terminal_native_audit_ready") == "READY")
    state, next_gate, reason = decide_state(closure, requirements, capabilities, terminal_ready, stage_context.get("status"), stage_context.get("reason"), stage_context.get("next_action"))
    checkpoint = stage_context.get("checkpoint") or {}
    checkpoint_stale = bool(checkpoint.get("material_dirty_since_freeze")) or bool(
        checkpoint.get("freeze_sha") and identity.get("material_head_sha") and str(checkpoint["freeze_sha"]) != str(identity["material_head_sha"])
    )
    libera = bool(state == "aprovado-internamente-pendente-auditoria-independente" and terminal_ready and stage_context.get("status") == "READY" and capabilities["status"] == "READY" and not checkpoint_stale)
    stages = plan.get("stages") or []
    files = sorted({str(path) for stage in stages if isinstance(stage, dict) for path in stage.get("paths") or []}) if isinstance(stages, list) else []
    diagnostics = base_diagnostics(identity, stage_context, closure, requirements, terminal_ready, reason, next_gate, libera, plan)
    diagnostics.extend(capability_diagnostics(identity, stage_context, capabilities))
    dimensions = {
        "capability": capabilities["status"],
        "implementation": stage_context.get("status") if stage_context.get("stage") in ("implementation", "hygiene", "specialties", "gate-final", "remediation") else "UNKNOWN",
        "ci": str(handoff.get("ci_status") or "UNKNOWN"),
        "handoff": "READY" if terminal_ready else "PENDING",
        "independent_review": "PENDING",
        "authorized_integration": "AUTHORIZED" if handoff.get("integration_authorized") is True else "NOT_AUTHORIZED",
    }
    return {
        "schema_version": 1,
        "state": state,
        "reason": reason,
        "stage": stage_context.get("stage"),
        "stage_status": stage_context.get("status"),
        "stage_reason": stage_context.get("reason"),
        "identity": identity,
        "requirements": requirements,
        "capabilities": capabilities,
        "work_items": list(plan.get("work_items") or []),
        "impediment": None if libera else reason,
        "next_action": next_gate or stage_context.get("next_action"),
        "dimensions": dimensions,
        "files": files,
        "gates": list(stage_context.get("gates") or []),
        "commands": sorted({stage_context.get("next_action"), next_gate} - {None}),
        "evidence": {"plan_fingerprint": stage_context["fingerprints"]["plan"], "closure": stage_context["fingerprints"]["closure"], "sources": stage_context["fingerprints"]["sources"]},
        "findings": handoff.get("findings") or [],
        "diagnostics": diagnostics,
        "frozen_sha": stage_context["checkpoint"].get("freeze_sha") or identity.get("material_head_sha"),
        "remote_state": {"audit_transport": stage_context["policy"].get("audit_transport"), "ci_mode": stage_context["policy"].get("ci_mode"), "ci_status": dimensions["ci"]},
        "next_gate": next_gate,
        "libera_auditoria": libera,
        "checkpoint_stale": checkpoint_stale,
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
    derive.add_argument("--capability-preflight")
    derive.add_argument("--preflight-adapter", choices=("local-git", "connector-only", "artifact-bundle"))
    derive.add_argument("--capabilities-config", default=str(DEFAULT_CAPABILITIES))
    derive.add_argument("--contracts-dir", default=str(Path(__file__).resolve().parents[1] / "contracts"))
    derive.add_argument("--out", required=True)

    result = sub.add_parser("emit-result")
    result.add_argument("--controller-context", required=True)
    result.add_argument("--plan", required=True)
    result.add_argument("--stage")
    result.add_argument("--closure")
    result.add_argument("--saturation")
    result.add_argument("--handoff")
    result.add_argument("--capability-preflight")
    result.add_argument("--preflight-adapter", choices=("local-git", "connector-only", "artifact-bundle"))
    result.add_argument("--capabilities-config", default=str(DEFAULT_CAPABILITIES))
    result.add_argument("--contracts-dir", default=str(Path(__file__).resolve().parents[1] / "contracts"))
    result.add_argument("--out", required=True)

    args = parser.parse_args()

    try:
        context = load_object(Path(args.controller_context))
        plan = load_object(Path(args.plan))
        extra = {name: load_object(Path(getattr(args, option))) for name, option in SOURCE_OPTIONS.items() if getattr(args, option)}
        preflight = load_object(Path(args.capability_preflight)) if args.capability_preflight else None
        capabilities_config = load_object(Path(args.capabilities_config)) if args.capabilities_config else None
        version = contract_version(Path(args.contracts_dir))
        stage = resolve_stage(args.stage, context, plan)
        stage_context = build_context(stage, context, plan, extra, version, capabilities_config, preflight, args.preflight_adapter)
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
