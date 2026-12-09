import importlib
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
preflight = importlib.import_module("preflight_capabilities")
PreflightError = preflight.PreflightError
derive_required = preflight.derive_required
capability_block = importlib.import_module("stage_runtime").capability_block

CONFIG = json.loads((ROOT.parent / "config/capabilities.json").read_text())
IDENTITY = {"pull_request": 3}
PLAN = {"schema_version": 2, "stages": {}, "required_gates": [], "domain_requests": []}


class CanonicalPreflight(unittest.TestCase):
    def test_visual_gate_or_post_implementation_request(self):
        requests = [{"skill": "design-interface", "mode": "internal-verification",
                     "phase": "post-implementation"}]
        for plan in ({**PLAN, "required_gates": ["visual"]}, {**PLAN, "domain_requests": requests}):
            with self.subTest(plan=plan):
                self.assertIn("visual-validation", derive_required(
                    "specialties", CONFIG, plan, IDENTITY, "connector-only"))
        pre_work = {**requests[0], "phase": "pre-implementation"}
        self.assertNotIn("visual-validation", derive_required(
            "specialties", CONFIG, {**PLAN, "domain_requests": [pre_work]}, IDENTITY, "connector-only"))

    def test_pr_scope_requires_ci_read_but_does_not_prove_it(self):
        status = capability_block("readiness", CONFIG, PLAN, None,
                                  identity=IDENTITY, adapter="connector-only")
        self.assertEqual(status["status"], "UNKNOWN")
        self.assertEqual({r["capability"]: r["state"] for r in status["results"]}["ci-read"], "UNKNOWN")

    def test_ambiguous_or_conflicting_scope_fails_closed(self):
        for identity in ({"remote": True}, {"pull_request": True}, {"pull_request": 3, "pull_request_number": 4}):
            with self.subTest(identity=identity), self.assertRaises(PreflightError):
                derive_required("readiness", CONFIG, PLAN, identity, "connector-only")

    def test_consumer_rejects_omitted_or_added_inventory(self):
        base = derive_required("specialties", CONFIG, PLAN, IDENTITY, "connector-only")
        req = lambda n: {"capability": n, "state": "PASS", "evidence": "test fixture"}
        visual = {**PLAN, "required_gates": ["visual"]}
        for plan, inventory in ((visual, base), (PLAN, [*base, "visual-validation"])):
            supplied = {"schema_version": 1, "stage": "specialties", "status": "READY",
                        "required": inventory, "results": [req(n) for n in inventory]}
            with self.subTest(plan=plan):
                status = capability_block("specialties", CONFIG, plan, supplied,
                                          identity=IDENTITY, adapter="connector-only")
                self.assertEqual(status["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
