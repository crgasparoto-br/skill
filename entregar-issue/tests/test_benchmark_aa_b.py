"""Controles do benchmark A/A/B (#248).

Os positivos provam a classificacao de ganho material, ruido e regressao; os
negativos provam que amostra adulterada, material stale, ambiente incomparavel,
workload reduzido, A/A ausente, sequencia em blocos, fixture promovido a execucao
real, perda de cobertura e soma de ganhos sobrepostos sao recusados.
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import benchmark_aa_b as bench  # noqa: E402 - scripts da skill fora do pacote raiz
import benchmark_aa_b_plan as plan_module  # noqa: E402 - caminho da skill fora do pacote raiz
from benchmark_aa_b_stats import classify, noise_estimate, sequence_errors  # noqa: E402 - scripts da skill fora do pacote raiz

A = "a" * 40
B = "b" * 40
C = "c" * 40
SEQUENCE = ["B", "A", "A", "A", "B", "A", "A", "A", "B"] * 2
A1 = [400.0, 402.0, 398.0, 401.0, 399.0, 400.0]
A2 = [401.0, 399.0, 400.0, 402.0, 398.0, 401.0]


def arm(sha: str, *, provenance: str = "observed") -> dict:
    return {
        "status": "declared",
        "cohort": "cohort-1",
        "repository": "example/repo",
        "subject_sha": sha,
        "tree_sha": C,
        "provenance": provenance,
        "runner": "github-hosted",
        "environment": {"os": "linux-x86_64", "python": "3.12.16", "image": "ubuntu26"},
        "command": "python -m pytest -q --junitxml=junit.xml",
        "workload": {
            "entrypoint": "python -m pytest",
            "covered_operations": ["collect", "setup", "call", "teardown"],
        },
        "cache_policy": "cold",
        "parallelism": 1,
    }


def group(sha: str, values: list[float]) -> dict:
    return {"subject_sha": sha, "values": list(values)}


def metric(values: list[float] | None = None, *, provenance: str = "observed") -> dict:
    item = {
        "id": "suite.wall_seconds",
        "source": "suite",
        "unit": "seconds",
        "direction": "lower-is-better",
        "primary": True,
        "denominator": "one full pytest run",
        "aggregation": "standalone",
        "provenance": provenance,
        "relevance": 0.05,
    }
    if values is not None:
        item.update({
            "aa": [group(A, A1), group(A, A2)],
            "baseline": group(A, A1),
            "candidate": group(B, values),
        })
    return item


def quality() -> dict:
    return {
        "status": "declared",
        "controls_preserved": True,
        "semantic_evidence": "evidence/quality.txt#sha256:" + "d" * 64,
        "functional_regression": False,
        "oracle_unchanged": True,
        "coverage": {
            "baseline_cases": 100,
            "candidate_cases": 100,
            "equivalent": True,
            "mapping": None,
        },
        "validation_abandoned": False,
        "duplicate_writes": False,
        "rate_limit_ignored": False,
        "coverage_reduced": False,
    }


def failure_metric() -> dict:
    return {
        "id": "workflow.resume.seconds",
        "source": "workflow",
        "unit": "seconds",
        "direction": "lower-is-better",
        "primary": False,
        "scenario": "resume",
        "denominator": "one resumed workflow",
        "aggregation": "standalone",
        "provenance": "observed",
    }


def base_plan(values: list[float] | None = None) -> dict:
    return {
        "schema_version": 1,
        "issue": "#248",
        "claim": "real-execution",
        "sum_individual_gains": False,
        "baseline": arm(A),
        "candidate": arm(B),
        "measurement": {
            "rounds": 6,
            "min_rounds": 6,
            "warmup_rounds": 1,
            "sequence": list(SEQUENCE),
            "noise_basis": "aa",
            "relevance": 0.05,
        },
        "metrics": [metric(values), failure_metric()],
        "quality": quality(),
        "checkpoints": [
            {"id": "#245/G0", "cohort": "g0-pre-migration", "status": "read-only"},
            {"id": "#247", "cohort": "post-247", "status": "pending"},
        ],
        "interventions": [],
        "limitations": ["tempo humano e filas nao observaveis ficam UNKNOWN"],
        "promotion": {
            "status": "declared",
            "main_reexecution": "none",
            "evidence": "evidence/promotion.txt#sha256:" + "e" * 64,
            "guarantee_preserved": True,
        },
        "meta": {"target_reduction": 0.30, "metric": "suite.wall_seconds"},
    }


def errors_of(plan: dict) -> list[str]:
    errors, _, _ = plan_module.validate_plan(plan)
    return errors


class BenchmarkEvaluationTest(unittest.TestCase):
    def test_material_gain_is_classified_and_target_attained(self) -> None:
        report = bench.evaluate(base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0]))
        self.assertEqual(report["verdict"], "approved")
        self.assertTrue(report["gain_claimed"])
        item = report["metrics"][0]
        self.assertEqual(item["classification"], "improvement")
        self.assertTrue(item["accepted_gain"])
        self.assertLessEqual(item["delta"], -0.30)
        self.assertEqual(report["meta"]["status"], "attained")

    def test_variation_within_aa_noise_is_not_a_gain(self) -> None:
        report = bench.evaluate(base_plan([399.0, 401.0, 400.0, 398.0, 402.0, 400.0]))
        self.assertEqual(report["verdict"], "approved")
        self.assertFalse(report["gain_claimed"])
        self.assertEqual(report["metrics"][0]["classification"], "within-noise")
        self.assertEqual(report["meta"]["status"], "not-attained")

    def test_regression_is_rejected(self) -> None:
        report = bench.evaluate(base_plan([460.0, 462.0, 459.0, 461.0, 460.0, 458.0]))
        self.assertEqual(report["verdict"], "rejected")
        self.assertEqual(report["metrics"][0]["classification"], "regression")
        self.assertFalse(report["gain_claimed"])

    def test_missing_samples_remain_unknown_and_inconclusive(self) -> None:
        report = bench.evaluate(base_plan(None))
        self.assertEqual(report["verdict"], "inconclusive")
        self.assertEqual(report["metrics"][0]["classification"], "unknown")
        self.assertEqual(report["meta"]["status"], "unknown")
        self.assertFalse(report["gain_claimed"])

    def test_projection_never_replaces_observation(self) -> None:
        plan = base_plan(None)
        plan["metrics"][0]["projection"] = 0.30
        report = bench.evaluate(plan)
        self.assertEqual(report["meta"]["status"], "unknown")
        self.assertFalse(report["gain_claimed"])

    def test_fixture_result_cannot_claim_real_execution(self) -> None:
        plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["metrics"][0]["provenance"] = "fixture"
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertEqual(report["metrics"][0]["classification"], "fixture-only")
        self.assertFalse(report["gain_claimed"])

    def test_fixture_validation_does_not_claim_gain(self) -> None:
        plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["claim"] = "fixture-validation"
        plan["metrics"][0]["provenance"] = "fixture"
        report = bench.evaluate(plan)
        self.assertEqual(report["metrics"][0]["classification"], "improvement")
        self.assertFalse(report["metrics"][0]["accepted_gain"])
        self.assertFalse(report["gain_claimed"])

    def test_gain_with_functional_regression_is_rejected(self) -> None:
        plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["quality"]["functional_regression"] = True
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertEqual(report["metrics"][0]["classification"], "rejected-gain")
        self.assertFalse(report["gain_claimed"])

    def test_coverage_reduction_without_mapping_is_rejected(self) -> None:
        plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["quality"]["coverage"]["candidate_cases"] = 90
        plan["quality"]["coverage"]["equivalent"] = False
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertTrue(any("cobertura" in error for error in report["quality_errors"]))

    def test_case_suppression_with_equivalent_coverage_is_rejected(self) -> None:
        plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["quality"]["coverage"]["candidate_cases"] = 90
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertTrue(any("supressao" in error for error in report["quality_errors"]))

    def test_combined_attribution_cannot_be_summed(self) -> None:
        plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["sum_individual_gains"] = True
        plan["interventions"] = [
            {"id": "#246", "checkpoint": "post-246", "cohort": "post-246", "attribution": "combined", "overlaps": ["#247"]},
            {"id": "#247", "checkpoint": "post-247", "cohort": "post-247", "attribution": "combined", "overlaps": ["#246"]},
        ]
        self.assertTrue(any("soma" in error for error in errors_of(plan)))

    def test_g0_checkpoint_is_read_only(self) -> None:
        plan = base_plan(None)
        plan["checkpoints"][0]["status"] = "measured"
        self.assertTrue(any("G0" in error for error in errors_of(plan)))


class BenchmarkPlanValidationTest(unittest.TestCase):
    def test_non_finite_or_negative_sample_is_invalid(self) -> None:
        for bad in (-1.0, float("nan"), float("inf"), True):
            plan = base_plan([400.0, 400.0, 400.0, 400.0, 400.0, bad])
            self.assertTrue(any("nao numerica" in error for error in errors_of(plan)), bad)

    def test_stale_sample_is_rejected(self) -> None:
        plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["metrics"][0]["candidate"]["subject_sha"] = A
        self.assertTrue(any("stale" in error for error in errors_of(plan)))

    def test_tampered_sample_is_rejected(self) -> None:
        plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["metrics"][0]["candidate"]["values_sha256"] = "sha256:" + "0" * 64
        self.assertTrue(any("adulterada" in error for error in errors_of(plan)))

    def test_incomparable_environment_is_rejected(self) -> None:
        plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["candidate"]["environment"]["python"] = "3.13.0"
        self.assertTrue(any("environment" in error for error in errors_of(plan)))

    def test_skipped_productive_operation_is_rejected(self) -> None:
        plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["candidate"]["workload"]["covered_operations"] = ["collect", "setup", "call"]
        self.assertTrue(any("omite operacao" in error for error in errors_of(plan)))

    def test_missing_aa_control_is_rejected(self) -> None:
        plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["metrics"][0]["aa"] = None
        self.assertTrue(any("A/A" in error for error in errors_of(plan)))

    def test_blocked_sequence_without_rotation_is_rejected(self) -> None:
        plan = base_plan(None)
        plan["measurement"]["sequence"] = ["A"] * 12 + ["B"] * 6
        self.assertTrue(any("rodada" in error for error in errors_of(plan)))

    def test_denominator_mixing_is_rejected(self) -> None:
        plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["metrics"][0]["candidate"]["denominator"] = "per module"
        self.assertTrue(any("denominador" in error for error in errors_of(plan)))

    def test_pending_quality_cannot_have_samples(self) -> None:
        plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["quality"] = {"status": "pending"}
        self.assertTrue(any("quality" in error for error in errors_of(plan)))

    def test_missing_failure_scenario_is_rejected(self) -> None:
        plan = base_plan(None)
        plan["metrics"] = [plan["metrics"][0]]
        self.assertTrue(any("falha ou retomada" in error for error in errors_of(plan)))

    def test_hotspot_outside_suite_is_rejected(self) -> None:
        plan = base_plan(None)
        plan["metrics"][1]["hotspot"] = "workflow.resume"
        self.assertTrue(any("hotspot" in error for error in errors_of(plan)))

    def test_promotion_without_guarantee_is_rejected(self) -> None:
        plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["promotion"]["guarantee_preserved"] = False
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertTrue(any("garantia" in error for error in report["quality_errors"]))

    def test_forbidden_shortcuts_are_rejected(self) -> None:
        for key in ("validation_abandoned", "duplicate_writes", "rate_limit_ignored", "coverage_reduced"):
            plan = base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
            plan["quality"][key] = True
            report = bench.evaluate(plan)
            self.assertEqual(report["verdict"], "rejected", key)
            self.assertFalse(report["gain_claimed"], key)

    def test_duplicate_end_to_end_indicator_is_rejected(self) -> None:
        plan = base_plan(None)
        second = copy.deepcopy(plan["metrics"][0])
        second.update({"id": "end_to_end.seconds", "source": "end-to-end", "aggregation": "end-to-end", "primary": False})
        third = copy.deepcopy(second)
        third["id"] = "end_to_end.duplicate"
        plan["metrics"].extend([second, third])
        self.assertTrue(any("end-to-end" in error for error in errors_of(plan)))


class BenchmarkCliTest(unittest.TestCase):
    def run_cli(self, plan: dict) -> subprocess.CompletedProcess[str]:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        plan_path = base / "plan.json"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "benchmark_aa_b.py"), "--plan", str(plan_path),
             "--out", str(base / "report.json"), "--markdown", str(base / "report.md")],
            capture_output=True, text=True, check=False,
        )

    def test_cli_exit_codes_follow_verdict(self) -> None:
        self.assertEqual(self.run_cli(base_plan([280.0, 282.0, 279.0, 281.0, 280.0, 278.0])).returncode, 0)
        self.assertEqual(self.run_cli(base_plan([460.0, 462.0, 459.0, 461.0, 460.0, 458.0])).returncode, 2)
        self.assertEqual(self.run_cli(base_plan(None)).returncode, 3)

    def test_versioned_plan_is_inconclusive_and_claims_no_gain(self) -> None:
        versioned = json.loads((ROOT / "references" / "benchmark-aa-b-plan.json").read_text(encoding="utf-8"))
        report = bench.evaluate(versioned)
        self.assertEqual(report["verdict"], "inconclusive")
        self.assertFalse(report["gain_claimed"])
        self.assertEqual(report["meta"]["status"], "unknown")
        self.assertTrue(report["unknowns"])
        markdown = bench.render_markdown(report)
        self.assertIn("Ganho comprovado: nao", markdown)
        self.assertIn("UNKNOWN", markdown)


class BenchmarkStatsTest(unittest.TestCase):
    def test_noise_uses_aa_and_dispersion(self) -> None:
        noise = noise_estimate([100.0, 101.0, 99.0], [130.0, 131.0, 129.0], 0.05)
        self.assertGreater(noise["aa_delta"], 0.2)
        self.assertGreaterEqual(noise["threshold"], noise["aa_delta"])

    def test_classification_respects_direction(self) -> None:
        self.assertEqual(classify(-0.3, 0.1, "lower-is-better"), "improvement")
        self.assertEqual(classify(0.3, 0.1, "higher-is-better"), "improvement")
        self.assertEqual(classify(0.05, 0.1, "lower-is-better"), "within-noise")

    def test_sequence_requires_rotated_aa_b(self) -> None:
        self.assertEqual(sequence_errors(SEQUENCE, 6, 6), [])
        self.assertTrue(sequence_errors(["A"] * 12 + ["B"] * 6, 6, 6))
