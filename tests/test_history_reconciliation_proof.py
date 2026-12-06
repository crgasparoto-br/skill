"""Use Git objects generated in disposable repositories, not invented ancestry."""
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from scripts.history_reconciliation_proof import (
    Commit,
    ReconciliationError,
    Snapshot,
    prove_reconciliation,
)


class Graph:
    def __init__(self, path: Path):
        self.path = path
        self.git("init", "-q")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "user.name", "Fixture history test")

    def git(self, *args: str, data: str | None = None) -> str:
        return subprocess.run(
            ["git", "-C", str(self.path), *args], input=data, check=True,
            text=True, capture_output=True,
        ).stdout.strip()

    def tree(self, value: str) -> str:
        b = self.git("hash-object", "-w", "--stdin", data=value)
        return self.git("mktree", data=f"100644 blob {b}\tevidence.txt\n")

    def commit(self, contents: str, label: str, *p: Commit) -> Commit:
        tree = self.tree(contents)
        options = [part for obj in p for part in ("-p", obj.sha)]
        sha = self.git("commit-tree", tree, *options, data=label + "\n")
        return self.get(sha)

    def get(self, sha: str) -> Commit:
        parents = self.git("show", "-s", "--format=%P", sha).split()
        return Commit(sha, self.git("rev-parse", f"{sha}^{{tree}}"), tuple(parents))

    def snapshot(self, develop: Commit, main: Commit, head: Commit, preview: Commit) -> Snapshot:
        return Snapshot("example/skill", 17, "develop", "example/skill",
                        f"reconcile/119-history/{main.sha}", develop.sha, main.sha, head.sha, preview.sha, 0)


class TestHistoryReconciliation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.graph = Graph(Path(tmp.name))
        self.common = self.graph.commit("v1", "common")
        self.develop = self.graph.commit("v2", "develop", self.common)
        self.main = self.graph.commit("v1", "main-only history", self.common)
        self.head = self.graph.commit("v2", "reconcile", self.develop, self.main)
        self.preview = self.graph.commit("v2", "develop merge preview", self.develop, self.head)
        self.snapshot = self.graph.snapshot(self.develop, self.main, self.head, self.preview)

    def prove(self, initial=None, refreshed=None, **overrides):
        a = self.snapshot if initial is None else initial
        b = a if refreshed is None else refreshed
        fields = {
            "expected_repository": "example/skill", "expected_pull_request": 17,
            "develop": self.develop, "main": self.main, "head": self.head, "preview": self.preview,
        }
        return prove_reconciliation(a, b, **{**fields, **overrides})

    def test_same_tree_real_graph_proof_and_stable_digest(self):
        proof = self.prove()
        self.assertEqual(proof.develop.tree, proof.preview.tree)
        self.assertEqual(proof.head.parents[1], proof.main.sha)
        self.assertEqual(len(proof.digest()), 64)
        self.assertEqual(self.prove().canonical(), proof.canonical())

    def test_stale_tip_or_preview_rejected_even_if_bytes_unchanged(self):
        for field in ("main", "develop", "preview"):
            with self.subTest(field=field), self.assertRaisesRegex(ReconciliationError, "drifted"):
                self.prove(refreshed=replace(self.snapshot, **{field: self.common.sha}))

    def test_wrong_repo_wrong_branch_or_unplanned_files(self):
        for obj in (replace(self.snapshot, head_repository="another/skill"),
                    replace(self.snapshot, target_ref="main"),
                    replace(self.snapshot, head_ref="arbitrary"),
                    replace(self.snapshot, changed_files=1)):
            with self.subTest(obj=obj), self.assertRaises(ReconciliationError):
                self.prove(initial=obj)

    def test_same_bytes_cherry_pick_does_not_carry_main_ancestry(self):
        h = self.graph.commit("v2", "same tree, missing main ancestry", self.develop)
        self.assertEqual(h.tree, self.develop.tree)
        p = self.graph.commit("v2", "candidate preview", self.develop, h)
        s = self.graph.snapshot(self.develop, self.main, h, p)
        with self.assertRaisesRegex(ReconciliationError, "canonical ordered parents"):
            self.prove(initial=s, head=h, preview=p)

    def test_preview_parent_order_and_content_mutation_fail(self):
        wrong_order = self.graph.commit("v2", "wrong", self.head, self.develop)
        changed = self.graph.commit("altered", "content mutation", self.develop, self.head)
        for p, reason in ((wrong_order, "ordered"), (changed, "content")):
            with self.subTest(p=p), self.assertRaisesRegex(ReconciliationError, reason):
                self.prove(initial=replace(self.snapshot, preview=p.sha), preview=p)

    def test_two_consecutive_conventional_cycles(self):
        develop, main = self.develop, self.main
        for i in range(2):
            data = f"v{i+2}"
            h = self.graph.commit(data, f"reconcile {i}", develop, main)
            p = self.graph.commit(data, f"develop merge {i}", develop, h)
            s = self.graph.snapshot(develop, main, h, p)
            self.prove(initial=s, develop=develop, main=main, head=h, preview=p)
            promotion = self.graph.commit(data, f"main promotion {i}", main, p)
            self.assertEqual(p.tree, promotion.tree)
            self.assertEqual(promotion.parents, (main.sha, p.sha))
            develop = self.graph.commit(f"v{i+3}", f"next develop delivery {i}", p)
            main = promotion

if __name__ == "__main__":
    unittest.main()
