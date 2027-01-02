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

    def test_material_head_invalidates_final_gate_without_repeating_implementation(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/service.py"]))
            identity = temp / "identity.json"

            def refresh(fields, *extra):
                identity.write_text(json.dumps(fields))
                invoke_main(CONTROLLER, [
                    "refresh-context", "--context", str(context), "--identity-file", str(identity), *extra,
                ])

            refresh({"head_sha": "a" * 40, "base_sha": "b" * 40, "merge_preview_sha": "c" * 40})
            previous_path = temp / "first.json"
            first = self.run_plan(context, changed, previous_path)
            expected = first["execution_order"][first["execution_order"].index("final-gate"):]
            self.assertEqual(expected, [
                "final-gate", "internal-adversarial-gate", "freeze", "remote-gate", "decision",
            ])

            cases = [
                ("new-head", {"head_sha": "d" * 40}, expected, []),
                ("same-head", {"head_sha": "d" * 40}, [], []),
                ("base-preview-only", {"base_sha": "e" * 40, "merge_preview_sha": "f" * 40},
                 expected[1:], []),
                ("preview-only", {"merge_preview_sha": "1" * 40}, expected[1:], []),
                ("observation", {"observed_at": "2026-08-05T12:30:00Z"}, [], ["--metric", "subskill_calls"]),
                ("unknown-head", {"head_sha": None}, expected, []),
                ("known-head", {"head_sha": "2" * 40}, expected, []),
            ]
            for label, fields, invalidated, extra in cases:
                with self.subTest(label=label):
                    refresh(fields, *extra)
                    out = temp / f"{label}.json"
                    plan = self.run_plan(context, changed, out, "--previous-plan", str(previous_path))
                    self.assertEqual(plan["invalidated_stages"], invalidated)
                    self.assertEqual(plan["reusable_stages"], [
                        stage for stage in plan["execution_order"] if stage not in invalidated
                    ])
                    self.assertEqual(
                        plan["stages"]["implementation"]["fingerprint"],
                        first["stages"]["implementation"]["fingerprint"],
                    )
                    previous_path = out

    def test_old_final_gate_fingerprint_replans_without_repeating_implementation(self):
        with tempfile.TemporaryDirectory() as temp_value:
            temp = Path(temp_value)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/service.py"]))
            previous_path = temp / "previous.json"
            current_inputs = PLANNER.stage_inputs_for_plan

            def legacy_inputs(*args, **kwargs):
                inputs = current_inputs(*args, **kwargs)
                inputs["final-gate"] = inputs["final-gate"][:-1]
                return inputs

            # Build the historical v2 fingerprint with precisely the old gate inputs.
            with patch.object(PLANNER, "stage_inputs_for_plan", side_effect=legacy_inputs):
                previous = self.run_plan(context, changed, previous_path)
            current = self.run_plan(context, changed, temp / "current.json", "--previous-plan", str(previous_path))
            self.assertEqual(current["invalidated_stages"], [
                "final-gate", "internal-adversarial-gate", "freeze", "remote-gate", "decision",
            ])
            self.assertEqual(current["stages"]["implementation"], previous["stages"]["implementation"] | {
                "reused": True, "invalidated_by": [],
            })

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


    def read_stage_view(self, context: Path, plan: Path, stage: str) -> dict:
        before = {path: path.read_bytes() for path in context.parent.rglob("*") if path.is_file()}
        stdout = io.StringIO()
        with patch.object(sys, "argv", [str(CONTROLLER.__file__), "inspect-stage",
                                       "--context", str(context), "--plan", str(plan), "--stage", stage]), contextlib.redirect_stdout(stdout):
            self.assertEqual(CONTROLLER.main(), 0)
        after = {path: path.read_bytes() for path in context.parent.rglob("*") if path.is_file()}
        self.assertEqual(after, before)
        return json.loads(stdout.getvalue())

    def assert_stage_view_rejected(self, context: Path, plan: Path, stage: str, message: str) -> None:
        before = {path: path.read_bytes() for path in context.parent.rglob("*") if path.is_file()}
        stderr = io.StringIO()
        stdout = io.StringIO()
        with patch.object(sys, "argv", [str(CONTROLLER.__file__), "inspect-stage",
                                       "--context", str(context), "--plan", str(plan), "--stage", stage]), contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(stdout), self.assertRaises(SystemExit) as error:
            CONTROLLER.main()
        self.assertEqual(error.exception.code, 2)
        self.assertIn(message, stderr.getvalue())
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual({path: path.read_bytes() for path in context.parent.rglob("*") if path.is_file()}, before)

    def test_stage_view_is_read_only_and_scopes_plan_declarations(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            requirements = temp / "requirements.json"
            changed.write_text(json.dumps(["src/ui/Form.tsx"]))
            requirements.write_text(json.dumps({"requirements": [
                {"id": "UI-1", "statement": "Criar uma pagina responsiva."},
            ]}))
            path = temp / "plan.json"
            plan = self.run_plan(context, changed, path, "--requirements", str(requirements),
                                 "--local-green", "--material-change")
            self.assertTrue(plan["publication"]["allowed"])
            view = self.read_stage_view(context, path, "implementation")
            self.assertEqual(view["stage_declaration"], plan["stages"]["implementation"])
            self.assertEqual(view["planned_internal_work"][0]["requirements"], ["UI-1"])
            self.assertEqual(view["planned_internal_work"][0]["paths"], ["src/ui/Form.tsx"])
            self.assertEqual(view["planned_internal_work"][0]["write_owner"], "entregar-issue")
            self.assertEqual(view["planned_skill_work"], [])
            self.assertEqual(view["plan_required_gates"], plan["required_gates"])
            self.assertEqual(view["plan_applicable_skills"], plan["applicable_skills"])
            self.assertEqual(view["context_fingerprints"], plan["context_fingerprints"])
            self.assertNotIn("publication", view)
            self.assertIs(view["authorization"], False)
            for field in ("required_sources", "contract_inputs", "capability_evidence",
                          "checkpoint", "remote_identity", "next_action", "plan_provenance"):
                self.assertEqual(view[field], "UNKNOWN")
            guidance = self.read_stage_view(context, path, "domain-guidance")
            validation = self.read_stage_view(context, path, "domain-validation")
            self.assertEqual(guidance["planned_skill_work"][0]["mode"], "guidance")
            self.assertEqual(validation["planned_skill_work"][0]["mode"], "internal-verification")
            self.assertEqual(guidance["planned_internal_work"], [])
            self.assertFalse(guidance["authorization"])
            self.assert_stage_view_rejected(context, path, "independent-audit", "unknown stage")

    def test_stage_view_detects_stale_context_even_without_revision_change(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/current.py"]))
            path = temp / "plan.json"
            self.run_plan(context, changed, path)
            original = context.read_bytes()
            mutations = [
                ("controller_context_id", "another-context", "controller_context_id mismatch"),
                ("controller_revision", 2, "controller_revision mismatch"),
                ("controller_cycle", 2, "controller_cycle mismatch"),
                ("contract_version", "invalid", "contract_version"),
                ("source_manifest", {"source": "changed"}, "material fingerprints mismatch"),
                ("baseline", {"data": "changed"}, "material fingerprints mismatch"),
                ("workflow_inventory", [{"name": "changed"}], "material fingerprints mismatch"),
                ("branch", "foreign-branch", "preflight identity mismatch"),
                ("repository", "owner/foreign", "preflight identity mismatch"),
                ("issue", 9, "preflight identity mismatch"),
            ]
            for key, value, message in mutations:
                with self.subTest(field=key):
                    state = json.loads(original)
                    state[key] = value
                    context.write_text(json.dumps(state))
                    self.assert_stage_view_rejected(context, path, "implementation", message)
            for key, nested, value in (
                ("identity", "head_sha", "a" * 40),
                ("workflow_policy", "workflow_change_authorized", True),
                ("permissions", "may_write_code", False),
            ):
                with self.subTest(field=nested):
                    state = json.loads(original)
                    state[key][nested] = value
                    context.write_text(json.dumps(state))
                    self.assert_stage_view_rejected(context, path, "implementation", "material fingerprints mismatch")
            context.write_bytes(original)
            self.assertFalse(self.read_stage_view(context, path, "implementation")["authorization"])

    def test_stage_view_rejects_rehashed_inconsistent_plan_declarations(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            context = self.init_context(temp)
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/ui/Form.tsx"]))
            path = temp / "plan.json"
            self.run_plan(context, changed, path)
            original = path.read_bytes()
            for case, message in (
                ("missing-gate", "required gates differ"),
                ("applicable-skill", "applicable skills disagree"),
                ("dependency", "stage dependencies mismatch"),
                ("stage-fingerprint", "stage fingerprint mismatch"),
                ("owner", "internal stage owner mismatch"),
                ("scope", "stage input declaration mismatch"),
                ("skill", "skill entries disagree"),
                ("work-items", "work item fingerprint mismatch"),
                ("historical", "requires current classification"),
                ("domain-phase", "domain request phase or mode is invalid"),
                ("domain-mode", "domain request phase or mode is invalid"),
                ("skill-phase", "skill phase or mode is invalid"),
                ("skill-mode", "skill phase or mode is invalid"),
                ("malformed-action", "invalid execution plan declaration"),
            ):
                with self.subTest(case=case):
                    plan = json.loads(original)
                    if case == "missing-gate":
                        plan["required_gates"].remove("contract")
                    elif case == "applicable-skill":
                        plan["applicable_skills"].remove("design-interface")
                    elif case == "dependency":
                        plan["stages"]["implementation"]["depends_on"] = []
                    elif case == "stage-fingerprint":
                        plan["stages"]["decision"]["fingerprint"] = "a" * 64
                    elif case == "owner":
                        plan["internal_plan"][0]["write_owner"] = "auditar-issue"
                    elif case == "scope":
                        plan["internal_plan"][0]["paths"] = ["src/foreign.py"]
                    elif case == "skill":
                        item = next(item for item in plan["skill_plan"] if item["skill"] == "design-interface")
                        item["paths"] = ["src/foreign.py"]
                    elif case == "work-items":
                        plan["work_items"] = ["unexpected"]
                    elif case == "historical":
                        plan["change_classification"].pop("tests_touched")
                    elif case == "domain-phase":
                        plan["domain_requests"][0]["phase"] = []
                    elif case == "domain-mode":
                        plan["domain_requests"][0]["mode"] = []
                    elif case == "skill-phase":
                        plan["skill_plan"][0]["phase"] = []
                    elif case == "skill-mode":
                        plan["skill_plan"][0]["mode"] = []
                    elif case == "malformed-action":
                        plan["internal_plan"][0]["action"] = []
                    plan["plan_fingerprint"] = PLANNER.execution_plan_fingerprint(plan)
                    path.write_text(json.dumps(plan))
                    self.assert_stage_view_rejected(context, path, "implementation", message)
            path.write_bytes(original)
            self.assertFalse(self.read_stage_view(context, path, "implementation")["authorization"])

    def test_stage_view_remediation_resume_and_read_only_are_declarations_not_authority(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            context = self.init_context(temp)
            state = json.loads(context.read_text())
            state["permissions"]["may_write_code"] = False
            context.write_text(json.dumps(state))
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/current.py"]))
            findings = temp / "findings.json"
            findings.write_text(json.dumps({"work_items": [{"id": "finding-1", "paths": ["src/current.py"]}]}))
            path = temp / "plan.json"
            first = self.run_plan(context, changed, path, "--work-items", str(findings))
            self.assertTrue(first["work_items"])
            resumed = temp / "resumed.json"
            second = self.run_plan(context, changed, resumed, "--work-items", str(findings),
                                   "--previous-plan", str(path))
            self.assertTrue(second["stages"]["implementation"]["reused"])
            view = self.read_stage_view(context, resumed, "implementation")
            self.assertEqual(view["plan_work_items"], second["work_items"])
            self.assertEqual(view["planned_internal_work"][0]["action"], "reuse-candidate")
            self.assertTrue(view["stage_declaration"]["reused"])
            self.assertFalse(view["declared_permissions"]["may_write_code"])
            self.assertEqual(view["checkpoint"], "UNKNOWN")
            self.assertEqual(view["next_action"], "UNKNOWN")
            self.assertEqual(view["plan_provenance"], "UNKNOWN")
            self.assertFalse(view["authorization"])
            self.assertEqual(self.read_stage_view(context, resumed, "remote-gate")["remote_identity"], "UNKNOWN")



    def test_stage_view_binds_only_local_work_item_start_declaration(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            context = self.init_context(temp)
            state = json.loads(context.read_text())
            state["identity"]["head_sha"] = "a" * 40
            state["work_item_start_sha"] = "b" * 40
            context.write_text(json.dumps(state))
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/current.py"]))
            path = temp / "plan.json"
            first_plan = self.run_plan(context, changed, path)
            view = self.read_stage_view(context, path, "implementation")
            self.assertEqual(view["identity"]["work_item_start_sha"], "b" * 40)
            self.assertEqual(view["work_item_start_sha_binding"], "LOCAL_DECLARED")
            self.assertEqual(view["plan_provenance"], "UNKNOWN")
            self.assertEqual(view["next_action"], "UNKNOWN")
            self.assertFalse(view["authorization"])

            state["work_item_start_sha"] = "c" * 40
            context.write_text(json.dumps(state))
            self.assert_stage_view_rejected(context, path, "implementation", "material fingerprints mismatch")
            with self.assertRaisesRegex(ValueError, "previous plan.*same revision"):
                self.run_plan(context, changed, temp / "rejected.json", "--previous-plan", str(path))
            self.assertFalse((temp / "rejected.json").exists())

            state["controller_revision"] += 1
            context.write_text(json.dumps(state))
            changed.write_text(json.dumps(["src/new.py"]))
            second_path = temp / "second.json"
            second = self.run_plan(context, changed, second_path, "--previous-plan", str(path))
            self.assertEqual(second["invalidated_stages"], first_plan["execution_order"])
            self.assertEqual(second["reusable_stages"], [])
            implementation = next(item for item in second["internal_plan"] if item["stage"] == "implementation")
            self.assertEqual(implementation["paths"], ["src/new.py"])
            view = self.read_stage_view(context, second_path, "implementation")
            self.assertEqual(view["identity"]["head_sha"], "a" * 40)
            self.assertEqual(view["identity"]["work_item_start_sha"], "c" * 40)
            self.assertEqual(view["work_item_start_sha_binding"], "LOCAL_DECLARED")
            self.assertFalse(view["authorization"])
            state["identity"]["observed_at"] = "2026-08-05T12:30:00Z"
            context.write_text(json.dumps(state))
            same = self.run_plan(context, changed, temp / "same.json", "--previous-plan", str(second_path))
            self.assertEqual(same["reusable_stages"], second["execution_order"])
            self.assertEqual(same["invalidated_stages"], [])

            state["controller_revision"] += 1
            state["branch"] = "different-target"
            context.write_text(json.dumps(state))
            changed.write_text(json.dumps(["src/other_target.py"]))
            retargeted = self.run_plan(context, changed, temp / "retargeted.json", "--previous-plan", str(second_path))
            self.assertEqual(retargeted["invalidated_stages"], same["execution_order"])
            implementation = next(item for item in retargeted["internal_plan"] if item["stage"] == "implementation")
            self.assertEqual(implementation["paths"], ["src/other_target.py"])

    def test_unknown_work_item_start_does_not_infer_head(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            context = self.init_context(temp)
            state = json.loads(context.read_text())
            state["identity"]["head_sha"] = "a" * 40
            state.pop("work_item_start_sha", None)
            context.write_text(json.dumps(state))
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/initial.py"]))
            unknown_path = temp / "unknown.json"
            unknown = self.run_plan(context, changed, unknown_path)
            view = self.read_stage_view(context, unknown_path, "implementation")
            self.assertIsNone(view["identity"]["work_item_start_sha"])
            self.assertEqual(view["work_item_start_sha_binding"], "UNKNOWN")
            state["work_item_start_sha"] = None
            context.write_text(json.dumps(state))
            same = self.run_plan(context, changed, temp / "null.json", "--previous-plan", str(unknown_path))
            self.assertEqual(same["reusable_stages"], unknown["execution_order"])

            state["controller_revision"] += 1
            state["work_item_start_sha"] = "b" * 40
            context.write_text(json.dumps(state))
            known_path = temp / "known.json"
            known = self.run_plan(context, changed, known_path, "--previous-plan", str(unknown_path))
            self.assertEqual(known["invalidated_stages"], unknown["execution_order"])
            state["controller_revision"] += 1
            state["work_item_start_sha"] = None
            context.write_text(json.dumps(state))
            again = self.run_plan(context, changed, temp / "again.json", "--previous-plan", str(known_path))
            self.assertEqual(again["invalidated_stages"], known["execution_order"])

    def test_historic_known_but_unbound_plan_must_be_replanned(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            context = self.init_context(temp)
            state = json.loads(context.read_text())
            state["work_item_start_sha"] = "b" * 40
            context.write_text(json.dumps(state))
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/previous.py"]))
            legacy_path = temp / "legacy.json"
            current_fingerprints = PLANNER.fingerprint_context
            current_preflight = PLANNER.preflight_stage_inputs

            def legacy_fingerprints(payload):
                return current_fingerprints({**payload, "work_item_start_sha": None})

            def legacy_preflight(payload, fingerprints):
                return current_preflight({**payload, "work_item_start_sha": None}, fingerprints)

            with patch.object(PLANNER, "fingerprint_context", side_effect=legacy_fingerprints), patch.object(
                PLANNER, "preflight_stage_inputs", side_effect=legacy_preflight
            ):
                legacy = self.run_plan(context, changed, legacy_path)
            self.assert_stage_view_rejected(context, legacy_path, "implementation", "material fingerprints mismatch")
            state["controller_revision"] += 1
            context.write_text(json.dumps(state))
            changed.write_text(json.dumps(["src/new.py"]))
            current = self.run_plan(context, changed, temp / "current.json", "--previous-plan", str(legacy_path))
            self.assertEqual(current["invalidated_stages"], legacy["execution_order"])
            implementation = next(item for item in current["internal_plan"] if item["stage"] == "implementation")
            self.assertEqual(implementation["paths"], ["src/new.py"])

    def test_policy_or_permission_change_invalidates_not_discards_planned_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            context = self.init_context(temp)
            state = json.loads(context.read_text())
            state["work_item_start_sha"] = "b" * 40
            context.write_text(json.dumps(state))
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/a.py"]))
            scope = temp / "scope.json"
            scope.write_text(json.dumps(["src/a.py", "src/b.py"]))
            previous = temp / "prior.json"
            first = self.run_plan(context, changed, previous, "--scope-paths", str(scope))
            for group, key, value in (
                ("workflow_policy", "workflow_change_authorized", True),
                ("permissions", "may_write_code", False),
            ):
                with self.subTest(field=key):
                    state["controller_revision"] += 1
                    state[group][key] = value
                    context.write_text(json.dumps(state))
                    path = temp / f"{key}.json"
                    plan = self.run_plan(context, changed, path, "--previous-plan", str(previous))
                    self.assertEqual(plan["invalidated_stages"], first["execution_order"])
                    self.assertEqual(plan["reusable_stages"], [])
                    work = next(item for item in plan["internal_plan"] if item["stage"] == "implementation")
                    self.assertEqual(work["paths"], ["src/a.py", "src/b.py"])
                    view = self.read_stage_view(context, path, "implementation")
                    self.assertFalse(view["authorization"])
                    self.assertEqual(view["plan_provenance"], "UNKNOWN")
                    self.assertEqual(view["work_item_start_sha_binding"], "LOCAL_DECLARED")
                    previous = path

    def test_malformed_work_item_start_cannot_supply_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            context = self.init_context(temp)
            state = json.loads(context.read_text())
            changed = temp / "changed.json"
            changed.write_text(json.dumps(["src/current.py"]))
            for value in ("short", "A" * 40, "g" * 40, 17):
                with self.subTest(value=value):
                    state["work_item_start_sha"] = value
                    context.write_text(json.dumps(state))
                    out = temp / "plan.json"
                    with self.assertRaisesRegex(ValueError, "work_item_start_sha"):
                        self.run_plan(context, changed, out)
                    self.assertFalse(out.exists())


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
