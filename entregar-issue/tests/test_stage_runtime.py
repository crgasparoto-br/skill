from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts/stage_runtime.py"
CONTRACTS = ROOT / "contracts"


def controller_context(**overrides):
    payload = {
        "schema_version": 1,
        "contract_version": "2026-08-20.3",
        "controller_context_id": "context-0001",
        "controller_revision": 3,
        "controller_cycle": 2,
        "repository": "owner/repo",
        "issue": 246,
        "base_ref": "develop",
        "branch": "feat/246",
        "pull_request": 301,
        "identity": {"head_sha": "a" * 40, "base_sha": "b" * 40, "merge_preview_sha": None},
        "work_item_start_sha": "c" * 40,
        "context_fingerprints": {"sources": "sha256:" + "d" * 64},
        "checkpoint": {"last_terminal_stage": "hygiene", "freeze_sha": None, "material_dirty_since_freeze": False},
    }
    payload.update(overrides)
    return payload


def execution_plan(**overrides):
    payload = {
        "schema_version": 1,
        "contract_version": "2026-08-20.3",
        "controller_context_id": "context-0001",
        "controller_revision": 3,
        "controller_cycle": 2,
        "profile": {"name": "standard", "evidence_profile": "standard"},
        "plan_fingerprint": "sha256:" + "e" * 64,
        "required_gates": ["final-gate"],
        "stages": [{"stage": "implementation", "paths": ["src/app.py"]}],
    }
    payload.update(overrides)
    return payload


class StageRuntimeTests(unittest.TestCase):
    def run_cli(self, command, context, plan, extra=None, stage=None):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            (temp / "controller-context.json").write_text(json.dumps(context))
            (temp / "plan.json").write_text(json.dumps(plan))
            args = [sys.executable, str(CLI), command, "--controller-context", str(temp / "controller-context.json"), "--plan", str(temp / "plan.json"), "--contracts-dir", str(CONTRACTS), "--out", str(temp / "out.json")]
            if stage:
                args += ["--stage", stage]
            for name, payload in (extra or {}).items():
                (temp / f"{name}.json").write_text(json.dumps(payload))
                args += [f"--{name}", str(temp / f"{name}.json")]
            completed = subprocess.run(args, capture_output=True, text=True, check=False)
            output = json.loads((temp / "out.json").read_text()) if (temp / "out.json").exists() else None
            return completed, output

    def test_ready_context_for_gate_final(self):
        completed, output = self.run_cli("derive-context", controller_context(), execution_plan(), {"closure": {"requirements": []}, "saturation": {"families": []}}, stage="gate-final")
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(output["status"], "READY")
        self.assertEqual(output["stage"], "gate-final")
        self.assertEqual(output["identity"]["issue_number"], 246)
        self.assertEqual(output["identity"]["pull_request_number"], 301)
        self.assertIn("final-gate", output["gates"])
        self.assertEqual(output["required_sources"], ["closure", "saturation"])

    def test_divergent_plan_blocks(self):
        completed, output = self.run_cli("derive-context", controller_context(), execution_plan(controller_revision=2), {"closure": {"requirements": []}, "saturation": {}}, stage="gate-final")
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("controller_revision-diverges", output["reason"])
        self.assertEqual(output["next_action"], "reclassify-identity-and-refingerprint")

    def test_missing_required_source_is_unknown(self):
        completed, output = self.run_cli("derive-context", controller_context(), execution_plan(), {"closure": {"requirements": []}}, stage="6")
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "UNKNOWN")
        self.assertIn("missing-required-source:saturation", output["reason"])

    def test_derivation_is_deterministic(self):
        extra = {"closure": {"requirements": [{"id": "R1", "status": "passed"}]}, "saturation": {"families": ["authorization"]}}
        _, first = self.run_cli("derive-context", controller_context(), execution_plan(), extra, stage="gate-final")
        _, second = self.run_cli("derive-context", controller_context(), execution_plan(), extra, stage="gate-final")
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))

    def test_emit_result_blocks_when_requirement_open(self):
        closure = {"requirements": [{"id": "R1", "status": "passed"}, {"id": "R2", "status": "pending"}]}
        _completed, output = self.run_cli("emit-result", controller_context(), execution_plan(), {"closure": closure, "saturation": {}, "handoff": {"terminal_handoff": "READY"}}, stage="gate-final")
        self.assertEqual(output["state"], "bloqueado-por-impedimento-real")
        self.assertFalse(output["libera_auditoria"])
        self.assertEqual(output["requirements"]["open"], 1)

    def test_emit_result_releases_only_with_terminal_handoff(self):
        closure = {"requirements": [{"id": "R1", "status": "passed"}]}
        _, output = self.run_cli("emit-result", controller_context(), execution_plan(), {"closure": closure, "saturation": {}, "handoff": {"terminal_handoff": "READY", "audit_transport": "certified-handoff"}}, stage="remote")
        self.assertEqual(output["state"], "aprovado-internamente-pendente-auditoria-independente")
        self.assertTrue(output["libera_auditoria"])
        self.assertEqual(output["next_gate"], "auditar-issue-independent")

    def test_emit_result_does_not_release_without_handoff(self):
        closure = {"requirements": [{"id": "R1", "status": "passed"}]}
        _, output = self.run_cli("emit-result", controller_context(), execution_plan(), {"closure": closure, "saturation": {}, "handoff": {}}, stage="remote")
        self.assertFalse(output["libera_auditoria"])
        self.assertEqual(output["next_gate"], "terminal-handoff")

    def test_unknown_stage_is_rejected(self):
        completed, output = self.run_cli("derive-context", controller_context(), execution_plan(), {}, stage="does-not-exist")
        self.assertEqual(completed.returncode, 2)
        self.assertIsNone(output)


if __name__ == "__main__":
    unittest.main()
