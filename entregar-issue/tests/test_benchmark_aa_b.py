"""Controles do benchmark A/A/B (#248).

Os positivos provam a classificacao de ganho material, ruido e regressao; os
negativos provam que amostra adulterada ou sem digest, material stale, ambiente,
coorte ou workload incomparavel, A/A ausente ou divergente da baseline, sequencia
em blocos, fixture promovido a execucao real, proveniencia inconsistente, perda
de cobertura, reexecucao na main, cadeia de promocao incompleta e soma de ganhos
sobrepostos sao recusados.
"""
from __future__ import annotations

import copy
import hashlib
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
GAIN = [280.0, 282.0, 279.0, 281.0, 280.0, 278.0]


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
            "params": {},
        },
        "cache_policy": "cold",
        "parallelism": 1,
    }


def group(sha: str, values: list[float]) -> dict:
    return {"subject_sha": sha, "values": list(values), "values_sha256": plan_module.values_digest(list(values))}


def attach(item: dict, values: list[float]) -> dict:
    item.update({"aa": [group(A, A1), group(A, A2)], "baseline": group(A, A1), "candidate": group(B, values)})
    return item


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
    return attach(item, values) if values is not None else item


def quality() -> dict:
    return {
        "status": "declared",
        "controls_preserved": True,
        "semantic_evidence": "evidence/quality.txt#sha256:" + "d" * 64,
        "junit_evidence": "evidence/junit.xml#sha256:" + "f" * 64,
        "control_map": "evidence/controls.json#sha256:" + "a" * 64,
        "adversarial_controls": ["#179/replay", "#112/suppression"],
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
            "chain": {
                "develop_protected": True,
                "main_protected": True,
                "authenticated_chain": True,
                "novel_content": False,
            },
            "guarantee_preserved": True,
        },
        "meta": {"target_reduction": 0.30, "metric": "suite.wall_seconds"},
    }


def errors_of(plan: dict) -> list[str]:
    errors, _, _ = plan_module.validate_plan(plan)
    return errors


class BenchmarkEvaluationTest(unittest.TestCase):
    def test_material_gain_is_classified_and_target_attained(self) -> None:
        report = bench.evaluate(base_plan(GAIN))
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
        plan = base_plan(GAIN)
        plan["metrics"][0]["provenance"] = "fixture"
        plan["baseline"]["provenance"] = plan["candidate"]["provenance"] = "fixture"
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertEqual(report["metrics"][0]["classification"], "fixture-only")
        self.assertFalse(report["gain_claimed"])

    def test_fixture_validation_does_not_claim_gain(self) -> None:
        plan = base_plan(GAIN)
        plan["claim"] = "fixture-validation"
        plan["metrics"][0]["provenance"] = "fixture"
        plan["baseline"]["provenance"] = plan["candidate"]["provenance"] = "fixture"
        report = bench.evaluate(plan)
        self.assertEqual(report["metrics"][0]["classification"], "improvement")
        self.assertFalse(report["metrics"][0]["accepted_gain"])
        self.assertFalse(report["gain_claimed"])

    def test_metric_provenance_must_match_both_arms(self) -> None:
        plan = base_plan(GAIN)
        plan["candidate"]["provenance"] = "fixture"
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertEqual(report["metrics"][0]["classification"], "invalid-sample")
        self.assertFalse(report["gain_claimed"])

    def test_gain_with_functional_regression_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["quality"]["functional_regression"] = True
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertEqual(report["metrics"][0]["classification"], "rejected-gain")
        self.assertFalse(report["gain_claimed"])

    def test_secondary_regression_blocks_approved(self) -> None:
        plan = base_plan(GAIN)
        attach(plan["metrics"][1], [460.0, 462.0, 459.0, 461.0, 460.0, 458.0])
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertFalse(report["gain_claimed"])
        self.assertEqual(report["metrics"][1]["classification"], "regression")

    def test_secondary_fixture_metric_blocks_approved(self) -> None:
        plan = base_plan(GAIN)
        attach(plan["metrics"][1], [280.0, 282.0, 279.0, 281.0, 280.0, 278.0])
        plan["metrics"][1]["provenance"] = "fixture"
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertEqual(report["metrics"][1]["classification"], "invalid-sample")

    def test_coverage_reduction_without_mapping_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["quality"]["coverage"]["candidate_cases"] = 90
        plan["quality"]["coverage"]["equivalent"] = False
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertTrue(any("cobertura" in error for error in report["quality_errors"]))

    def test_case_suppression_with_equivalent_coverage_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["quality"]["coverage"]["candidate_cases"] = 90
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertTrue(any("supressao" in error for error in report["quality_errors"]))

    def test_combined_attribution_cannot_be_summed(self) -> None:
        plan = base_plan(GAIN)
        plan["sum_individual_gains"] = True
        plan["interventions"] = [
            {"id": "#246", "checkpoint": "#247", "cohort": "post-247", "attribution": "combined", "overlaps": ["#247"]},
            {"id": "#247", "checkpoint": "#247", "cohort": "post-247", "attribution": "combined", "overlaps": ["#246"]},
        ]
        self.assertTrue(any("soma" in error for error in errors_of(plan)))

    def test_intervention_with_unknown_checkpoint_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["interventions"] = [
            {"id": "#246", "checkpoint": "#999", "cohort": "post-246", "attribution": "isolated", "overlaps": []},
        ]
        self.assertTrue(any("checkpoint inexistente" in error for error in errors_of(plan)))

    def test_g0_checkpoint_is_read_only(self) -> None:
        plan = base_plan(None)
        plan["checkpoints"][0]["status"] = "measured"
        self.assertTrue(any("G0" in error for error in errors_of(plan)))

    def test_meta_label_follows_declared_target(self) -> None:
        plan = base_plan([355.0, 356.0, 354.0, 355.0, 356.0, 354.0])
        plan["meta"]["target_reduction"] = 0.10
        report = bench.evaluate(plan)
        self.assertEqual(report["meta"]["status"], "attained")
        markdown = bench.render_markdown(report)
        self.assertIn("Meta de reducao de 10%", markdown)
        self.assertNotIn("30%", markdown)

    def test_absolute_delta_is_reported(self) -> None:
        report = bench.evaluate(base_plan(GAIN))
        self.assertAlmostEqual(report["metrics"][0]["delta_absolute"], -120.0)
        self.assertIn("Delta abs.", bench.render_markdown(report))

    def test_secondary_gain_does_not_claim_primary_gain(self) -> None:
        plan = base_plan([399.0, 401.0, 400.0, 398.0, 402.0, 400.0])
        attach(plan["metrics"][1], GAIN)
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "approved")
        self.assertFalse(report["gain_claimed"])

    def test_plan_digest_is_reported(self) -> None:
        plan = base_plan(GAIN)
        report = bench.evaluate(plan, "plan.json")
        self.assertEqual(report["plan"]["source"], "plan.json")
        self.assertTrue(report["plan"]["sha256"].startswith("sha256:"))
        self.assertIn(report["plan"]["sha256"], bench.render_markdown(report))


class BenchmarkPlanValidationTest(unittest.TestCase):
    def test_non_finite_or_negative_sample_is_invalid(self) -> None:
        for bad in (-1.0, float("nan"), float("inf"), True):
            plan = base_plan([400.0, 400.0, 400.0, 400.0, 400.0, bad])
            self.assertTrue(any("nao numerica" in error for error in errors_of(plan)), bad)

    def test_sample_without_digest_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        del plan["metrics"][0]["candidate"]["values_sha256"]
        self.assertTrue(any("digest" in error for error in errors_of(plan)))

    def test_stale_sample_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["metrics"][0]["candidate"]["subject_sha"] = A
        self.assertTrue(any("stale" in error for error in errors_of(plan)))

    def test_tampered_sample_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["metrics"][0]["candidate"]["values_sha256"] = "sha256:" + "0" * 64
        self.assertTrue(any("adulterada" in error for error in errors_of(plan)))

    def test_baseline_must_match_aa_arm(self) -> None:
        plan = base_plan(GAIN)
        plan["metrics"][0]["baseline"] = group(A, [1000.0] * 6)
        self.assertTrue(any("braco A/A" in error for error in errors_of(plan)))

    def test_incomparable_environment_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["candidate"]["environment"]["python"] = "3.13.0"
        self.assertTrue(any("environment" in error for error in errors_of(plan)))

    def test_different_cohort_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["candidate"]["cohort"] = "cohort-2"
        self.assertTrue(any("coortes" in error for error in errors_of(plan)))

    def test_skipped_productive_operation_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["candidate"]["workload"]["covered_operations"] = ["collect", "setup", "call"]
        self.assertTrue(any("workload" in error for error in errors_of(plan)))

    def test_workload_parameter_divergence_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["candidate"]["workload"]["params"] = {"markers": "fast"}
        self.assertTrue(any("workload" in error for error in errors_of(plan)))

    def test_missing_aa_control_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["metrics"][0]["aa"] = None
        self.assertTrue(any("A/A" in error for error in errors_of(plan)))

    def test_blocked_sequence_without_rotation_is_rejected(self) -> None:
        plan = base_plan(None)
        plan["measurement"]["sequence"] = ["A"] * 12 + ["B"] * 6
        self.assertTrue(any("rodada" in error for error in errors_of(plan)))

    def test_denominator_mixing_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["metrics"][0]["candidate"]["denominator"] = "per module"
        self.assertTrue(any("denominador" in error for error in errors_of(plan)))

    def test_pending_quality_cannot_have_samples(self) -> None:
        plan = base_plan(GAIN)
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
        plan = base_plan(GAIN)
        plan["promotion"]["guarantee_preserved"] = False
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertTrue(any("garantia" in error for error in report["quality_errors"]))

    def test_main_reexecution_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["promotion"]["main_reexecution"] = "declared"
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertTrue(any("reexecucao" in error for error in report["quality_errors"]))

    def test_promotion_chain_must_be_authenticated(self) -> None:
        for key, value in (("authenticated_chain", False), ("develop_protected", False), ("novel_content", True)):
            plan = base_plan(GAIN)
            plan["promotion"]["chain"][key] = value
            report = bench.evaluate(plan)
            self.assertEqual(report["verdict"], "rejected", key)

    def test_null_relevance_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["metrics"][0]["relevance"] = None
        self.assertTrue(any("relevance" in error for error in errors_of(plan)))

    def test_zero_coverage_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["quality"]["coverage"].update({"baseline_cases": 0, "candidate_cases": 0})
        self.assertTrue(any("coverage" in error for error in errors_of(plan)))

    def test_arbitrary_adversarial_label_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["quality"]["adversarial_controls"] = ["x"]
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")

    def test_weak_evidence_text_is_rejected(self) -> None:
        for key in ("semantic_evidence", "junit_evidence", "control_map"):
            plan = base_plan(GAIN)
            plan["quality"][key] = "ev"
            self.assertTrue(any(key in error for error in errors_of(plan) + plan_module.validate_plan(plan)[1]), key)

    def test_forbidden_shortcuts_are_rejected(self) -> None:
        for key in ("validation_abandoned", "duplicate_writes", "rate_limit_ignored", "coverage_reduced"):
            plan = base_plan(GAIN)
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


def direct_main_plan() -> dict:
    plan = base_plan()
    plan.update({"schema_version": 2, "route": "direct-main", "claim": "fixture-validation"})
    for arm_value in (plan["baseline"], plan["candidate"]):
        arm_value.update({"route": "direct-main", "provenance": "fixture"})
        arm_value["workload"]["params"] = {"versions_sha256": "1" * 64, "configuration_sha256": "2" * 64}
    for item in plan["metrics"]:
        item["provenance"] = "fixture"
    plan["metrics"][1].update({"route_scope": "direct-main", "denominator": "direct-main: one resumed delivery"})
    plan["metrics"].append({
        "id": "promotion.seconds", "source": "promotion", "unit": "seconds",
        "direction": "lower-is-better", "primary": False, "denominator": "not-applicable: pure promotion",
        "aggregation": "component", "provenance": "fixture", "applicability": "not-applicable",
    })
    plan["promotion"] = {
        "status": "not-applicable", "repository": plan["baseline"]["repository"],
        "reason": "direct-main fixture", "evidence": "evidence/route.txt#sha256:" + "e" * 64,
    }
    for checkpoint, cohort in (("G5", "post-g5"), ("main-promotion", "main-promotion")):
        plan["checkpoints"].append({
            "id": checkpoint, "cohort": cohort, "status": "not-applicable", "reason": "no promotion",
        })
    return plan


class DirectMainBenchmarkTest(unittest.TestCase):
    def test_not_applicable_is_not_unknown_zero_or_gain(self) -> None:
        plan = direct_main_plan()
        report = bench.evaluate(plan)
        self.assertEqual(report["schema_version"], 2)
        self.assertEqual(report["verdict"], "inconclusive")
        self.assertFalse(report["gain_claimed"])
        self.assertEqual(report["unknowns"], ["suite.wall_seconds", "workflow.resume.seconds"])
        self.assertEqual(report["metrics"][-1]["classification"], "not-applicable")
        self.assertNotIn("delta", report["metrics"][-1])
        self.assertNotIn("samples", report["metrics"][-1])
        self.assertIn("N/A", bench.render_markdown(report))
        plan["candidate"] = {"status": "pending", "route": "direct-main", "repository": "example/repo", "reason": "not frozen"}
        self.assertEqual(bench.evaluate(plan)["metrics"][-1]["classification"], "not-applicable")

    def test_fixture_comparison_preserves_quality_and_no_real_gain(self) -> None:
        plan = direct_main_plan()
        attach(plan["metrics"][0], GAIN)
        report = bench.evaluate(plan)
        self.assertEqual(report["metrics"][0]["classification"], "improvement")
        self.assertFalse(report["gain_claimed"])
        plan["quality"]["controls_preserved"] = False
        self.assertEqual(bench.evaluate(plan)["verdict"], "rejected")

    def test_incompatible_route_or_versions_rejected(self) -> None:
        for field, value in (("route", "promotion"), ("repository", "other/repo")):
            with self.subTest(field=field):
                plan = direct_main_plan()
                plan["candidate"][field] = value
                self.assertTrue(errors_of(plan))
        for key in ("versions_sha256", "configuration_sha256"):
            with self.subTest(key=key):
                plan = direct_main_plan()
                plan["candidate"]["workload"]["params"][key] = "3" * 64
                self.assertTrue(errors_of(plan))

    def test_promotion_only_not_applicable_and_never_sampled(self) -> None:
        for field, value in (("primary", True), ("baseline_reference", {"value": 0, "source": "fixture"}),
                             ("baseline", group(A, [0] * 6)), ("delta", 0)):
            with self.subTest(field=field):
                plan = direct_main_plan()
                plan["metrics"][-1][field] = value
                self.assertTrue(errors_of(plan))
        plan = direct_main_plan()
        plan["metrics"][0]["applicability"] = "not-applicable"
        self.assertTrue(errors_of(plan))
        plan = direct_main_plan()
        plan["interventions"].append({"id": "G5", "checkpoint": "G5", "cohort": "G5", "attribution": "combined"})
        self.assertTrue(errors_of(plan))

    def test_nonapplicable_promotion_cannot_replace_failure_scenario(self) -> None:
        plan = direct_main_plan()
        del plan["metrics"][1]
        plan["metrics"][-1]["scenario"] = "resume"
        errors = errors_of(plan)
        self.assertTrue(any("cenario de falha ou retomada" in error for error in errors))
        self.assertTrue(any("promotion.seconds" in error for error in errors))

    def test_promotion_cohort_cannot_be_reintroduced_by_alias(self) -> None:
        for cohort in ("post-g5", "main-promotion"):
            with self.subTest(cohort=cohort):
                plan = direct_main_plan()
                plan["checkpoints"].append({"id": "alias", "cohort": cohort, "status": "measured"})
                plan["interventions"].append({
                    "id": "alias", "checkpoint": "alias", "cohort": cohort, "attribution": "isolated",
                })
                errors = errors_of(plan)
                self.assertTrue(any("coorte historica de promocao reservada" in error for error in errors))
                self.assertTrue(any("promocao/G5 nao podem contribuir" in error for error in errors))
        plan = direct_main_plan()
        plan["checkpoints"][-2]["cohort"] = "ordinary"
        self.assertTrue(any("promocao/G5 exige" in error for error in errors_of(plan)))

    def test_v1_cannot_opt_into_not_applicable_and_old_denominator_refused(self) -> None:
        plan = direct_main_plan()
        plan["schema_version"] = 1
        self.assertTrue(errors_of(plan))
        plan = direct_main_plan()
        plan["metrics"][1]["denominator"] = "one resumed workflow in the develop-to-main cycle"
        self.assertTrue(errors_of(plan))
        plan = direct_main_plan()
        del plan["promotion"]["evidence"]
        self.assertTrue(errors_of(plan))


class BenchmarkCliTest(unittest.TestCase):
    def run_cli(self, plan: object, *, evidence: bool = True, tamper: str | None = None) -> subprocess.CompletedProcess[str]:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        plan_path = base / "plan.json"
        if evidence and isinstance(plan, dict):
            for owner, key in (
                (plan.get("quality", {}), "semantic_evidence"), (plan.get("quality", {}), "junit_evidence"),
                (plan.get("quality", {}), "control_map"), (plan.get("promotion", {}), "evidence"),
            ):
                path, _, _digest = str(owner.get(key, "")).partition("#sha256:")
                if path:
                    target = base / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(key, encoding="utf-8")
                    owner[key] = path + "#sha256:" + hashlib.sha256(target.read_bytes()).hexdigest()
            if tamper:
                plan["quality"][tamper] = plan["quality"][tamper].split("#")[0] + "#sha256:" + "0" * 64
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "benchmark_aa_b.py"), "--plan", str(plan_path),
             "--out", str(base / "report.json"), "--markdown", str(base / "report.md")],
            capture_output=True, text=True, check=False,
        )

    def test_direct_main_cli_requires_route_evidence_even_pending(self) -> None:
        plan = direct_main_plan()
        self.assertEqual(self.run_cli(copy.deepcopy(plan)).returncode, 3)
        self.assertEqual(self.run_cli(copy.deepcopy(plan), tamper="junit_evidence").returncode, 2)
        plan["quality"] = {"status": "pending", "reason": "no frozen material"}
        self.assertEqual(self.run_cli(copy.deepcopy(plan)).returncode, 3)
        self.assertEqual(self.run_cli(copy.deepcopy(plan), evidence=False).returncode, 2)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        route = root / "evidence" / "route.txt"
        route.parent.mkdir()
        route.write_text("unmatched route proof", encoding="utf-8")
        report = bench.evaluate(plan, "plan.json", root)
        self.assertEqual(report["verdict"], "rejected")
        self.assertTrue(any("promotion.evidence" in error and "digest" in error for error in report["quality_errors"]))

    def test_cli_exit_codes_follow_verdict(self) -> None:
        self.assertEqual(self.run_cli(base_plan(GAIN)).returncode, 0)
        self.assertEqual(self.run_cli(base_plan([460.0, 462.0, 459.0, 461.0, 460.0, 458.0])).returncode, 2)
        self.assertEqual(self.run_cli(base_plan(None)).returncode, 3)

    def test_missing_evidence_file_is_rejected(self) -> None:
        self.assertEqual(self.run_cli(base_plan(GAIN), evidence=False).returncode, 2)

    def test_tampered_evidence_digest_is_rejected(self) -> None:
        self.assertEqual(self.run_cli(base_plan(GAIN), tamper="junit_evidence").returncode, 2)

    def test_non_text_evidence_is_rejected_without_crash(self) -> None:
        plan = base_plan(GAIN)
        plan["quality"]["semantic_evidence"] = 1
        report = bench.evaluate(plan)
        self.assertEqual(report["verdict"], "rejected")
        self.assertTrue(any("semantic_evidence" in error for error in report["quality_errors"]))

    def test_evidence_outside_plan_directory_is_rejected(self) -> None:
        plan = base_plan(GAIN)
        plan["quality"]["control_map"] = "../outside.txt#sha256:" + "a" * 64
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        report = bench.evaluate(plan, "plan.json", Path(directory.name))
        self.assertEqual(report["verdict"], "rejected")
        self.assertTrue(any("relativo" in error for error in report["quality_errors"]))

    def test_non_object_plan_is_rejected_not_crashed(self) -> None:
        result = self.run_cli([])
        self.assertEqual(result.returncode, 2)
        self.assertIn("veredito: rejected", result.stdout)

    def test_versioned_plan_is_inconclusive_and_claims_no_gain(self) -> None:
        versioned = json.loads((ROOT / "references" / "benchmark-aa-b-plan.json").read_text(encoding="utf-8"))
        report = bench.evaluate(versioned, "references/benchmark-aa-b-plan.json")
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

    def test_noisy_candidate_raises_threshold(self) -> None:
        noisy = [300.0, 460.0, 380.0, 300.0, 460.0, 380.0]
        noise = noise_estimate(A1, A2, 0.05, A1, noisy)
        self.assertGreaterEqual(noise["threshold"], noise["dispersion"])
        self.assertEqual(classify(-0.05, noise["threshold"], "lower-is-better"), "within-noise")

    def test_classification_respects_direction(self) -> None:
        self.assertEqual(classify(-0.3, 0.1, "lower-is-better"), "improvement")
        self.assertEqual(classify(0.3, 0.1, "higher-is-better"), "improvement")
        self.assertEqual(classify(0.05, 0.1, "lower-is-better"), "within-noise")
        with self.assertRaises(ValueError):
            classify(0.3, 0.1, "unknown")

    def test_sequence_requires_rotated_aa_b(self) -> None:
        self.assertEqual(sequence_errors(SEQUENCE, 6, 6), [])
        self.assertTrue(sequence_errors(["A"] * 12 + ["B"] * 6, 6, 6))
