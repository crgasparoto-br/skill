from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts/stage_runtime.py"
CONTRACTS = ROOT / "contracts"
CAPABILITIES = ROOT.parent / "config/capabilities.json"


def plan_digest(plan):
    stable = {key: value for key, value in plan.items() if key not in ("plan_fingerprint", "generated_at")}
    return hashlib.sha256(json.dumps(stable, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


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
        "context_fingerprints": {},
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
        "repository": "owner/repo",
        "issue": 246,
        "pull_request": 301,
        "branch": "feat/246",
        "base_ref": "develop",
        "profile": {"name": "standard", "evidence_profile": "standard"},
        "required_gates": ["final-gate"],
        "stages": [{"stage": "implementation", "paths": ["src/app.py"]}],
    }
    payload.update(overrides)
    payload["plan_fingerprint"] = "sha256:" + plan_digest(payload)
    return payload


def preflight_ready(stage):
    config = json.loads(CAPABILITIES.read_text())
    required = sorted(set(config["stages"][stage]) | {"ci-read", "repository-read", "issue-read"})
    evidence = {"capabilities": {name: {"state": "PASS", "evidence": "observed"} for name in required}}
    with tempfile.TemporaryDirectory() as raw_temp:
        out = Path(raw_temp) / "preflight.json"
        (Path(raw_temp) / "evidence.json").write_text(json.dumps(evidence))
        (Path(raw_temp) / "identity.json").write_text(json.dumps({"pull_request": controller_context()["pull_request"]}))
        completed = subprocess.run([sys.executable, str(ROOT / "scripts/preflight_capabilities.py"), "--stage", stage, "--capabilities", str(CAPABILITIES), "--identity", str(Path(raw_temp) / "identity.json"), "--adapter", "connector-only", "--evidence", str(Path(raw_temp) / "evidence.json"), "--out", str(out)], capture_output=True, text=True, check=False)
        assert completed.returncode == 0, completed.stdout + completed.stderr
        return json.loads(out.read_text())


class StageRuntimeTests(unittest.TestCase):
    def run_cli(self, command, context, plan, extra=None, stage=None, preflight=None):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            (temp / "controller-context.json").write_text(json.dumps(context))
            (temp / "plan.json").write_text(json.dumps(plan))
            args = [sys.executable, str(CLI), command, "--preflight-adapter", "connector-only", "--controller-context", str(temp / "controller-context.json"), "--plan", str(temp / "plan.json"), "--contracts-dir", str(CONTRACTS), "--out", str(temp / "out.json")]
            if stage:
                args += ["--stage", stage]
            for name, payload in (extra or {}).items():
                (temp / f"{name}.json").write_text(json.dumps(payload))
                args += [f"--{name}", str(temp / f"{name}.json")]
            if preflight is not None:
                (temp / "preflight.json").write_text(json.dumps(preflight))
                args += ["--capability-preflight", str(temp / "preflight.json")]
            completed = subprocess.run(args, capture_output=True, text=True, check=False)
            output = json.loads((temp / "out.json").read_text()) if (temp / "out.json").exists() else None
            return completed, output

    def test_ready_context_for_gate_final(self):
        completed, output = self.run_cli("derive-context", controller_context(), execution_plan(), {"closure": {"requirements": []}, "saturation": {"families": []}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(output["status"], "READY")
        self.assertEqual(output["stage"], "gate-final")
        self.assertEqual(output["identity"]["issue_number"], 246)
        self.assertEqual(output["identity"]["pull_request_number"], 301)
        self.assertIn("final-gate", output["gates"])
        self.assertEqual(output["required_sources"], ["closure", "saturation"])
        self.assertEqual(output["capabilities"]["status"], "READY")
        self.assertTrue(output["capabilities"]["results"])

    def test_context_requires_capability_preflight(self):
        completed, output = self.run_cli("derive-context", controller_context(), execution_plan(), {"closure": {"requirements": []}, "saturation": {"families": []}}, stage="gate-final")
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "UNKNOWN")
        self.assertEqual(output["reason"], "capability-preflight-absent")
        self.assertEqual(output["capabilities"]["source"], "declared")
        self.assertEqual({row["state"] for row in output["capabilities"]["results"]}, {"UNKNOWN"})

    def test_plan_capability_without_preflight_observation_is_unknown(self):
        completed, output = self.run_cli("derive-context", controller_context(), execution_plan(capabilities=["visual-validation"]), {"closure": {"requirements": []}, "saturation": {}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "UNKNOWN")
        row = next(item for item in output["capabilities"]["results"] if item["capability"] == "visual-validation")
        self.assertEqual((row["state"], row["source"]), ("UNKNOWN", "declared"))

    def test_context_lists_applicable_requirements(self):
        closure = {"requirements": [{"id": "R1", "status": "passed"}, {"id": "R2", "status": "pending", "stage": "gate-final"}, {"id": "R3", "status": "pending", "stage": "implementation"}]}
        _, output = self.run_cli("derive-context", controller_context(), execution_plan(), {"closure": closure, "saturation": {}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual([item["id"] for item in output["requirements"]["applicable"]], ["R1", "R2"])
        self.assertEqual(output["requirements"]["open"], 1)

    def test_plan_required_gates_are_kept(self):
        _, output = self.run_cli("derive-context", controller_context(), execution_plan(required_gates=["performance-critical-path"]), {"closure": {"requirements": []}, "saturation": {}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertIn("performance-critical-path", output["gates"])
        self.assertEqual(output["missing_plan_gates"], ["performance-critical-path"])

    def work_item(self, **overrides):
        payload = {"id": "W1", "requirement": "R1", "acceptance": "A1", "owner": "entregar-issue", "scope": ["src/app.py"]}
        payload.update(overrides)
        return payload

    def derive_with_items(self, items):
        plan = execution_plan(work_items=items)
        return self.run_cli("derive-context", controller_context(), plan, {"closure": {"requirements": []}, "saturation": {}}, stage="gate-final", preflight=preflight_ready("gate-final"))

    def test_work_item_gap_blocks(self):
        completed, output = self.derive_with_items([{"id": "W1", "requirement": "R1"}])
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("work-item-gap:W1:acceptance,owner,scope", output["reason"])

    def test_unresolved_dependency_blocks(self):
        completed, output = self.derive_with_items([self.work_item(depends_on=["W9"])])
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("dependency-unresolved:W1:W9", output["reason"])

    def test_contradictory_interface_blocks(self):
        items = [
            self.work_item(interfaces=[{"name": "plan-api", "role": "produces", "contract": "v1"}]),
            self.work_item(id="W2", interfaces=[{"name": "plan-api", "role": "consumes", "contract": "v2"}]),
        ]
        completed, output = self.derive_with_items(items)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("interface-contradiction:plan-api", output["reason"])

    def test_structured_work_items_are_accepted(self):
        items = [
            self.work_item(interfaces=[{"name": "plan-api", "role": "produces", "contract": "v1"}], depends_on=["W2"]),
            self.work_item(id="W2", interfaces=[{"name": "plan-api", "role": "consumes", "contract": "v1"}]),
        ]
        completed, output = self.derive_with_items(items)
        self.assertEqual(completed.returncode, 0, output["reason"])
        self.assertEqual(output["status"], "READY")

    def test_v2_plan_with_work_item_details_is_supported(self):
        plan = execution_plan(schema_version=2, stages={"contract": {"fingerprint": "a" * 64}}, execution_order=["contract", "implementation", "final-gate"], work_item_details=[self.work_item(components=["stage_runtime"], commands=["pytest"], expected="READY", exit_condition="exit 0")])
        completed, output = self.run_cli("derive-context", controller_context(), plan, {"closure": {"requirements": []}, "saturation": {}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(completed.returncode, 0, output["reason"])
        self.assertEqual(output["status"], "READY")

    def test_stage_phase_outside_execution_order_blocks(self):
        plan = execution_plan(schema_version=2, stages={"contract": {}}, execution_order=["contract"])
        completed, output = self.run_cli("derive-context", controller_context(), plan, {"closure": {"requirements": []}, "saturation": {}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("stage-phase-not-planned:final-gate", output["reason"])

    def test_work_item_details_gap_blocks(self):
        plan = execution_plan(work_item_details=[{"id": "W1", "requirement": "R1"}])
        completed, output = self.run_cli("derive-context", controller_context(), plan, {"closure": {"requirements": []}, "saturation": {}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(completed.returncode, 1)
        self.assertIn("work-item-gap:W1:acceptance,owner,scope", output["reason"])

    def test_plan_source_fingerprint_divergence_blocks(self):
        plan = execution_plan(context_fingerprints={"sources": "0" * 64})
        completed, output = self.run_cli("derive-context", controller_context(), plan, {"closure": {"requirements": []}, "saturation": {}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("sources-fingerprint-diverges", output["reason"])

    def test_divergent_plan_blocks(self):
        completed, output = self.run_cli("derive-context", controller_context(), execution_plan(controller_revision=2), {"closure": {"requirements": []}, "saturation": {}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("controller_revision-diverges", output["reason"])
        self.assertEqual(output["next_action"], "reclassify-identity-and-refingerprint")

    def test_invalid_plan_fingerprint_blocks(self):
        plan = execution_plan()
        plan["plan_fingerprint"] = "sha256:" + "e" * 64
        completed, output = self.run_cli("derive-context", controller_context(), plan, {"closure": {"requirements": []}, "saturation": {}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("plan-fingerprint-invalid", output["reason"])

    def test_missing_identity_blocks(self):
        completed, output = self.run_cli("derive-context", controller_context(identity={}), execution_plan(), {"closure": {"requirements": []}, "saturation": {}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("identity-missing", output["reason"])

    def test_unsupported_schema_version_blocks(self):
        completed, output = self.run_cli("derive-context", controller_context(schema_version=99), execution_plan(), {"closure": {"requirements": []}, "saturation": {}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("unsupported-schema-version:controller-context:99", output["reason"])

    def test_missing_required_source_is_unknown(self):
        completed, output = self.run_cli("derive-context", controller_context(), execution_plan(), {"closure": {"requirements": []}}, stage="6")
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "UNKNOWN")
        self.assertIn("missing-required-source:saturation", output["reason"])

    def test_derivation_is_deterministic(self):
        extra = {"closure": {"requirements": [{"id": "R1", "status": "passed"}]}, "saturation": {"families": ["authorization"]}}
        preflight = preflight_ready("gate-final")
        _, first = self.run_cli("derive-context", controller_context(), execution_plan(), extra, stage="gate-final", preflight=preflight)
        _, second = self.run_cli("derive-context", controller_context(), execution_plan(), extra, stage="gate-final", preflight=preflight)
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))

    def test_emit_result_blocks_when_requirement_open(self):
        closure = {"requirements": [{"id": "R1", "status": "passed"}, {"id": "R2", "status": "pending"}]}
        completed, output = self.run_cli("emit-result", controller_context(), execution_plan(), {"closure": closure, "saturation": {}, "handoff": {"terminal_handoff": "READY"}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout.strip(), "READY")
        self.assertEqual(output["stage_status"], "READY")
        self.assertEqual(output["state"], "bloqueado-por-impedimento-real")
        self.assertFalse(output["libera_auditoria"])
        self.assertEqual(output["requirements"]["open"], 1)

    def test_emit_result_blocks_without_closure(self):
        _completed, output = self.run_cli("emit-result", controller_context(), execution_plan(), {"saturation": {}, "handoff": {"terminal_handoff": "READY"}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(output["state"], "bloqueado-por-impedimento-real")
        self.assertFalse(output["libera_auditoria"])
        self.assertEqual(output["next_gate"], "obtain-required-source:closure")
        self.assertEqual(output["reason"], "missing-required-source:closure")

    def test_emit_result_releases_only_with_terminal_handoff(self):
        closure = {"requirements": [{"id": "R1", "status": "passed"}]}
        context = controller_context(checkpoint={"last_terminal_stage": "gate-final", "freeze_sha": "a" * 40, "material_dirty_since_freeze": False})
        completed, output = self.run_cli("emit-result", context, execution_plan(), {"closure": closure, "saturation": {}, "handoff": {"terminal_handoff": "READY", "audit_transport": "certified-handoff"}}, stage="remote", preflight=preflight_ready("remote"))
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout.strip(), "READY")
        self.assertEqual(output["stage_status"], "READY")
        self.assertEqual(output["state"], "aprovado-internamente-pendente-auditoria-independente")
        self.assertTrue(output["libera_auditoria"])
        self.assertEqual(output["next_gate"], "auditar-issue-independent")
        self.assertEqual(output["dimensions"]["independent_review"], "PENDING")
        self.assertEqual(output["dimensions"]["authorized_integration"], "NOT_AUTHORIZED")

    def test_remote_after_non_terminal_checkpoint_blocks(self):
        closure = {"requirements": [{"id": "R1", "status": "passed"}]}
        context = controller_context(checkpoint={"last_terminal_stage": "hygiene", "freeze_sha": None, "material_dirty_since_freeze": False})
        _, output = self.run_cli("emit-result", context, execution_plan(), {"closure": closure, "saturation": {}, "handoff": {"terminal_handoff": "READY"}}, stage="remote", preflight=preflight_ready("remote"))
        self.assertEqual(output["stage_status"], "BLOCK")
        self.assertIn("remote-requires-terminal-checkpoint", output["stage_reason"])
        self.assertFalse(output["libera_auditoria"])
        self.assertEqual(output["state"], "bloqueado-por-impedimento-real")
        self.assertEqual(output["impediment"], output["stage_reason"])
        self.assertEqual(output["next_gate"], output["next_action"])

    def test_empty_closure_does_not_release_audit(self):
        context = controller_context(checkpoint={"last_terminal_stage": "gate-final", "freeze_sha": "a" * 40, "material_dirty_since_freeze": False})
        _, output = self.run_cli("emit-result", context, execution_plan(), {"closure": {"requirements": []}, "saturation": {}, "handoff": {"terminal_handoff": "READY"}}, stage="remote", preflight=preflight_ready("remote"))
        self.assertEqual(output["reason"], "requirement-closure-empty")
        self.assertFalse(output["libera_auditoria"])

    def test_canonical_closure_v3_obligations_are_accepted(self):
        closure = {"schema_version": 3, "obligations": [{"id": "O1", "status": "passed"}]}
        completed, output = self.run_cli("derive-context", controller_context(), execution_plan(), {"closure": closure, "saturation": {"families": []}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(completed.returncode, 0, output["reason"])
        self.assertEqual(output["status"], "READY")
        self.assertEqual([item["id"] for item in output["requirements"]["applicable"]], ["O1"])

    def test_emit_result_does_not_release_without_handoff(self):
        closure = {"requirements": [{"id": "R1", "status": "passed"}]}
        context = controller_context(checkpoint={"last_terminal_stage": "gate-final", "freeze_sha": "a" * 40, "material_dirty_since_freeze": False})
        completed, output = self.run_cli("emit-result", context, execution_plan(), {"closure": closure, "saturation": {}, "handoff": {}}, stage="remote", preflight=preflight_ready("remote"))
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout.strip(), "READY")
        self.assertEqual(output["stage_status"], "READY")
        self.assertFalse(output["libera_auditoria"])
        self.assertEqual(output["next_gate"], "terminal-handoff")

    def test_result_diagnostics_cover_each_component(self):
        closure = {"requirements": [{"id": "R1", "status": "passed"}]}
        _, output = self.run_cli("emit-result", controller_context(), execution_plan(), {"closure": closure, "saturation": {}, "handoff": {"terminal_handoff": "READY"}}, stage="remote", preflight=preflight_ready("remote"))
        fields = {"identity", "component", "origin", "result", "cause", "evidence", "scope", "missing", "impact", "next_action",
                  "frontier", "hypothesis", "control", "cause_status", "minimal_correction"}
        self.assertTrue(output["diagnostics"])
        for row in output["diagnostics"]:
            self.assertEqual(set(row), fields)
        components = {row["component"] for row in output["diagnostics"]}
        self.assertTrue({"identity", "requirement-closure", "plan", "handoff"} <= components)
        self.assertTrue(any(item.startswith("capability:") for item in components))

    def test_multi_component_failure_reports_first_frontier_and_hypothesis(self):
        closure = {"requirements": [{"id": "R1", "status": "pending"}]}
        _, output = self.run_cli("emit-result", controller_context(), execution_plan(), {"closure": closure, "saturation": {}, "handoff": {}}, stage="remote", preflight=preflight_ready("remote"))
        hypotheses = [row for row in output["diagnostics"] if row["cause_status"] == "hypothesis"]
        self.assertTrue(hypotheses)
        first = hypotheses[0]
        for field in ("frontier", "hypothesis", "control", "minimal_correction"):
            self.assertTrue(first[field], field)
        self.assertNotEqual(first["cause_status"], "proven")
        proven = [row for row in output["diagnostics"] if row["cause_status"] == "proven"]
        self.assertTrue(all(row["hypothesis"] is None for row in proven))
        self.assertIn("requirement-closure", {row["component"] for row in output["diagnostics"]})

    def test_result_reports_work_items_and_impediment(self):
        _, output = self.run_cli("emit-result", controller_context(), execution_plan(work_items=["W1"]), {"saturation": {}, "handoff": {}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(output["work_items"], ["W1"])
        self.assertEqual(output["impediment"], "missing-required-source:closure")
        self.assertEqual(output["next_action"], "obtain-required-source:closure")

    def test_result_distinguishes_dimensions(self):
        closure = {"requirements": [{"id": "R1", "status": "passed"}]}
        _, output = self.run_cli("emit-result", controller_context(), execution_plan(), {"closure": closure, "saturation": {}, "handoff": {"terminal_handoff": "READY", "ci_status": "SUCCESS", "integration_authorized": True}}, stage="remote", preflight=preflight_ready("remote"))
        self.assertEqual(output["dimensions"]["ci"], "SUCCESS")
        self.assertEqual(output["dimensions"]["handoff"], "READY")
        self.assertEqual(output["dimensions"]["authorized_integration"], "AUTHORIZED")

    def test_resume_uses_last_terminal_stage(self):
        context = controller_context()
        context["checkpoint"]["next_stage"] = None
        completed, output = self.run_cli("derive-context", context, execution_plan(), {"closure": {"requirements": []}, "saturation": {}}, preflight=preflight_ready("hygiene"))
        self.assertEqual(completed.returncode, 0, completed.stdout)
        self.assertEqual(output["stage"], "hygiene")

    def test_checkpoint_freeze_divergence_blocks(self):
        context = controller_context(checkpoint={"last_terminal_stage": "gate-final", "freeze_sha": "d" * 40, "material_dirty_since_freeze": False})
        completed, output = self.run_cli("derive-context", context, execution_plan(), {"closure": {"requirements": []}, "saturation": {}}, stage="gate-final", preflight=preflight_ready("gate-final"))
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("checkpoint-freeze-diverges", output["reason"])

    def test_material_dirty_since_freeze_withholds_audit_release(self):
        context = controller_context(checkpoint={"last_terminal_stage": "remote", "freeze_sha": "a" * 40, "material_dirty_since_freeze": True})
        closure = {"requirements": [{"id": "R1", "status": "passed"}]}
        _, output = self.run_cli("emit-result", context, execution_plan(), {"closure": closure, "saturation": {}, "handoff": {"terminal_handoff": "READY"}}, stage="remote", preflight=preflight_ready("remote"))
        self.assertEqual(output["stage_status"], "BLOCK")
        self.assertIn("material-dirty-since-freeze", output["stage_reason"])
        self.assertTrue(output["checkpoint_stale"])
        self.assertFalse(output["libera_auditoria"])

    def test_remediation_stage_derives_minimal_context(self):
        completed, output = self.run_cli("derive-context", controller_context(), execution_plan(), {"closure": {"requirements": []}, "saturation": {"families": []}}, stage="remediation", preflight=preflight_ready("remediation"))
        self.assertEqual(completed.returncode, 0, output["reason"])
        self.assertEqual(output["status"], "READY")
        self.assertEqual(output["stage"], "remediation")
        self.assertIn("audit-escape-closure", output["gates"])

    def test_unknown_stage_is_rejected(self):
        completed, output = self.run_cli("derive-context", controller_context(), execution_plan(), {}, stage="does-not-exist")
        self.assertEqual(completed.returncode, 2)
        self.assertIsNone(output)


if __name__ == "__main__":
    unittest.main()
