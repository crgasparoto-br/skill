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
    def run_preflight(self, stage, evidence=None):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            args = [sys.executable, str(PREFLIGHT), "--stage", stage, "--capabilities", str(CAPABILITIES), "--out", str(temp / "out.json")]
            if evidence is not None:
                (temp / "evidence.json").write_text(json.dumps(evidence))
                args += ["--evidence", str(temp / "evidence.json")]
            completed = subprocess.run(args, capture_output=True, text=True, check=False)
            output = json.loads((temp / "out.json").read_text()) if (temp / "out.json").exists() else None
            return completed, output

    def test_all_pass_is_ready(self):
        evidence = {"capabilities": {"repository-read": {"state": "PASS", "evidence": "git status"}, "issue-read": {"state": "PASS", "evidence": "issue lida"}, "immutable-identity": {"state": "PASS", "evidence": "sha reconferido"}}}
        completed, output = self.run_preflight("0", evidence)
        self.assertEqual(completed.returncode, 0, completed.stdout)
        self.assertEqual(output["status"], "READY")
        states = {item["capability"]: item["state"] for item in output["results"]}
        self.assertEqual(set(states.values()), {"PASS"})

    def test_missing_block_capability_fails(self):
        evidence = {"capabilities": {"repository-read": {"state": "PASS"}}}
        completed, output = self.run_preflight("0", evidence)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        states = {item["capability"]: item["state"] for item in output["results"]}
        self.assertEqual(states["issue-read"], "FAIL")
        self.assertEqual(states["immutable-identity"], "FAIL")

    def test_unknown_capability_degrades_to_unknown(self):
        evidence = {"capabilities": {"repository-write": {"state": "PASS"}, "immutable-identity": {"state": "PASS"}}}
        completed, output = self.run_preflight("remote", evidence)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "UNKNOWN")
        ci = next(item for item in output["results"] if item["capability"] == "ci-read")
        self.assertEqual(ci["state"], "UNKNOWN")
        self.assertEqual(ci["fallback"], "return-unknown")

    def test_fail_blocks_and_keeps_declared_fallback(self):
        evidence = {"capabilities": {"repository-read": {"state": "PASS"}, "repository-write": {"state": "FAIL", "impact": "sem push"}, "evidence-execution": {"state": "PASS"}, "test-execution": {"state": "PASS"}}}
        completed, output = self.run_preflight("3", evidence)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        write = next(item for item in output["results"] if item["capability"] == "repository-write")
        self.assertEqual(write["fallback"], "return-plan-only")

    def test_unknown_stage_is_rejected(self):
        completed, output = self.run_preflight("99", {})
        self.assertEqual(completed.returncode, 2)
        self.assertIsNone(output)


class ClassifyFailureTests(unittest.TestCase):
    def run_classify(self, failure, attempt=1, deadline=120, elapsed=0):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            (temp / "failure.json").write_text(json.dumps(failure))
            completed = subprocess.run([sys.executable, str(CLASSIFY), "--failure", str(temp / "failure.json"), "--attempt", str(attempt), "--deadline", str(deadline), "--elapsed", str(elapsed), "--out", str(temp / "out.json")], capture_output=True, text=True, check=False)
            output = json.loads((temp / "out.json").read_text()) if (temp / "out.json").exists() else None
            return completed, output

    def test_rate_limit_respects_retry_after(self):
        _, output = self.run_classify({"kind": "server-error", "http_status": 429, "retry_after": 7})
        self.assertEqual(output["class"], "rate-limited")
        self.assertTrue(output["retryable"])
        self.assertGreaterEqual(output["next_delay_seconds"], 7)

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

    def test_deadline_exhaustion_blocks(self):
        _, output = self.run_classify({"http_status": 503}, attempt=1, deadline=30, elapsed=30)
        self.assertFalse(output["retryable"])
        self.assertEqual(output["deadline_left"], 0)

    def test_jitter_is_deterministic(self):
        _, first = self.run_classify({"http_status": 503, "message": "upstream"})
        _, second = self.run_classify({"http_status": 503, "message": "upstream"})
        self.assertEqual(first["next_delay_seconds"], second["next_delay_seconds"])

    def test_unknown_failure_blocks(self):
        _, output = self.run_classify({"message": "algo estranho"})
        self.assertEqual(output["class"], "unknown")
        self.assertEqual(output["action"], "block")


if __name__ == "__main__":
    unittest.main()
