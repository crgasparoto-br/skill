import importlib.util
from pathlib import Path
from unittest import TestCase, main

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/reconcile_write.py"
SPEC = importlib.util.spec_from_file_location("reconcile_write_under_test", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
reconcile = MODULE.reconcile

P = {
    "repository": "example/project",
    "pull_request_number": 10,
    "base_ref": "develop",
    "base_sha": "1" * 40,
    "head_repository": "example/project",
    "head_ref": "work",
    "head_sha": "2" * 40,
}
C = {
    "repository": "example/project",
    "ref": "refs/heads/work",
    "head_sha": "2" * 40,
    "tree_sha": "3" * 40,
}


class Contract(TestCase):
    def expect(self, op, e, o, state):
        r = reconcile(op, e, o)
        self.assertEqual(r["status"], state)
        self.assertFalse(r["retry_allowed"])
        self.assertEqual(
            r["action"], "confirm-success" if state == "applied" else "block"
        )

    def test_complete_pr(self):
        self.expect("pull-request", P, P, "applied")

    def test_complete_commit(self):
        self.expect("commit", C, C, "applied")

    def test_incomplete_readback(self):
        for k in P:
            with self.subTest(field=k):
                self.expect(
                    "pull-request",
                    P,
                    {a: v for a, v in P.items() if a != k},
                    "ambiguous",
                )

    def test_unknown_create_receipt(self):
        self.expect("pull-request", {**P, "pull_request_number": None}, P, "ambiguous")

    def test_new_base_calls_for_review(self):
        self.expect("pull-request", P, {**P, "base_sha": "4" * 40}, "ambiguous")

    def test_concurrent_commit_is_not_absence(self):
        self.expect(
            "commit", C, {**C, "head_sha": "4" * 40, "tree_sha": "5" * 40}, "ambiguous"
        )

    def test_numeric_identity_is_typed(self):
        self.expect("pull-request", P, {**P, "pull_request_number": "10"}, "ambiguous")

    def test_comment_regression(self):
        v = {"marker": "sample", "fingerprint": "sample-digest"}
        self.expect("comment", v, v, "applied")

    def test_blob_regression(self):
        self.expect("blob", {"digest": "sample"}, {"digest": "sample"}, "applied")


if __name__ == "__main__":
    main()
