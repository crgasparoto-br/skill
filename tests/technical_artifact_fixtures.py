"""Authenticated API response shapes shared by technical evidence fixtures."""
from __future__ import annotations

from tests.test_session_review_runner import runner


def legacy_run_records(identity, artifact, *, run, verifier_id, producer_id, check_id, evidence_check):
    """Provide one official completed PR attempt and two independently read ZIP records."""
    repo, base, head = identity["repository"], identity["base_ref"], identity["head_sha"]
    run_url = f"/repos/{repo}/actions/runs/{run}"
    auth_repo = {"full_name": repo, "id": 501}
    suite = 360
    uploader, step = (
        ("Collect main technical tests", "Upload exact opaque technical evidence") if base == "main" else
        ("collect / Collect exact-SHA technical evidence", "Upload evidence and blocking diagnostics")
    )
    artifact = dict(artifact, workflow_run={"id": run, "repository_id": auth_repo["id"],
                                           "head_repository_id": auth_repo["id"], "head_sha": head})
    status = {"head_sha": head, "status": "completed", "conclusion": "success"}
    job = dict(status, run_id=run, run_attempt=1)
    check = dict(status, app={"id": 15368}, check_suite={"id": suite},
                 details_url=f"{runner.github_facts.technical_web_root()}/{repo}/actions/runs/{run}/job/{verifier_id}")
    origin = {"run_id": run, "run_attempt": 1, "producer_attempt": 1, "verifier_job_id": verifier_id, "producer_job_id": producer_id,
              "artifact_id": artifact["id"], "artifact_digest": artifact["digest"]}
    responses = {
        run_url: dict(status, id=run, event="pull_request", run_attempt=1, check_suite_id=suite,
                      repository=dict(auth_repo), head_repository=dict(auth_repo)),
        f"{run_url}/attempts/1/jobs?per_page=100": {"total_count": 2, "jobs": [
            dict(job, id=producer_id, name=uploader,
                 steps=[{"name": step, "status": "completed", "conclusion": "success"}]),
            dict(job, id=verifier_id, name=evidence_check,
                 check_run_url=f"{runner.github_facts.technical_api_root()}/repos/{repo}/check-runs/{check_id}"),
        ]},
        f"{run_url}/artifacts?per_page=100": {"total_count": 1, "artifacts": [artifact]},
        f"/repos/{repo}/actions/artifacts/{artifact['id']}": dict(artifact, workflow_run=dict(artifact["workflow_run"])),
    }
    return check, origin, responses
