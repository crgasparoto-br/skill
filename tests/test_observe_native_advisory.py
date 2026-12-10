import importlib
import json
import sys
import unittest
from copy import deepcopy
from io import BytesIO
from os import environ
from pathlib import Path
from unittest.mock import patch
from warnings import catch_warnings, simplefilter
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
subject = importlib.import_module("observe_native_advisory")
HEAD = "a"*40
BASE = "b"*40
PREVIEW = "c"*40
CANDIDATE = subject.Suite(subject.REPOSITORY_ID, 5, 393517739, HEAD, BASE,
                          PREVIEW, 8, 1, 10)
JOBS = 12


def event_json(*, branch="develop", base=BASE, preview=PREVIEW, number=5):
    return json.dumps({
        "repository": {"full_name": subject.SLUG},
        "pull_request": {"number": number, "merge_commit_sha": preview,
                         "base": {"ref": branch, "sha": base}, "head": {"sha": HEAD}},
    })


def event_zip(values):
    data = BytesIO()
    with catch_warnings(), ZipFile(data, "w") as archive:
        simplefilter("ignore", UserWarning)
        for value in values:
            archive.writestr("certification-event.json", value)
    return data.getvalue()


class AdvisoryTest(unittest.TestCase):
    def check(self, origins, sources, archive=None):
        archive = archive or subject.BoundZip(1, "sha256:"+"2"*64, event_zip([event_json()]))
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

    def test_requires_one_bounded_unambiguous_event(self):
        origin = (CANDIDATE, JOBS)
        valid = event_json()
        for members in ([], [valid, valid], ["x" * (subject.MAX_BODY + 1)],
                        [valid.replace('"number": 5', '"number": 5, "number": 5')], [event_json(number=True)]):
            with self.subTest(count=len(members)):
                blob = event_zip(members)
                out, _, _ = self.check([origin], [True], subject.BoundZip(1, "sha256:"+"2"*64, blob))
                self.assertEqual(out, {"status": "EVIDENCE_UNPROVEN"})

    def test_main_uses_the_same_identity_envelope(self):
        subject.require_frozen_event(event_zip([event_json(branch="main")]), CANDIDATE, "main")
        with self.assertRaises(ValueError):
            subject.require_frozen_event(event_zip([event_json()]), CANDIDATE, "main")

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

class AdvisoryTransportTest(unittest.TestCase):
    """Stub only the external GitHub transport; keep the verifier and binder real."""

    def exercise(self, change=None):
        prefix = f"/repos/{subject.SLUG}"
        repo = {"id": subject.REPOSITORY_ID, "full_name": subject.SLUG}
        workflow, path, producer, validator = subject.ROUTES["develop"]
        run_url = f"{prefix}/actions/runs/8"
        meta_url = f"{prefix}/actions/artifacts/21"
        run = {
            "id": 8, "run_number": 1, "workflow_id": workflow, "path": path, "run_attempt": 1,
            "check_suite_id": 10, "event": "pull_request", "head_sha": HEAD, "pull_requests": [{"number": 5}],
            "status": "completed", "conclusion": "success", "repository": repo, "head_repository": repo,
        }
        pr = {
            "state": "open", "number": 5, "head": {"sha": HEAD, "repo": repo},
            "base": {"sha": BASE, "ref": "develop", "repo": repo}, "merge_commit_sha": PREVIEW,
        }
        check = {
            "id": JOBS, "name": validator, "head_sha": HEAD, "app": {"id": subject.APP_ID},
            "check_suite": {"id": 10}, "status": "completed", "conclusion": "success",
            "details_url": f"https://github.example/{subject.SLUG}/actions/runs/8/job/{JOBS}",
        }
        common = {"status": "completed", "conclusion": "success", "run_id": 8, "run_attempt": 1, "head_sha": HEAD}
        jobs = [
            dict(common, id=11, name=producer, steps=[
                {"name": "Upload evidence and blocking diagnostics", "status": "completed", "conclusion": "success"}
            ]),
            dict(common, id=JOBS, name=validator,
                 check_run_url=f"https://api.github.example/repos/{subject.SLUG}/check-runs/{JOBS}"),
        ]
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr("certification-event.json", event_json(
                base="0" * 40 if change == "archive-base" else BASE,
                preview="9" * 40 if change == "archive-preview" else PREVIEW,
            ))
        original = data.getvalue()
        original_digest = "sha256:" + subject.sha256(original).hexdigest()
        artifact = {
            "id": 21, "name": f"handoff-evidence-5-{HEAD}", "digest": original_digest, "expired": False,
            "workflow_run": {"id": 8, "head_sha": HEAD, "repository_id": repo["id"], "head_repository_id": repo["id"]},
        }

        def tree(sha, name, child):
            return {"sha": sha, "truncated": False, "tree": [{"path": name, "type": "tree", "mode": "040000", "sha": child}]}

        base_tree, preview_tree, base_github, preview_github = (c * 40 for c in "1234")
        workflow_tree = "5" * 40
        new_preview = "d" * 40
        preview_commit = {"sha": PREVIEW, "tree": {"sha": preview_tree}, "parents": [{"sha": BASE}, {"sha": HEAD}]}
        rows = {
            f"{prefix}/pulls/5": pr,
            f"{prefix}/branches/develop": {"commit": {"sha": BASE}},
            f"{prefix}/actions/runs?event=pull_request&head_sha={HEAD}&per_page=100": {
                "total_count": 1, "workflow_runs": [run]},
            f"{prefix}/commits/{HEAD}/check-runs?filter=all&per_page=100": {"total_count": 1, "check_runs": [check]},
            run_url: run,
            f"{run_url}/attempts/1/jobs?per_page=100": {"total_count": 2, "jobs": jobs},
            f"{run_url}/artifacts?per_page=100": {"total_count": 1, "artifacts": [artifact]},
            meta_url: artifact,
            f"{prefix}/git/commits/{BASE}": {"sha": BASE, "tree": {"sha": base_tree}},
            f"{prefix}/git/commits/{PREVIEW}": preview_commit,
            f"{prefix}/git/commits/{new_preview}": dict(preview_commit, sha=new_preview),
            f"{prefix}/git/trees/{base_tree}": tree(base_tree, ".github", base_github),
            f"{prefix}/git/trees/{preview_tree}": tree(preview_tree, ".github", preview_github),
            f"{prefix}/git/trees/{base_github}": tree(base_github, "workflows", workflow_tree),
            f"{prefix}/git/trees/{preview_github}": tree(preview_github, "workflows", workflow_tree),
        }
        if change in {"run-failure", "run-cancelled", "run-skipped"}:
            run["conclusion"] = change.removeprefix("run-")
        if change in {"collector-failure", "collector-cancelled", "collector-skipped"}:
            jobs[0]["conclusion"] = change.removeprefix("collector-")
        if change in {"validator-failure", "validator-skipped"}:
            check["conclusion"] = jobs[1]["conclusion"] = change.removeprefix("validator-")

        traffic = []

        def api(endpoint, *, method="GET", binary=False):
            self.assertEqual(method, "GET")
            traffic.append(endpoint)
            if binary:
                self.assertEqual(endpoint, meta_url + "/zip")
                if change == "preview":
                    pr["merge_commit_sha"] = new_preview
                if change == "workflow":
                    rows[f"{prefix}/git/trees/{preview_github}"] = tree(preview_github, "workflows", "6" * 40)
                return original[:-1] + bytes([original[-1] ^ 1]) if change == "digest" else original
            return deepcopy(rows[endpoint])

        def paginate(slug, endpoint):
            self.assertEqual((slug, endpoint), (subject.SLUG, f"commits/{HEAD}/pulls"))
            return [deepcopy(pr)]

        with patch.dict(environ, {
            "GITHUB_SERVER_URL": "https://github.example",
            "GITHUB_API_URL": "https://api.github.example",
        }):
            report = subject.inspect_pull_request(5, api=api, paginate=paginate)
        unsuccessful = change is not None and change.startswith(("run-", "collector-", "validator-"))
        self.assertEqual(traffic.count(meta_url + "/zip"), 0 if unsuccessful else 1)
        return report, traffic, original_digest, meta_url

    def test_real_digest_accepts_original_zip_with_no_authority(self):
        report, traffic, digest, meta_url = self.exercise()
        self.assertEqual(report, {
            "status": "TRANSPORT_OBSERVED_ONLY", "artifact_id": 21, "artifact_digest": digest,
            "semantic_certification": "NOT_ASSERTED", "independent_review": "NOT_ASSERTED",
            "merge_authority": "NOT_ASSERTED",
        })
        read = traffic.index(meta_url + "/zip")
        self.assertIn(meta_url, traffic[:read])
        self.assertIn(meta_url, traffic[read + 1:])

    def test_incomplete_native_evidence_never_opens_artifact(self):
        for change in ("run-failure", "run-cancelled", "run-skipped", "collector-failure",
                       "collector-cancelled", "collector-skipped", "validator-failure", "validator-skipped"):
            with self.subTest(change=change):
                report, traffic, _, meta_url = self.exercise(change)
                expected = "ORIGIN_UNPROVEN" if change.startswith("run-") else "EVIDENCE_UNPROVEN"
                self.assertEqual(report, {"status": expected})
                self.assertNotIn(meta_url + "/zip", traffic)

    def test_old_base_or_preview_denied_even_with_authentic_digest(self):
        for change in ("archive-base", "archive-preview"):
            with self.subTest(change=change):
                report, traffic, _, meta_url = self.exercise(change)
                self.assertEqual(report, {"status": "EVIDENCE_UNPROVEN"})
                self.assertIn(meta_url, traffic[traffic.index(meta_url + "/zip") + 1:])

    def test_real_digest_rejects_tampered_zip_with_unchanged_metadata(self):
        report, traffic, _, meta_url = self.exercise("digest")
        self.assertEqual(report, {"status": "EVIDENCE_UNPROVEN"})
        self.assertNotIn(meta_url, traffic[traffic.index(meta_url + "/zip") + 1:])

    def test_rejects_preview_change_after_valid_zip_download(self):
        report, traffic, _, meta_url = self.exercise("preview")
        self.assertEqual(report, {"status": "ORIGIN_CHANGED"})
        self.assertIn(f"{subject.PREFIX}/commits/" + "d" * 40, traffic[traffic.index(meta_url + "/zip") + 1:])

    def test_rejects_workflow_tree_change_after_valid_zip_download(self):
        report, traffic, _, meta_url = self.exercise("workflow")
        self.assertEqual(report, {"status": "ORIGIN_CHANGED"})
        self.assertIn(f"{subject.PREFIX}/trees/" + "4" * 40, traffic[traffic.index(meta_url + "/zip") + 1:])
