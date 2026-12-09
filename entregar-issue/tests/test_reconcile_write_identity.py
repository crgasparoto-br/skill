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

    def test_comment_requires_complete_readback(self):
        marker_only = {"marker": "sample", "fingerprint": "d"*64}
        self.expect("comment", marker_only, marker_only, "ambiguous")
        comment = {
            **marker_only, "repository": "example/project",
            "work_item_kind": "pull_request", "work_item_number": 10, "author_id": 42,
        }
        observed = {**comment, "comment_id": 20}
        self.expect("comment", comment, observed, "applied")
        for delta in ({"author_id": 99}, {"work_item_number": 11},
                      {"work_item_kind": "issue"}, {"repository": "example/other"},
                      {"fingerprint": "e"*64}, {"comment_id": None},
                      {"work_item_number": "10"}, {"comment_id": True}):
            with self.subTest(delta=delta):
                self.expect("comment", comment, {**observed, **delta}, "ambiguous")
        self.expect("comment", {**comment, "comment_id": 21}, observed, "ambiguous")
        self.expect("comment", comment, {}, "ambiguous")

    def test_terminal_requires_matching_ready_state_and_scope(self):
        term = {
            "repository": "example/project", "issue_number": 3,
            "pull_request_number": 10, "base_ref": "develop",
            "published_handoff_head_sha": "1"*40, "current_head_sha": "1"*40,
        }
        observed = {**term, "status": "READY"}
        self.expect("terminal", term, observed, "applied")
        for delta in ({"status": "UNKNOWN"}, {"status": None}, {"base_ref": "main"},
                      {"issue_number": 4}, {"pull_request_number": 11}, {"current_head_sha": "2"*40}):
            with self.subTest(delta=delta):
                self.expect("terminal", term, {**observed, **delta}, "ambiguous")
        drift = {**term, "current_head_sha": "2"*40}
        self.expect("terminal", drift, {**drift, "status": "READY"}, "ambiguous")

    def test_blob_requires_exact_scope_and_digest_without_retry(self):
        blob = {
            "repository": "example/project", "head_sha": "a" * 40,
            "manifest_path": "evidence/manifest.json", "blob_path": "evidence/shard.json",
            "digest": "b" * 64,
        }
        self.expect("blob", blob, blob, "applied")
        self.expect("blob", {"digest": "sample"}, {"digest": "sample"}, "ambiguous")
        self.expect("blob", blob, {**blob, "digest": "c" * 64}, "ambiguous")
        for field in blob:
            with self.subTest(field=field):
                self.expect("blob", blob, {k: v for k, v in blob.items() if k != field}, "ambiguous")
        for delta in ({"repository": "example/other"}, {"head_sha": "d" * 40},
                      {"manifest_path": "another/manifest.json"}, {"blob_path": "other.json"}):
            self.expect("blob", blob, {**blob, **delta}, "ambiguous")


if __name__ == "__main__":
    main()
