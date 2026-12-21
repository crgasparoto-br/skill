from copy import deepcopy
import importlib.util
from pathlib import Path

import unittest

spec = importlib.util.spec_from_file_location(
    "readonly_evidence",
    Path(__file__).resolve().parents[1] / "scripts/check_github_readonly_evidence.py",
)
assert spec and spec.loader
validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validator)


def inputs():
    base, head, preview, tree, common = (digit * 40 for digit in "abcdef"[:5])
    start = {
        "repository": "owner/repo", "pr": 1, "base": base, "head": head,
        "preview": preview, "tree": tree, "merge_base": common,
        "preview_parents": [base, head], "pr_files_complete": True,
        "diff_complete": True, "pr_paths": ["src/main.py", "tests/test_main.py"],
        "diff_paths": ["tests/test_main.py", "src/main.py"], "changed_file_count": 2,
    }
    required = {
        "name": "Required CI", "workflow": ".github/workflows/ci.yml",
        "app_id": 15368, "event": "pull_request", "run_head": head,
        "tested_sha": preview, "run": 123, "attempt": 2, "steps": ["test"],
    }
    seen = {
        **required, "job": 456, "status": "completed", "conclusion": "success",
        "workflow_verified": True, "steps": {"test": "success"},
    }
    return start, deepcopy(start), [required], [seen]


class TestReadOnlyProof(unittest.TestCase):
    def test_accepts_concordant_head_and_preview(self):
        self.assertEqual(validator.verify_snapshot(*inputs()), [])

    def test_rejects_changed_identity(self):
        cases = [(key, "0" * 40) for key in ("head", "base", "preview", "tree")]
        for key, wrong in cases + [("preview_parents", [])]:
            with self.subTest(key=key):
                data = inputs()
                data[1][key] = wrong
                self.assertEqual(validator.verify_snapshot(*data), ["identity-unproved-or-changed"])

    def test_rejects_incomplete_or_divergent_paths(self):
        for key, wrong in [
            ("pr_files_complete", False), ("diff_complete", False),
            ("changed_file_count", 3), ("diff_paths", ["src/main.py"]),
            ("pr_paths", ["src/main.py", "src/main.py"]),
        ]:
            with self.subTest(key=key):
                data = inputs()
                data[0][key] = wrong
                self.assertEqual(validator.verify_snapshot(*data), ["diff-incomplete-or-divergent"])

    def test_rejects_wrong_or_missing_ci_proof(self):
        for key, wrong in [
            ("app_id", 13), ("workflow", ".github/workflows/other.yml"),
            ("event", "push"), ("run", 99), ("attempt", 1),
            ("run_head", "0" * 40), ("tested_sha", "0" * 40),
            ("workflow_verified", False), ("conclusion", "skipped"),
            ("conclusion", "neutral"), ("conclusion", "cancelled"),
            ("status", "in_progress"), ("steps", {}), ("steps", {"test": "skipped"}),
        ]:
            with self.subTest(key=key, wrong=wrong):
                data = inputs()
                data[3][0][key] = wrong
                self.assertTrue(validator.verify_snapshot(*data))

    def test_no_ci_definition_or_two_possible_jobs_fail_closed(self):
        start, end, required, observed = inputs()
        self.assertTrue(validator.verify_snapshot(start, end, [], observed))
        self.assertTrue(validator.verify_snapshot(start, end, required, observed * 2))
