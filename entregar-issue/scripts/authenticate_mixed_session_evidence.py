"""Candidate read-only trust boundary for mixed runner evidence in a review.

It consumes the same authenticated evidence workflow the session verifier has
already selected. It does not require a live checkout, choose a new workflow,
authorize a result, or trust a candidate's runner IDs.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from authenticated_runner_git_snapshot import AuthenticatedRunnerGitSnapshot
from runner_grounding_provenance import (
    compare_archive_to_bundle,
    context_from_authenticated_receipt,
    protected_runner_policy,
    validate_run_identity,
    verify_artifact_metadata,
)

if TYPE_CHECKING:
    from pathlib import Path

def _current_job(api, repo, run_id, attempt, job_id, name, head):
    jobs = api(f"/repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
    if not isinstance(jobs, dict) or not isinstance(jobs.get("jobs"), list) or (
        jobs.get("total_count") != len(jobs["jobs"])
    ):
        raise ValueError("authenticated runner job inventory incomplete")
    candidates = [row for row in jobs["jobs"] if isinstance(row, dict) and row.get("id") == job_id]
    if len(candidates) != 1:
        raise ValueError("selected runner evidence job not uniquely present in current attempt")
    row = candidates[0]
    if (row.get("name") != name or row.get("run_id") != run_id or row.get("run_attempt") != attempt
        or row.get("head_sha") != head or row.get("status") != "completed" or row.get("conclusion") != "success"):
        raise ValueError("selected runner evidence job does not match the authenticated current attempt")

def authenticate_mixed_session_evidence(identity: dict, chosen: dict, artifact: dict, raw: bytes,
                                        directory: Path, *, api, root: Path):
    """Return only validated context + exact Git handle, not an approval."""
    repo, number = identity["repository"], identity["pull_request"]
    head, base = identity["head_sha"], identity["base_sha"]
    if identity.get("base_ref") != "develop":
        raise ValueError("mixed session evidence is not installed for this branch")
    details = chosen.get("details_url")
    match = re.fullmatch(r"https://github\.com/" + re.escape(repo)
                         + r"/actions/runs/([1-9][0-9]*)/job/([1-9][0-9]*)", details or "")
    if not match:
        raise ValueError("selected runner evidence job lacks an exact GitHub Actions identity")
    run_id, job_id = map(int, match.groups())
    snapshot = AuthenticatedRunnerGitSnapshot(api, repo, base, head)
    policy = protected_runner_policy(root, base, head, read_blob=snapshot.read_regular)
    if policy is None:
        raise ValueError("mixed session evidence has no installed protected runner plan")
    run = api(f"/repos/{repo}/actions/runs/{run_id}")
    attempt = run.get("run_attempt")
    origin = validate_run_identity(run, repository=repo, number=number, head=head, base=base,
                                   run_id=run_id, attempt=attempt, policy=policy)
    _current_job(api, repo, run_id, attempt, job_id, chosen.get("name"), head)
    verify_artifact_metadata(artifact, run_id=run_id, head=head, raw=raw)
    receipt = compare_archive_to_bundle(raw, directory)
    return context_from_authenticated_receipt(policy, origin, receipt), snapshot
