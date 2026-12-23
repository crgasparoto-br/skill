from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
CONTROLLER_SCRIPTS = ROOT / "scripts"
DELIVERY_SCRIPTS = ROOT / "scripts"
for scripts_dir in (CONTROLLER_SCRIPTS, DELIVERY_SCRIPTS):
    value = str(scripts_dir)
    if value not in sys.path:
        sys.path.insert(0, value)


def load_script(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


CONTROLLER = load_script("delivery_controller_cli", CONTROLLER_SCRIPTS / "controller_cli.py")
PLANNER = load_script("delivery_plan_execution", DELIVERY_SCRIPTS / "plan_execution.py")
from planning_contract_runtime import CATALOG_SKILLS  # noqa: E402 - sys.path ajustado acima antes do import local


def invoke_main(module, args: list[str]) -> None:
    stdout = io.StringIO()
    with patch.object(sys, "argv", [str(module.__file__), *args]), contextlib.redirect_stdout(stdout):
        result = module.main()
    if result not in (None, 0):
        raise AssertionError(f"{module.__name__} failed with {result}: {stdout.getvalue()}")


class PlanningTests(unittest.TestCase):
    def init_context(self, temp: Path, *, cycle: int = 1) -> Path:
        context = temp / "controller.json"
        invoke_main(CONTROLLER, ["init-context", "--repository", "owner/repo", "--repository-path", str(temp), "--issue", "5", "--base-ref", "main", "--branch", "issue-5", "--controller-cycle", str(cycle), "--out", str(context)])
        return context

    def run_plan(self, context: Path, changed: Path, out: Path, *extra: str) -> dict:
        invoke_main(PLANNER, ["--controller-context", str(context), "--changed-files", str(changed), *extra, "--out", str(out)])
        return json.loads(out.read_text())

    def test_planner_deduplicates_domains_and_controls_publication(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/ui/CallbackForm.tsx", "src/webhook/parser.ts"]))
            out = temp / "plan.json"
            payload = self.run_plan(context, changed, out, "--local-green", "--material-change")
            self.assertEqual(payload["profile"], "critical")
            self.assertIn("design-interface", payload["applicable_skills"])
            self.assertIn("fluxos-conversacionais", payload["applicable_skills"])
            self.assertEqual(len(payload["applicable_skills"]), len(set(payload["applicable_skills"])))
            self.assertTrue(payload["publication"]["allowed"])
            self.assertTrue({"implementation", "documentation-delta", "hygiene"}.issubset({item["stage"] for item in payload["internal_plan"]}))
            self.assertTrue({item["skill"] for item in payload["skill_plan"]} <= CATALOG_SKILLS)
            for request in payload["domain_requests"]:
                self.assertEqual(len(request["input_fingerprint"]), 64)
                self.assertIn("requirements", request)
                self.assertIn("paths", request)
            schema = json.loads((ROOT / "schemas" / "execution-plan.schema.json").read_text(encoding="utf-8"))
            self.assertEqual(list(Draft202012Validator(schema).iter_errors(payload)), [])

    def test_requirement_driven_plan_works_before_files_are_known(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text("[]")
            requirements = temp / "requirements.json"
            requirements.write_text(json.dumps({"requirements": [
                {"id": "R1", "statement": "Exibir um formulario responsivo para confirmar a acao."},
                {"id": "R2", "statement": "Persistir o estado e retomar pelo callback em mensagem futura."},
            ]}))
            payload = self.run_plan(context, changed, temp / "plan.json", "--requirements", str(requirements))
            self.assertEqual(payload["profile"], "critical")
            self.assertIn("interface", payload["risk_signals"])
            self.assertIn("continuation", payload["risk_signals"])
            self.assertIn("design-interface", payload["applicable_skills"])
            self.assertIn("fluxos-conversacionais", payload["applicable_skills"])
            for request in payload["domain_requests"]:
                self.assertEqual(request["requirements"], ["R1", "R2"])

    def test_new_page_requires_design_guidance_before_implementation_and_verification_after(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text("[]")
            requirements = temp / "requirements.json"
            requirements.write_text(json.dumps({"requirements": [
                {"id": "UI-1", "statement": "Criar uma nova pagina de administracao para configurar cobranca."},
            ]}))
            payload = self.run_plan(context, changed, temp / "plan.json", "--requirements", str(requirements))
            self.assertIn("interface", payload["risk_signals"])
            design = [item for item in payload["skill_plan"] if item["skill"] == "design-interface"]
            self.assertEqual(len(design), 2)
            guidance = next(item for item in design if item["phase"] == "pre-implementation")
            verification = next(item for item in design if item["phase"] == "post-implementation")
            self.assertEqual(guidance["mode"], "guidance")
            self.assertEqual(verification["mode"], "internal-verification")
            self.assertEqual(guidance["action"], "run")
            self.assertEqual(verification["action"], "run")
            self.assertLess(
                payload["execution_order"].index("domain-guidance"),
                payload["execution_order"].index("implementation"),
            )
            self.assertLess(
                payload["execution_order"].index("implementation"),
                payload["execution_order"].index("domain-validation"),
            )

    def test_previous_plan_from_another_context_cannot_supply_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            first_context = self.init_context(temp)
            old_changes = temp / "old-changes.json"
            old_changes.write_text(json.dumps(["src/foreign.py"]))
            prior = temp / "foreign-plan.json"
            self.run_plan(first_context, old_changes, prior)
            second_context = temp / "second-context.json"
            invoke_main(CONTROLLER, [
                "init-context", "--repository", "owner/repo", "--repository-path", str(temp),
                "--issue", "6", "--base-ref", "main", "--branch", "issue-6", "--out", str(second_context),
            ])
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/current.py"]))
            out = temp / "replanned.json"
            with self.assertRaisesRegex(ValueError, "previous plan.*controller context"):
                self.run_plan(second_context, changed, out, "--previous-plan", str(prior))
            self.assertFalse(out.exists())

    def test_malformed_previous_plan_is_rejected_before_scope_reuse(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/current.py"]))
            prior = temp / "malformed-plan.json"
            prior.write_text(json.dumps({
                "controller_context_id": json.loads(context.read_text())["controller_context_id"],
                "internal_plan": [{"stage": "implementation", "paths": ["src/foreign.py"]}],
            }))
            out = temp / "replanned.json"
            with self.assertRaisesRegex(ValueError, "execution plan missing fields"):
                self.run_plan(context, changed, out, "--previous-plan", str(prior))
            self.assertFalse(out.exists())

    def test_previous_plan_digest_must_match_before_inheriting_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/current.py"]))
            prior = temp / "plan.json"
            payload = self.run_plan(context, changed, prior)

            # Observation time is not part of the stable payload.
            payload["generated_at"] = "2026-01-01T00:00:00Z"
            prior.write_text(json.dumps(payload))
            resumed = self.run_plan(context, changed, temp / "resumed.json", "--previous-plan", str(prior))
            implementation = next(item for item in resumed["internal_plan"] if item["stage"] == "implementation")
            self.assertEqual(implementation["paths"], ["src/current.py"])
            self.assertEqual(resumed["invalidated_stages"], [])

            altered = next(item for item in payload["internal_plan"] if item["stage"] == "implementation")
            altered["paths"] = ["src/other_issue.py"]
            prior.write_text(json.dumps(payload))
            out = temp / "replanned.json"
            with self.assertRaisesRegex(ValueError, "plan_fingerprint does not match"):
                self.run_plan(context, changed, out, "--previous-plan", str(prior))
            self.assertFalse(out.exists())

    def test_previous_plan_cannot_resume_from_a_newer_controller_revision(self):
        for mode in ("refresh", "advance-cycle"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                temp = Path(directory)
                context = self.init_context(temp)
                changed = temp / "changed.json"
                changed.write_text(json.dumps(["src/old.py"]))
                older = temp / "older-context.json"
                older.write_bytes(context.read_bytes())
                old_plan = temp / "old-plan.json"
                self.run_plan(older, changed, old_plan)
                if mode == "refresh":
                    manifest = temp / "manifest.json"
                    manifest.write_text(json.dumps({"sources": [{"path": "README.md", "sha256": "b" * 64}]}))
                    invoke_main(CONTROLLER, ["refresh-context", "--context", str(context), "--source-manifest-file", str(manifest)])
                else:
                    invoke_main(CONTROLLER, ["advance-cycle", "--context", str(context)])
                newer_scope = temp / "newer-scope.json"
                newer_scope.write_text(json.dumps(["src/future.py"]))
                newer = temp / "newer-plan.json"
                self.run_plan(context, changed, newer, "--scope-paths", str(newer_scope))
                out = temp / "replanned.json"
                with self.assertRaisesRegex(ValueError, "previous plan.*newer controller"):
                    self.run_plan(older, changed, out, "--previous-plan", str(newer))
                self.assertFalse(out.exists())
                # In the normal direction the previous plan is still eligible as
                # an input; fingerprint invalidation remains authoritative.
                self.run_plan(context, changed, out, "--previous-plan", str(old_plan))
                self.assertTrue(out.exists())

    def test_same_revision_cannot_reuse_scope_after_source_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/current.py"]))
            prior = temp / "plan.json"
            self.run_plan(context, changed, prior)
            payload = json.loads(context.read_text())
            payload["source_manifest"] = {"sources": [{"path": "README.md", "sha256": "b" * 64}]}
            # Simulate a restored or independently edited context without a
            # corresponding controller refresh. A valid schema is insufficient.
            context.write_text(json.dumps(payload))
            out = temp / "replanned.json"
            with self.assertRaisesRegex(ValueError, "previous plan.*same revision"):
                self.run_plan(context, changed, out, "--previous-plan", str(prior))
            self.assertFalse(out.exists())

    def test_dependency_changes_propagate_and_metrics_do_not(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/service.py"]))
            first_path = temp / "first.json"
            first = self.run_plan(context, changed, first_path)

            invoke_main(CONTROLLER, ["record-metric", "--context", str(context), "--metric", "subskill_calls"])
            second_path = temp / "second.json"
            second = self.run_plan(context, changed, second_path, "--previous-plan", str(first_path))
            self.assertEqual(second["invalidated_stages"], [])
            self.assertEqual(second["reusable_stages"], second["execution_order"])
            self.assertEqual(first["stages"]["contract"]["fingerprint"], second["stages"]["contract"]["fingerprint"])

            manifest = temp / "manifest.json"
            manifest.write_text(json.dumps({"sources": [{"path": "README.md", "sha256": "b" * 64}]}))
            invoke_main(CONTROLLER, ["refresh-context", "--context", str(context), "--source-manifest-file", str(manifest)])
            third = self.run_plan(context, changed, temp / "third.json", "--previous-plan", str(second_path))
            self.assertIn("preflight", third["reusable_stages"])
            self.assertNotIn("contract", third["reusable_stages"])
            contract_index = third["execution_order"].index("contract")
            self.assertEqual(third["invalidated_stages"], third["execution_order"][contract_index:])
            self.assertIn("dependency-changed:contract", third["stages"]["implementation"]["invalidated_by"])

    def test_requirement_content_invalidates_contract_without_changing_ids(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)
            changed = temp / 'changed.json'
            changed.write_text(json.dumps(['src/service.py']))
            requirements = temp / 'requirements.json'
            a = {'id': 'R1', 'statement': 'Limitar quantidade a 10.'}
            b = {'id': 'R2', 'statement': 'Registrar contador.'}

            def plan(items, out, previous=None):
                requirements.write_text(json.dumps({'requirements': items}))
                args = ['--requirements', str(requirements)]
                if previous is not None:
                    args += ['--previous-plan', str(previous)]
                return self.run_plan(context, changed, temp / out, *args)

            first_path = temp / 'first.json'
            first = plan([a, b], first_path.name)
            equivalent = plan([b, {'statement': a['statement'], 'id': 'R1'}, a], 'equivalent.json', first_path)
            self.assertEqual(equivalent['invalidated_stages'], [])
            self.assertEqual(equivalent['reusable_stages'], first['execution_order'])
            self.assertEqual(equivalent['skill_plan'][0]['input_fingerprint'], first['skill_plan'][0]['input_fingerprint'])
            for items in ([dict(a, statement='Limitar quantidade a 20.'), b],
                          [a, b, dict(a, statement='Limitar quantidade a 20.')],
                          [dict(a, acceptance_criteria=['Valor limite 10']), b]):
                with self.subTest(items=items):
                    updated = plan(items, 'updated.json', first_path)
                    for field in ('context_fingerprints', 'controller_revision', 'profile', 'risk_signals'):
                        self.assertEqual(updated[field], first[field])
                    self.assertEqual(updated['internal_plan'][0]['requirements'], ['R1', 'R2'])
                    self.assertEqual(updated['reusable_stages'], ['preflight'])
                    self.assertEqual(updated['invalidated_stages'], first['execution_order'][1:])
                    self.assertIn('stage-input-changed', updated['stages']['contract']['invalidated_by'])
                    self.assertEqual(updated['internal_plan'][0]['action'], 'run')
                    self.assertNotEqual(updated['skill_plan'][0]['input_fingerprint'], first['skill_plan'][0]['input_fingerprint'])
            string_path = temp / 'string.json'
            string_plan = plan(['R1', 'R2'], string_path.name)
            ignored = plan(['R2', 'R1', {}, None, {'unknown': 'ignored'}], 'ignored.json', string_path)
            self.assertEqual(ignored['reusable_stages'], string_plan['execution_order'])
            promoted = plan([a, 'R2'], 'promoted.json', string_path)
            self.assertEqual(promoted['internal_plan'][0]['requirements'], string_plan['internal_plan'][0]['requirements'])
            self.assertEqual(promoted['reusable_stages'], ['preflight'])
            self.assertEqual(promoted['invalidated_stages'], string_plan['execution_order'][1:])

    def test_external_domain_requests_are_canonicalized_and_deduplicated(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/page.tsx"]))
            requests = temp / "requests.json"
            requests.write_text(json.dumps({"domain_requests": [
                {"skill": "design-interface", "requirements": ["R2", "R1"], "paths": ["src/page.tsx"], "reason": "implementer"},
                {"skill": "design-interface", "requirements": ["R1", "R2"], "paths": ["src/page.tsx"], "reason": "planner"},
            ]}))
            payload = self.run_plan(context, changed, temp / "plan.json", "--domain-requests", str(requests))
            design = [item for item in payload["domain_requests"] if item["skill"] == "design-interface"]
            self.assertEqual(len(design), 2)
            guidance = next(item for item in design if item["phase"] == "pre-implementation")
            verification = next(item for item in design if item["phase"] == "post-implementation")
            self.assertEqual(guidance["mode"], "guidance")
            self.assertEqual(verification["mode"], "internal-verification")
            self.assertEqual(verification["requirements"], ["R1", "R2"])
            self.assertIn("implementer", verification["reason"])
            self.assertIn("planner", verification["reason"])

    def test_identity_reobservation_reuses_the_entire_plan(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/service.py"]))
            first_path = temp / "first.json"
            first = self.run_plan(context, changed, first_path)

            current = json.loads(context.read_text())
            identity = temp / "identity.json"
            identity.write_text(json.dumps({
                "head_sha": current["identity"]["head_sha"],
                "base_sha": current["identity"]["base_sha"],
                "merge_preview_sha": current["identity"]["merge_preview_sha"],
                "observed_at": "2026-08-05T12:30:00Z",
            }))
            invoke_main(CONTROLLER, [
                "refresh-context", "--context", str(context), "--identity-file", str(identity),
            ])
            second = self.run_plan(
                context, changed, temp / "second.json", "--previous-plan", str(first_path)
            )
            self.assertEqual(second["invalidated_stages"], [])
            self.assertEqual(second["context_fingerprints"], first["context_fingerprints"])
            self.assertEqual(
                {name: item["fingerprint"] for name, item in second["stages"].items()},
                {name: item["fingerprint"] for name, item in first["stages"].items()},
            )

    def test_workflow_inventory_invalidates_only_remote_audit_and_decision(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/service.py"]))
            first_path = temp / "first.json"
            self.run_plan(context, changed, first_path)

            inventory = temp / "workflows.json"
            inventory.write_text(json.dumps({"workflow_inventory": [{
                "path": ".github/workflows/ci.yml",
                "classification": "observable",
                "sha256": "a" * 64,
            }]}))
            invoke_main(CONTROLLER, [
                "refresh-context", "--context", str(context), "--workflow-inventory-file", str(inventory),
            ])
            second = self.run_plan(
                context, changed, temp / "second.json", "--previous-plan", str(first_path)
            )
            self.assertEqual(second["invalidated_stages"], ["remote-gate", "decision"])
            self.assertTrue(second["stages"]["freeze"]["reused"])
            self.assertFalse(second["stages"]["remote-gate"]["reused"])

    def test_new_work_item_reopens_implementation_without_path_change(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/service.py"]))
            first_items = temp / "items-1.json"
            first_items.write_text(json.dumps({"work_items": [{"id": "F-1", "severity": "blocking"}]}))
            first_path = temp / "first.json"
            self.run_plan(context, changed, first_path, "--work-items", str(first_items))

            second_items = temp / "items-2.json"
            second_items.write_text(json.dumps({"work_items": [
                {"id": "F-1", "severity": "blocking"},
                {"id": "F-2", "severity": "blocking", "reason": "new evidence"},
            ]}))
            second = self.run_plan(
                context, changed, temp / "second.json",
                "--work-items", str(second_items), "--previous-plan", str(first_path),
            )
            self.assertEqual(second["reusable_stages"], ["preflight", "contract"])
            self.assertEqual(second["invalidated_stages"], second["execution_order"][2:])
            self.assertNotEqual(second["work_item_fingerprint"], json.loads(first_path.read_text())["work_item_fingerprint"])


    def test_observed_diff_does_not_invalidate_implementation_output(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)
            empty = temp / "empty.json"
            empty.write_text("[]")
            first_path = temp / "first.json"
            self.run_plan(context, empty, first_path)

            observed = temp / "observed.json"
            observed.write_text(json.dumps(["src/service.py"]))
            second = self.run_plan(
                context, observed, temp / "second.json", "--previous-plan", str(first_path)
            )
            self.assertTrue(second["stages"]["implementation"]["reused"])
            self.assertEqual(
                next(item for item in second["internal_plan"] if item["stage"] == "implementation")["action"],
                "reuse-candidate",
            )
            self.assertFalse(second["stages"]["documentation"]["reused"])

    def test_new_work_item_expands_stable_implementation_scope(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)
            empty = temp / "empty.json"
            empty.write_text("[]")
            first_path = temp / "first.json"
            self.run_plan(context, empty, first_path)

            observed = temp / "observed.json"
            observed.write_text(json.dumps(["src/service.py"]))
            work_items = temp / "work-items.json"
            work_items.write_text(json.dumps({"work_items": [{
                "id": "F-1", "severity": "blocking", "paths": ["src/service.py"]
            }]}))
            second = self.run_plan(
                context, observed, temp / "second.json",
                "--work-items", str(work_items), "--previous-plan", str(first_path),
            )
            implementation = next(
                item for item in second["internal_plan"] if item["stage"] == "implementation"
            )
            self.assertEqual(implementation["action"], "run")
            self.assertEqual(implementation["paths"], ["src/service.py"])

    def test_fast_paths_skip_hygiene_and_runtime_suite_when_not_applicable(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)

            docs = temp / "docs.json"
            docs.write_text(json.dumps(["docs/guide.md"]))
            docs_plan = self.run_plan(context, docs, temp / "docs-plan.json")
            self.assertEqual(docs_plan["profile"], "light")
            self.assertFalse(docs_plan["change_classification"]["behavioral_change"])
            self.assertNotIn("final-suite", docs_plan["required_gates"])
            hygiene = next(item for item in docs_plan["internal_plan"] if item["stage"] == "hygiene")
            self.assertEqual(hygiene["action"], "not-applicable")

            config = temp / "config.json"
            config.write_text(json.dumps(["config/runtime.yaml"]))
            config_plan = self.run_plan(context, config, temp / "config-plan.json")
            self.assertTrue(config_plan["change_classification"]["runtime_config_touched"])
            self.assertTrue(config_plan["change_classification"]["behavioral_change"])
            self.assertIn("final-suite", config_plan["required_gates"])
            hygiene = next(item for item in config_plan["internal_plan"] if item["stage"] == "hygiene")
            self.assertEqual(hygiene["action"], "not-applicable")


    def test_internal_adversarial_gate_precedes_freeze_and_is_not_external_audit(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/service.py"]))
            payload = self.run_plan(context, changed, temp / "plan.json")
            order = payload["execution_order"]
            self.assertNotIn("audit", order)
            self.assertLess(order.index("final-gate"), order.index("internal-adversarial-gate"))
            self.assertLess(order.index("internal-adversarial-gate"), order.index("freeze"))

if __name__ == "__main__":
    unittest.main()


def test_planner_classifies_test_only_and_preserves_gate_contract():
    with tempfile.TemporaryDirectory() as temp_value:
        temp = Path(temp_value)
        planner = PlanningTests()
        context = planner.init_context(temp)
        changed = temp / "changed.json"
        changed.write_text(json.dumps(["features/checkout.feature"]))
        payload = planner.run_plan(context, changed, temp / "plan.json")
        classification = payload["change_classification"]
        assert classification["tests_touched"] is True
        assert classification["test_only"] is True
        assert classification["code_touched"] is False
        assert classification["hygiene_applicable"] is False
        assert "codebase-grounding" in payload["required_gates"]
        schema = json.loads((ROOT / "schemas" / "execution-plan.schema.json").read_text())
        assert list(Draft202012Validator(schema).iter_errors(payload)) == []


def test_historical_v2_plan_schema_and_runtime_compatible():
    from jsonschema import Draft202012Validator
    from planning_contract_runtime import validate_execution_plan
    with tempfile.TemporaryDirectory() as dirname:
        temp = Path(dirname)
        planner = PlanningTests()
        context = planner.init_context(temp)
        changed = temp / "changed.json"
        changed.write_text(json.dumps(["features/checkout.feature"]))
        current = planner.run_plan(context, changed, temp / "plan.json")
        legacy = json.loads(json.dumps(current))
        legacy["change_classification"].pop("tests_touched")
        # Represent an actual historical payload, not an edit with a stale digest.
        legacy["plan_fingerprint"] = PLANNER.digest({
            key: value for key, value in legacy.items() if key not in {"generated_at", "plan_fingerprint"}
        })
        schema = json.loads((ROOT / "schemas" / "execution-plan.schema.json").read_text())
        assert not list(Draft202012Validator(schema).iter_errors(legacy))
        validate_execution_plan(legacy)
        assert current["change_classification"]["tests_touched"] is True
        previous = temp / "legacy.json"
        previous.write_text(json.dumps(legacy))
        updated = planner.run_plan(context, changed, temp / "replanned.json", "--previous-plan", str(previous))
        assert not updated["reusable_stages"]
        assert updated["change_classification"]["tests_touched"] is True
