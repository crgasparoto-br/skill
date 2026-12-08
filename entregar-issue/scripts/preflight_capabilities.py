#!/usr/bin/env python3
"""Preflight de capacidades por etapa, derivado do config, do plano, da identidade remota e do adaptador.

A tabela `stages` de `config/capabilities.json` e o piso declarado; o plano, a
identidade remota e o adaptador efetivamente disponivel so podem ampliar esse
conjunto. `SKIP` exige justificativa e evidencia objetiva; sem prova vira
`UNKNOWN`, nunca readiness.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

STATES = ("PASS", "FAIL", "SKIP", "UNKNOWN")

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

ADAPTER_CAPABILITIES: dict[str, tuple[str, ...]] = {
    "local-git": ("repository-read", "repository-write"),
    "connector-only": ("repository-read", "issue-read"),
    "artifact-bundle": ("repository-read", "evidence-execution"),
}


class PreflightError(ValueError):
    pass


def load_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise PreflightError(f"{path} must contain a JSON object")
    return value


def canonical_stage(raw: str) -> str:
    name = ALIASES.get(str(raw), str(raw))
    if name not in ALIASES.values():
        raise PreflightError(f"unknown stage: {raw}")
    return name


def capability_list(value: Any, label: str) -> set[str]:
    if value is None:
        return set()
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise PreflightError(f"{label} must be a list of capability names")
    return set(value)


def planned_visual_validation(stage: str, plan: dict[str, Any]) -> bool:
    if stage != "specialties" or plan.get("schema_version") != 2:
        return False
    if not isinstance(plan.get("stages"), dict):
        raise PreflightError("canonical plan stages must be an object")
    if not isinstance(plan.get("required_gates"), list):
        raise PreflightError("canonical plan must contain required_gates")
    gates = capability_list(plan["required_gates"], "plan.required_gates")
    requests = plan.get("domain_requests")
    if not isinstance(requests, list) or any(
        not isinstance(item, dict)
        or any(not isinstance(item.get(key), str) or not item[key] for key in ("skill", "mode", "phase"))
        or item["phase"] not in ("pre-implementation", "post-implementation")
        for item in requests
    ):
        raise PreflightError("canonical plan domain_requests are missing or malformed")
    return "visual" in gates or any(
        item["skill"] == "design-interface"
        and item["mode"] == "internal-verification"
        and item["phase"] == "post-implementation"
        for item in requests
    )


def project_pull_request_scope(identity: dict[str, Any] | None) -> int | None:
    """A PR number classifies requirements; it does not prove any capability."""
    identity = identity or {}
    values = [identity[key] for key in ("pull_request", "pull_request_number")
              if key in identity and identity[key] is not None]
    if any(type(value) is not int or value < 1 for value in values) or len(set(values)) > 1:
        raise PreflightError("invalid or conflicting PR identity")
    if not values and any(identity.get(key) is not None and identity[key] is not False
                          for key in ("remote", "ci")):
        raise PreflightError("remote/CI hint lacks a canonical PR for this route")
    return values[0] if values else None


def derive_required(stage: str, config: dict[str, Any], plan: dict[str, Any] | None,
                    identity: dict[str, Any] | None, adapter: str | None) -> list[str]:
    stages = config.get("stages")
    if not isinstance(stages, dict) or not isinstance(stages.get(stage), list):
        raise PreflightError(f"stage not declared in capabilities config: {stage}")
    required = capability_list(stages[stage], f"stages.{stage}")
    if plan:
        if planned_visual_validation(stage, plan):
            required.add("visual-validation")
        required |= capability_list(plan.get("capabilities"), "plan.capabilities")
        for item in plan.get("stages") or []:
            if isinstance(item, dict) and item.get("stage") in (None, stage):
                required |= capability_list(item.get("capabilities"), "plan.stages[].capabilities")
    if project_pull_request_scope(identity) is not None:
        required.add("ci-read")
    if adapter:
        if adapter not in ADAPTER_CAPABILITIES:
            raise PreflightError(f"unknown adapter: {adapter}")
        required |= set(ADAPTER_CAPABILITIES[adapter])
    return sorted(required)


def evaluate(capability: str, declaration: dict[str, Any], observation: dict[str, Any] | None) -> dict[str, Any]:
    missing_state = str(declaration.get("missing_state") or "BLOCK")
    fallback = str(declaration.get("fallback") or "return-unknown")
    if observation is None:
        state, evidence, impact = missing_state if missing_state == "UNKNOWN" else "FAIL", "not-observed", "unknown"
    else:
        state = str(observation.get("state") or "UNKNOWN").upper()
        if state not in STATES:
            raise PreflightError(f"invalid state for {capability}: {state}")
        evidence = str(observation.get("evidence") or "")
        impact = str(observation.get("impact") or "")
        if state == "PASS" and not evidence.strip():
            state, impact = "UNKNOWN", "pass-without-proof"
        if state == "SKIP":
            justification = str(observation.get("justification") or "").strip()
            if not justification or not evidence.strip():
                state, impact = "UNKNOWN", "skip-without-proof"
            elif declaration.get("skippable") is not True:
                state, impact = "UNKNOWN", "skip-not-allowed"
    applied_fallback = fallback if state in ("FAIL", "UNKNOWN") else None
    return {"capability": capability, "state": state, "evidence": evidence, "impact": impact, "fallback": applied_fallback}


def overall(results: list[dict[str, Any]]) -> str:
    if any(item["state"] == "FAIL" for item in results):
        return "BLOCK"
    if any(item["state"] == "UNKNOWN" for item in results):
        return "UNKNOWN"
    return "READY"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", required=True)
    parser.add_argument("--capabilities", required=True)
    parser.add_argument("--plan")
    parser.add_argument("--identity")
    parser.add_argument("--adapter", choices=sorted(ADAPTER_CAPABILITIES))
    parser.add_argument("--evidence")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    try:
        stage = canonical_stage(args.stage)
        config = load_object(Path(args.capabilities))
        declared = config.get("capabilities")
        if not isinstance(declared, dict):
            raise PreflightError("capabilities file must declare a capabilities object")
        plan = load_object(Path(args.plan)) if args.plan else None
        identity = load_object(Path(args.identity)) if args.identity else None
        required = derive_required(stage, config, plan, identity, args.adapter)
        observations = {}
        if args.evidence:
            payload = load_object(Path(args.evidence))
            observations = payload.get("capabilities") or payload
            if not isinstance(observations, dict):
                raise PreflightError("evidence file must map capability to observation")
        results = []
        for capability in required:
            if capability not in declared:
                raise PreflightError(f"capability not declared: {capability}")
            result = evaluate(capability, declared[capability], observations.get(capability))
            if result["state"] == "SKIP":
                result.update({"state": "UNKNOWN", "impact": "skip-not-allowed", "fallback": result["fallback"] or "return-unknown"})
            results.append(result)
    except Exception as exc:
        print(f"BLOCK: {exc}")
        return 2

    payload = {"schema_version": 1, "stage": stage, "status": overall(results), "required": required, "results": results}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(payload["status"])
    return 0 if payload["status"] == "READY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
