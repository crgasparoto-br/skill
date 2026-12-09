from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = ROOT.parent
PREFLIGHT = ROOT / "scripts/preflight_capabilities.py"
CLASSIFY = ROOT / "scripts/classify_failure.py"
CAPABILITIES = SKILL_ROOT / "config/capabilities.json"


class PreflightCapabilitiesTests(unittest.TestCase):
    def run_preflight(self, stage, evidence=None, plan=None, identity=None, adapter=None):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            args = [sys.executable, str(PREFLIGHT), "--stage", stage, "--capabilities", str(CAPABILITIES), "--out", str(temp / "out.json")]
            if evidence is not None:
                (temp / "evidence.json").write_text(json.dumps(evidence))
                args += ["--evidence", str(temp / "evidence.json")]
            if plan is not None:
                (temp / "plan.json").write_text(json.dumps(plan))
                args += ["--plan", str(temp / "plan.json")]
            if identity is not None:
                (temp / "identity.json").write_text(json.dumps(identity))
                args += ["--identity", str(temp / "identity.json")]
            if adapter is not None:
                args += ["--adapter", adapter]
            completed = subprocess.run(args, capture_output=True, text=True, check=False)
            output = json.loads((temp / "out.json").read_text()) if (temp / "out.json").exists() else None
            return completed, output

    def test_capabilities_schema_keeps_v1_records_without_stages_valid(self):
        import jsonschema
        schema = json.loads((SKILL_ROOT / "schemas/capabilities.schema.json").read_text())
        legacy = {"schema_version": 1, "system": "skill-capabilities", "capabilities": {"repository-read": {"description": "leitura do repositorio", "missing_state": "BLOCK", "fallback": "return-unknown"}}}
        jsonschema.Draft202012Validator(schema).validate(legacy)
        jsonschema.Draft202012Validator(schema).validate(json.loads(CAPABILITIES.read_text()))
        unsupported = dict(legacy, schema_version=2)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.Draft202012Validator(schema).validate(unsupported)

    def test_pass_without_evidence_is_unknown(self):
        evidence = {"capabilities": {"repository-read": {"state": "PASS"}, "issue-read": {"state": "PASS", "evidence": "issue lida"}, "immutable-identity": {"state": "PASS", "evidence": "sha reconferido"}}}
        completed, output = self.run_preflight("0", evidence)
        self.assertEqual(completed.returncode, 1, completed.stdout)
        self.assertEqual(output["status"], "UNKNOWN")
        row = next(item for item in output["results"] if item["capability"] == "repository-read")
        self.assertEqual((row["state"], row["impact"]), ("UNKNOWN", "pass-without-proof"))

    def test_all_pass_is_ready(self):
        evidence = {"capabilities": {"repository-read": {"state": "PASS", "evidence": "git status"}, "issue-read": {"state": "PASS", "evidence": "issue lida"}, "immutable-identity": {"state": "PASS", "evidence": "sha reconferido"}}}
        completed, output = self.run_preflight("0", evidence)
        self.assertEqual(completed.returncode, 0, completed.stdout)
        self.assertEqual(output["status"], "READY")
        self.assertEqual(output["stage"], "preflight")
        states = {item["capability"]: item["state"] for item in output["results"]}
        self.assertEqual(set(states.values()), {"PASS"})

    def test_missing_block_capability_fails(self):
        evidence = {"capabilities": {"repository-read": {"state": "PASS", "evidence": "observed"}}}
        completed, output = self.run_preflight("0", evidence)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        states = {item["capability"]: item["state"] for item in output["results"]}
        self.assertEqual(states["issue-read"], "FAIL")
        self.assertEqual(states["immutable-identity"], "FAIL")

    def test_unknown_capability_degrades_to_unknown(self):
        evidence = {"capabilities": {"repository-write": {"state": "PASS", "evidence": "observed"}, "immutable-identity": {"state": "PASS", "evidence": "observed"}}}
        completed, output = self.run_preflight("remote", evidence)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "UNKNOWN")
        ci = next(item for item in output["results"] if item["capability"] == "ci-read")
        self.assertEqual(ci["state"], "UNKNOWN")
        self.assertEqual(ci["fallback"], "return-unknown")

    def test_fail_blocks_and_keeps_declared_fallback(self):
        evidence = {"capabilities": {"repository-read": {"state": "PASS", "evidence": "observed"}, "repository-write": {"state": "FAIL", "impact": "sem push"}, "evidence-execution": {"state": "PASS", "evidence": "observed"}, "test-execution": {"state": "PASS", "evidence": "observed"}}}
        completed, output = self.run_preflight("3", evidence)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        write = next(item for item in output["results"] if item["capability"] == "repository-write")
        self.assertEqual(write["fallback"], "return-plan-only")

    def test_skip_without_proof_is_unknown(self):
        evidence = {"capabilities": {name: {"state": "SKIP"} for name in ("repository-read", "issue-read", "immutable-identity")}}
        completed, output = self.run_preflight("0", evidence)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "UNKNOWN")
        self.assertEqual({item["state"] for item in output["results"]}, {"UNKNOWN"})
        self.assertEqual({item["impact"] for item in output["results"]}, {"skip-without-proof"})

    def test_skip_of_required_capability_is_unknown_even_with_proof(self):
        evidence = {"capabilities": {"repository-read": {"state": "PASS", "evidence": "observed"}, "visual-validation": {"state": "SKIP", "justification": "capacidade opcional nao exigida pela etapa", "evidence": "plano sem impacto visual"}}}
        plan = {"schema_version": 1, "capabilities": ["visual-validation"], "stages": []}
        completed, output = self.run_preflight("5", evidence, plan=plan)
        self.assertEqual(completed.returncode, 1, completed.stdout)
        self.assertEqual(output["status"], "UNKNOWN")
        row = next(item for item in output["results"] if item["capability"] == "visual-validation")
        self.assertEqual((row["state"], row["impact"]), ("UNKNOWN", "skip-not-allowed"))

    def test_skip_of_mandatory_capability_is_unknown(self):
        evidence = {"capabilities": {"repository-read": {"state": "SKIP", "justification": "capacidade nao exigida pela etapa", "evidence": "sem checkout"}, "issue-read": {"state": "PASS", "evidence": "observed"}, "immutable-identity": {"state": "PASS", "evidence": "observed"}}}
        completed, output = self.run_preflight("0", evidence)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "UNKNOWN")
        read = next(item for item in output["results"] if item["capability"] == "repository-read")
        self.assertEqual(read["state"], "UNKNOWN")
        self.assertEqual(read["impact"], "skip-not-allowed")

    def test_connector_only_adapter_requires_remote_reads(self):
        evidence = {"capabilities": {"repository-read": {"state": "PASS", "evidence": "observed"}, "issue-read": {"state": "PASS", "evidence": "observed"}}}
        completed, output = self.run_preflight("1", evidence, adapter="connector-only")
        self.assertEqual(completed.returncode, 0, completed.stdout)
        self.assertEqual(output["required"], ["issue-read", "repository-read"])
        denied = {"capabilities": {"repository-read": {"state": "PASS", "evidence": "observed"}, "issue-read": {"state": "FAIL", "impact": "permission denied"}}}
        completed, output = self.run_preflight("1", denied, adapter="connector-only")
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")

    def test_plan_declares_additional_capabilities(self):
        plan = {"schema_version": 1, "capabilities": ["visual-validation"], "stages": [{"stage": "hygiene", "capabilities": ["browser-check"]}]}
        evidence = {"capabilities": {"evidence-execution": {"state": "PASS", "evidence": "observed"}, "test-execution": {"state": "PASS", "evidence": "observed"}, "visual-validation": {"state": "PASS", "evidence": "observed"}}}
        completed, output = self.run_preflight("4", evidence, plan=plan)
        self.assertEqual(completed.returncode, 2, completed.stdout)
        self.assertIn("browser-check", completed.stdout)
        plan["stages"][0]["capabilities"] = ["visual-validation"]
        completed, output = self.run_preflight("4", evidence, plan=plan)
        self.assertEqual(completed.returncode, 0, completed.stdout)
        self.assertIn("visual-validation", output["required"])

    def test_remote_identity_adds_ci_read(self):
        evidence = {"capabilities": {"repository-read": {"state": "PASS", "evidence": "observed"}, "issue-read": {"state": "PASS", "evidence": "observed"}, "ci-read": {"state": "PASS", "evidence": "observed"}}}
        completed, output = self.run_preflight("1", evidence, identity={"pull_request": 301})
        self.assertEqual(completed.returncode, 0, completed.stdout)
        self.assertIn("ci-read", output["required"])

    def test_adapter_adds_capabilities(self):
        evidence = {"capabilities": {"repository-read": {"state": "PASS", "evidence": "observed"}, "immutable-identity": {"state": "PASS", "evidence": "observed"}, "evidence-execution": {"state": "PASS", "evidence": "observed"}}}
        completed, output = self.run_preflight("2", evidence, adapter="artifact-bundle")
        self.assertEqual(completed.returncode, 0, completed.stdout)
        self.assertIn("evidence-execution", output["required"])

    def test_unknown_stage_is_rejected(self):
        completed, output = self.run_preflight("99", {})
        self.assertEqual(completed.returncode, 2)
        self.assertIsNone(output)


class ClassifyFailureTests(unittest.TestCase):
    def run_classify(self, failure, attempt=1, deadline=120, elapsed=0, owner="entregar-issue", owner_attempt=None, max_attempts=None):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            (temp / "failure.json").write_text(json.dumps(failure))
            args = [sys.executable, str(CLASSIFY), "--failure", str(temp / "failure.json"), "--attempt", str(attempt), "--owner", owner, "--deadline", str(deadline), "--elapsed", str(elapsed), "--out", str(temp / "out.json")]
            if owner_attempt is not None:
                args += ["--owner-attempt", str(owner_attempt)]
            if max_attempts is not None:
                args += ["--max-attempts", str(max_attempts)]
            completed = subprocess.run(args, capture_output=True, text=True, check=False)
            output = json.loads((temp / "out.json").read_text()) if (temp / "out.json").exists() else None
            return completed, output

    def test_rate_limit_respects_retry_after(self):
        _, output = self.run_classify({"kind": "server-error", "http_status": 429, "retry_after": 7})
        self.assertEqual(output["class"], "rate-limited")
        self.assertTrue(output["retryable"])
        self.assertGreaterEqual(output["next_delay_seconds"], 7)

    def test_retry_after_outside_deadline_is_blocked(self):
        for retry_after in (60, 30, 29.1):
            with self.subTest(retry_after=retry_after):
                _, output = self.run_classify({"http_status": 429, "retry_after": retry_after}, deadline=40, elapsed=10)
                self.assertFalse(output["retryable"])
                self.assertEqual(output["action"], "block")
                self.assertEqual(output["reason"], "retry-after-exceeds-deadline")
                self.assertEqual(output["next_delay_seconds"], 0)

    def test_retry_after_inside_deadline_is_not_truncated(self):
        _, output = self.run_classify({"http_status": 429, "retry_after": 7.1}, deadline=10)
        self.assertTrue(output["retryable"])
        self.assertGreaterEqual(output["next_delay_seconds"], 8)
        self.assertLess(output["next_delay_seconds"], 10)

    def test_invalid_retry_after_does_not_authorize_early_retry(self):
        _, output = self.run_classify({"http_status": 429, "retry_after": "unknown"}, deadline=30)
        self.assertFalse(output["retryable"])
        self.assertEqual(output["reason"], "retry-after-invalid")

    def test_permission_is_terminal(self):
        _, output = self.run_classify({"http_status": 403})
        self.assertEqual(output["class"], "permission")
        self.assertFalse(output["retryable"])
        self.assertEqual(output["action"], "block")

    def test_uncertain_write_requires_reconciliation(self):
        _, output = self.run_classify({"kind": "timeout", "write_started": True})
        self.assertEqual(output["class"], "uncertain-write")
        self.assertFalse(output["retryable"])
        self.assertEqual(output["action"], "reconcile")

    def test_ci_failure_is_not_infrastructure(self):
        _, output = self.run_classify({"kind": "test-failure"})
        self.assertEqual(output["class"], "delivery-failure")
        self.assertEqual(output["action"], "remediate")

    def test_retry_budget_is_bounded(self):
        _, output = self.run_classify({"kind": "connection-reset"}, attempt=3)
        self.assertFalse(output["retryable"])
        self.assertEqual(output["action"], "block")
        self.assertEqual(output["reason"], "retry-budget-or-deadline-exhausted")

    def test_owner_budget_bounds_retry(self):
        _, output = self.run_classify({"kind": "connection-reset"}, attempt=1, owner="corrigir-ci", owner_attempt=3)
        self.assertFalse(output["retryable"])
        self.assertEqual(output["owner"], "corrigir-ci")
        self.assertEqual(output["owner_attempts_left"], 0)

    def test_deadline_exhaustion_blocks(self):
        _, output = self.run_classify({"http_status": 503}, attempt=1, deadline=30, elapsed=30)
        self.assertFalse(output["retryable"])
        self.assertEqual(output["deadline_left"], 0)

    def test_jitter_is_deterministic(self):
        _, first = self.run_classify({"http_status": 503, "message": "upstream"})
        _, second = self.run_classify({"http_status": 503, "message": "upstream"})
        self.assertEqual(first["next_delay_seconds"], second["next_delay_seconds"])

    def test_retry_delay_has_floor(self):
        _, output = self.run_classify({"kind": "connection-reset", "message": "upstream"}, deadline=60)
        self.assertTrue(output["retryable"])
        self.assertGreaterEqual(output["next_delay_seconds"], 1)

    def test_conflict_is_concurrency_drift(self):
        _, output = self.run_classify({"http_status": 409})
        self.assertEqual(output["class"], "concurrency-drift")
        self.assertEqual(output["action"], "reconcile")

    def test_drift_kind_is_concurrency_drift(self):
        _, output = self.run_classify({"kind": "stale-identity"})
        self.assertEqual(output["class"], "concurrency-drift")

    def test_missing_evidence_is_invalid(self):
        _, output = self.run_classify({"kind": "evidence-missing"})
        self.assertEqual(output["class"], "evidence-invalid")
        self.assertEqual(output["action"], "recollect-evidence")

    def test_runtime_interruption_resumes_checkpoint(self):
        _, output = self.run_classify({"kind": "interrupted-by-runtime"})
        self.assertEqual(output["class"], "runtime-interrupted")
        self.assertFalse(output["retryable"])
        self.assertEqual(output["action"], "resume-from-checkpoint")

    def test_unknown_failure_blocks(self):
        _, output = self.run_classify({"message": "algo estranho"})
        self.assertEqual(output["class"], "unknown")
        self.assertEqual(output["action"], "block")

    def test_retry_budget_comes_from_baseline(self):
        _, output = self.run_classify({"kind": "connection-reset"}, attempt=1)
        self.assertEqual(output["budget_limit"], 6)
        self.assertEqual(output["max_attempts"], 3)

    def test_max_attempts_above_budget_blocks(self):
        completed, output = self.run_classify({"kind": "connection-reset"}, attempt=1, max_attempts=7)
        self.assertEqual(completed.returncode, 2)
        self.assertIsNone(output)
        self.assertIn("retry-attempts budget (6)", completed.stdout)

    def test_uncertain_write_points_to_reconciliation(self):
        _, output = self.run_classify({"kind": "timeout", "write_started": True})
        self.assertEqual(output["class"], "uncertain-write")
        self.assertEqual(output["action"], "reconcile")
        self.assertEqual(output["reconcile_with"], "scripts/reconcile_write.py")


class ReconcileWriteTests(unittest.TestCase):
    def run_reconcile(self, operation, expected, observed):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            (temp / "expected.json").write_text(json.dumps(expected))
            (temp / "observed.json").write_text(json.dumps(observed))
            completed = subprocess.run([
                sys.executable, str(ROOT / "scripts/reconcile_write.py"),
                "--operation", operation, "--expected", str(temp / "expected.json"),
                "--observed", str(temp / "observed.json"), "--out", str(temp / "out.json"),
            ], capture_output=True, text=True, check=False)
            output = json.loads((temp / "out.json").read_text()) if (temp / "out.json").exists() else None
            return completed, output

    def test_matching_commit_identity_is_applied(self):
        expected = {"repository": "owner/repo", "ref": "refs/heads/work",
                    "head_sha": "a" * 40, "tree_sha": "c" * 40}
        completed, output = self.run_reconcile("commit", expected, expected)
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(output["status"], "applied")
        self.assertFalse(output["retry_allowed"])

    def test_divergent_complete_commit_is_ambiguous_without_retry(self):
        expected = {"repository": "owner/repo", "ref": "refs/heads/work",
                    "head_sha": "a" * 40, "tree_sha": "c" * 40}
        observed = dict(expected, head_sha="b" * 40, tree_sha="d" * 40)
        completed, output = self.run_reconcile("commit", expected, observed)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "ambiguous")
        self.assertFalse(output["retry_allowed"])
        self.assertEqual(output["action"], "block")

    def test_unobserved_state_is_ambiguous(self):
        completed, output = self.run_reconcile("comment", {"marker": "solverit-review"}, {})
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "ambiguous")
        self.assertFalse(output["retry_allowed"])
        self.assertEqual(output["action"], "block")


if __name__ == "__main__":
    unittest.main()
