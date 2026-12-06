import unittest
from dataclasses import replace

from scripts.history_reconciliation_proof import ReconciliationError
from scripts.history_reconciliation_trigger import (
    SESSION_PATH,
    ProtectedExecution,
    require_protected_develop_push,
)

D = "a" * 40
MAIN = "b" * 40
REPO = "example/skill"


class TestProtectedPush(unittest.TestCase):
    def setUp(self):
        self.runtime = ProtectedExecution(
            "push", "refs/heads/develop", f"{REPO}/{SESSION_PATH}@refs/heads/develop", D, D, 91, 1
        )
        self.event = {"repository": {"full_name": REPO}, "ref": "refs/heads/develop", "after": D,
                      "deleted": False, "forced": False}
        self.run_row = {"id": 91, "run_attempt": 1, "event": "push", "path": SESSION_PATH,
                        "head_branch": "develop", "head_sha": D, "repository": {"full_name": REPO},
                        "head_repository": {"full_name": REPO}}

    def verify(self):
        return require_protected_develop_push(self.runtime, self.event, self.run_row,
                                              repository=REPO, live_develop=D)

    def test_exact_push_and_explicitly_bound_rerun(self):
        self.verify()
        self.runtime = replace(self.runtime, attempt=2)
        with self.assertRaisesRegex(ReconciliationError, "Actions run"):
            self.verify()
        self.run_row["run_attempt"] = 2
        self.verify()

    def test_pr_event_running_default_checkout_is_rejected(self):
        self.runtime = replace(self.runtime, event_name="pull_request_target",
                               workflow_sha=MAIN, checkout_sha=MAIN)
        with self.assertRaisesRegex(ReconciliationError, "installed protected"):
            self.verify()

    def test_candidate_or_stale_checkout_is_rejected_even_for_push(self):
        for patch in [{"checkout_sha": MAIN}, {"workflow_sha": MAIN},
                      {"workflow_ref": f"{REPO}/{SESSION_PATH}@refs/heads/untrusted"}]:
            with self.subTest(patch=patch), self.assertRaisesRegex(ReconciliationError, "installed protected"):
                original = self.runtime
                try:
                    self.runtime = replace(original, **patch)
                    self.verify()
                finally:
                    self.runtime = original

    def test_wrong_event_or_attempt_is_rejected(self):
        for field, val in [("id", 92), ("run_attempt", 2), ("event", "workflow_run"),
                           ("head_sha", MAIN), ("head_repository", {"full_name": "fork/skill"})]:
            with self.subTest(field=field), self.assertRaisesRegex(ReconciliationError, "Actions run"):
                old = self.run_row[field]
                try:
                    self.run_row[field] = val
                    self.verify()
                finally:
                    self.run_row[field] = old

    def test_noncanonical_push_is_rejected(self):
        for name, val in [("forced", True), ("deleted", True), ("after", MAIN), ("ref", "refs/heads/main")]:
            with self.subTest(name=name), self.assertRaisesRegex(ReconciliationError, "push event"):
                old = self.event[name]
                try:
                    self.event[name] = val
                    self.verify()
                finally:
                    self.event[name] = old
