import unittest
from copy import deepcopy

from scripts.history_reconciliation_proof import ReconciliationError
from scripts.history_reconciliation_reader import read_history_proof

D, M, H, P, T = (letter * 40 for letter in "abcde")
REPO = "example/skill"


class TestHistoryRead(unittest.TestCase):
    def setUp(self):
        self.prefix = f"/repos/{REPO}"
        self.calls = []
        self.pr = {
            "number": 17, "state": "open", "draft": False,
            "base": {"sha": D, "ref": "develop", "repo": {"full_name": REPO}},
            "head": {"sha": H, "ref": f"reconcile/119-history/{M}", "repo": {"full_name": REPO}},
            "merge_commit_sha": P, "changed_files": 0,
        }
        self.objects = {}
        for obj, parents in [(D, []), (M, []), (H, [D, M]), (P, [D, H])]:
            self.objects[obj] = {"sha": obj, "tree": {"sha": T},
                                 "parents": [{"sha": x} for x in parents]}

    def get(self, path):
        self.calls.append(path)
        self.assertTrue(path.startswith(self.prefix + "/"))
        tail = path.removeprefix(self.prefix)
        if tail == "/pulls/17":
            return deepcopy(self.pr)
        if tail in {"/git/ref/heads/develop", "/git/ref/heads/main"}:
            branch = tail.split("/")[-1]
            return {"ref": f"refs/heads/{branch}", "object": {"type": "commit", "sha": D if branch == "develop" else M}}
        if tail.startswith("/git/commits/"):
            return deepcopy(self.objects[tail.split("/")[-1]])
        raise AssertionError(f"Unexpected read: {path}")

    def prove(self, getter=None):
        return read_history_proof(getter or self.get, repository=REPO, number=17)

    def test_precise_read_inventory_only(self):
        proof = self.prove()
        self.assertEqual(proof.preview.sha, P)
        snapshots = ["/git/ref/heads/develop", "/git/ref/heads/main", "/pulls/17"]
        objects = [f"/git/commits/{x}" for x in [D, M, H, P]]
        self.assertEqual(self.calls, [self.prefix + r for r in snapshots + objects + snapshots])

    def test_foreign_git_response_and_missing_preview_fail(self):
        self.objects[P]["sha"] = H
        with self.assertRaisesRegex(ReconciliationError, "foreign commit"):
            self.prove()
        self.pr["merge_commit_sha"] = None
        with self.assertRaisesRegex(ReconciliationError, "bad Git object"):
            self.prove()

    def test_second_snapshot_drift_rejected(self):
        def getter(path):
            row = self.get(path)
            if path.endswith("/git/ref/heads/main") and self.calls.count(path) == 2:
                row["object"]["sha"] = "f"*40
            return row
        with self.assertRaisesRegex(ReconciliationError, "drifted"):
            self.prove(getter)

    def test_stale_base_or_draft_is_rejected_before_commit_reads(self):
        for mut in ("stale", "draft"):
            with self.subTest(mut=mut):
                self.calls.clear()
                self.pr["base"]["sha"] = M if mut == "stale" else D
                self.pr["draft"] = mut == "draft"
                with self.assertRaisesRegex(ReconciliationError, "open ready base"):
                    self.prove()
                self.assertFalse(any("/git/commits/" in x for x in self.calls))

    def test_repository_segments_cannot_escape_route(self):
        with self.assertRaisesRegex(ReconciliationError, "invalid protected route"):
            read_history_proof(self.get, repository="../skill", number=17)
        self.assertEqual(self.calls, [])
