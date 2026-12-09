import importlib
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
subject = importlib.import_module("observe_native_advisory")
HEAD = "a"*40
BASE = "b"*40
PREVIEW = "c"*40
CANDIDATE = subject.Suite(subject.REPOSITORY_ID, 5, 393517739, HEAD, BASE,
                          PREVIEW, 8, 1, 10)
JOBS = 12


class AdvisoryTest(unittest.TestCase):
    def check(self, origins, sources, archive=None):
        archive = archive or subject.BoundZip(1, "sha256:"+"2"*64, b"fixture")
        with patch.object(subject, "observe", side_effect=origins), \
             patch.object(subject, "unchanged_workflow_sources", side_effect=sources) as source, \
             patch.object(subject, "read_bound_zip", return_value=archive) as transport:
            result = subject.advisory(CANDIDATE, "develop", get=None, pages=None, download=None)
            return result, source.call_count, transport.call_count

    def test_transport_never_grants_merge(self):
        origin = (CANDIDATE, JOBS)
        out, sources, transports = self.check([origin, origin], [True, True])
        self.assertEqual(out["status"], "TRANSPORT_OBSERVED_ONLY")
        self.assertEqual([out[k] for k in ("merge_authority", "independent_review", "semantic_certification")], ["NOT_ASSERTED"]*3)
        self.assertEqual((sources, transports), (2, 1))

    def test_source_change_rejects_before_transport(self):
        self.assertEqual(self.check([(CANDIDATE,JOBS)], [False]),
                         ({"status":"ORIGIN_UNPROVEN"},1,0))

    def test_newer_invalid_run_does_not_fall_back(self):
        make = lambda i, concl: {"id":i,"run_number":i,"check_suite_id":i,
                "workflow_id":393517739,"head_sha":HEAD,"path":subject.ROUTES["develop"][1],
                "event":"pull_request","conclusion":concl,"pull_requests":[]}
        rollout = [make(1,"success"),make(2,"failure")]
        result = subject.resolve_run("develop", subject.Target(5,HEAD,BASE,PREVIEW),
                                      lambda path: {"total_count":2,"workflow_runs":rollout})
        self.assertEqual(result["id"],2)
        self.assertEqual(result["conclusion"],"failure")

    def test_job_change_while_reading_never_recognizes_transport(self):
        before = (CANDIDATE,JOBS)
        after = (CANDIDATE,14)
        self.assertEqual(self.check([before, after], [True, True]),
                         ({"status":"ORIGIN_CHANGED"},2,1))

    def test_unknown_target_does_not_consume_historical_artifact(self):
        self.assertEqual(self.check([None], []), ({"status":"ORIGIN_UNPROVEN"},0,0))

    def test_cli_never_falls_back_to_closed_pr_artifact(self):
        def api(path, method="GET", **kw):
            self.assertEqual((path, method, kw), ("/repos/crgasparoto-br/skill/pulls/5","GET",{}))
            return {"state":"closed","number":5}
        self.assertEqual(subject.inspect_pull_request(5, api=api, paginate=None),
                         {"status":"ORIGIN_UNPROVEN"})

    def test_cli_rechecks_tip_after_observation(self):
        def api(path, method="GET", **kw):
            self.assertEqual(method,"GET")
            if path.endswith("/pulls/5"):
                return {"number":5,"state":"open","base":{"ref":"develop"},"head":{"sha":HEAD}}
            self.assertTrue(path.endswith("/branches/develop"))
            return {"commit":{"sha":tips.pop(0)}}
        tips = [BASE, "f"*40]
        with patch.object(subject, "observe", return_value=(CANDIDATE,JOBS)), \
             patch.object(subject, "advisory", return_value={"status":"TRANSPORT_OBSERVED_ONLY"}):
            self.assertEqual(subject.inspect_pull_request(5, api=api, paginate=None),
                             {"status":"ORIGIN_CHANGED"})
