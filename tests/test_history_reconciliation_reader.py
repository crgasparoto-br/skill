import unittest
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256

from scripts.history_reconciliation_anchor import (
    HISTORY_SOURCE_PATH,
    HistoryAnchor,
    derive_history_source,
    verify_history_anchor,
)
from scripts.history_reconciliation_lane import collect_pushed_history_evidence
from scripts.history_reconciliation_proof import ReconciliationError
from scripts.history_reconciliation_reader import read_history_proof
from scripts.history_reconciliation_requirements import (
    HistoryControls,
    verify_history_requirements,
)
from scripts.history_reconciliation_trigger import SESSION_PATH, ProtectedExecution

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

    def source(self):
        return derive_history_source(self.get, repository=REPO, number=17)

    def anchor(self, source):
        target = source.raw.decode().splitlines()
        line = next(i for i, row in enumerate(target, 1) if '"kind"' in row)
        return HistoryAnchor(source.path, line, line, sha256(target[line-1].encode()).hexdigest())

    def test_history_anchor_accepts_exact_source_and_fresh_facts(self):
        source = self.source()
        anchor = self.anchor(source)
        self.assertEqual(source.path, HISTORY_SOURCE_PATH)
        verify_history_anchor(self.get, repository=REPO, number=17, original_source=source.raw,
                              original_sha256=source.sha256, anchor=anchor)

    def test_self_consistent_forged_source_is_rejected(self):
        src = self.source()
        modified = src.raw.replace(b'protected-history-reconciliation-v1', b'protected-history-reconciliation-v2')
        self.assertNotEqual(src.raw, modified)
        with self.assertRaisesRegex(ReconciliationError, "fresh authenticated"):
            verify_history_anchor(self.get, repository=REPO, number=17, original_source=modified,
                                  original_sha256=sha256(modified).hexdigest(), anchor=self.anchor(src))

    def test_rejected_source_path_cannot_expand_frozen_inventory(self):
        src = self.source()
        self.calls.clear()
        with self.assertRaisesRegex(ReconciliationError, "history-only source anchor"):
            verify_history_anchor(self.get, repository=REPO, number=17, original_source=src.raw,
                                  original_sha256=src.sha256, anchor=HistoryAnchor("head/source.py",1,1,D+"0"*24))
        self.assertEqual(self.calls, [])

    def test_anchor_rejects_tampered_interval_and_digest(self):
        src = self.source()
        anchor = self.anchor(src)
        for broken in [HistoryAnchor(src.path,1,999,anchor.sha256),
                       HistoryAnchor(src.path,anchor.start_line,anchor.end_line,"1"*64)]:
            with self.subTest(broken=broken), self.assertRaises(ReconciliationError):
                verify_history_anchor(self.get, repository=REPO, number=17, original_source=src.raw,
                                      original_sha256=src.sha256, anchor=broken)

    def collect(self, checkout=D, event_name="push"):
        execution = ProtectedExecution(
            event_name, "refs/heads/develop", f"{REPO}/{SESSION_PATH}@refs/heads/develop",
            checkout, checkout, 42, 1,
        )
        event = {"repository": {"full_name": REPO}, "ref": execution.ref, "after": checkout,
                 "deleted": False, "forced": False}
        run = {"id":42,"run_attempt":1,"event":"push","path":SESSION_PATH,
               "head_sha":checkout,"head_branch":"develop","repository":{"full_name":REPO},
               "head_repository":{"full_name":REPO}}
        return collect_pushed_history_evidence(self.get, repository=REPO,number=17,
                                               execution=execution,event=event,run=run)

    def test_assemble_read_only_source_from_exact_installed_push(self):
        proof = self.collect()
        self.assertEqual(proof.source, self.source())
        self.assertEqual((proof.base_sha,proof.workflow_sha,proof.run_id,proof.run_attempt), (D,D,42,1))

    def test_default_event_rejected_before_reading_candidate_git(self):
        with self.assertRaisesRegex(ReconciliationError, "installed protected"):
            self.collect(event_name="workflow_run")
        self.assertEqual(self.calls, [])

    def test_stale_push_with_valid_git_graph_has_no_authority(self):
        with self.assertRaisesRegex(ReconciliationError, "drifted from installed workflow"):
            self.collect(checkout="f"*40)

    def reviewer_inputs(self):
        evidence = self.collect()
        anchor = self.anchor(evidence.source)
        controls = HistoryControls(REPO,17,D,H,P,15368,"8"*64,frozenset({"p","n","r"}))
        row = {
            "candidate_key":"history-bound",
            "analysis":"Verified Git parents prove ancestry without changing the protected tree.",
            "sources":[{"path":anchor.path,"start_line":anchor.start_line,
                        "end_line":anchor.end_line,"sha256":anchor.sha256}],
            "controls":[{"kind":kind,"test_case_id":test,"rationale":"Direct fixture for the exact control."}
                        for kind,test in [("positive","p"),("negative","n"),("regression","r")]],
        }
        return evidence, controls, [row]

    def check_requirements(self, evidence, controls, rows):
        return verify_history_requirements(rows, requirements=[{"candidate_key":"history-bound"}],
                                           git_evidence=evidence, technical=controls, required_app_id=15368)

    def test_existing_matrix_verifier_accepts_only_an_exact_history_source(self):
        evidence, controls, rows = self.reviewer_inputs()
        self.check_requirements(evidence,controls,rows)
        rows[0]["sources"][0]["path"] = "head/unrelated.py"
        with self.assertRaisesRegex(ValueError,"source not in frozen"):
            self.check_requirements(evidence,controls,rows)

    def test_wrong_app_or_head_cannot_satisfy_review_matrix(self):
        evidence, controls, rows = self.reviewer_inputs()
        for diff in [{"app_id":3},{"head_sha":"9"*40},{"preview_sha":"f"*40}]:
            with self.subTest(diff=diff), self.assertRaisesRegex(ReconciliationError,"exact history target"):
                self.check_requirements(evidence, replace(controls, **diff), rows)

    def test_missing_technical_control_cannot_pass(self):
        evidence, controls, rows = self.reviewer_inputs()
        with self.assertRaisesRegex(ValueError,"absent, failed or skipped"):
            self.check_requirements(evidence,replace(controls,passed_ids=frozenset({"p","r"})),rows)
