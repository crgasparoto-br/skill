#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

STATES = ("PASS", "FAIL", "SKIP", "UNKNOWN")

# Etapa -> capacidades declaradas como necessarias.
STAGE_CAPABILITIES: dict[str, tuple[str, ...]] = {
    "0": ("repository-read", "issue-read", "immutable-identity"),
    "preflight": ("repository-read", "issue-read", "immutable-identity"),
    "1": ("repository-read", "issue-read"),
    "readiness": ("repository-read", "issue-read"),
    "2": ("repository-read", "immutable-identity"),
    "plan": ("repository-read", "immutable-identity"),
    "3": ("repository-read", "repository-write", "evidence-execution", "test-execution"),
    "implementation": ("repository-read", "repository-write", "evidence-execution", "test-execution"),
    "4": ("evidence-execution", "test-execution"),
    "hygiene": ("evidence-execution", "test-execution"),
    "5": ("repository-read", "visual-validation"),
    "specialties": ("repository-read", "visual-validation"),
    "6": ("evidence-execution", "test-execution", "immutable-identity"),
    "gate-final": ("evidence-execution", "test-execution", "immutable-identity"),
    "final-gate": ("evidence-execution", "test-execution", "immutable-identity"),
    "7": ("repository-write", "evidence-execution"),
    "remediation": ("repository-write", "evidence-execution"),
    "8": ("repository-write", "ci-read", "immutable-identity"),
    "remote": ("repository-write", "ci-read", "immutable-identity"),
}


class PreflightError(ValueError):
    pass


def load_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise PreflightError(f"{path} must contain a JSON object")
    return value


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
    parser.add_argument("--evidence")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    try:
        if args.stage not in STAGE_CAPABILITIES:
            raise PreflightError(f"unknown stage: {args.stage}")
        declared = load_object(Path(args.capabilities)).get("capabilities")
        if not isinstance(declared, dict):
            raise PreflightError("capabilities file must declare a capabilities object")
        observations = {}
        if args.evidence:
            payload = load_object(Path(args.evidence))
            observations = payload.get("capabilities") or payload
            if not isinstance(observations, dict):
                raise PreflightError("evidence file must map capability to observation")
        results = []
        for capability in STAGE_CAPABILITIES[args.stage]:
            if capability not in declared:
                raise PreflightError(f"capability not declared: {capability}")
            results.append(evaluate(capability, declared[capability], observations.get(capability)))
    except Exception as exc:
        print(f"BLOCK: {exc}")
        return 2

    payload = {"schema_version": 1, "stage": args.stage, "status": overall(results), "results": results}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(payload["status"])
    return 0 if payload["status"] == "READY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
