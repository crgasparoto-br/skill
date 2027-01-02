#!/usr/bin/env python3
"""Report controller efficiency KPIs from telemetry and the deterministic execution plan."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from controller_contract_runtime import validate_controller_context
from plan_execution import validate_current_plan_declarations


def load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError(f'expected JSON object: {path}')
    return value


def ratio(n: int | float, d: int | float) -> float | None:
    return round(float(n) / float(d), 4) if d else None


def baseline_summary(report: dict[str, Any]) -> dict[str, Any]:
    """Consome a baseline canônica sem recomputar nem declarar ganho."""
    if report.get('report') != 'controller-baseline' or report.get('schema_version') != 1:
        raise ValueError('baseline: não é um relatório controller-baseline v1')
    identity = report['identity']
    suite = report['suite']
    return {
        'cohort': identity['cohort'],
        'subject_sha': identity['subject_sha'],
        'tree_sha': identity['tree_sha'],
        'provenance': identity['provenance'],
        'cases': suite['cases'],
        'sum_case_seconds': suite['sum_case_seconds'],
        'wall_status': report['wall_comparison']['status'],
        'unknowns': report['unknowns'],
    }


def operation_accounting() -> dict[str, Any]:
    """Os acumuladores locais não identificam ocorrências nem o responsável pela operação."""
    dimensions = (
        ("physical_job_executions", "job-execution", "repository/run_id/attempt/job_id vinculados ao responsável"),
        ("result_observations", "result-observation", "ocorrência de leitura do resultado vinculada ao responsável"),
        ("material_cycles", "material-cycle", "ciclo material e transição de identidade vinculados ao responsável"),
        ("retries", "retry", "ocorrência de tentativa vinculada à entrada e ao responsável"),
    )
    rows = {}
    for name, unit, missing_source in dimensions:
        rows[name] = {
            "unit": unit,
            "owner_subtotals": {
                owner: {"status": "UNKNOWN", "count": None,
                        "reason": "contador cumulativo sem atribuição de ocorrência ao responsável",
                        "missing_source": missing_source}
                for owner in ("entregar-issue", "corrigir-ci")
            },
            "combined": {
                "status": "UNKNOWN", "count": None,
                "reason": "sem identidade de ocorrência compartilhada e unidades compatíveis comprovadas",
                "missing_source": f"{missing_source}; identidade compartilhada e unidade comparável",
            },
        }
    return {"scope": "entregar-issue-and-corrigir-ci-only", "dimensions": rows}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--context', required=True)
    parser.add_argument('--plan', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--baseline', help='relatório controller-baseline do material medido')
    args = parser.parse_args()
    context = load(Path(args.context))
    validate_controller_context(context)  # Preserve delivery's artifact_reuse validation.
    plan = load(Path(args.plan))
    # Reuse the current plan's canonical declaration checks. No stage selection
    # or execution, remote authentication, or approval is inferred.
    fingerprints, _, required_gates = validate_current_plan_declarations(context, plan)
    metrics = context['metrics']
    stages = plan['execution_order']
    reusable = plan['reusable_stages']
    applicable = plan['applicable_skills']
    material_commits = metrics['material_commits']
    measures = {
        'planning_amplification': (metrics['planning_runs'], context['controller_cycle'], 'zero_controller_cycle'),
        'validation_amplification': (
            metrics['focused_checks'] + metrics['full_suites'], len(required_gates), 'zero_required_gates'
        ),
        'delegation_amplification': (metrics['subskill_calls'], len(applicable), 'zero_applicable_skills'),
        'publication_amplification': (
            material_commits + metrics['handoff_commits'], material_commits, 'zero_material_commits'
        ),
        'reuse_ratio': (len(reusable), len(stages), 'zero_stages'),
        'remote_collections_per_material_commit': (
            metrics['remote_collections'], material_commits, 'zero_material_commits'
        ),
    }
    payload = {
        'schema_version': 1,
        'contract_version': context['contract_version'],
        'controller_context_id': context['controller_context_id'],
        'controller_revision': context['controller_revision'],
        'controller_cycle': context['controller_cycle'],
        'plan_fingerprint': plan['plan_fingerprint'],
        'plan_context_fingerprints': fingerprints,
        'plan_provenance': 'UNKNOWN',
        'raw_metrics_scope': 'cumulative-controller-context',
        'raw_metrics': metrics,
        'operation_accounting': operation_accounting(),
        'kpis': {name: ratio(n, d) for name, (n, d, _) in measures.items()},
        'plan_counts': {
            'stages': len(stages),
            'reused_stages': len(reusable),
            'required_gates': len(required_gates),
            'applicable_skills': len(applicable),
        },
    }
    unknowns = {name: reason for name, (_, d, reason) in measures.items() if not d}
    if unknowns:
        payload['kpi_unknowns'] = unknowns
    if args.baseline:
        payload['baseline'] = baseline_summary(load(Path(args.baseline)))
    out=Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(out)
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
