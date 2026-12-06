from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts/controller_cli.py"
PLAN = ROOT / "scripts/plan_execution.py"

class ControllerContextTests(unittest.TestCase):
    def test_telemetry_does_not_invalidate_semantic_revision(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "controller-context.json"
            subprocess.run([sys.executable, str(CLI), "init-context", "--repository", "owner/repo", "--repository-path", str(temp), "--issue", "1", "--base-ref", "main", "--branch", "issue-1", "--last-terminal-stage", "hygiene", "--out", str(out)], check=True)
            initial = json.loads(out.read_text())
            self.assertEqual(initial["controller_revision"], 1)

            subprocess.run([sys.executable, str(CLI), "record-metric", "--context", str(out), "--metric", "subskill_calls"], check=True)
            after_metric = json.loads(out.read_text())
            self.assertEqual(after_metric["metrics"]["subskill_calls"], 1)
            self.assertEqual(after_metric["controller_revision"], 1)

            subprocess.run([sys.executable, str(CLI), "refresh-context", "--context", str(out), "--branch", "issue-1"], check=True)
            after_noop = json.loads(out.read_text())
            self.assertEqual(after_noop["controller_revision"], 1)

            manifest = temp / "source-manifest.json"
            manifest.write_text(json.dumps({"sources": [{"path": "README.md", "sha256": "a" * 64}]}))
            subprocess.run([sys.executable, str(CLI), "refresh-context", "--context", str(out), "--source-manifest-file", str(manifest)], check=True)
            after_refresh = json.loads(out.read_text())
            self.assertEqual(after_refresh["controller_revision"], 2)

            subprocess.run([sys.executable, str(CLI), "refresh-context", "--context", str(out), "--source-manifest-file", str(manifest)], check=True)
            after_repeated_refresh = json.loads(out.read_text())
            self.assertEqual(after_repeated_refresh["controller_revision"], 2)

            subprocess.run([sys.executable, str(CLI), "advance-cycle", "--context", str(out)], check=True)
            payload = json.loads(out.read_text())
            self.assertEqual(payload["contract_version"], "2026-08-20.3")
            self.assertEqual(payload["controller_cycle"], 2)
            self.assertEqual(payload["controller_revision"], 3)

    def test_identity_observation_does_not_increment_revision(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "controller-context.json"
            subprocess.run([
                sys.executable, str(CLI), "init-context",
                "--repository", "owner/repo", "--repository-path", str(temp),
                "--issue", "2", "--base-ref", "main", "--branch", "issue-2",
                "--head-sha", "a" * 40, "--base-sha", "b" * 40,
                "--merge-preview-sha", "c" * 40, "--out", str(out),
            ], check=True)
            initial = json.loads(out.read_text())

            identity = temp / "identity.json"
            identity.write_text(json.dumps({
                "head_sha": "a" * 40,
                "base_sha": "b" * 40,
                "merge_preview_sha": "c" * 40,
                "observed_at": "2026-08-05T12:00:00Z",
            }))
            completed = subprocess.run([
                sys.executable, str(CLI), "refresh-context", "--context", str(out),
                "--identity-file", str(identity),
            ], check=True, capture_output=True, text=True)
            observed = json.loads(out.read_text())

            self.assertIn("context-observed", completed.stdout)
            self.assertEqual(observed["controller_revision"], initial["controller_revision"])
            self.assertEqual(observed["identity"]["captured_at"], initial["identity"]["captured_at"])
            self.assertEqual(observed["identity"]["observed_at"], "2026-08-05T12:00:00Z")

    def test_refresh_can_batch_metrics_without_semantic_revision(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "controller-context.json"
            subprocess.run([
                sys.executable, str(CLI), "init-context",
                "--repository", "owner/repo", "--repository-path", str(temp),
                "--issue", "3", "--base-ref", "main", "--branch", "issue-3",
                "--out", str(out),
            ], check=True)
            subprocess.run([
                sys.executable, str(CLI), "refresh-context", "--context", str(out),
                "--metric", "subskill_calls=2", "--metric", "reused_stages=3",
            ], check=True)
            payload = json.loads(out.read_text())
            self.assertEqual(payload["controller_revision"], 1)
            self.assertEqual(payload["metrics"]["subskill_calls"], 2)
            self.assertEqual(payload["metrics"]["reused_stages"], 3)

    def test_context_emits_and_refreshes_checkpoint(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "controller-context.json"
            subprocess.run([
                sys.executable, str(CLI), "init-context",
                "--repository", "owner/repo", "--repository-path", str(temp),
                "--issue", "4", "--base-ref", "main", "--branch", "issue-4", "--head-sha", "d" * 40,
                "--last-terminal-stage", "hygiene", "--out", str(out),
            ], check=True)
            initial = json.loads(out.read_text())
            self.assertEqual(initial["checkpoint"], {"last_terminal_stage": "hygiene", "freeze_sha": None, "material_dirty_since_freeze": False})
            subprocess.run([
                sys.executable, str(CLI), "refresh-context", "--context", str(out),
                "--last-terminal-stage", "gate-final", "--freeze-sha", "d" * 40,
                "--material-dirty-since-freeze",
            ], check=True)
            refreshed = json.loads(out.read_text())
            self.assertEqual(refreshed["checkpoint"]["last_terminal_stage"], "gate-final")
            self.assertEqual(refreshed["checkpoint"]["freeze_sha"], "d" * 40)
            self.assertTrue(refreshed["checkpoint"]["material_dirty_since_freeze"])
            self.assertGreater(refreshed["controller_revision"], initial["controller_revision"])

    def test_advance_cycle_requires_checkpoint(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "controller-context.json"
            subprocess.run([
                sys.executable, str(CLI), "init-context",
                "--repository", "owner/repo", "--repository-path", str(temp),
                "--issue", "5", "--base-ref", "main", "--branch", "issue-5", "--head-sha", "d" * 40,
                "--out", str(out),
            ], check=True)
            mismatched = subprocess.run([
                sys.executable, str(CLI), "refresh-context", "--context", str(out),
                "--last-terminal-stage", "gate-final", "--freeze-sha", "e" * 40,
            ], capture_output=True, text=True, check=False)
            self.assertNotEqual(mismatched.returncode, 0)
            self.assertIn("head_sha", mismatched.stderr)
            completed = subprocess.run([sys.executable, str(CLI), "advance-cycle", "--context", str(out)], capture_output=True, text=True, check=False)
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("last_terminal_stage", completed.stderr)

    def test_cycle_limit_respects_flow_cycles_budget(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "controller-context.json"
            base = [sys.executable, str(CLI), "init-context", "--repository", "owner/repo", "--repository-path", str(temp), "--issue", "6", "--base-ref", "main", "--branch", "issue-6", "--out", str(out)]
            subprocess.run([*base, "--controller-cycle-limit", "10"], check=True)
            self.assertEqual(json.loads(out.read_text())["controller_cycle_limit"], 10)
            completed = subprocess.run([*base, "--controller-cycle-limit", "11"], capture_output=True, text=True, check=False)
            self.assertNotEqual(completed.returncode, 0)

    def test_plan_execution_blocks_context_over_cycle_limit(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "controller-context.json"
            subprocess.run([
                sys.executable, str(CLI), "init-context",
                "--repository", "owner/repo", "--repository-path", str(temp),
                "--issue", "7", "--base-ref", "main", "--branch", "issue-7", "--out", str(out),
            ], check=True)
            payload = json.loads(out.read_text())
            payload["controller_cycle_limit"] = 12
            out.write_text(json.dumps(payload))
            changed = temp / "changed.json"
            changed.write_text("[]")
            completed = subprocess.run([
                sys.executable, str(PLAN), "--controller-context", str(out),
                "--changed-files", str(changed), "--out", str(temp / "plan.json"),
            ], capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, 2)
            self.assertIn("BLOCK", completed.stdout)

if __name__ == "__main__":
    unittest.main()
