"""Replay the advisory consumer without granting it writing authority."""
import importlib
import json
import sys
import unittest
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from scripts.history_reconciliation_anchor import (
    HISTORY_SOURCE_PATH,
    FrozenHistorySource,
)
from scripts.history_reconciliation_delivery import (
    JOB,
    ProtectedBundlePin,
    verify_history_delivery,
)
from scripts.history_reconciliation_lane import HistoryLaneEvidence
from scripts.history_reconciliation_proof import ReconciliationError
from scripts.history_reconciliation_trigger import SESSION_PATH

D, H, P = (x * 40 for x in "abc")
REPO = "example/skill"
API = "https://api.example.invalid"
WEB = "https://code.example.invalid"


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        body = {"kind": "protected-history-reconciliation-v1", "repository": REPO,
                "pull_request": 17, "develop": {"sha": D}, "head": {"sha": H}, "preview": {"sha": P}}
        raw = json.dumps(body, sort_keys=True, indent=2).encode() + b"\n"
        self.fresh = HistoryLaneEvidence(FrozenHistorySource(HISTORY_SOURCE_PATH, raw, sha256(raw).hexdigest()),
                                         D, D, 42, 1)
        first = raw.splitlines()[1]
        self.matrix = [{
            "candidate_key": "history-bound",
            "analysis": "The bounded fixture tests technical evidence linkage.",
            "sources": [{"path": HISTORY_SOURCE_PATH, "start_line": 2, "end_line": 2,
                         "sha256": sha256(first).hexdigest()}],
            "controls": [{"kind": kind, "test_case_id": case, "rationale": "Distinct fixture evidence."}
                         for kind, case in (("positive", "p"), ("negative", "n"), ("regression", "r"))],
        }]
        self.pin = ProtectedBundlePin(REPO, 5, 17, D, H, P, 42, 1, 9, 15368, 195, "7" * 64, API, WEB)
        x = self.pin
        repo = {"id": 5, "full_name": x.repository}
        self.run = {"id": 42, "run_attempt": 1, "event": "push", "path": SESSION_PATH,
                    "head_sha": x.base, "head_branch": "develop", "repository": repo,
                    "head_repository": repo, "status": "completed", "conclusion": "success"}
        self.job = {"id": 9, "run_id": 42, "run_attempt": 1, "name": JOB, "head_sha": x.base,
                    "status": "completed", "conclusion": "success", "started_at": "2026-12-06T23:00:00Z",
                    "completed_at": "2026-12-06T23:01:00Z",
                    "check_run_url": f"{API}/repos/{x.repository}/check-runs/9"}
        self.check = {"id": 9, "app": {"id": x.app}, "name": JOB, "head_sha": x.base,
                      "status": "completed", "conclusion": "success",
                      "details_url": f"{WEB}/{x.repository}/actions/runs/42/job/9"}
        self.launch = {"base":x.base,"head":x.head,"preview":x.preview,"repository":x.repository,
                       "pull_request":17,"run":42,"attempt":1,"job":9,"launch_sha256":x.launch_sha256}
        scripts = Path(__file__).resolve().parents[1] / "entregar-issue" / "scripts"
        with patch.object(sys, "path", [str(scripts), *sys.path]):
            self.verify = importlib.import_module("validate_native_actions_evidence").check_test_execution
            derive = importlib.import_module("build_test_candidate_index").collect
        junit = b'<testsuite><testcase classname="s" name="p"/><testcase classname="s" name="n"/><testcase classname="s" name="r"/></testsuite>'
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "pytest-exact-head.xml"
            path.write_bytes(junit)
            self.index = derive(path,x.head)
        log = b"three controlled offline test cases passed"
        self.members = {"history-execution.json": json.dumps(self.launch).encode(),
                        self.fresh.source.path:self.fresh.source.raw,
                        "pytest-exact-head.xml":junit, "pytest-exact-head.log":log,
                        "test-candidate-index.json":json.dumps(self.index).encode(),
                        "test-execution-facts.json":json.dumps({"subject_sha":x.head,"verification":"passed",
                            "execution":{"exit_code":0,"command":"pytest","log_path":"pytest-exact-head.log",
                                         "log_sha256":sha256(log).hexdigest()}}).encode()}
        for control in self.matrix[0]["controls"]:
            control["test_case_id"] = "s::" + control["test_case_id"]

    def request(self, change_artifact=None, change_raw=None):
        with BytesIO() as stream:
            with ZipFile(stream, "w") as z:
                for name, body in self.members.items():
                    z.writestr(name,body)
            raw = stream.getvalue()
        x = self.pin
        art = {"id": 195,"name":f"history-advisory-pr-17-{x.head}-attempt-1","expired":False,
               "digest":"sha256:"+sha256(raw).hexdigest(),"size_in_bytes":len(raw),
               "created_at":"2026-12-06T23:00:30Z",
               "workflow_run":{"id":42,"repository_id":5,"head_repository_id":5,
                               "head_branch":"develop","head_sha":x.base}}
        if change_artifact:
            change_artifact(art)
        return verify_history_delivery(pin=x,run=self.run,job=self.job,check=self.check,artifact=art,
            raw=change_raw(raw) if change_raw else raw, recollect=lambda:self.fresh,
            rebuild_index=self.verify, matrix=self.matrix, requirements=[{"candidate_key":"history-bound"}])

    def test_good_advisory_is_only_validation(self):
        self.assertIsNone(self.request())

    def test_foreign_check_app_is_rejected(self):
        self.check["app"]["id"] = 10
        with self.assertRaisesRegex(ReconciliationError, "check provenance"):
            self.request()

    def test_zip_bytes_are_checked_prior_to_open(self):
        with self.assertRaisesRegex(ReconciliationError, "original bounded archive"):
            self.request(change_raw=lambda x:x[:-1])

    def test_late_upload_is_rejected(self):
        with self.assertRaisesRegex(ReconciliationError, "artifact origin"):
            self.request(change_artifact=lambda x:x.update(created_at="2026-12-06T23:01:01Z"))

    def test_untrusted_launch_mismatch(self):
        self.members["history-execution.json"] = json.dumps(dict(self.launch,launch_sha256="9"*64)).encode()
        with self.assertRaisesRegex(ReconciliationError, "launch binding"):
            self.request()

    def test_index_from_the_wrong_head_even_rehashed_is_rejected(self):
        self.members["test-candidate-index.json"] = json.dumps(dict(self.index,subject_sha="9"*40)).encode()
        with self.assertRaisesRegex(ValueError, "index differs"):
            self.request()

    def test_attempt_drift_during_fresh_read_is_rejected(self):
        self.fresh = replace(self.fresh, run_attempt=2)
        with self.assertRaisesRegex(ReconciliationError, "fresh, exact evidence"):
            self.request()

    def test_ordinary_pull_request_evidence_is_not_the_protected_producer(self):
        self.run["event"] = "pull_request"
        with self.assertRaisesRegex(ReconciliationError, "successful protected push"):
            self.request()

    def test_launch_rejects_non_integer_even_if_comparison_would_match(self):
        for name, value in (("attempt", True), ("attempt", 1.0), ("run", 42.0),
                            ("pull_request", 17.0), ("job", 9.0)):
            with self.subTest(name=name, value=value):
                supplied = dict(self.launch)
                supplied[name] = value
                self.members["history-execution.json"] = json.dumps(supplied).encode()
                with self.assertRaisesRegex(ReconciliationError, "launch binding"):
                    self.request()

    def test_actions_attempt_requires_exact_integer(self):
        for obj in (self.run, self.job):
            for invalid in (True, 1.0):
                with self.subTest(invalid=invalid, keys=tuple(obj)):
                    obj["run_attempt"] = invalid
                    try:
                        with self.assertRaisesRegex(ReconciliationError, "non-integer identity"):
                            self.request()
                    finally:
                        obj["run_attempt"] = 1

    def test_nested_artifact_repo_id_requires_exact_integer(self):
        def change(record):
            record["workflow_run"]["repository_id"] = 5.0

        with self.assertRaisesRegex(ReconciliationError, "non-integer identity"):
            self.request(change_artifact=change)
