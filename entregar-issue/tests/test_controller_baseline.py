"""Controles do baseline de eficiência (#245).

Os casos positivos provam a medição das fontes reais; os negativos provam que a
amostra é recusada quando a identidade diverge, o artefato é stale, um ID aparece
duas vezes, os totais declarados não fecham, a coorte é misturada ou uma métrica
não instrumentada seria convertida em zero.
"""
from __future__ import annotations

import copy
import io
import json
import stat
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import benchmark_aa_b as benchmark  # noqa: E402 - caminho da skill fora do pacote raiz
import record_baseline_artifact as recorder  # noqa: E402 - caminho da skill fora do pacote raiz
import report_controller_baseline as baseline  # noqa: E402 - caminho da skill fora do pacote raiz

SUBJECT = "a" * 40
TREE = "b" * 40
BASE = "c" * 40
WORKFLOW = """name: Validate
on:
  push:
jobs:
  validate:
    runs-on: ubuntu-latest
    steps:
      - name: Structure and tests
        run: python -m pytest -q --junitxml=result.xml
      - name: Lint only
        run: python scripts/validate_lint.py --root .
  native:
    runs-on: ubuntu-latest
    steps:
      - name: Isolated collector
        run: python -I trusted/scripts/run_main_evidence_tests.py --evidence result
"""
JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="3" failures="0" errors="0" skipped="1" time="4.0">
    <testcase classname="tests.test_alpha" name="test_ok" time="1.0"/>
    <testcase classname="tests.test_alpha" name="test_param[a]" time="2.5"/>
    <testcase classname="tests.test_beta" name="test_skip" time="0.5"><skipped/></testcase>
  </testsuite>
</testsuites>
"""
SKILL = "## objetivo\n\ncontrol plane sintetico\n"
REFERENCE = "## guia\n\nreferencia sintetica\n"


def identity(**changes):
    value = {
        "schema_version": 1,
        "repository": "example/repo",
        "cohort": "engineering-baseline",
        "subject_sha": SUBJECT,
        "tree_sha": TREE,
        "base_ref": "develop",
        "base_sha": BASE,
        "command": "python -m pytest -q",
        "environment": {"runner": "local", **baseline.runtime_environment()},
        "provenance": "fixture",
        "wall_seconds": 5.0,
    }
    value.update(changes)
    return value


def build_root(directory: Path, *, allowance: bool = True) -> Path:
    root = directory / "repo"
    (root / "config").mkdir(parents=True)
    (root / "alpha" / "references").mkdir(parents=True)
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / "alpha" / "SKILL.md").write_text(SKILL, encoding="utf-8")
    (root / "alpha" / "references" / "guide.md").write_text(REFERENCE, encoding="utf-8")
    (root / ".github" / "workflows" / "validate.yml").write_text(WORKFLOW, encoding="utf-8")
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (root / "junit.xml").write_text(JUNIT, encoding="utf-8")
    config = {
        "schema_version": 1,
        "system": "context-budget",
        "discovery": {"control_plane": ["*/SKILL.md"], "reference": ["*/references/**/*.md"]},
        "defaults": {
            "control_plane": {"max_bytes": 32, "max_line_chars": 80},
            "reference": {"max_bytes": 200, "max_line_chars": 80},
        },
        "allowances": {},
    }
    if allowance:
        config["allowances"]["alpha/SKILL.md"] = {
            "max_bytes": len(SKILL.encode()), "reason": "control plane sintetico maior que o teto",
        }
    (root / "config" / "context-budget.json").write_text(json.dumps(config), encoding="utf-8")
    return root


def write_json(path: Path, value) -> Path:
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


class BaselineReportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = build_root(Path(self.directory.name))

    def report(self, identity_value=None, *, facts=None, mapping=None, flows=None):
        return baseline.build_report(
            self.root,
            identity_value or identity(),
            self.root / "junit.xml",
            facts,
            self.root / "config" / "context-budget.json",
            mapping,
            flows,
        )

    def test_measures_context_suite_and_workflows(self):
        payload = self.report()
        context = payload["context_cost"]
        self.assertEqual(context["control_planes"], 1)
        self.assertEqual(context["references"], 1)
        self.assertEqual(context["initial_load_bytes"], len(SKILL.encode()))
        self.assertEqual(context["exceptions"], ["alpha/SKILL.md"])
        self.assertEqual(context["exceeding"], [])
        suite = payload["suite"]
        self.assertEqual(suite["cases"], 3)
        self.assertEqual(suite["counts"], {"tests": 3, "passed": 2, "failures": 0, "errors": 0, "skipped": 1})
        self.assertEqual(suite["sum_case_seconds"], 4.0)
        self.assertEqual(suite["hotspots"][0]["id"], "tests.test_alpha::test_param[a]")
        self.assertEqual(payload["wall_comparison"]["status"], "serial")
        self.assertEqual(payload["wall_comparison"]["overhead_seconds"], 1.0)
        self.assertEqual(len(payload["workflows"]), 2)
        self.assertEqual([row["kind"] for row in payload["workflows"]], ["direct", "indirect"])
        self.assertEqual(payload["workflows"][1]["runner"], "isolated-pytest-collector")
        self.assertTrue(payload["workflows"][0]["junit_configured"])
        self.assertEqual(payload["workflows"][0]["purpose"], "UNKNOWN")
        self.assertIn("workflow-purpose:.github/workflows/validate.yml", payload["unknowns"])
        self.assertEqual(payload["binding"]["checkout"]["status"], "unavailable")

    def test_missing_wall_time_is_unknown_not_zero(self):
        value = identity()
        value.pop("wall_seconds")
        payload = self.report(value)
        self.assertEqual(payload["wall_comparison"]["status"], "UNKNOWN")
        self.assertNotIn("wall_seconds", payload["wall_comparison"])
        self.assertIn("wall_comparison: tempo de parede não instrumentado", payload["unknowns"])

    def test_wall_below_case_sum_is_overlap_not_gain(self):
        payload = self.report(identity(wall_seconds=1.0))
        self.assertEqual(payload["wall_comparison"]["status"], "parallel-or-overlap")
        self.assertLess(payload["wall_comparison"]["overhead_seconds"], 0)

    def test_partial_case_times_are_not_comparable_with_wall_time(self):
        partial = JUNIT.replace('name="test_param[a]" time="2.5"', 'name="test_param[a]"')
        (self.root / "junit.xml").write_text(partial, encoding="utf-8")
        payload = self.report()
        self.assertEqual(payload["suite"]["sum_case_seconds"], 1.5)
        self.assertEqual(payload["suite"]["cases_without_time"], 1)
        self.assertEqual(payload["wall_comparison"], {
            "status": "UNKNOWN", "reason": "soma parcial: nem todos os casos trazem tempo",
        })
        self.assertIn("cases_without_time", payload["unknowns"])

    def test_non_finite_junit_times_are_rejected(self):
        for value in ("NaN", "Infinity", "1e309"):
            with self.subTest(value=value):
                malformed = JUNIT.replace('time="1.0"', f'time="{value}"')
                (self.root / "junit.xml").write_text(malformed, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "junit: tempo não finito"):
                    self.report()

    def test_finite_case_times_cannot_overflow_the_report_total(self):
        junit = JUNIT.replace('time="1.0"', 'time="1e308"').replace('time="2.5"', 'time="1e308"')
        (self.root / "junit.xml").write_text(junit, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "junit: soma dos tempos fora da faixa finita"):
            self.report()

    def test_finite_inputs_cannot_publish_an_infinite_wall_ratio(self):
        junit = JUNIT.replace('time="1.0"', 'time="0.000001"')
        junit = junit.replace('time="2.5"', 'time="0"').replace('time="0.5"', 'time="0"')
        (self.root / "junit.xml").write_text(junit, encoding="utf-8")
        payload = self.report(identity(wall_seconds=1e308))
        self.assertEqual(payload["suite"]["sum_case_seconds"], 0.000001)
        self.assertEqual(payload["wall_comparison"], {
            "status": "UNKNOWN", "reason": "razão entre parede e soma fora da faixa finita",
        })
        json.dumps(payload, allow_nan=False)

    def test_invalid_wall_seconds_are_rejected(self):
        for value in (float("nan"), float("inf"), -1, True, "5"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "identity: wall_seconds"):
                self.report(identity(wall_seconds=value))

    def test_wall_from_facts_is_validated_and_zero_is_an_observation(self):
        facts_path = Path(self.directory.name) / "facts.json"
        valid = write_json(facts_path, {"exit_code": 0, "pytest_seconds": 0})
        self.assertEqual(self.report(identity(wall_seconds=None), facts=valid)["wall_comparison"]["wall_seconds"], 0)
        for value in ("true", '"5"', "-1", "1e309"):
            with self.subTest(value=value):
                facts_path.write_text('{"exit_code": 0, "pytest_seconds": ' + value + '}', encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "facts-identity-mismatch: pytest_seconds"):
                    self.report(identity(wall_seconds=None), facts=facts_path)

    def test_duplicate_case_id_is_rejected(self):
        (self.root / "junit.xml").write_text(JUNIT.replace("test_param[a]", "test_ok"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "ID de caso repetido"):
            self.report()

    def test_declared_failure_totals_must_match_parsed_cases(self):
        (self.root / "junit.xml").write_text(JUNIT.replace('failures="0"', 'failures="9"'), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "total declarado de failures"):
            self.report()

    def test_declared_tests_above_cases_do_not_become_subtests_without_facts(self):
        (self.root / "junit.xml").write_text(JUNIT.replace('tests="3"', 'tests="99999"'), encoding="utf-8")
        payload = self.report()
        self.assertEqual(payload["suite"]["cases"], 3)
        self.assertEqual(payload["suite"]["declared_tests"], 99999)
        self.assertIsNone(payload["suite"]["subtests_declared"])
        self.assertIn("subtest-identity: subtestes sem contagem própria no recibo de fatos", payload["unknowns"])

    def test_facts_supply_the_subtest_count(self):
        facts = write_json(Path(self.directory.name) / "facts.json", {"subtests": 4, "exit_code": 0})
        payload = self.report(facts=facts)
        self.assertEqual(payload["suite"]["subtests_declared"], 4)
        self.assertNotIn("subtest-identity: subtestes sem contagem própria no recibo de fatos", payload["unknowns"])

    def test_explicit_zero_failures_cannot_hide_failed_cases(self):
        failed = JUNIT.replace('failures="0"', 'failures="0"').replace(
            '<testcase classname="tests.test_alpha" name="test_ok" time="1.0"/>',
            '<testcase classname="tests.test_alpha" name="test_ok" time="1.0"><failure message="x"/></testcase>')
        (self.root / "junit.xml").write_text(failed, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "total declarado de failures"):
            self.report()

    def test_absent_times_are_unknown_not_zero(self):
        no_time = JUNIT.replace(' time="4.0"', '').replace(' time="1.0"', '').replace(' time="2.5"', '').replace(' time="0.5"', '')
        (self.root / "junit.xml").write_text(no_time, encoding="utf-8")
        payload = self.report()
        self.assertIsNone(payload["suite"]["sum_case_seconds"])
        self.assertEqual(payload["wall_comparison"]["status"], "UNKNOWN")
        self.assertIn("wall_comparison: soma de casos indisponível: nenhum caso traz tempo", payload["unknowns"])

    def test_divergent_environment_is_rejected(self):
        value = identity(environment={"runner": "local", "os": "windows-x86", "python": "2.7"})
        with self.assertRaisesRegex(ValueError, "environment-mismatch"):
            self.report(value)

    def test_github_hosted_requires_facts(self):
        value = identity(environment={"runner": "github-hosted", "os": "ubuntu-24.04", "python": "3.12.3"},
                         workflow={"run_id": 1, "attempt": 1})
        with self.assertRaisesRegex(ValueError, "exige recibo de fatos"):
            self.report(value)

    def test_github_hosted_facts_bind_the_run(self):
        value = identity(environment={"runner": "github-hosted", "os": "ubuntu-24.04", "python": "3.12.3"},
                         workflow={"run_id": 1, "attempt": 1})
        facts = write_json(Path(self.directory.name) / "facts.json", {"run_id": 2, "attempt": 1})
        with self.assertRaisesRegex(ValueError, "run_id difere"):
            self.report(value, facts=facts)

    def test_merge_preview_absence_is_unknown(self):
        payload = self.report()
        self.assertEqual(payload["binding"]["merge_preview"]["status"], "UNKNOWN")
        self.assertIn("merge-preview: merge preview não declarado; HEAD e merge SHA não são equivalentes por presunção", payload["unknowns"])

    def test_g0_absence_is_unknown_and_observed_requires_fields(self):
        payload = self.report()
        self.assertEqual(payload["g0"]["status"], "UNKNOWN")
        self.assertTrue(payload["g0"]["read_only"])
        with self.assertRaisesRegex(ValueError, "campo ausente"):
            baseline.g0_record({"schema_version": 1, "status": "observed"})

    def test_history_must_be_declared_not_observed(self):
        with self.assertRaisesRegex(ValueError, "não pode se declarar observed"):
            baseline.history_baseline({"schema_version": 1, "observations": [
                {"id": "run-1", "source": "https://example.invalid", "provenance": "observed"},
            ]})

    def test_declared_test_command_of_reusable_workflow_is_inventoried(self):
        reusable = """name: Reusable
on:
  workflow_call:
    inputs:
      test-command:
        default: 'python -m pytest -vv --junitxml=evidence.xml'
jobs:
  evidence:
    runs-on: ubuntu-latest
    with:
      test-command: python -m pytest -q
    steps:
      - name: Run
        run: bash -c "$TEST_COMMAND"
"""
        (self.root / ".github" / "workflows" / "reusable.yml").write_text(reusable, encoding="utf-8")
        rows = baseline.workflow_inventory(self.root, None)
        declared = [row for row in rows if row["workflow"].endswith("reusable.yml")]
        self.assertEqual(declared[0]["step"], "with.test-command")
        self.assertEqual(declared[0]["kind"], "direct")

    def test_quoted_indirect_runner_is_inventoried(self):
        payload = self.report()
        self.assertEqual([row["kind"] for row in payload["workflows"]], ["direct", "indirect"])

    def test_repository_ci_wrapper_is_inventoried_without_junit(self):
        root = SCRIPTS.parents[1]
        workflow = ".github/workflows/validate.yml"
        rows = [row for row in baseline.workflow_inventory(root, None) if row["workflow"] == workflow]
        step = [row for row in rows if row["job"] == "validate" and row["step"] == "Run skill tests"]
        self.assertEqual(len(step), 1)
        self.assertEqual((step[0]["kind"], step[0]["runner"]), ("indirect", "repository-pytest-runner"))
        self.assertEqual(step[0]["command"], "python scripts/run_tests_ci.py --root . --workers 4 --require-clean")
        self.assertFalse(step[0]["junit_configured"])

        for command in (
            "python scripts/run_tests_ci.py",
            "python3 ./scripts/run_tests_ci.py --serial",
            "python scripts/run_tests_ci.py --root pytest --workers -4 --require-clean",
        ):
            with self.subTest(command=command):
                self.assertEqual(
                    baseline.pytest_invocations(command), ("indirect", "repository-pytest-runner"),
                )
        for command in (
            "python scripts/run_tests_ci.py --help",
            "python3 ./scripts/run_tests_ci.py -h",
            "python scripts/run_tests_ci.py --hel",
            "python scripts/run_tests_ci.py --junitxml out.xml",
            "python scripts/run_tests_ci.py --unknown",
            "python scripts/run_tests_ci.py --root pytest --unknown",
            "python scripts/run_tests_ci.py --root --serial",
            "python scripts/run_tests_ci.py --workers four",
            "cat scripts/run_tests_ci.py",
            "echo python scripts/run_tests_ci.py --root .",
            "# python scripts/run_tests_ci.py --root .",
            "python -c \"open('scripts/run_tests_ci.py').read()\"",
            "python entregar-issue/scripts/test_path_discovery.py",
        ):
            with self.subTest(command=command):
                self.assertIsNone(baseline.pytest_invocations(command))

    def test_repository_ci_wrapper_never_infers_junit_from_paths_or_invalid_args(self):
        valid = "python scripts/run_tests_ci.py --root out/--junitxml"
        invalid = "python scripts/run_tests_ci.py --junitxml out.xml"
        steps = [{"name": "wrapper", "run": valid}, {"name": "invalid", "run": invalid}]
        with_block = {"with": {"test-command": valid, "invalid-test-command": invalid}}
        step_rows = baseline.step_inventory("validate.yml", "validate", steps, None, [])
        declared_rows = baseline.declared_test_commands("validate.yml", "validate", with_block, None, [])
        for rows in (step_rows, declared_rows):
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["command"], valid)
            self.assertEqual(rows[0]["runner"], "repository-pytest-runner")
            self.assertFalse(rows[0]["junit_configured"])

    def test_mcp_suite_without_workflow_step_is_unknown(self):
        payload = self.report()
        self.assertEqual(payload["mcp_suite"]["status"], "UNKNOWN")
        self.assertIn("mcp-suite: nenhum passo MCP declarado nos workflows lidos", payload["unknowns"])

    def test_controls_map_tests_to_execution(self):
        controls = {"schema_version": 1, "controls": [
            {"area": "suite", "test": "tests.test_alpha::test_ok", "risk": "dupla contagem", "oracle": "JUnit"},
        ]}
        payload = baseline.controls_mapping(controls, {"tests.test_alpha::test_ok"})
        self.assertTrue(payload["controls"][0]["test_executed"])

    def test_declared_total_below_parsed_cases_is_rejected(self):
        (self.root / "junit.xml").write_text(JUNIT.replace('tests="3"', 'tests="2"'), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "menor que os casos lidos"):
            self.report()

    def test_stale_artifact_digest_is_rejected(self):
        value = identity(artifact={"id": 7, "digest": "sha256:" + "0" * 64})
        with self.assertRaisesRegex(ValueError, "artifact-record: identidade com artefato exige registro"):
            self.report(value)

    def test_facts_from_another_head_are_rejected(self):
        facts = write_json(Path(self.directory.name) / "facts.json", {"subject_sha": "d" * 40})
        with self.assertRaisesRegex(ValueError, "facts-identity-mismatch"):
            self.report(facts=facts)

    def test_facts_junit_digest_must_match_read_bytes(self):
        facts = write_json(Path(self.directory.name) / "facts.json", {"junit_sha256": "0" * 64})
        with self.assertRaisesRegex(ValueError, "junit_sha256"):
            self.report(facts=facts)

    def test_failed_execution_is_not_a_baseline(self):
        facts = write_json(Path(self.directory.name) / "facts.json", {"exit_code": 1})
        with self.assertRaisesRegex(ValueError, "não terminou com sucesso"):
            self.report(facts=facts)

    def test_workflow_map_cannot_reference_missing_workflow(self):
        with self.assertRaisesRegex(ValueError, "caminhos inexistentes"):
            self.report(mapping={".github/workflows/missing.yml": {"purpose": "x"}})

    def test_workflow_map_supplies_declared_purpose(self):
        payload = self.report(mapping={
            ".github/workflows/validate.yml": {"purpose": "official validation", "ownership": "validate"},
        })
        self.assertEqual(payload["workflows"][0]["purpose"], "official validation")
        self.assertNotIn("workflow-purpose:.github/workflows/validate.yml", payload["unknowns"])

    def test_flows_are_reported_as_fixture_and_unknown_observation(self):
        flows = {"schema_version": 1, "subject_sha": SUBJECT, "scenarios": [
            {"id": "normal", "events": [{"kind": "plan", "fingerprint": "a"}]},
        ]}
        payload = self.report(flows=flows)
        self.assertEqual(payload["flows"]["provenance"], "fixture")
        self.assertIn("flow-observation: cenários são fixture, não sessão real", payload["unknowns"])

    def test_report_is_deterministic(self):
        first = json.dumps(self.report(), sort_keys=True)
        second = json.dumps(self.report(), sort_keys=True)
        self.assertEqual(first, second)

    def test_missing_identity_field_is_rejected(self):
        value = identity()
        value.pop("tree_sha")
        with self.assertRaisesRegex(ValueError, "campos ausentes"):
            self.report(value)

    def test_negative_time_is_rejected(self):
        (self.root / "junit.xml").write_text(JUNIT.replace('time="1.0"', 'time="-1.0"'), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "tempo negativo"):
            self.report()

    def test_allowance_must_be_an_actual_measurement(self):
        payload = self.report()
        row = next(item for item in payload["context_cost"]["entries"] if item["path"] == "alpha/SKILL.md")
        self.assertTrue(row["allowance_matches"])

    def test_allowance_matches_each_declared_dimension(self):
        config_path = self.root / "config" / "context-budget.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        cases = (
            ("line-only", 100, 20, {"max_line_chars": 23}, True),
            ("line-stale", 100, 20, {"max_line_chars": 24}, False),
            ("both-exact", 32, 20, {"max_bytes": 37, "max_line_chars": 23}, True),
            ("both-line-stale", 32, 20, {"max_bytes": 37, "max_line_chars": 24}, False),
            ("both-bytes-stale", 32, 20, {"max_bytes": 38, "max_line_chars": 23}, False),
            ("unneeded-line", 32, 80, {"max_bytes": 37, "max_line_chars": 100}, False),
            ("no-allowance", 100, 80, {}, None),
        )
        for label, byte_limit, line_limit, declared, expected in cases:
            with self.subTest(label=label):
                config["defaults"]["control_plane"] = {"max_bytes": byte_limit, "max_line_chars": line_limit}
                config["allowances"] = (
                    {"alpha/SKILL.md": {**declared, "reason": "fixture de orçamento"}} if declared else {}
                )
                config_path.write_text(json.dumps(config), encoding="utf-8")
                context = self.report()["context_cost"]
                row = next(item for item in context["entries"] if item["path"] == "alpha/SKILL.md")
                self.assertEqual((row["bytes"], row["max_line_chars"]), (37, 23))
                self.assertIs(row["allowance_matches"], expected)
                self.assertEqual(row["exception"], bool(declared))
                self.assertEqual(row["limit"], {
                    "max_bytes": declared.get("max_bytes", byte_limit),
                    "max_line_chars": declared.get("max_line_chars", line_limit),
                })
                self.assertFalse(row["exceeds_bytes"])
                self.assertFalse(row["exceeds_line_chars"])
                self.assertEqual(context["initial_load_bytes"], 37)


class FlowScenarioTest(unittest.TestCase):
    def scenarios(self):
        return {
            "schema_version": 1,
            "subject_sha": SUBJECT,
            "scenarios": [
                {"id": "normal", "events": [
                    {"kind": "plan", "fingerprint": "a"},
                    {"kind": "check", "fingerprint": "a"},
                    {"kind": "suite", "fingerprint": "a"},
                    {"kind": "publish", "fingerprint": "a"},
                ]},
                {"id": "remediation", "retry_limit": 2, "events": [
                    {"kind": "check", "fingerprint": "a"},
                    {"kind": "retry", "fingerprint": "a"},
                    {"kind": "check", "fingerprint": "b"},
                    {"kind": "retry", "fingerprint": "b", "new_input": True},
                    {"kind": "publish", "fingerprint": "b"},
                ]},
                {"id": "recovery", "events": [
                    {"kind": "check", "fingerprint": "a"},
                    {"kind": "wait", "fingerprint": "a"},
                    {"kind": "resume", "fingerprint": "a", "checkpoint": "step-3"},
                    {"kind": "reuse", "fingerprint": "a"},
                    {"kind": "publish", "fingerprint": "a"},
                ]},
                {"id": "limit", "retry_limit": 1, "events": [
                    {"kind": "retry", "fingerprint": "a", "attempt": 2},
                    {"kind": "resume", "fingerprint": "a"},
                    {"kind": "mystery"},
                ]},
            ],
        }

    def test_scenarios_classify_required_work_and_avoidable_repetition(self):
        result = baseline.flow_baseline(self.scenarios(), identity())
        rows = {row["id"]: row for row in result["scenarios"]}
        self.assertEqual(result["provenance"], "fixture")
        self.assertEqual(rows["normal"]["material_steps"], 4)
        self.assertEqual(rows["normal"]["avoidable_repetition"], 0)
        self.assertEqual(rows["remediation"]["avoidable_repetition"], 1)
        self.assertEqual(rows["remediation"]["material_steps"], 3)
        self.assertEqual(rows["recovery"]["recovery"], 1)
        self.assertEqual(rows["recovery"]["required_wait"], 1)
        self.assertEqual(rows["recovery"]["reuse"], 1)
        self.assertEqual(rows["limit"]["limit_reached"], 1)
        self.assertEqual(rows["limit"]["counts"]["resume-without-checkpoint"], 1)
        self.assertEqual(rows["limit"]["counts"]["unknown-event"], 1)

    def test_retry_compares_latest_admitted_input_in_chronological_order(self):
        flows = self.scenarios()
        flows["scenarios"] = [{"id": "chronology", "events": [
            {"kind": "check", "fingerprint": "a"},
            {"kind": "retry", "fingerprint": "b", "attempt": 1},
            {"kind": "retry", "fingerprint": "b", "attempt": 2},
            {"kind": "retry", "fingerprint": "c", "attempt": 4},
            {"kind": "retry", "fingerprint": "b", "attempt": 3},
            {"kind": "check", "fingerprint": "d"},
            {"kind": "plan", "fingerprint": "e"},
            {"kind": "retry", "fingerprint": "e", "attempt": 1},
            {"kind": "retry", "fingerprint": "e", "attempt": 2, "new_input": True},
            {"kind": "check", "fingerprint": "f"},
            {"kind": "retry", "fingerprint": "f", "attempt": 1},
        ]}]
        row = baseline.flow_baseline(flows, identity())["scenarios"][0]
        self.assertEqual(row["counts"], {
            "check": 3, "plan": 1, "limit-reached": 1,
            "retry-with-new-input": 2, "retry-without-new-hypothesis": 4,
        })
        self.assertEqual(row["material_steps"], 4)
        self.assertEqual(row["avoidable_repetition"], 4)
        self.assertEqual(row["limit_reached"], 1)
        self.assertEqual(row["unknown_events"], [])

    def test_scenarios_from_another_material_are_rejected(self):
        flows = self.scenarios()
        flows["subject_sha"] = "d" * 40
        with self.assertRaisesRegex(ValueError, "flows-identity-mismatch"):
            baseline.flow_baseline(flows, identity())

    def test_duplicate_scenario_ids_are_rejected(self):
        flows = self.scenarios()
        flows["scenarios"].append(dict(flows["scenarios"][0]))
        with self.assertRaisesRegex(ValueError, "id único"):
            baseline.flow_baseline(flows, identity())


class CheckoutBindingTest(unittest.TestCase):
    def test_divergent_checkout_is_rejected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
            (root / "file.txt").write_text("x\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "material"], cwd=root, check=True)
            head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=root, text=True).strip()
            self.assertEqual(baseline.checkout_binding(root, identity(subject_sha=head, tree_sha=tree))["status"], "verified")
            with self.assertRaisesRegex(ValueError, "identity-diverges-from-checkout"):
                baseline.checkout_binding(root, identity())


    def test_cycle_budget_distinguishes_reference_from_exact_material_policy(self):
        with TemporaryDirectory() as directory:
            root = build_root(Path(directory))
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
            schema_path = root / "entregar-issue/contracts/controller-context.schema.json"
            cli_path = root / "entregar-issue/scripts/controller_cli.py"
            schema_path.parent.mkdir(parents=True)
            cli_path.parent.mkdir(parents=True)
            budgets = {"schema_version": 1, "budgets": [
                {"phase": "flow-cycles", "ownership": "entregar-issue", "unit": "cycles", "limit": 12,
                 "measure": "UNKNOWN", "source": "referência declarada"},
            ]}

            def commit(maximum, default, malformed=False):
                schema_path.write_text(json.dumps({"properties": {"controller_cycle_limit": {
                    "type": "integer", "minimum": 1, "maximum": maximum,
                }}}), encoding="utf-8")
                cli_path.write_text(
                    "invalid (" if malformed else
                    f'init.add_argument("--controller-cycle-limit", type=int, default={default}, '
                    f'choices=range(1, {maximum + 1}))\n', encoding="utf-8",
                )
                subprocess.run(["git", "add", "."], cwd=root, check=True)
                subprocess.run(["git", "commit", "-qm", "fixture policy"], cwd=root, check=True)
                return identity(
                    subject_sha=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
                    tree_sha=subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=root, text=True).strip(),
                )

            def row(value):
                report = baseline.build_report(
                    root, value, root / "junit.xml", None,
                    root / "config/context-budget.json", None, budgets=budgets,
                )
                result = report["budgets"]["rows"][0]
                self.assertEqual(result["limit"], 12)
                self.assertEqual(result["limit_scope"], "comparison-reference")
                self.assertIsNone(result["consumption"])
                self.assertEqual(result["status"], "UNKNOWN")
                return result["effective_policy"]

            original = commit(10, 10)
            first = row(original)
            self.assertEqual((first["maximum"], first["default"], first["configured_limit"]), (10, 10, None))
            self.assertEqual(first["subject_sha"], original["subject_sha"])
            self.assertEqual(first["tree_sha"], original["tree_sha"])
            for source in first["sources"]:
                blob = subprocess.check_output(
                    ["git", "rev-parse", f"{original['subject_sha']}:{source['path']}"],
                    cwd=root, text=True,
                ).strip()
                self.assertEqual(source["blob"], blob)
            current = commit(8, 6)
            self.assertEqual(row(original), first)
            second = row(current)
            self.assertEqual((second["maximum"], second["default"]), (8, 6))
            self.assertNotEqual(first["sources"], second["sources"])
            malformed = commit(8, 6, malformed=True)
            self.assertEqual(row(malformed)["status"], "UNKNOWN")
            self.assertEqual(row(original), first)
            cli_path.unlink()
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "fixture missing policy"], cwd=root, check=True)
            missing = identity(
                subject_sha=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
                tree_sha=subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=root, text=True).strip(),
            )
            self.assertEqual(row(missing)["status"], "UNKNOWN")
            self.assertEqual(row(original), first)


    def test_material_policy_dimensions_are_bound_without_measuring_consumption(self):
        with TemporaryDirectory() as directory:
            root = build_root(Path(directory))
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
            paths = (
                "entregar-issue/contracts/ci-ownership.json",
                "corrigir-ci/contracts/ci-ownership.json",
                "entregar-issue/references/controller-execution-efficiency.md",
                "entregar-issue/references/result-only-pr-recovery.md",
                "entregar-issue/scripts/validate_result_only_pr_recovery.py",
            )
            originals = {path: (SCRIPTS.parents[1] / path).read_bytes() for path in paths}
            budgets = {"schema_version": 1, "budgets": [
                {"phase": "flow-cycles", "ownership": "entregar-issue", "unit": "cycles", "limit": 12,
                 "measure": "UNKNOWN", "source": "referência declarada"},
            ]}

            def commit(label, overrides):
                for path, content in originals.items():
                    destination = root / path
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    value = overrides.get(path, content)
                    if value is None:
                        destination.unlink(missing_ok=True)
                    else:
                        destination.write_bytes(value)
                subprocess.run(["git", "add", "."], cwd=root, check=True)
                subprocess.run(["git", "commit", "--allow-empty", "-qm", label], cwd=root, check=True)
                return identity(
                    subject_sha=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
                    tree_sha=subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=root, text=True).strip(),
                )

            def report(value):
                result = baseline.build_report(
                    root, value, root / "junit.xml", None,
                    root / "config/context-budget.json", None, budgets=budgets,
                )
                self.assertEqual(result["budgets"]["rows"][0]["limit"], 12)
                self.assertEqual(result["budgets"]["rows"][0]["status"], "UNKNOWN")
                self.assertEqual(result["budgets"]["rows"][0]["effective_policy"]["status"], "UNKNOWN")
                return result

            original = commit("recognized declarations", {})
            first = report(original)
            rows = first["budgets"]["effective_policy_dimensions"]
            self.assertEqual([row["maximum"] for row in rows], [1, 1])
            self.assertNotIn("same_pr_sibling_budget", rows[0])
            self.assertEqual(rows[1]["same_pr_sibling_budget"], 0)
            for row in rows:
                self.assertEqual(row["status"], "declared-policy")
                self.assertEqual(row["subject_sha"], original["subject_sha"])
                self.assertEqual(row["tree_sha"], original["tree_sha"])
                self.assertIsNone(row["configured_limit"])
                self.assertIsNone(row["consumption"])
                self.assertEqual(row["authority"], "UNKNOWN")
                for source in row["sources"]:
                    blob = subprocess.check_output(
                        ["git", "rev-parse", f"{original['subject_sha']}:{source['path']}"],
                        cwd=root, text=True,
                    ).strip()
                    self.assertEqual(source["blob"], blob)
            self.assertIn("filho irmão na mesma PR: 0", "\n".join(baseline.cost_lines(first)))
            del first["budgets"]["effective_policy_dimensions"]
            self.assertNotIn("prs-per-invocation", "\n".join(baseline.cost_lines(first)))

            # The report must select the measured material, not silently read these later files.
            cases = (
                ("missing copy", {paths[1]: None}, 0),
                ("whitespace-only copy drift", {paths[1]: originals[paths[1]] + b"\n"}, 0),
                ("malformed contract", {paths[0]: b"{", paths[1]: b"{"}, 0),
                ("typed mode drift", dict.fromkeys(paths[:2], originals[paths[0]].replace(
                    b'"waits_until_terminal": false', b'"waits_until_terminal": 0')), 0),
                ("ownership drift", dict.fromkeys(paths[:2], originals[paths[0]].replace(
                    b"single-snapshot-per-material-sha", b"repeat-snapshot")), 0),
                ("missing guidance", {paths[2]: b""}, 0),
                ("extra conflicting declaration", {paths[3]: originals[paths[3]] + b"\nreplacement_pr_budget=2\n"}, 1),
                ("wrong typed budget", {paths[4]: originals[paths[4]].replace(
                    b"replacement_pr_budget=1,", b"replacement_pr_budget=True,")}, 1),
                ("wrong branch", {paths[4]: originals[paths[4]].replace(
                    b'args.pr_state != "open"', b'args.pr_state == "open"')}, 1),
                ("wrong sibling strategy", {paths[4]: originals[paths[4]].replace(
                    b"replace-result-only-child-in-original-pr", b"publish-in-original-pr")}, 1),
            )
            for label, overrides, unknown_index in cases:
                with self.subTest(label=label):
                    current = commit(label, overrides)
                    actual = report(current)["budgets"]["effective_policy_dimensions"]
                    self.assertEqual(actual[unknown_index]["status"], "UNKNOWN")
                    self.assertNotIn("maximum", actual[unknown_index])
                    self.assertEqual(actual[1 - unknown_index]["status"], "declared-policy")
                    self.assertEqual(report(original)["budgets"]["effective_policy_dimensions"], rows)

            # Context cost still rejects an invalid UTF-8 reference in the current checkout.
            # The independent policy reader has to tolerate that same blob in historical material.
            invalid_bytes = originals[paths[3]] + b"\xff"
            invalid = commit("invalid UTF-8 historical guidance", {paths[3]: invalid_bytes})
            self.assertEqual(subprocess.check_output(
                ["git", "show", f"{invalid['subject_sha']}:{paths[3]}"], cwd=root,
            ), invalid_bytes)
            with self.assertRaises(UnicodeDecodeError):
                report(invalid)
            restored = commit("restore valid guidance", {})
            historical = report(invalid)
            self.assertEqual(historical["binding"]["checkout"]["status"], "stored-record")
            actual = historical["budgets"]["effective_policy_dimensions"]
            self.assertEqual(actual[0]["status"], "declared-policy")
            self.assertEqual(actual[0]["subject_sha"], invalid["subject_sha"])
            self.assertEqual(actual[1]["status"], "UNKNOWN")
            self.assertNotIn("maximum", actual[1])
            self.assertEqual(report(original)["budgets"]["effective_policy_dimensions"], rows)
            self.assertEqual(
                [row["maximum"] for row in report(restored)["budgets"]["effective_policy_dimensions"]], [1, 1],
            )

    def direct_report_fixture(self, root):
        for name in baseline.DIRECT_CONFIG:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((SCRIPTS.parents[1] / name).read_bytes())
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
        subprocess.run(["git", "add", "."], cwd=root, check=True)
        subprocess.run(["git", "commit", "-qm", "direct-main fixture"], cwd=root, check=True)
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
        tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=root, text=True).strip()
        sources = {name: baseline.sha256((root / name).read_bytes()).removeprefix("sha256:")
                   for name in baseline.DIRECT_CONFIG}
        value = identity(
            repository="crgasparoto-br/skill", cohort="ci-baseline-245-direct-main",
            subject_sha=head, tree_sha=tree, base_ref="main", base_sha=head, route="direct-main",
            command="python -m pytest -q -c pytest.ini -n 0 -p no:cacheprovider "
                    "--junitxml=../controller-baseline-direct-main/junit.xml",
            environment={"runner": "github-hosted", "os": "linux-x86_64", "python": "3.12.16", "image": "fixture-image"},
            workflow={"name": "Measure controller baseline", "run_id": 1, "attempt": 1, "job": "measure"},
            comparison_profile_version=1, parallelism=1, cache_policy=baseline.DIRECT_CACHE,
            configuration_sources=sources, workload={
                "entrypoint": "measure-controller-baseline-serial", "covered_operations": ["full-pytest-serial"],
                "params": {"versions_sha256": "1" * 64, "configuration_sha256": baseline.profile_digest(sources)},
            },
        )
        xml = ET.fromstring(JUNIT)
        props = ET.SubElement(xml.find("testsuite"), "properties")
        for key, item in (("skill.subject_sha", head), ("skill.tree_sha", tree),
                          ("skill.run_id", "1"), ("skill.run_attempt", "1")):
            ET.SubElement(props, "property", {"name": key, "value": item})
        junit = root / "junit.xml"
        junit.write_bytes(ET.tostring(xml, encoding="utf-8"))
        facts = {
            "subject_sha": head, "tree_sha": tree, "junit_sha256": baseline.sha256(junit.read_bytes()).removeprefix("sha256:"),
            "run_id": 1, "attempt": 1, "exit_code": 0, "command": value["command"], "pytest_seconds": 5.0,
            "comparison_profile_sha256": baseline.direct_profile_digest(value),
        }
        fact_path = write_json(root / "baseline-facts.json", facts)
        report = baseline.build_report(root, value, junit, fact_path, root / "config/context-budget.json", None)
        return value, facts, report

    def test_direct_main_canonical_report_rejects_profile_and_source_drift(self):
        with TemporaryDirectory() as directory:
            root = build_root(Path(directory))
            value, facts, report = self.direct_report_fixture(root)
            self.assertEqual(report["identity"], value)
            self.assertEqual(report["binding"]["checkout"]["status"], "verified")
            self.assertEqual(report["wall_comparison"]["wall_seconds"], 5.0)
            self.assertEqual(report["suite"]["sum_case_seconds"], 4.0)
            self.assertEqual(report["cohorts"]["status"], "UNKNOWN")
            self.assertEqual(report["g0"]["status"], "UNKNOWN")
            for field, invalid in (("route", "promotion"), ("parallelism", True), ("parallelism", 2),
                                   ("comparison_profile_version", True), ("base_sha", "f" * 40)):
                with (
                    self.subTest(field=field, invalid=invalid),
                    self.assertRaisesRegex(ValueError, "direct-main"),
                ):
                    baseline.validate_identity({**value, field: invalid})
            with self.assertRaisesRegex(ValueError, "perfil direct-main"):
                baseline.validate_facts({**facts, "comparison_profile_sha256": "0" * 64}, value,
                                        report["binding"]["junit_sha256"])
            changed = copy.deepcopy(value)
            changed["configuration_sources"]["pytest.ini"] = "0" * 64
            changed["workload"]["params"]["configuration_sha256"] = baseline.profile_digest(changed["configuration_sources"])
            baseline.validate_identity(changed)
            with self.assertRaisesRegex(ValueError, "configuração direct-main diverge"):
                baseline.validate_direct_configuration(root, changed)

            raw = {"baseline.json": json.dumps(report).encode(), "baseline.md": b"fixture",
                   "junit.xml": (root / "junit.xml").read_bytes(),
                   "baseline-identity.json": json.dumps(value).encode(),
                   "baseline-facts.json": json.dumps(facts).encode()}
            parsed = baseline.parse_junit(raw["junit.xml"])
            recorder.validate_direct_report(raw, value, parsed, facts)
            changed_report = copy.deepcopy(report)
            changed_report["suite"]["sum_case_seconds"] += 1
            with self.assertRaisesRegex(ValueError, "relatório diverge do JUnit"):
                recorder.validate_direct_report({**raw, "baseline.json": json.dumps(changed_report).encode()},
                                                value, parsed, facts)

    def test_direct_main_v2_consumes_actual_fixture_report_bytes_without_samples(self):
        with TemporaryDirectory() as directory:
            temp = Path(directory)
            root = build_root(temp)
            value, _facts, report = self.direct_report_fixture(root)
            reference_dir = temp / "references"
            reference_dir.mkdir()
            references = SCRIPTS.parent / "references"
            plan = json.loads((references / "benchmark-aa-b-plan-v2.json").read_text())
            route_source = "performance-critical-path-gate.md"
            (reference_dir / route_source).write_bytes((references / route_source).read_bytes())
            source = write_json(reference_dir / "baseline.json", report)
            plan["claim"] = "fixture-validation"
            plan["baseline"] = {key: value[key] for key in (
                "cohort", "repository", "subject_sha", "tree_sha", "provenance", "command",
                "workload", "route", "cache_policy", "parallelism",
            )}
            plan["baseline"].update(status="declared", runner=value["environment"]["runner"],
                                    environment={key: value["environment"][key] for key in ("os", "python", "image")})
            plan["candidate"]["cohort"] = value["cohort"]
            metric = next(item for item in plan["metrics"] if item["id"] == "suite.wall_seconds")
            metric["provenance"] = "fixture"
            metric["baseline_reference"] = {"source": f"baseline.json#{baseline.sha256(source.read_bytes())}", "value": 5.0}
            sum_metric = next(item for item in plan["metrics"] if item["id"] == "suite.sum_case_seconds")
            sum_metric["provenance"] = "fixture"
            sum_metric["baseline_reference"] = {"source": metric["baseline_reference"]["source"], "value": 4.0}
            result = benchmark.evaluate(plan, root=reference_dir)
            self.assertEqual(result["verdict"], "inconclusive")
            self.assertFalse(result["gain_claimed"])
            binding = result["baseline_reference_bindings"][0]
            self.assertEqual(binding["scope"], "reference-only-not-sample")
            self.assertEqual(binding["provenance"], "fixture")
            self.assertEqual(binding["source_sha256"], baseline.sha256(source.read_bytes()))
            self.assertIsNone(binding["receipt_sha256"])
            self.assertEqual(result["baseline_reference_bindings"][1]["metric"], "suite.sum_case_seconds")
            self.assertNotIn("samples", result["metrics"][0])
            for mutation in ("value", "digest", "denominator", "workload", "real-claim", "cases-discovered"):
                with self.subTest(mutation=mutation):
                    invalid = copy.deepcopy(plan)
                    item = next(row for row in invalid["metrics"] if row["id"] == "suite.wall_seconds")
                    if mutation == "value":
                        item["baseline_reference"]["value"] = 6.0
                    elif mutation == "digest":
                        item["baseline_reference"]["source"] = "baseline.json#sha256:" + "0" * 64
                    elif mutation == "denominator":
                        item["denominator"] = "sum of case seconds in one full pytest run"
                    elif mutation == "workload":
                        invalid["baseline"]["workload"]["params"]["versions_sha256"] = "2" * 64
                    elif mutation == "real-claim":
                        invalid["claim"] = "real-execution"
                    else:
                        cases = next(row for row in invalid["metrics"] if row["id"] == "suite.cases")
                        cases["provenance"] = "fixture"
                        cases["baseline_reference"] = {"source": metric["baseline_reference"]["source"], "value": 3}
                    rejected = benchmark.evaluate(invalid, root=reference_dir)
                    self.assertEqual(rejected["verdict"], "rejected")
                    self.assertFalse(rejected["gain_claimed"])
                    self.assertTrue(rejected["errors"])

    def test_direct_main_reference_requires_canonical_acquisition_receipt(self):
        with TemporaryDirectory() as directory:
            temp = Path(directory)
            root = build_root(temp)
            value, facts, _fixture_report = self.direct_report_fixture(root)
            # Emulate the hosted receipt contract with a synthetic Git/JUnit fixture and mocked API.
            # No actual hosted execution or benchmark is asserted by this test.
            value["provenance"] = "observed"
            value["environment"]["image"] = "ubuntu26/20261214.36.1"
            facts["comparison_profile_sha256"] = baseline.direct_profile_digest(value)
            write_json(root / "baseline-facts.json", facts)
            report = baseline.build_report(root, value, root / "junit.xml", root / "baseline-facts.json",
                                           root / "config/context-budget.json", None)
            raw = {"baseline.json": json.dumps(report).encode(), "baseline.md": b"synthetic diagnostic",
                   "junit.xml": (root / "junit.xml").read_bytes(),
                   "baseline-identity.json": json.dumps(value).encode(),
                   "baseline-facts.json": json.dumps(facts).encode()}
            downloaded = temp / "downloaded"
            downloaded.mkdir()
            for name, content in raw.items():
                (downloaded / name).write_bytes(content)
            zip_path = temp / "original.zip"
            with zipfile.ZipFile(zip_path, "w") as archive:
                for name, content in raw.items():
                    archive.writestr(name, content)
            head = value["subject_sha"]
            repo = {"id": 10, "full_name": recorder.REPO}
            run = {"id": 1, "run_attempt": 1, "head_sha": head, "head_branch": "main", "repository": repo,
                   "head_repository": repo, "path": recorder.WORKFLOW_PATH, "event": "workflow_dispatch",
                   "status": "completed", "conclusion": "success"}
            job = {"id": 3, "name": recorder.JOB_NAME, "run_id": 1, "run_attempt": 1,
                   "head_sha": head, "status": "completed", "conclusion": "success"}
            artifact = {"id": 9, "name": f"controller-baseline-1-1-{head}", "expired": False,
                        "digest": baseline.sha256(zip_path.read_bytes()), "size_in_bytes": zip_path.stat().st_size,
                        "workflow_run": {"id": 1, "repository_id": 10, "head_repository_id": 10, "head_sha": head}}
            responses = {
                "actions/runs/1/attempts/1": run,
                "actions/runs/1/attempts/1/jobs?per_page=100": {"total_count": 1, "jobs": [job]},
                "actions/runs/1/artifacts?per_page=100": {"total_count": 1, "artifacts": [artifact]},
            }
            args = recorder.argparse.Namespace(run=1, attempt=1, zip=str(zip_path), dir=str(downloaded))
            with patch.object(recorder, "gh_api", side_effect=responses.__getitem__):
                _updated, record = recorder.acquire(args)
                self.assertEqual(record["job_id"], 3)
                self.assertEqual(record["route"], "direct-main")
                run["head_branch"] = "develop"
                with self.assertRaisesRegex(ValueError, "ref/attempt"):
                    recorder.acquire(args)
                run["head_branch"] = "main"
                job["conclusion"] = "failure"
                with self.assertRaisesRegex(ValueError, "não terminou com sucesso"):
                    recorder.acquire(args)
            source = downloaded / "baseline.json"
            receipt = write_json(downloaded / "baseline-artifact.json", record)
            arm = {key: value[key] for key in ("cohort", "repository", "subject_sha", "tree_sha", "provenance",
                                               "command", "workload", "route", "cache_policy", "parallelism")}
            arm.update(status="declared", runner=value["environment"]["runner"],
                       environment={key: value["environment"][key] for key in ("os", "python", "image")})
            metric = {"id": "suite.wall_seconds", "source": "suite", "unit": "seconds", "denominator": "one full pytest run",
                      "provenance": "observed", "baseline_reference": {
                          "source": f"baseline.json#{baseline.sha256(source.read_bytes())}", "value": 5.0,
                          "artifact_record": f"baseline-artifact.json#{baseline.sha256(receipt.read_bytes())}",
                      }}
            compatible = benchmark.bind_direct_reference(metric, arm, "real-execution", downloaded)
            self.assertEqual(compatible["scope"], "reference-only-not-sample")
            self.assertNotIn("samples", compatible)
            for key, invalid in (("job_id", 0), ("run_id", 2), ("head_sha", "0" * 40), ("attempt", 2)):
                with (
                    self.subTest(key=key),
                    self.assertRaisesRegex(ValueError, "recibo de aquisição"),
                ):
                    benchmark.validate_reference_receipt({**record, key: invalid}, report,
                                                         baseline.sha256(source.read_bytes()))
            for invalid_source in (None, "fixture", "gh api actions/runs/2/attempts/1"):
                with self.subTest(source=invalid_source):
                    mutated_receipt = write_json(receipt, {**record, "source": invalid_source})
                    metric["baseline_reference"]["artifact_record"] = f"baseline-artifact.json#{baseline.sha256(mutated_receipt.read_bytes())}"
                    with self.assertRaisesRegex(ValueError, "fonte canônica"):
                        benchmark.bind_direct_reference(metric, arm, "real-execution", downloaded)
            write_json(receipt, record)
            metric["baseline_reference"]["artifact_record"] = f"baseline-artifact.json#{baseline.sha256(receipt.read_bytes())}"
            for field, unknown in (("os", "UNKNOWN"), ("python", "UNKNOWN"), ("image", "UNKNOWN"),
                                   ("image", "ubuntu26/UNKNOWN")):
                with self.subTest(environment=field, value=unknown):
                    changed_report = copy.deepcopy(report)
                    changed_identity = changed_report["identity"]
                    changed_identity["environment"][field] = unknown
                    changed_facts = {**facts, "comparison_profile_sha256": baseline.direct_profile_digest(changed_identity)}
                    fact_path = write_json(root / "baseline-facts.json", changed_facts)
                    with self.assertRaisesRegex(ValueError, "ambiente efetivo direct-main"):
                        baseline.build_report(root, changed_identity, root / "junit.xml", fact_path,
                                              root / "config/context-budget.json", None)
                    changed_source = write_json(source, changed_report)
                    changed_record = copy.deepcopy(record)
                    changed_record["files"]["baseline.json"] = baseline.sha256(changed_source.read_bytes())
                    changed_record["files"]["baseline-identity.json"] = baseline.sha256(json.dumps(changed_identity).encode())
                    changed_record["files"]["baseline-facts.json"] = baseline.sha256(json.dumps(changed_facts).encode())
                    changed_receipt = write_json(receipt, changed_record)
                    changed_metric = copy.deepcopy(metric)
                    changed_metric["baseline_reference"].update(
                        source=f"baseline.json#{baseline.sha256(changed_source.read_bytes())}",
                        artifact_record=f"baseline-artifact.json#{baseline.sha256(changed_receipt.read_bytes())}",
                    )
                    changed_arm = copy.deepcopy(arm)
                    changed_arm["environment"][field] = unknown
                    with self.assertRaisesRegex(ValueError, "ambiente efetivo direct-main"):
                        benchmark.bind_direct_reference(changed_metric, changed_arm, "real-execution", downloaded)
            source.write_bytes(raw["baseline.json"])
            write_json(receipt, record)
            del metric["baseline_reference"]["artifact_record"]
            with self.assertRaisesRegex(ValueError, "recibo original"):
                benchmark.bind_direct_reference(metric, arm, "real-execution", downloaded)


class BaselineCliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = build_root(Path(self.directory.name))
        self.identity = write_json(Path(self.directory.name) / "identity.json", identity())

    def run_cli(self, *extra):
        return subprocess.run([
            sys.executable, str(SCRIPTS / "report_controller_baseline.py"),
            "--root", str(self.root), "--identity", str(self.identity),
            "--junit", str(self.root / "junit.xml"), "--out", str(Path(self.directory.name) / "out.json"),
            "--diagnosis", str(Path(self.directory.name) / "out.md"), *extra,
        ], capture_output=True, text=True, check=False)

    def test_cli_writes_json_and_markdown(self):
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads((Path(self.directory.name) / "out.json").read_text())
        self.assertEqual(payload["report"], "controller-baseline")
        markdown = (Path(self.directory.name) / "out.md").read_text()
        self.assertIn("# Baseline de eficiência — engineering-baseline", markdown)
        self.assertIn("## UNKNOWN", markdown)

    def test_cli_rejects_mixed_cohort(self):
        result = self.run_cli("--cohort", "post-246")
        self.assertEqual(result.returncode, 2)
        self.assertIn("mixed-cohort", result.stderr)
        self.assertFalse((Path(self.directory.name) / "out.json").exists())


class Round3BindingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = build_root(Path(self.directory.name))

    def report(self, identity_value=None, *, flows=None, mapping=None, budgets=None, recon=None, g0=None):
        return baseline.build_report(
            self.root, identity_value or identity(), self.root / "junit.xml", None,
            self.root / "config" / "context-budget.json", mapping, flows, g0, None, None, budgets, recon,
        )

    def test_merge_preview_records_head_and_unresolved_trees(self):
        value = identity(head_sha="d" * 40, merge_preview_sha="e" * 40)
        preview = self.report(value)["binding"]["merge_preview"]
        self.assertEqual(preview["status"], "declared")
        self.assertTrue(preview["differs_from_head"])
        self.assertTrue(preview["head_differs_from_merge"])
        self.assertEqual(preview["tree_equality"], "UNKNOWN")
        self.assertIn("merge-preview: árvores não resolvidas no checkout; igualdade de tree não é presumida",
                      self.report(value)["unknowns"])

    def test_github_hosted_facts_require_subject_and_digest(self):
        value = identity(environment={"runner": "github-hosted", "os": "linux-x86_64", "python": "3.12.3"},
                         workflow={"run_id": 1, "attempt": 1})
        facts = write_json(Path(self.directory.name) / "facts.json", {"run_id": 1, "attempt": 1})
        with self.assertRaisesRegex(ValueError, "exige subject_sha"):
            baseline.build_report(self.root, value, self.root / "junit.xml", facts,
                                  self.root / "config" / "context-budget.json", None)

    def test_flow_template_without_subject_is_a_declared_model(self):
        flows = {"schema_version": 1, "scenarios": [
            {"id": "normal", "events": [{"kind": "plan", "fingerprint": "a"}]},
        ]}
        payload = self.report(flows=flows)
        self.assertTrue(payload["flows"]["template"])
        self.assertIn("flow-identity: fixture de modelo sem SHA do material", payload["unknowns"])

    def test_module_without_time_is_unknown_not_zero(self):
        no_time = """<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="2" failures="0" errors="0" skipped="0" time="1.0">
    <testcase classname="alpha.test_ok" name="test_ok" time="1.0"/>
    <testcase classname="beta.test_none" name="test_none"/>
  </testsuite>
</testsuites>
"""
        (self.root / "junit.xml").write_text(no_time, encoding="utf-8")
        payload = self.report()
        module = next(row for row in payload["suite"]["modules"] if row["module"] == "beta.test_none")
        self.assertIsNone(module["seconds"])
        self.assertIsNone(module["share"])
        markdown = baseline.markdown(payload)
        self.assertIn("| `beta.test_none` | 1 | UNKNOWN | UNKNOWN |", markdown)
        self.assertIn("Total declarado x casos lidos: consistente", markdown)

    def test_declared_tests_above_cases_is_recorded(self):
        (self.root / "junit.xml").write_text(JUNIT.replace('tests="3"', 'tests="99999"'), encoding="utf-8")
        payload = self.report()
        self.assertEqual(payload["declared_discrepancy"]["status"], "UNKNOWN")
        self.assertEqual(payload["declared_discrepancy"]["difference"], 99996)
        self.assertIn("declared-tests-above-cases: 99996 declarados a mais sem recibo de subtestes", payload["unknowns"])

    def test_budgets_mark_within_exceeded_and_unknown(self):
        budgets = {"schema_version": 1, "budgets": [
            {"phase": "context", "ownership": "skill", "unit": "bytes", "limit": 10000,
             "measure": "initial_load_bytes", "source": "teto sintetico"},
            {"phase": "suite", "ownership": "validate", "unit": "seconds", "limit": 1,
             "measure": "suite_seconds", "source": "teto sintetico"},
            {"phase": "audit", "ownership": "audit", "unit": "seconds", "limit": 10,
             "measure": "UNKNOWN", "source": "nao cronometrado"},
        ]}
        report = baseline.budgets_report(budgets, {"initial_load_bytes": 100}, {"cases": 3, "sum_case_seconds": 4.0})
        statuses = {row["phase"]: row["status"] for row in report["rows"]}
        self.assertEqual(statuses, {"context": "within", "suite": "exceeded", "audit": "UNKNOWN"})
        with self.assertRaisesRegex(ValueError, "phase, ownership e source"):
            baseline.budgets_report({"schema_version": 1, "budgets": [{"phase": "x"}]}, {}, {})

    def test_partial_suite_timing_does_not_classify_a_time_budget(self):
        partial = JUNIT.replace('name="test_param[a]" time="2.5"', 'name="test_param[a]"')
        (self.root / "junit.xml").write_text(partial, encoding="utf-8")
        budgets = {"schema_version": 1, "budgets": [
            {"phase": "duration", "ownership": "validate", "unit": "seconds", "limit": 2,
             "measure": "suite_seconds", "source": "fixture", "reference_value": 1.5},
            {"phase": "cases", "ownership": "validate", "unit": "cases", "limit": 3,
             "measure": "suite_cases", "source": "fixture"},
        ]}
        report = self.report(budgets=budgets)
        duration, cases = report["budgets"]["rows"]
        self.assertEqual(report["suite"]["sum_case_seconds"], 1.5)
        self.assertEqual(duration["status"], "UNKNOWN")
        self.assertEqual(duration["reason"], "tempos parciais da suíte")
        self.assertIsNone(duration["consumption"])
        self.assertIsNone(duration["reference_delta"])
        self.assertEqual(duration["source_consistency"], "UNKNOWN")
        self.assertEqual(cases["status"], "within")
        self.assertEqual(cases["consumption"], 3)

    def test_suite_reference_wall_is_not_case_sum_comparison(self):
        budgets = {"schema_version": 1, "budgets": [
            {"phase": "suite-seconds", "ownership": "validate", "unit": "seconds", "limit": 600,
             "measure": "suite_seconds", "source": "referência histórica de pytest",
             "reference_value": 417.57, "reference_run": 7},
        ]}
        history = {"schema_version": 1, "observations": [{
            "id": "history", "kind": "historical-index", "source": "https://example.invalid/actions/runs/7",
            "pytest_seconds": 417.57, "provenance": "declared", "disposition": "informs-budget",
        }]}
        value = identity(wall_seconds=375.675)
        payload = baseline.build_report(
            self.root, value, self.root / "junit.xml", None,
            self.root / "config/context-budget.json", None, history=history, budgets=budgets,
        )
        row = payload["budgets"]["rows"][0]
        self.assertEqual(row["consumption"], 4.0)
        self.assertEqual(row["consumption_basis"], "sum-case-seconds")
        self.assertEqual(row["wall_seconds"], 375.675)
        self.assertEqual(row["reference_value"], 417.57)
        self.assertEqual(row["reference_basis"], "declared-pytest-wall")
        self.assertIsNone(row["reference_delta"])
        self.assertEqual(row["source_consistency"], "UNKNOWN")
        self.assertEqual(row["limit_scope"], "comparison-reference")
        self.assertEqual(row["effective_policy"]["status"], "UNKNOWN")
        self.assertIn("base da referência `declared-pytest-wall`; comparação UNKNOWN", baseline.markdown(payload))

        unbound = self.report(value, budgets=budgets)["budgets"]["rows"][0]
        self.assertEqual(unbound["reference_basis"], "UNKNOWN")
        self.assertIsNone(unbound["reference_delta"])
        self.assertEqual(unbound["source_consistency"], "UNKNOWN")

    def test_candidates_measure_named_modules(self):
        suite = {"modules": [
            {"module": "tests/test_eval_harness.py", "cases": 2, "seconds": 1.5, "without_time": 0},
            {"module": "tests/test_hygiene_gate.py", "cases": 1, "seconds": 0.5, "without_time": 0},
        ]}
        rows = {row["candidate"]: row for row in baseline.candidate_costs(suite)}
        self.assertEqual(rows["eval-harness"]["status"], "measured")
        self.assertEqual(rows["eval-harness"]["seconds"], 1.5)
        self.assertEqual(rows["hygiene"]["cases"], 1)
        self.assertEqual(rows["publisher"]["status"], "UNKNOWN")
        self.assertIsNone(rows["publisher"]["seconds"])

    def test_workflow_rows_carry_material_isolation_authority_and_gate(self):
        payload = self.report(identity(merge_preview_sha=SUBJECT), mapping={
            ".github/workflows/validate.yml": {"purpose": "official validation", "ownership": "validate", "gate": True, "material": "merge"},
        })
        row = payload["workflows"][0]
        self.assertEqual(row["material_sha"], SUBJECT)
        self.assertEqual(row["material_source"], "merge")
        without = self.report(mapping={
            ".github/workflows/validate.yml": {"purpose": "official validation", "ownership": "validate", "gate": True, "material": "merge"},
        })
        self.assertEqual(without["workflows"][0]["material_sha"], "UNKNOWN")
        self.assertTrue(row["workflow_sha256"].startswith("sha256:"))
        self.assertEqual(row["isolation"]["runs_on"], "ubuntu-latest")
        self.assertFalse(row["isolation"]["container"])
        self.assertEqual(row["authority"]["permissions"], "UNKNOWN")
        self.assertTrue(row["gate"])

    def test_workflow_gate_must_be_boolean(self):
        with self.assertRaisesRegex(ValueError, "gate deve ser booleano"):
            self.report(mapping={".github/workflows/validate.yml": {"purpose": "x", "gate": "yes"}})

    def test_reconciliation_requires_all_three_issues(self):
        entry = {"issue": 112, "title": "t", "relevance": "r", "status": "covered", "evidence": ["a.py"]}
        with self.assertRaisesRegex(ValueError, "#112, #179 e #241"):
            baseline.reconciliation_record({"schema_version": 1, "entries": [entry]})
        complete = {"schema_version": 1, "entries": [
            entry,
            {**entry, "issue": 179, "status": "not-applicable"},
            {**entry, "issue": 241, "status": "partial"},
        ]}
        payload = self.report(recon=complete)
        self.assertEqual(payload["reconciliation"]["status"], "declared")
        self.assertIn("reconciliation:#241:partial", payload["unknowns"])

    def test_g0_observed_requires_workflows_checks_and_runs(self):
        with self.assertRaisesRegex(ValueError, "campo ausente: workflows"):
            baseline.g0_record({"schema_version": 1, "status": "observed", "source": "x",
                                "identity": {}, "availability": {}})

    def test_cli_accepts_budgets_and_reconciliation(self):
        root = Path(self.directory.name)
        budgets = write_json(root / "budgets.json", {"schema_version": 1, "budgets": [
            {"phase": "context", "ownership": "skill", "unit": "bytes", "limit": 10000,
             "measure": "initial_load_bytes", "source": "teto sintetico"},
        ]})
        recon = write_json(root / "recon.json", {"schema_version": 1, "entries": [
            {"issue": 112, "title": "t", "relevance": "r", "status": "covered", "evidence": ["a.py"]},
            {"issue": 179, "title": "t", "relevance": "r", "status": "not-applicable", "evidence": ["a.py"]},
            {"issue": 241, "title": "t", "relevance": "r", "status": "covered", "evidence": ["a.py"]},
        ]})
        result = subprocess.run([
            sys.executable, str(SCRIPTS / "report_controller_baseline.py"),
            "--root", str(self.root), "--identity", str(write_json(root / "identity.json", identity())),
            "--junit", str(self.root / "junit.xml"), "--budgets", str(budgets),
            "--reconciliation", str(recon), "--out", str(root / "out.json"),
        ], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads((root / "out.json").read_text())
        self.assertEqual(payload["budgets"]["rows"][0]["status"], "within")
        self.assertEqual(payload["reconciliation"]["status"], "declared")


if __name__ == "__main__":
    unittest.main()


class Round4BindingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = build_root(Path(self.directory.name))

    def report(self, identity_value=None, *, facts=None, mapping=None, budgets=None, g0=None):
        return baseline.build_report(
            self.root, identity_value or identity(), self.root / "junit.xml", facts,
            self.root / "config" / "context-budget.json", mapping, None, g0, None, None, budgets, None,
        )

    def test_junit_with_another_subject_is_rejected(self):
        embedded = JUNIT.replace(
            '<testsuite name="pytest"',
            f'<testsuite name="pytest"><properties><property name="skill.subject_sha" value="{"d" * 40}"/></properties>',
        )
        (self.root / "junit.xml").write_text(embedded, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "junit-subject-mismatch"):
            self.report()

    def write_junit_identity_pair(self, key=None, first=None, second=None):
        document = ET.Element("testsuites")
        for index, (seconds, override) in enumerate(((0.75, first), (1.25, second)), 1):
            suite = ET.SubElement(document, "testsuite", {
                "name": f"suite-{index}", "tests": "1", "failures": "0",
                "errors": "0", "skipped": "0", "time": str(seconds),
            })
            properties = ET.SubElement(suite, "properties")
            declared = {"skill.subject_sha": SUBJECT, "skill.tree_sha": TREE}
            if key is not None:
                declared[key] = override
            for name, value in declared.items():
                attributes = {"name": name}
                if value is not None:
                    attributes["value"] = value
                ET.SubElement(properties, "property", attributes)
            ET.SubElement(properties, "property", {"name": "example.label", "value": str(index)})
            ET.SubElement(suite, "testcase", {
                "classname": "tests.test_alpha", "name": f"test_pair_{index}", "time": str(seconds),
            })
        ET.ElementTree(document).write(self.root / "junit.xml", encoding="utf-8", xml_declaration=True)
        return document

    def test_repeated_identical_junit_identity_preserves_two_suite_denominator(self):
        document = self.write_junit_identity_pair()
        report = self.report()
        self.assertEqual(report["identity"]["provenance"], "fixture")
        self.assertEqual(report["suite"]["cases"], 2)
        self.assertEqual(report["suite"]["sum_case_seconds"], 2.0)
        self.assertEqual(report["suite"]["junit_subject_sha"], SUBJECT)
        self.assertEqual(report["suite"]["junit_tree_sha"], TREE)
        self.assertEqual(baseline.junit_properties(document)["example.label"], "2")

    def test_negative_suite_counters_cannot_cancel_other_suites(self):
        for key, aggregate in (("tests", 2), ("failures", 0), ("errors", 0), ("skipped", 0)):
            for negative_index in (0, 1):
                with self.subTest(key=key, negative_index=negative_index):
                    document = self.write_junit_identity_pair()
                    suites = document.findall("testsuite")
                    suites[negative_index].set(key, "-1")
                    suites[1 - negative_index].set(key, str(aggregate + 1))
                    ET.ElementTree(document).write(
                        self.root / "junit.xml", encoding="utf-8", xml_declaration=True,
                    )
                    with self.assertRaisesRegex(ValueError, f"junit: atributo {key} negativo"):
                        self.report()

    def test_nonnegative_suite_counters_preserve_observed_and_declared_counts(self):
        document = self.write_junit_identity_pair()
        suites = document.findall("testsuite")
        suites[0].set("tests", "2")
        suites[1].set("tests", "2")
        ET.ElementTree(document).write(self.root / "junit.xml", encoding="utf-8", xml_declaration=True)
        suite = self.report()["suite"]
        self.assertEqual(suite["counts"], {"tests": 2, "passed": 2, "failures": 0, "errors": 0, "skipped": 0})
        self.assertEqual(suite["declared_tests"], 4)
        self.assertIsNone(suite["subtests_declared"])
        self.assertEqual(suite["sum_case_seconds"], 2.0)

    def test_conflicting_or_malformed_junit_identity_never_shadows_a_suite(self):
        for key, expected in (("skill.subject_sha", SUBJECT), ("skill.tree_sha", TREE)):
            for label, other in (("foreign", "d" * 40), ("malformed", "invalid"), ("missing-value", None)):
                for order, pair in (("first", (other, expected)), ("last", (expected, other))):
                    with self.subTest(key=key, label=label, order=order):
                        self.write_junit_identity_pair(key, *pair)
                        with self.assertRaisesRegex(ValueError, "junit-subject-mismatch"):
                            self.report()

    def test_github_hosted_requires_subject_inside_junit(self):
        import hashlib
        value = identity(environment={"runner": "github-hosted", "os": "ubuntu-24.04", "python": "3.12.3"},
                         workflow={"run_id": 1, "attempt": 1})
        digest = hashlib.sha256((self.root / "junit.xml").read_bytes()).hexdigest()
        facts = write_json(Path(self.directory.name) / "facts.json", {
            "subject_sha": SUBJECT, "junit_sha256": digest, "exit_code": 0, "run_id": 1, "attempt": 1,
        })
        with self.assertRaisesRegex(ValueError, "exige o SHA medido dentro do JUnit"):
            self.report(value, facts=facts)

    def test_subtests_from_facts_explain_declared_total(self):
        (self.root / "junit.xml").write_text(JUNIT.replace('tests="3"', 'tests="7"'), encoding="utf-8")
        facts = write_json(Path(self.directory.name) / "facts.json", {"subtests": 4, "exit_code": 0})
        payload = self.report(facts=facts)
        self.assertEqual(payload["declared_discrepancy"]["status"], "subtests-declared")
        self.assertEqual(payload["declared_discrepancy"]["subtests"], 4)
        self.assertNotIn("declared-tests-above-cases: 4 declarados a mais sem recibo de subtestes", payload["unknowns"])

    def test_budget_reference_divergence_is_recorded(self):
        budgets = {"schema_version": 1, "budgets": [
            {"phase": "suite", "ownership": "validate", "unit": "cases", "limit": 5000,
             "measure": "suite_cases", "source": "referencia historica", "reference_value": 2},
        ]}
        report = baseline.budgets_report(budgets, {"initial_load_bytes": 100}, {"cases": 3, "sum_case_seconds": 4.0})
        row = report["rows"][0]
        self.assertEqual(row["reference_delta"], 1)
        self.assertEqual(row["source_consistency"], "divergent")

    def test_measured_workflow_row_has_junit_and_head_material(self):
        workflow = """name: Measure
on:
  workflow_dispatch:
jobs:
  measure:
    runs-on: ubuntu-latest
    steps:
      - name: Run suite and measure
        run: python scripts/measure_controller_baseline_ci.py --root .
"""
        (self.root / ".github" / "workflows" / "measure.yml").write_text(workflow, encoding="utf-8")
        head = "e" * 40
        payload = self.report(identity(head_sha=head), mapping={
            ".github/workflows/measure.yml": {"purpose": "measure", "gate": False, "material": "head"},
        })
        row = next(item for item in payload["workflows"] if item["workflow"].endswith("measure.yml"))
        self.assertEqual(row["kind"], "indirect")
        self.assertEqual(row["runner"], "measured-suite")
        self.assertTrue(row["junit_configured"])
        self.assertEqual(row["material_sha"], head)
        self.assertEqual(row["material_source"], "head")

    def test_g0_rejects_hash_that_does_not_match_checkout(self):
        g0 = self.g0_payload("sha256:" + "0" * 64)
        with self.assertRaisesRegex(ValueError, "hash de .* difere do arquivo"):
            baseline.g0_record(g0, self.root, identity())

    def test_g0_rejects_captured_at_before_material(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-qm", "material"], cwd=self.root, check=True)
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.root, text=True).strip()
        tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=self.root, text=True).strip()
        g0 = self.g0_payload(baseline.sha256((self.root / ".github" / "workflows" / "validate.yml").read_bytes()),
                             captured_at="2000-01-01T00:00:00Z")
        with self.assertRaisesRegex(ValueError, "antecede o commit do workflow registrado"):
            baseline.g0_record(g0, self.root, identity(subject_sha=head, tree_sha=tree))

    def g0_payload(self, digest, captured_at="2030-01-01T00:00:00Z"):
        return {
            "schema_version": 1, "status": "observed", "captured_at": captured_at,
            "source": "gh api", "identity": {"develop": {"sha": SUBJECT, "tree": TREE},
                                            "main": {"sha": BASE, "tree": TREE}},
            "availability": {"runs": "observed"},
            "workflows": {
                "files": [{
                    "path": ".github/workflows/validate.yml", "sha256": digest,
                    "triggers": ["workflow_dispatch"], "dispatch": True,
                }],
                "dispatch": [".github/workflows/validate.yml"],
                "dispatch_reason": "a medição roda no workflow sob demanda",
                "measurement": ".github/workflows/validate.yml",
                "gate": ".github/workflows/validate.yml",
            },
            "checks": {"required": [{"ruleset": 1, "name": "Protect develop", "contexts": ["Structure and tests"]}]},
            "runs": {"observed": [{
                "id": 1, "head_sha": SUBJECT, "event": "push", "conclusion": "success",
                "jobs": [{"id": 2, "name": "validate", "started_at": "2030-01-01T00:00:00Z",
                          "completed_at": "2030-01-01T00:01:40Z"}],
            }]},
            "provenance": {"captured_by": "gh api"},
        }


class StoredBaselineTest(unittest.TestCase):
    def test_ancestor_commit_is_a_stored_record_not_a_divergence(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
            (root / "file.txt").write_text("x\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "material"], cwd=root, check=True)
            subject = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=root, text=True).strip()
            (root / "baseline.json").write_text("{}\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "stored baseline"], cwd=root, check=True)
            binding = baseline.checkout_binding(root, identity(subject_sha=subject, tree_sha=tree))
            self.assertEqual(binding["status"], "stored-record")
            self.assertEqual(binding["subject_sha"], subject)
            with self.assertRaisesRegex(ValueError, "tree declarada"):
                baseline.checkout_binding(root, identity(subject_sha=subject, tree_sha="f" * 40))


class Round5FailClosedTest(unittest.TestCase):
    """Controles negativos da rodada 5: ausência nunca vira zero nem sucesso."""

    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = build_root(Path(self.directory.name))

    def junit_with_subject(self, run_id=7, attempt=1) -> None:
        """JUnit de execução remota: o material medido viaja dentro do XML."""
        properties = (
            f'<properties><property name="skill.subject_sha" value="{SUBJECT}"/>'
            f'<property name="skill.tree_sha" value="{TREE}"/>'
            f'<property name="skill.run_id" value="{run_id}"/>'
            f'<property name="skill.run_attempt" value="{attempt}"/></properties>'
        )
        (self.root / "junit.xml").write_text(JUNIT.replace('time="4.0">', f'time="4.0">{properties}'), encoding="utf-8")

    def report(self, identity_value=None, *, facts=None, flows=None, hotspots=None, cohorts=None,
               artifact=None, mapping=None):
        record = json.loads(Path(artifact).read_text(encoding="utf-8")) if artifact is not None else None
        return baseline.build_report(
            self.root, identity_value or identity(), self.root / "junit.xml", facts,
            self.root / "config" / "context-budget.json", mapping, flows,
            hotspots=hotspots, cohorts=cohorts, artifact=record,
        )

    def test_observed_sample_without_facts_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "amostra observada exige recibo de fatos"):
            self.report(identity(provenance="observed"))

    def test_observed_sample_without_git_checkout_is_rejected(self):
        facts = write_json(Path(self.directory.name) / "facts.json", {"exit_code": 0})
        with self.assertRaisesRegex(ValueError, "checkout-unavailable"):
            self.report(identity(provenance="observed"), facts=facts)

    def test_fixture_without_git_checkout_is_unknown_not_verified(self):
        payload = self.report()
        self.assertEqual(payload["binding"]["checkout"]["status"], "unavailable")
        self.assertIn("checkout: checkout sem repositório Git", payload["unknowns"])

    def test_g0_all_unknown_jobs_never_produce_zero_seconds(self):
        runs = {"observed": [{
            "id": 1, "head_sha": SUBJECT, "event": "push", "conclusion": "success",
            "jobs": [{"id": 2, "name": "a", "conclusion": "success"},
                     {"id": 3, "name": "b", "started_at": "2030-01-01T00:00:05Z", "completed_at": "2030-01-01T00:00:01Z"}],
        }]}
        rows, seconds, status = baseline.g0_runs(runs)
        self.assertIsNone(seconds)
        self.assertEqual(status, "UNKNOWN")
        self.assertEqual([job["duration_status"] for job in rows[0]["jobs"]], ["UNKNOWN", "clock-skew"])

    def test_g0_skipped_job_is_not_counted(self):
        runs = {"observed": [{
            "id": 1, "head_sha": SUBJECT, "event": "push", "conclusion": "success",
            "jobs": [{"id": 2, "name": "a", "conclusion": "success",
                      "started_at": "2030-01-01T00:00:00Z", "completed_at": "2030-01-01T00:01:00Z"},
                     {"id": 3, "name": "b", "conclusion": "skipped",
                      "started_at": "2030-01-01T00:02:00Z", "completed_at": "2030-01-01T00:05:00Z"}],
        }]}
        rows, seconds, status = baseline.g0_runs(runs)
        self.assertEqual(seconds, 60.0)
        self.assertEqual(status, "observed")
        self.assertEqual(rows[0]["jobs"][1]["duration_status"], "skipped")

    def test_g0_empty_identity_is_rejected(self):
        g0 = {"schema_version": 1, "status": "observed", "source": "x", "identity": {},
              "availability": {}, "workflows": {"files": []}, "checks": {}, "runs": {}, "provenance": {}}
        with self.assertRaisesRegex(ValueError, "identity não pode ser vazio"):
            baseline.g0_record(g0)

    def test_verify_mode_of_native_collector_is_not_a_suite_run(self):
        self.assertIsNone(baseline.pytest_invocations(
            "python -I trusted/scripts/run_main_evidence_tests.py --verify --evidence evidence"))
        self.assertEqual(baseline.pytest_invocations(
            "python -I trusted/scripts/run_main_evidence_tests.py --evidence evidence"),
            ("indirect", "isolated-pytest-collector"))

    def test_unknown_flow_event_is_reported_not_hidden(self):
        flows = {"schema_version": 1, "scenarios": [
            {"id": "limit", "events": [{"kind": "plan", "fingerprint": "a"}, {"kind": "mystery"}]},
        ]}
        payload = self.report(flows=flows)
        scenario = payload["flows"]["scenarios"][0]
        self.assertEqual(scenario["unknown_events"], [2])
        self.assertIn("flow-unknown-event:limit:1", payload["unknowns"])
        self.assertIn("Eventos desconhecidos", baseline.markdown(payload))

    def test_retry_missing_comparable_input_is_unknown_in_report(self):
        flows = {"schema_version": 1, "scenarios": [
            {"id": "missing-retry-input", "events": [
                {"kind": "check", "fingerprint": "a"},
                {"kind": "retry"},
                {"kind": "retry", "fingerprint": "a"},
                {"kind": "retry", "fingerprint": "a"},
            ]},
            {"id": "missing-anchor", "events": [
                {"kind": "plan", "fingerprint": "a"},
                {"kind": "check", "fingerprint": ""},
                {"kind": "retry", "fingerprint": "a"},
                {"kind": "retry", "new_input": True},
                {"kind": "retry", "fingerprint": "a"},
            ]},
        ]}
        payload = self.report(flows=flows)
        rows = {row["id"]: row for row in payload["flows"]["scenarios"]}
        self.assertEqual(rows["missing-retry-input"]["unknown_events"], [2, 3])
        self.assertEqual(rows["missing-retry-input"]["counts"], {
            "check": 1, "unknown-event": 2, "retry-without-new-hypothesis": 1,
        })
        self.assertEqual(rows["missing-anchor"]["unknown_events"], [3, 5])
        self.assertEqual(rows["missing-anchor"]["counts"], {
            "plan": 1, "check": 1, "unknown-event": 2, "retry-with-new-input": 1,
        })
        self.assertIn("flow-unknown-event:missing-retry-input:2", payload["unknowns"])
        self.assertIn("flow-unknown-event:missing-anchor:2", payload["unknowns"])
        self.assertEqual(payload["flows"]["provenance"], "fixture")
        self.assertIn("Eventos desconhecidos", baseline.markdown(payload))

    def test_flow_trace_binds_declarations_without_echoing_source_fields(self):
        first = {"schema_version": 1, "scenarios": [
            {"id": "trace", "events": [
                {"kind": "plan-deviation", "fingerprint": "p", "phase": "fixture",
                 "cause": "causa anterior", "anchor": "referencia anterior", "effect": "efeito anterior"},
            ]},
        ]}
        second = json.loads(json.dumps(first))
        marker = "synthetic-sensitive-marker"
        second["scenarios"][0]["events"][0].update(
            cause=marker, anchor=marker + "-anchor", effect=marker + "-effect",
        )
        one, two = self.report(flows=first), self.report(flows=second)
        for original, report in ((first, one), (second, two)):
            flow = report["flows"]
            canonical = json.dumps(original, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
            self.assertEqual(flow["declared_source_sha256"], baseline.sha256(canonical))
            self.assertEqual(flow["provenance"], "fixture")
            self.assertEqual(flow["causal_proof"], "UNKNOWN")
            row = flow["scenarios"][0]
            self.assertEqual(row["scenario_index"], 1)
            self.assertEqual(row["event_trace"], [
                {"event_index": 1, "classification": "plan-deviation", "reason": "trace-declared"},
            ])
            self.assertIn(flow["declared_source_sha256"], baseline.markdown(report))
            self.assertIn("prova causal UNKNOWN", baseline.markdown(report))
        self.assertNotEqual(one["flows"]["declared_source_sha256"], two["flows"]["declared_source_sha256"])
        self.assertEqual(one["flows"]["scenarios"], two["flows"]["scenarios"])
        self.assertEqual(self.report(flows=second)["flows"], two["flows"])
        self.assertNotIn(marker, json.dumps(two))
        self.assertNotIn(marker, baseline.markdown(two))

    def test_flow_trace_preserves_retry_counts_and_declared_recovery_limits(self):
        flows = {"schema_version": 1, "scenarios": [
            {"id": "trace", "retry_limit": 2, "events": [
                {"kind": "plan", "fingerprint": "a"},
                {"kind": "retry", "fingerprint": "a", "attempt": 1},
                {"kind": "retry", "fingerprint": "b", "attempt": 2},
                {"kind": "retry", "fingerprint": "c", "attempt": 3},
                {"kind": "retry", "fingerprint": "b"},
                {"kind": "retry"},
                {"kind": "retry", "new_input": True},
                {"kind": "reuse"},
                {"kind": "resume"},
                {"kind": "resume", "checkpoint": "declared-only"},
                {"kind": "unexpected"},
            ]},
            {"id": "second", "events": [{"kind": "wait"}]},
        ]}
        flow = self.report(flows=flows)["flows"]
        row, second = flow["scenarios"]
        expected = [
            ("plan", "event-declared"),
            ("retry-without-new-hypothesis", "same-fingerprint"),
            ("retry-with-new-input", "different-fingerprint"),
            ("limit-reached", "retry-budget-exceeded"),
            ("retry-without-new-hypothesis", "same-fingerprint"),
            ("unknown-event", "missing-comparable-input"),
            ("retry-with-new-input", "explicit-new-input"),
            ("reuse", "event-declared"),
            ("resume-without-checkpoint", "missing-checkpoint"),
            ("recovery-resume", "checkpoint-declared"),
            ("unknown-event", "unknown-kind"),
        ]
        self.assertEqual(row["event_trace"], [
            {"event_index": index, "classification": outcome, "reason": reason}
            for index, (outcome, reason) in enumerate(expected, start=1)
        ])
        self.assertEqual(row["counts"], {
            "plan": 1, "retry-without-new-hypothesis": 2, "retry-with-new-input": 2,
            "limit-reached": 1, "unknown-event": 2, "reuse": 1,
            "resume-without-checkpoint": 1, "recovery-resume": 1,
        })
        self.assertEqual((row["material_steps"], row["avoidable_repetition"], row["recovery"]), (1, 2, 1))
        self.assertEqual(row["unknown_events"], [6, 11])
        self.assertEqual((row["scenario_index"], second["scenario_index"]), (1, 2))
        self.assertEqual(second["event_trace"], [
            {"event_index": 1, "classification": "required-wait", "reason": "wait-declared"},
        ])
        self.assertEqual(flow["causal_proof"], "UNKNOWN")

    def test_trace_events_require_phase_cause_anchor_and_effect(self):
        flows = {"schema_version": 1, "scenarios": [
            {"id": "remediation", "events": [{"kind": "plan-deviation", "fingerprint": "a"}]},
        ]}
        with self.assertRaisesRegex(ValueError, "plan-deviation exige phase, cause, anchor, effect"):
            self.report(flows=flows)

    def test_flow_scenarios_classify_recurrence_and_routing_failure(self):
        payload = self.report(flows={
            "schema_version": 1,
            "scenarios": [{"id": "limit", "events": [
                {"kind": "re-read", "fingerprint": "a", "phase": "p", "cause": "c", "anchor": "a", "effect": "e"},
                {"kind": "recurrence", "fingerprint": "a", "phase": "p", "cause": "c", "anchor": "a", "effect": "e"},
                {"kind": "routing-failure", "fingerprint": "b", "phase": "p", "cause": "c", "anchor": "a", "effect": "e"},
            ]}],
        })
        scenario = payload["flows"]["scenarios"][0]
        self.assertEqual((scenario["re_read"], scenario["recurrence"], scenario["routing_failure"]), (1, 1, 1))
        self.assertEqual(scenario["repeated_fingerprints"], ["a"])

    def test_hotspots_receive_risk_and_unknown_is_not_removed(self):
        risks = {"schema_version": 1, "rules": [
            {"match": "test_param", "risk": "obligatory", "reason": "contrato"},
        ]}
        payload = self.report(hotspots=risks)
        rows = {row["id"]: row for row in payload["hotspots"]["rows"]}
        self.assertEqual(rows["tests.test_alpha::test_param[a]"]["risk"], "obligatory")
        self.assertEqual(rows["tests.test_alpha::test_param[a]"]["action"], "keep")
        self.assertEqual(rows["tests.test_alpha::test_ok"]["risk"], "UNKNOWN")
        self.assertIn("hotspot-risk-unknown:tests.test_alpha::test_ok", payload["unknowns"])
        self.assertIn("tests.test_alpha::test_ok", baseline.markdown(payload).replace("`", ""))

    def test_hotspot_share_is_the_case_contribution(self):
        payload = self.report(hotspots={"schema_version": 1, "rules": [
            {"match": "test_ok", "risk": "obligatory", "reason": "contrato"},
        ]})
        row = next(item for item in payload["hotspots"]["rows"] if item["id"].endswith("test_ok"))
        self.assertEqual(row["share"], 0.25)
        self.assertEqual(row["module_share"], 0.875)

    def test_partial_junit_time_is_subtotal_not_total_candidate_cost_or_share(self):
        xml = (
            '<testsuite tests="4" failures="0" errors="0" skipped="1">'
            '<testcase classname="tests.test_eval_harness" name="test_a" time="2"/>'
            '<testcase classname="tests.test_eval_harness" name="test_skip"><skipped/></testcase>'
            '<testcase classname="tests.test_hygiene" name="test_zero" time="0"/>'
            '<testcase classname="tests.test_codebase_grounding" name="test_positive" time="3"/>'
            '</testsuite>'
        )
        for complete in (False, True):
            with self.subTest(complete=complete):
                text = xml.replace('name="test_skip"', 'name="test_skip" time="5"') if complete else xml
                (self.root / "junit.xml").write_text(text, encoding="utf-8")
                report = self.report(hotspots={"schema_version": 1, "rules": [
                    {"match": "test_a", "risk": "obligatory", "reason": "contrato"},
                ]})
                suite = report["suite"]
                self.assertEqual(suite["counts"], {"tests": 4, "passed": 3, "failures": 0,
                                                   "errors": 0, "skipped": 1})
                self.assertEqual(suite["sum_case_seconds"], 10.0 if complete else 5.0)
                modules = {row["module"]: row for row in suite["modules"]}
                eval_module = modules["tests.test_eval_harness"]
                self.assertEqual(eval_module["seconds"], 7.0 if complete else 2.0)
                self.assertEqual(eval_module["without_time"], 0 if complete else 1)
                self.assertEqual(eval_module["share"], 0.7 if complete else None)
                costs = {row["candidate"]: row for row in report["candidates"]}
                self.assertEqual(costs["eval-harness"]["cases"], 2)
                self.assertEqual(costs["eval-harness"]["seconds"], 7.0 if complete else None)
                self.assertEqual(costs["eval-harness"]["status"], "measured" if complete else "UNKNOWN")
                self.assertEqual(costs["hygiene"]["seconds"], 0.0)
                self.assertEqual(costs["hygiene"]["status"], "measured")
                self.assertEqual(costs["codebase-grounding"]["seconds"], 3.0)
                self.assertEqual(costs["codebase-grounding"]["status"], "measured")
                rows = report["hotspots"]["rows"]
                hotspot = next(r for r in rows if r["id"].endswith("test_a"))
                self.assertEqual((hotspot["seconds"], hotspot["risk"], hotspot["action"]), (2.0, "obligatory", "keep"))
                self.assertEqual(hotspot["share"], 0.2 if complete else None)
                self.assertEqual(hotspot["module_share"], 0.7 if complete else None)
                if not complete:
                    self.assertTrue(all(r["share"] is None for r in suite["modules"]))
                    self.assertTrue(all(r["share"] is None and r["module_share"] is None for r in rows))
                    self.assertFalse(any(r["id"].endswith("test_skip") for r in rows))
                    markdown = baseline.markdown(report)
                    self.assertIn("| eval-harness | 2 | UNKNOWN | UNKNOWN |", markdown)
                    self.assertIn("Tempos disponíveis são subtotais observados", markdown)

    def test_hotspot_waste_is_a_removal_candidate_and_never_a_keep(self):
        payload = self.report(hotspots={"schema_version": 1, "rules": [
            {"match": "test_ok", "risk": "waste", "reason": "caminho redundante declarado"},
        ]})
        row = next(item for item in payload["hotspots"]["rows"] if item["id"].endswith("test_ok"))
        self.assertEqual(row["risk"], "waste")
        self.assertEqual(row["action"], "candidate")
        markdown = baseline.markdown(payload)
        self.assertIn("test_ok", markdown.replace("`", ""))

    def test_all_skipped_g0_run_is_unknown_not_zero(self):
        runs = {"observed": [{
            "id": 1, "head_sha": SUBJECT, "event": "push", "conclusion": "success",
            "jobs": [{"id": 2, "name": "a", "conclusion": "skipped",
                      "started_at": "2030-01-01T00:00:00Z", "completed_at": "2030-01-01T00:01:00Z"}],
        }]}
        rows, seconds, status = baseline.g0_runs(runs)
        self.assertIsNone(seconds)
        self.assertEqual(status, "UNKNOWN")
        self.assertEqual(rows[0]["jobs"][0]["duration_status"], "skipped")

    def test_dirty_checkout_is_rejected(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-qm", "material"], cwd=self.root, check=True)
        (self.root / "alpha" / "SKILL.md").write_text(SKILL + "alteracao nao commitada\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "checkout-dirty"):
            self.report()
        (self.root / "alpha" / "SKILL.md").write_text(SKILL, encoding="utf-8")
        (self.root / "nota.txt").write_text("x\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "checkout-dirty"):
            self.report()

    def test_measurement_outputs_do_not_make_the_checkout_dirty(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-qm", "material"], cwd=self.root, check=True)
        (self.root / "junit.xml").write_text(JUNIT + "\n", encoding="utf-8")
        self.assertEqual(baseline.dirty_paths(self.root), [])

    def test_hotspots_reject_invalid_risk_level(self):
        with self.assertRaisesRegex(ValueError, "risk obrigatório/desperdício"):
            self.report(hotspots={"schema_version": 1, "rules": [{"match": "x", "risk": "maybe", "reason": "r"}]})

    def test_cohorts_must_declare_measured_material_and_checkpoints(self):
        cohorts = {"schema_version": 1,
                   "cohorts": [{"id": "engineering-baseline", "status": "measured", "material": "subject"}],
                   "checkpoints": [
                       {"after": "#246", "cohort": "post-246", "status": "pending", "reason": "r"},
                       {"after": "#247", "cohort": "post-247", "status": "pending", "reason": "r"},
                       {"after": "G5", "cohort": "post-g5", "status": "pending", "reason": "r"},
                   ]}
        with self.assertRaisesRegex(ValueError, "aponta coorte não declarada"):
            self.report(cohorts=cohorts)
        for missing in ("#246", "#247", "G5"):
            incomplete = {**cohorts, "cohorts": cohorts["cohorts"] + [
                {"id": "post-246", "status": "pending", "reason": "r"},
                {"id": "post-247", "status": "pending", "reason": "r"},
                {"id": "post-g5", "status": "pending", "reason": "r"},
            ], "checkpoints": [item for item in cohorts["checkpoints"] if item["after"] != missing]}
            with self.assertRaisesRegex(ValueError, "checkpoints de #246, #247 e G5"):
                self.report(cohorts=incomplete)

    def test_cohorts_mismatched_material_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "mediu outro material"):
            baseline.cohorts_record({"schema_version": 1, "cohorts": [
                {"id": "ci-baseline", "status": "measured", "material_sha": "d" * 40},
            ], "checkpoints": []}, identity(cohort="ci-baseline"))

    def test_cohorts_pending_are_unknowns(self):
        payload = self.report(cohorts={"schema_version": 1,
            "cohorts": [
                {"id": "engineering-baseline", "status": "measured", "material": "subject"},
                {"id": "post-246", "status": "pending", "reason": "r"},
                {"id": "post-247", "status": "pending", "reason": "r"},
                {"id": "post-g5", "status": "pending", "reason": "r"},
            ],
            "checkpoints": [
                {"after": "#246", "cohort": "post-246", "status": "pending", "reason": "r"},
                {"after": "#247", "cohort": "post-247", "status": "pending", "reason": "r"},
                {"after": "G5", "cohort": "post-g5", "status": "pending", "reason": "r"},
            ]})
        self.assertIn("checkpoint-pending:#246", payload["unknowns"])
        markdown = baseline.markdown(payload)
        self.assertIn("## Coortes e checkpoints", markdown)
        # Coorte pendente não tem material: a célula precisa dizer UNKNOWN, não `None`.
        self.assertIn("| post-246 | pending | `UNKNOWN` |", markdown)
        self.assertNotIn("| pending | `None` |", markdown)

    def test_observed_checkpoint_requires_known_linked_material_and_source(self):
        historical = "d" * 40
        cohorts = {"schema_version": 1, "cohorts": [
            {"id": "engineering-baseline", "status": "measured", "material": "subject"},
            {"id": "arbitrary-246", "phase": "after-246", "status": "pending",
             "reason": "amostra ausente", "material_sha": historical},
            {"id": "post-247", "status": "pending", "reason": "amostra ausente"},
            {"id": "post-g5", "status": "pending", "reason": "amostra ausente"},
        ], "checkpoints": [
            {"after": "#246", "cohort": "arbitrary-246", "status": "observed", "material_sha": historical,
             "source": "registro de fixture", "disposition": "intervenção declarada, amostra ausente"},
            {"after": "#247", "cohort": "post-247", "status": "pending", "reason": "amostra ausente"},
            {"after": "G5", "cohort": "post-g5", "status": "pending", "reason": "amostra ausente"},
        ]}
        for label, field, replacement in (
            ("missing-sha", "material_sha", None), ("unknown", "material_sha", "UNKNOWN"),
            ("malformed", "material_sha", "not-sha"), ("uppercase", "material_sha", "D" * 40),
            ("foreign", "material_sha", "e" * 40),
            ("missing-source", "source", None), ("blank-source", "source", " "),
            ("typed-source", "source", []), ("unknown-source", "source", " UNKNOWN "),
            ("missing-disposition", "disposition", None),
            ("blank-disposition", "disposition", ""), ("typed-disposition", "disposition", 1),
            ("unknown-disposition", "disposition", "unknown"),
        ):
            with self.subTest(case=label):
                invalid = json.loads(json.dumps(cohorts))
                if replacement is None:
                    del invalid["checkpoints"][0][field]
                else:
                    invalid["checkpoints"][0][field] = replacement
                with self.assertRaisesRegex(ValueError, "checkpoint observado"):
                    self.report(cohorts=invalid)
        for material in (None, "UNKNOWN", "not-sha", "D" * 40, 1, ""):
            with self.subTest(linked=material):
                invalid = json.loads(json.dumps(cohorts))
                invalid["cohorts"][1]["material_sha"] = material
                with self.assertRaisesRegex(ValueError, "cohorts:"):
                    self.report(cohorts=invalid)

        for phase in (None, "after-247", "engineering-baseline-before-246"):
            with self.subTest(phase=phase):
                invalid = json.loads(json.dumps(cohorts))
                invalid["cohorts"][1]["phase"] = phase
                with self.assertRaisesRegex(ValueError, "checkpoint observado diverge da fase"):
                    self.report(cohorts=invalid)

        pending = json.loads(json.dumps(cohorts))
        pending["checkpoints"][0] = {"after": "#246", "cohort": "arbitrary-246", "status": "pending",
                                     "reason": "amostra ausente", "material_sha": "e" * 40}
        with self.assertRaisesRegex(ValueError, "checkpoint pendente diverge do material"):
            self.report(cohorts=pending)
        for material in (historical, "UNKNOWN"):
            pending["checkpoints"][0]["material_sha"] = material
            row = self.report(cohorts=pending)["cohorts"]["checkpoints"][0]
            self.assertEqual(row["status"], "pending")
            self.assertEqual(row["material_sha"], material)

        payload = self.report(cohorts=cohorts)
        linked = payload["cohorts"]["cohorts"][1]
        checkpoint = payload["cohorts"]["checkpoints"][0]
        self.assertEqual(linked["status"], "pending")
        self.assertEqual(linked["material_sha"], historical)
        self.assertEqual(linked["reason"], "amostra ausente")
        self.assertEqual(checkpoint, cohorts["checkpoints"][0])
        self.assertNotIn("checkpoint-pending:#246", payload["unknowns"])
        self.assertIn("cohort-pending:arbitrary-246", payload["unknowns"])
        self.assertEqual(payload["identity"]["subject_sha"], SUBJECT)
        self.assertEqual(payload["cohorts"]["status"], "declared")

    def test_empty_controls_and_history_are_unknown(self):
        self.assertEqual(baseline.controls_mapping({"schema_version": 1, "controls": []}, set())["status"], "UNKNOWN")
        self.assertEqual(baseline.history_baseline({"schema_version": 1, "observations": []})["status"], "UNKNOWN")

    def test_duplicate_control_and_history_ids_are_rejected(self):
        control = {"area": "a", "test": "t", "risk": "r", "oracle": "o"}
        with self.assertRaisesRegex(ValueError, "teste repetido"):
            baseline.controls_mapping({"schema_version": 1, "controls": [control, control]}, set())
        observation = {"id": "o", "source": "s", "provenance": "declared", "disposition": "context-only"}
        with self.assertRaisesRegex(ValueError, "id repetido"):
            baseline.history_baseline({"schema_version": 1, "observations": [observation, observation]})

    def test_history_requires_individual_disposition(self):
        with self.assertRaisesRegex(ValueError, "exige disposition"):
            baseline.history_baseline({"schema_version": 1, "observations": [
                {"id": "o", "source": "s", "provenance": "declared"},
            ]})

    def test_artifact_record_binds_run_and_junit(self):
        self.junit_with_subject()
        junit_digest = baseline.sha256((self.root / "junit.xml").read_bytes())
        value = identity(environment={"runner": "github-hosted", "os": "linux-x86_64", "python": "3.12.3"},
                         workflow={"run_id": 7, "attempt": 1},
                         artifact={"id": 9, "digest": "sha256:" + "1" * 64})
        facts = write_json(Path(self.directory.name) / "facts.json", {
            "run_id": 7, "attempt": 1, "subject_sha": SUBJECT, "junit_sha256": junit_digest.removeprefix("sha256:"),
            "exit_code": 0,
        })
        record = write_json(Path(self.directory.name) / "artifact.json", {
            "schema_version": 1, "run_id": 7, "attempt": 1, "head_sha": SUBJECT,
            "artifact": {"id": 9, "digest": "sha256:" + "1" * 64},
            "files": {"junit.xml": junit_digest},
        })
        payload = self.report(value, facts=facts, artifact=record)
        self.assertEqual(payload["binding"]["artifact"]["status"], "verified")
        stale = write_json(Path(self.directory.name) / "stale.json", {
            "schema_version": 1, "run_id": 7, "attempt": 1, "head_sha": SUBJECT,
            "artifact": {"id": 9, "digest": "sha256:" + "1" * 64},
            "files": {"junit.xml": "sha256:" + "0" * 64},
        })
        with self.assertRaisesRegex(ValueError, "junit.xml do artefato difere"):
            self.report(value, facts=facts, artifact=stale)

    def test_artifact_record_with_another_run_is_rejected(self):
        self.junit_with_subject()
        junit_digest = baseline.sha256((self.root / "junit.xml").read_bytes())
        value = identity(environment={"runner": "github-hosted", "os": "linux-x86_64", "python": "3.12.3"},
                         workflow={"run_id": 7, "attempt": 1},
                         artifact={"id": 9, "digest": "sha256:" + "1" * 64})
        facts = write_json(Path(self.directory.name) / "facts.json", {
            "run_id": 7, "attempt": 1, "subject_sha": SUBJECT,
            "junit_sha256": junit_digest.removeprefix("sha256:"), "exit_code": 0,
        })
        record = write_json(Path(self.directory.name) / "artifact.json", {
            "schema_version": 1, "run_id": 8, "attempt": 1, "head_sha": SUBJECT,
            "artifact": {"id": 9, "digest": "sha256:" + "1" * 64},
            "files": {"junit.xml": junit_digest},
        })
        with self.assertRaisesRegex(ValueError, "run/attempt diverge"):
            self.report(value, facts=facts, artifact=record)

    def test_hosted_run_and_attempt_are_explicit_positive_integer_bindings(self):
        self.junit_with_subject(1, 2)
        digest = baseline.sha256((self.root / "junit.xml").read_bytes())
        value = identity(
            environment={"runner": "github-hosted", "os": "linux-x86_64", "python": "3.12.3"},
            workflow={"run_id": 1, "attempt": 2},
            artifact={"id": 9, "digest": "sha256:" + "1" * 64},
        )
        facts_value = {
            "run_id": 1, "attempt": 2, "subject_sha": SUBJECT,
            "junit_sha256": digest.removeprefix("sha256:"), "exit_code": 0,
        }
        artifact_value = {
            "schema_version": 1, "run_id": 1, "attempt": 2, "head_sha": SUBJECT,
            "artifact": value["artifact"], "files": {"junit.xml": digest},
        }
        facts_path = Path(self.directory.name) / "facts-attempt.json"
        artifact_path = Path(self.directory.name) / "artifact-attempt.json"
        facts = write_json(facts_path, facts_value)
        artifact = write_json(artifact_path, artifact_value)
        self.assertEqual(self.report(value, facts=facts, artifact=artifact)["binding"]["artifact"]["status"], "verified")

        for field, replacement in (
            ("run_id", None), ("run_id", True), ("run_id", 1.0),
            ("run_id", 0), ("run_id", 3), ("attempt", None),
            ("attempt", True), ("attempt", 2.0), ("attempt", 0), ("attempt", 1),
        ):
            with self.subTest(field=field, replacement=replacement, source="facts"):
                mutated = write_json(facts_path, {**facts_value, field: replacement})
                with self.assertRaisesRegex(ValueError, f"facts-identity-mismatch:.*{field}"):
                    self.report(value, facts=mutated, artifact=artifact)
            write_json(facts_path, facts_value)
            with self.subTest(field=field, replacement=replacement, source="artifact"):
                mutated = write_json(artifact_path, {**artifact_value, field: replacement})
                with self.assertRaisesRegex(ValueError, "artifact-record:.*(attempt|run_id)"):
                    self.report(value, facts=facts, artifact=mutated)
            write_json(artifact_path, artifact_value)
        for field in ("run_id", "attempt"):
            with self.subTest(field=field, source="missing facts"):
                mutated = dict(facts_value)
                del mutated[field]
                with self.assertRaisesRegex(ValueError, f"facts-identity-mismatch:.*{field}"):
                    self.report(value, facts=write_json(facts_path, mutated), artifact=artifact)
            write_json(facts_path, facts_value)
            with self.subTest(field=field, source="missing artifact"):
                mutated = dict(artifact_value)
                del mutated[field]
                with self.assertRaisesRegex(ValueError, "artifact-record:.*(attempt|run_id)"):
                    self.report(value, facts=facts, artifact=write_json(artifact_path, mutated))
            write_json(artifact_path, artifact_value)

        # Explicit historical attempt 1 is still valid. Its absent/Boolean alias
        # formerly passed the artifact's default-to-one and equality paths.
        self.junit_with_subject(1, 1)
        digest = baseline.sha256((self.root / "junit.xml").read_bytes())
        value["workflow"]["attempt"] = 1
        facts_value.update(attempt=1, junit_sha256=digest.removeprefix("sha256:"))
        artifact_value.update(attempt=1, files={"junit.xml": digest})
        write_json(facts_path, facts_value)
        write_json(artifact_path, artifact_value)
        self.assertEqual(self.report(value, facts=facts, artifact=artifact)["binding"]["artifact"]["status"], "verified")
        for mutation in ({k: v for k, v in artifact_value.items() if k != "attempt"},
                         {**artifact_value, "attempt": True}):
            with self.assertRaisesRegex(ValueError, "artifact-record:.*attempt"):
                self.report(value, facts=facts, artifact=write_json(artifact_path, mutation))


    def test_hosted_junit_requires_exact_attempt_per_suite_without_shadow(self):
        self.junit_with_subject(1, 2)
        original = (self.root / "junit.xml").read_text(encoding="utf-8")
        value = identity(environment={"runner": "github-hosted", "os": "linux-x86_64", "python": "3.12.3"},
                         workflow={"run_id": 1, "attempt": 2})
        def report_xml(raw):
            (self.root / "junit.xml").write_text(raw, encoding="utf-8")
            facts = write_json(Path(self.directory.name) / "facts-junit-run.json", {
                "run_id": 1, "attempt": 2, "subject_sha": SUBJECT,
                "junit_sha256": baseline.sha256(raw.encode()).removeprefix("sha256:"), "exit_code": 0,
            })
            return self.report(value, facts=facts)

        self.assertEqual(report_xml(original)["suite"]["junit_run_attempt"], "2")
        for nested in (True, False):
            document = ET.fromstring(original)
            direct = document.find("testsuite")
            # Keep aggregate counters consistent, so rejection is about the
            # unbound case location, not an incidental total mismatch.
            direct.set("tests", "4")
            parent = direct if nested else document
            if nested:
                parent = ET.SubElement(parent, "testsuite", tests="1")
            ET.SubElement(parent, "testcase", classname="tests.foreign", name="unbound", time="1")
            with self.subTest(nested=nested), self.assertRaisesRegex(ValueError, "junit-run-mismatch:.*fora"):
                report_xml(ET.tostring(document, encoding="unicode"))
        document = ET.fromstring(original)
        sibling = ET.fromstring(ET.tostring(document.find("testsuite")))
        for case in sibling.iter("testcase"):
            case.set("name", "sibling_" + case.get("name"))
        document.append(sibling)
        self.assertEqual(report_xml(ET.tostring(document, encoding="unicode"))["suite"]["cases"], 6)
        attempt_property = next(item for item in sibling.findall("properties/property") if item.get("name") == "skill.run_attempt")
        attempt_property.set("value", "1")
        with self.assertRaisesRegex(ValueError, "junit-run-mismatch"):
            report_xml(ET.tostring(document, encoding="unicode"))
        sibling.find("properties").remove(attempt_property)
        with self.assertRaisesRegex(ValueError, "junit-run-mismatch"):
            report_xml(ET.tostring(document, encoding="unicode"))
        for name, expected in (("skill.run_id", "1"), ("skill.run_attempt", "2")):
            property_xml = f'<property name="{name}" value="{expected}"/>'
            for replacement in ("", property_xml * 2, property_xml.replace(f'value="{expected}"', 'value="0"'),
                                property_xml.replace(f'value="{expected}"', 'value="01"'),
                                property_xml.replace(f'value="{expected}"', 'value="3"'),
                                property_xml.replace(f'value="{expected}"', 'value="٢"')):
                with self.subTest(name=name, replacement=replacement), self.assertRaisesRegex(ValueError, "junit-run-mismatch"):
                    report_xml(original.replace(property_xml, replacement))
            # The same name outside the suite's own properties is not evidence.
            with self.assertRaisesRegex(ValueError, "junit-run-mismatch"):
                report_xml(original.replace("</testsuites>", f"<properties>{property_xml}</properties></testsuites>"))
        for name, expected in (("skill.subject_sha", SUBJECT), ("skill.tree_sha", TREE)):
            property_xml = f'<property name="{name}" value="{expected}"/>'
            with self.assertRaisesRegex(ValueError, "junit-run-mismatch"):
                report_xml(original.replace(property_xml, ""))
            with self.assertRaisesRegex(ValueError, "junit-run-mismatch"):
                report_xml(original.replace("</testsuites>", f"<properties>{property_xml}</properties></testsuites>"))


class BaselineArtifactRecorderTest(unittest.TestCase):
    def fixture(self, root):
        xml = JUNIT.replace('time="4.0">', 'time="4.0"><properties>'
                            f'<property name="skill.subject_sha" value="{SUBJECT}"/>'
                            f'<property name="skill.tree_sha" value="{TREE}"/>'
                            '<property name="skill.run_id" value="1"/>'
                            '<property name="skill.run_attempt" value="2"/></properties>').encode()
        value = identity(repository=recorder.REPO, provenance="observed", environment={"runner": "github-hosted", "os": "linux", "python": "3.12.3"},
                         workflow={"run_id": 1, "attempt": 2})
        facts = {"run_id": 1, "attempt": 2, "subject_sha": SUBJECT, "tree_sha": TREE,
                 "junit_sha256": baseline.sha256(xml).removeprefix("sha256:"), "exit_code": 0, "command": value["command"]}
        return {"junit.xml": xml, "baseline.json": b"{}", "baseline.md": b"fixture",
                "baseline-facts.json": json.dumps(facts).encode(), "baseline-identity.json": json.dumps(value).encode()}

    def archive(self, files):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
            for name, content in files.items():
                archive.writestr(name, content)
        return buffer.getvalue()

    def metadata(self, raw):
        repo = {"id": 10, "full_name": recorder.REPO}
        run = {"id": 1, "run_attempt": 2, "head_sha": SUBJECT, "repository": repo,
               "head_repository": repo, "path": recorder.WORKFLOW_PATH,
               "event": "workflow_dispatch", "status": "completed", "conclusion": "success"}
        job = {"id": 3, "name": recorder.JOB_NAME, "run_id": 1, "run_attempt": 2,
               "head_sha": SUBJECT, "status": "completed", "conclusion": "success"}
        artifact = {"id": 9, "name": f"controller-baseline-1-2-{SUBJECT}", "expired": False,
                    "digest": baseline.sha256(raw), "size_in_bytes": len(raw),
                    "workflow_run": {"id": 1, "repository_id": 10, "head_repository_id": 10, "head_sha": SUBJECT}}
        return run, job, artifact

    def invoke(self, root, files, raw, metadata, *, run="1", attempt="2", error=None):
        for name, data in files.items():
            (root / name).write_bytes(data)
        zip_path = root / "original.zip"
        zip_path.write_bytes(raw)
        output = root / "artifact-record.json"
        output.write_bytes(b"previous record")
        identity_path = root / "baseline-identity.json"
        before = (identity_path.read_bytes(), output.read_bytes())
        api_run, job, artifact = metadata
        responses = {
            "actions/runs/1/attempts/2": api_run,
            "actions/runs/1/attempts/2/jobs?per_page=100": {"total_count": 1, "jobs": [job]},
            "actions/runs/1/artifacts?per_page=100": {"total_count": 1, "artifacts": [artifact]},
        }
        argv = ["record_baseline_artifact.py", "--run", run, "--attempt", attempt, "--zip", str(zip_path),
                "--dir", str(root), "--output", str(output)]
        with patch.object(recorder, "gh_api", side_effect=responses.__getitem__) as api, patch.object(sys, "argv", argv):
            if error is not None:
                with self.assertRaisesRegex(SystemExit, error):
                    recorder.main()
                self.assertEqual((identity_path.read_bytes(), output.read_bytes()), before)
            else:
                self.assertEqual(recorder.main(), 0)
                self.assertEqual([call.args[0] for call in api.call_args_list], list(responses))
                result = json.loads(output.read_bytes())
                self.assertEqual((result["run_id"], result["attempt"]), (1, 2))
                self.assertEqual(result["files"], {name: baseline.sha256(data) for name, data in files.items()})
                self.assertEqual(json.loads(identity_path.read_bytes())["artifact"], {"id": 9, "digest": artifact["digest"]})
        self.assertEqual(zip_path.read_bytes(), raw)

    def test_recorder_refuses_unbound_run_attempt_before_either_write(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            files = self.fixture(root)
            raw = self.archive(files)
            self.invoke(root, files, raw, self.metadata(raw))
            for field, replacement in (("id", None), ("id", True), ("id", 1.0), ("id", 0), ("id", 7),
                                       ("run_attempt", None), ("run_attempt", True), ("run_attempt", 2.0),
                                       ("run_attempt", 0), ("run_attempt", 1), ("run_attempt", "missing")):
                with self.subTest(source="api", field=field, replacement=replacement):
                    run, job, artifact = self.metadata(raw)
                    if replacement == "missing":
                        del run[field]
                    else:
                        run[field] = replacement
                    self.invoke(root, files, raw, (run, job, artifact), error="record-baseline-artifact:.*(run|ID)")
            for field, replacement in (("run_id", None), ("run_id", True), ("run_id", 1.0), ("run_id", 7),
                                       ("attempt", None), ("attempt", True), ("attempt", 2.0), ("attempt", 0),
                                       ("attempt", 1), ("attempt", "missing"), ("run_id", "missing")):
                with self.subTest(source="identity", field=field, replacement=replacement):
                    value = json.loads(files["baseline-identity.json"])
                    if replacement == "missing":
                        del value["workflow"][field]
                    else:
                        value["workflow"][field] = replacement
                    candidate = {**files, "baseline-identity.json": json.dumps(value).encode()}
                    mutated = self.archive(candidate)
                    self.invoke(root, candidate, mutated, self.metadata(mutated), error=".*(run|attempt)")
            self.invoke(root, files, raw, self.metadata(raw), run="0", error="run/attempt solicitado")

    def test_recorder_rejects_foreign_api_and_nonoriginal_or_unsafe_archive(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            files = self.fixture(root)
            raw = self.archive(files)
            for index, field, replacement in (
                (0, "path", ".github/workflows/other.yml"), (0, "event", "push"), (0, "conclusion", "failure"),
                (1, "run_attempt", 1), (1, "conclusion", "failure"),
                (2, "name", f"controller-baseline-1-1-{SUBJECT}"), (2, "expired", True),
                (2, "digest", "sha256:" + "f" * 64), (2, "size_in_bytes", len(raw) + 1),
            ):
                with self.subTest(field=field, index=index):
                    metadata = self.metadata(raw)
                    metadata[index][field] = replacement
                    self.invoke(root, files, raw, metadata, error="record-baseline-artifact:")
            # Same SHA, but different XML bytes and a correspondingly rehashed facts receipt.
            substitute = {**files, "junit.xml": files["junit.xml"].replace(b'value="2"', b'value="1"')}
            facts = json.loads(files["baseline-facts.json"])
            facts["junit_sha256"] = baseline.sha256(substitute["junit.xml"]).removeprefix("sha256:")
            substitute["baseline-facts.json"] = json.dumps(facts).encode()
            self.invoke(root, substitute, raw, self.metadata(raw), error="difere do membro original")
            substituted_zip = self.archive(substitute)
            self.invoke(root, substitute, substituted_zip, self.metadata(substituted_zip), error="junit-run-mismatch")
            for invalid in ({**files, "../escape": b"x"}, {**files, "extra.txt": b"x"}):
                unsafe = self.archive(invalid)
                self.invoke(root, files, unsafe, self.metadata(unsafe), error="ZIP deve conter exatamente")
            duplicate = io.BytesIO()
            with zipfile.ZipFile(duplicate, "w") as archive:
                for name, content in files.items():
                    archive.writestr(name, content)
                with self.assertWarns(UserWarning):
                    archive.writestr("junit.xml", files["junit.xml"])
            duplicate_raw = duplicate.getvalue()
            self.invoke(root, files, duplicate_raw, self.metadata(duplicate_raw), error="ZIP deve conter exatamente")
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                for name, content in files.items():
                    info = zipfile.ZipInfo(name)
                    if name == "junit.xml":
                        info.create_system = 3
                        info.external_attr = (stat.S_IFLNK | 0o777) << 16
                    archive.writestr(info, content)
            unsafe = buffer.getvalue()
            self.invoke(root, files, unsafe, self.metadata(unsafe), error="não regular")
            corrupt = raw.replace(b"fixture", b"fixturE", 1)
            self.assertNotEqual(corrupt, raw)
            self.invoke(root, files, corrupt, self.metadata(corrupt), error="CRC")


    def test_recorder_refuses_existing_hardlink_write_aliases(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            files = self.fixture(root)
            for name, data in files.items():
                (root / name).write_bytes(data)
            raw = self.archive(files)
            zip_path = root / "original.zip"
            zip_path.write_bytes(raw)
            identity_path = root / "baseline-identity.json"
            output = root / "artifact-record.json"
            alias = root / "baseline.md"
            output.hardlink_to(alias)
            argv = ["record_baseline_artifact.py", "--run", "1", "--attempt", "2", "--zip", str(zip_path),
                    "--dir", str(root), "--output", str(output)]
            with patch.object(recorder, "gh_api") as api, patch.object(sys, "argv", argv):
                with self.assertRaisesRegex(SystemExit, "saída não pode substituir"):
                    recorder.main()
                api.assert_not_called()
            self.assertEqual((output.read_bytes(), alias.read_bytes()), (files["baseline.md"],) * 2)
            self.assertTrue(output.samefile(alias))
            output.unlink()
            output.write_bytes(b"previous record")
            alias = root / "baseline.json"
            alias.unlink()
            alias.hardlink_to(identity_path)
            with patch.object(recorder, "gh_api") as api, patch.object(sys, "argv", argv):
                with self.assertRaisesRegex(SystemExit, "identidade não pode compartilhar inode"):
                    recorder.main()
                api.assert_not_called()
            self.assertEqual((identity_path.read_bytes(), alias.read_bytes()), (files["baseline-identity.json"],) * 2)
            self.assertTrue(identity_path.samefile(alias))
            self.assertEqual(output.read_bytes(), b"previous record")
            self.assertEqual(zip_path.read_bytes(), raw)
