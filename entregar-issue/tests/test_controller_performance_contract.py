import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_tenant_scoped_performance_gate_rejects_global_denominator():
    evidence = (ROOT / "references" / "performance-critical-path-gate.md").read_text(encoding="utf-8")
    assert "total global" in evidence
    assert "ruido deliberado fora do escopo" in evidence
    assert "consulta estruturalmente identica" in evidence


def test_gate_registry_is_machine_readable_and_has_unique_ids():
    registry = json.loads((ROOT / "contracts" / "gate-registry.json").read_text())
    ids = [item["id"] for item in registry["gates"]]
    assert len(ids) == len(set(ids))
    assert "input-parser-controls" in ids
    assert "negative-controls" in ids
    assert registry["governance"]["runtime_source_of_truth"] == "contracts/gate-registry.json"


@pytest.mark.parametrize(
    "material_commits,handoff_commits,remote_collections,publication,collections",
    [(1, 1, 1, 2.0, 1.0), (2, 1, 0, 1.5, 0.0), (2, 1, 3, 1.5, 1.5),
     (0, 0, 0, None, None), (0, 1, 3, None, None)],
)
def test_efficiency_report_uses_runtime_metrics(
    tmp_path, material_commits, handoff_commits, remote_collections, publication, collections,
):
    context = tmp_path / "context.json"
    subprocess.run([
        sys.executable, str(ROOT / "scripts/controller_cli.py"), "init-context",
        "--repository", "owner/repo", "--repository-path", str(tmp_path),
        "--issue", "1", "--base-ref", "main", "--branch", "issue-1", "--out", str(context),
    ], check=True)
    subprocess.run([
        sys.executable, str(ROOT / "scripts/controller_cli.py"), "refresh-context",
        "--context", str(context),
        "--metric", "planning_runs=1", "--metric", "focused_checks=3",
        "--metric", "full_suites=1", "--metric", "subskill_calls=3", "--metric", f"material_commits={material_commits}",
        "--metric", f"handoff_commits={handoff_commits}", "--metric", f"remote_collections={remote_collections}",
    ], check=True)
    changed = tmp_path / "changed.json"
    changed.write_text(json.dumps(["src/service.py"]))
    plan = tmp_path / "plan.json"
    subprocess.run([
        sys.executable, str(ROOT / "scripts/plan_execution.py"),
        "--controller-context", str(context), "--changed-files", str(changed), "--out", str(plan),
    ], check=True)
    report = tmp_path / "efficiency.json"
    subprocess.run([
        sys.executable, str(ROOT / "scripts/report_controller_efficiency.py"),
        "--context", str(context), "--plan", str(plan), "--out", str(report),
    ], check=True)
    payload = json.loads(report.read_text())
    assert payload["kpis"]["planning_amplification"] == 1.0
    assert payload["schema_version"] == 1
    assert {
        key: payload["raw_metrics"][key]
        for key in ("material_commits", "handoff_commits", "remote_collections")
    } == {
        "material_commits": material_commits,
        "handoff_commits": handoff_commits,
        "remote_collections": remote_collections,
    }
    # The declared counters are not attributable occurrences, even when they are zero.
    accounting = payload["operation_accounting"]
    assert accounting["scope"] == "entregar-issue-and-corrigir-ci-only"
    dimensions = accounting["dimensions"]
    assert {name: row["unit"] for name, row in dimensions.items()} == {
        "physical_job_executions": "job-execution",
        "result_observations": "result-observation",
        "material_cycles": "material-cycle",
        "retries": "retry",
    }
    expected_missing = {
        "physical_job_executions": "repository/run_id/attempt/job_id",
        "result_observations": "ocorrência de leitura do resultado",
        "material_cycles": "ciclo material e transição de identidade",
        "retries": "ocorrência de tentativa",
    }
    for name, row in dimensions.items():
        assert set(row["owner_subtotals"]) == {"entregar-issue", "corrigir-ci"}
        for subtotal in row["owner_subtotals"].values():
            assert subtotal["status"] == "UNKNOWN" and subtotal["count"] is None
            assert subtotal["reason"]
            assert expected_missing[name] in subtotal["missing_source"]
        combined = row["combined"]
        assert combined["status"] == "UNKNOWN" and combined["count"] is None
        assert "identidade de ocorrência compartilhada" in combined["reason"]
        assert expected_missing[name] in combined["missing_source"]
        assert "unidade comparável" in combined["missing_source"]
    assert payload["kpis"]["publication_amplification"] == publication
    assert payload["kpis"]["remote_collections_per_material_commit"] == collections
    assert payload["plan_counts"]["applicable_skills"] == 0
    assert payload["raw_metrics"]["subskill_calls"] == 3
    assert payload["kpis"]["delegation_amplification"] is None
    unknowns = {"delegation_amplification": "zero_applicable_skills"}
    if material_commits == 0:
        unknowns.update({
            "publication_amplification": "zero_material_commits",
            "remote_collections_per_material_commit": "zero_material_commits",
        })
    assert payload["kpi_unknowns"] == unknowns
    assert payload["plan_counts"]["stages"] >= 1


def test_efficiency_report_consumes_controller_baseline(tmp_path):
    context = tmp_path / "context.json"
    subprocess.run([
        sys.executable, str(ROOT / "scripts/controller_cli.py"), "init-context",
        "--repository", "owner/repo", "--repository-path", str(tmp_path),
        "--issue", "1", "--base-ref", "main", "--branch", "issue-1", "--out", str(context),
    ], check=True)
    subprocess.run([
        sys.executable, str(ROOT / "scripts/controller_cli.py"), "refresh-context",
        "--context", str(context),
        "--metric", "planning_runs=1", "--metric", "focused_checks=3",
        "--metric", "full_suites=1", "--metric", "material_commits=1",
        "--metric", "handoff_commits=1", "--metric", "remote_collections=1",
    ], check=True)
    changed = tmp_path / "changed.json"
    changed.write_text(json.dumps(["src/service.py"]))
    plan = tmp_path / "plan.json"
    subprocess.run([
        sys.executable, str(ROOT / "scripts/plan_execution.py"),
        "--controller-context", str(context), "--changed-files", str(changed), "--out", str(plan),
    ], check=True)
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({
        "schema_version": 1,
        "report": "controller-baseline",
        "identity": {"cohort": "ci-baseline-245", "subject_sha": "a" * 40,
                     "tree_sha": "b" * 40, "provenance": "observed"},
        "suite": {"cases": 7, "sum_case_seconds": 2.5},
        "wall_comparison": {"status": "serial"},
        "unknowns": ["budget-unknown:audit"],
    }))
    report = tmp_path / "efficiency.json"
    subprocess.run([
        sys.executable, str(ROOT / "scripts/report_controller_efficiency.py"),
        "--context", str(context), "--plan", str(plan), "--baseline", str(baseline),
        "--out", str(report),
    ], check=True)
    payload = json.loads(report.read_text())
    assert payload["baseline"] == {
        "cohort": "ci-baseline-245", "subject_sha": "a" * 40, "tree_sha": "b" * 40,
        "provenance": "observed", "cases": 7, "sum_case_seconds": 2.5,
        "wall_status": "serial", "unknowns": ["budget-unknown:audit"],
    }


def efficiency_inputs(root: Path, changed_path: str = "src/ui/Form.tsx", issue: str = "1"):
    root.mkdir(parents=True, exist_ok=True)
    context = root / "context.json"
    subprocess.run([
        sys.executable, str(ROOT / "scripts/controller_cli.py"), "init-context",
        "--repository", "owner/repo", "--repository-path", str(root),
        "--issue", issue, "--base-ref", "main", "--branch", f"issue-{issue}", "--out", str(context),
    ], check=True)
    changed = root / "changed.json"
    changed.write_text(json.dumps([changed_path]))
    plan = root / "plan.json"
    subprocess.run([
        sys.executable, str(ROOT / "scripts/plan_execution.py"),
        "--controller-context", str(context), "--changed-files", str(changed), "--out", str(plan),
    ], check=True)
    return context, plan


def efficiency_command(context: Path, plan: Path, report: Path):
    return [
        sys.executable, str(ROOT / "scripts/report_controller_efficiency.py"),
        "--context", str(context), "--plan", str(plan), "--out", str(report),
    ]


@pytest.mark.parametrize(("case", "diagnostic"), [
    ("foreign-context", "controller_context_id mismatch"),
    ("stale-cycle", "controller_revision mismatch"),
    ("stale-head", "material fingerprints mismatch"),
    ("empty-plan", "execution plan missing fields"),
    ("duplicate-skill", "applicable_skills"),
    ("rehashed-gates", "required gates differ"),
])
def test_efficiency_report_rejects_plan_not_current_or_inconsistent(tmp_path, case, diagnostic):
    context, plan = efficiency_inputs(tmp_path / "current")
    if case == "foreign-context":
        _, plan = efficiency_inputs(tmp_path / "foreign", issue="2")
    elif case == "stale-cycle":
        subprocess.run([
            sys.executable, str(ROOT / "scripts/controller_cli.py"), "advance-cycle",
            "--context", str(context),
        ], check=True)
    elif case == "stale-head":
        # An edited or stale material declaration cannot inherit the count even
        # if the caller supplies the unchanged revision number.
        payload = json.loads(context.read_text())
        payload["identity"]["head_sha"] = "a" * 40
        context.write_text(json.dumps(payload))
    elif case == "empty-plan":
        plan.write_text("{}")
    else:
        payload = json.loads(plan.read_text())
        if case == "duplicate-skill":
            payload["applicable_skills"].append("design-interface")
        else:
            payload["required_gates"].remove("contract")
        canonical = runpy.run_path(str(ROOT / "scripts/planning_contract_runtime.py"))
        payload["plan_fingerprint"] = canonical["execution_plan_fingerprint"](payload)
        plan.write_text(json.dumps(payload))
    report = tmp_path / "efficiency.json"
    before = context.read_bytes(), plan.read_bytes()
    result = subprocess.run(efficiency_command(context, plan, report), capture_output=True, text=True, check=False)
    assert result.returncode != 0
    assert diagnostic in result.stderr
    assert not report.exists()
    assert (context.read_bytes(), plan.read_bytes()) == before


def test_efficiency_report_accepts_metric_only_update_without_replanning(tmp_path):
    context, plan = efficiency_inputs(tmp_path / "current")
    before = json.loads(context.read_text())
    declared = json.loads(plan.read_text())
    assert declared["applicable_skills"] == ["design-interface"]
    subprocess.run([
        sys.executable, str(ROOT / "scripts/controller_cli.py"), "record-metric",
        "--context", str(context), "--metric", "subskill_calls", "--amount", "2",
    ], check=True)
    updated = json.loads(context.read_text())
    assert updated["controller_revision"] == before["controller_revision"]
    report = tmp_path / "efficiency.json"
    subprocess.run(efficiency_command(context, plan, report), check=True)
    payload = json.loads(report.read_text())
    assert payload["raw_metrics"]["subskill_calls"] == 2
    assert payload["raw_metrics_scope"] == "cumulative-controller-context"
    assert payload["kpis"]["delegation_amplification"] == 2.0
    assert "delegation_amplification" not in payload["kpi_unknowns"]
    assert payload["controller_revision"] == before["controller_revision"]
    assert payload["plan_fingerprint"] == declared["plan_fingerprint"]
    assert payload["plan_context_fingerprints"] == declared["context_fingerprints"]
    assert payload["plan_provenance"] == "UNKNOWN"
