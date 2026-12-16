import copy
import importlib.util
from pathlib import Path
import unittest

SPEC = importlib.util.spec_from_file_location(
    "observer", Path(__file__).resolve().parents[1] / "scripts" / "observe_native_evidence.py")
O = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(O)


def fixture(branch="develop"):
    repo = {"id": O.REPO_ID}
    base, head, preview, tree = (c * 40 for c in "abcd")
    b, h = {"repo": repo, "sha": base, "ref": branch}, {"repo": repo, "sha": head}
    number, attempt, run_id, suite, workflow_id = 11, 2, 22, 33, 44
    route, collector, native = O.ROUTES[branch]
    run = {"id": run_id, "run_attempt": attempt, "repository": repo, "head_repository": repo,
           "head_sha": head, "event": "pull_request", "path": route,
           "pull_requests": [{"number": number, "base": b, "head": h}],
           "status": "completed", "conclusion": "success", "check_suite_id": suite,
           "workflow_id": workflow_id}
    root = f"actions/runs/{run_id}"
    api = {f"pulls/{number}": {"number": number, "state": "open", "merged": False,
                              "head": h, "base": b, "merge_commit_sha": preview},
           f"branches/{branch}": {"protected": True, "commit": {"sha": base}},
           f"git/commits/{preview}": {"sha": preview, "parents": [{"sha": base}, {"sha": head}],
                                     "tree": {"sha": tree}},
           f"actions/workflows/{workflow_id}": {"id": workflow_id, "path": route},
           root: copy.deepcopy(run), f"{root}/attempts/{attempt}": copy.deepcopy(run)}
    jobs, checks = [], []
    for i, name in [(76, collector), (77, native)]:
        jobs.append({"id": i, "name": name, "status": "completed", "conclusion": "success",
                     "run_id": run_id, "run_attempt": attempt, "head_sha": head,
                     "check_run_url": f"https://api.github.com/repos/{O.REPO}/check-runs/{i}"})
        check = {"id": i, "head_sha": head, "status": "completed",
                 "app": {"id": 15368}, "check_suite": {"id": suite}, "conclusion": "success"}
        api[f"check-runs/{i}"] = check
        checks.append(check)
    api[f"commits/{head}/check-runs?filter=all&per_page=100"] = {"check_runs": checks, "total_count": len(checks)}
    api[f"{root}/attempts/{attempt}/jobs?per_page=100"] = {"jobs": jobs, "total_count": len(jobs)}
    return api, (number, run_id, attempt)


class NativeObserver(unittest.TestCase):
    def test_both_branches_observe_never_authorize(self):
        for branch in ("main", "develop"):
            with self.subTest(branch=branch):
                api, ids = fixture(branch)
                got = O.observe(api.__getitem__, *ids)
                self.assertEqual(got["observation"], "jobs_success")
                self.assertFalse(got["merge_authorized"])
                self.assertFalse(got["producer_trust_proven"])
                self.assertFalse(got["artifact_verified"])

    def test_terminal_non_success_never_counts_as_success(self):
        for status in ("failure", "cancelled", "neutral", "skipped"):
            with self.subTest(status=status):
                api, ids = fixture()
                api["check-runs/77"]["conclusion"] = status
                api["actions/runs/22/attempts/2/jobs?per_page=100"]["jobs"][1]["conclusion"] = status
                result = O.observe(api.__getitem__, *ids)
                self.assertEqual(result["observation"], "native_success_not_observed")
                self.assertFalse(result["merge_authorized"])

    def test_identity_negatives(self):
        for route, key, val in (
            ("actions/runs/22", "run_attempt", 3),
            ("actions/runs/22/attempts/2", "pull_requests", []),
            ("actions/runs/22/attempts/2", "path", ".github/workflows/other.yml"),
            ("actions/runs/22/attempts/2", "head_repository", {"id": 1}),
            ("check-runs/77", "check_suite", {"id": 123}),
            ("check-runs/77", "app", {"id": 123}),
            ("branches/develop", "commit", {"sha": "e" * 40}),
            ("actions/runs/22/attempts/2/jobs?per_page=100", "total_count", 3),
        ):
            with self.subTest(route=route, key=key):
                api, ids = fixture()
                api[route][key] = val
                with self.assertRaises(O.ObservationError):
                    O.observe(api.__getitem__, *ids)

    def test_moving_preview_rejected(self):
        api, ids = fixture()
        count = 0
        def get(rel):
            nonlocal count
            if rel == "pulls/11":
                count += 1
                if count > 1:
                    return dict(api[rel], merge_commit_sha="a" * 40)
            if rel == "git/commits/" + "a" * 40:
                return dict(api["git/commits/" + "c" * 40], sha="a" * 40)
            return api[rel]
        with self.assertRaisesRegex(O.ObservationError, "BINDING_CHANGED"):
            O.observe(get, *ids)
