"""List official artifact links after the protected packet-only dispatch."""
from __future__ import annotations

import os
from pathlib import Path

from proposed_review_matrix import matrix_from_pr
from review_packet_preflight import ARTIFACT_DIGEST, read_object, review_matrix
from session_review import require, validate_identity


def positive(value):
    return type(value) is int and value > 0


def job_attribution(get, repo, run_id, artifact_id, artifact_name, head, *, attempt=None):
    """Report a job/attempt only when the GitHub inventory makes it unambiguous."""
    endpoint = f"/repos/{repo}/actions/runs/{run_id}"
    run = get(endpoint)
    attempts = run.get("run_attempt")
    if (run.get("id") != run_id or run.get("head_sha") != head or
            not positive(attempts) or attempts > 10):
        return None
    artifacts = get(f"{endpoint}/artifacts?per_page=100")
    inventory = artifacts.get("artifacts", [])
    if artifacts.get("total_count") != len(inventory):
        return None
    matches = [row for row in inventory if row.get("name") == artifact_name]
    if not any(row.get("id") == artifact_id and row.get("expired") is False for row in matches):
        return None
    if attempt is None and (len(matches) != 1 or run.get("event") != "pull_request"):
        return None
    if attempt is not None and attempt != attempts:
        return None
    step_names = ({"Upload neutral packet"} if attempt else
                  {"Upload evidence and blocking diagnostics", "Upload exact opaque technical evidence"})
    found = []
    for number in ([attempt] if attempt else range(1, attempts + 1)):
        result = get(f"{endpoint}/attempts/{number}/jobs?per_page=100")
        jobs = result.get("jobs", [])
        if result.get("total_count") != len(jobs):
            return None
        for job in jobs:
            if (job.get("run_id") != run_id or job.get("run_attempt") != number or
                    job.get("head_sha") != head or not positive(job.get("id"))):
                return None
            if any(step.get("name") in step_names and step.get("conclusion") == "success"
                   for step in job.get("steps", [])):
                found.append((number, job["id"]))
    return found[0] if len(found) == 1 else None


def label(attribution):
    if attribution is None:
        return "job/attempt not independently attributed"
    attempt, job = attribution
    return f"attempt {attempt}, job {job}"


MATRIX_ACTIONS = {
    "matrix-not-provided": "Supply an advisory matrix for the current exact review subject.",
    "matrix-invalid": "Fix the proposed matrix JSON and revalidate.",
    "matrix-identity-mismatch": "Reanchor the proposed matrix to the current PR, issue and exact commits.",
    "matrix-ambiguous": "Resolve the multiple proposals before using the preflight.",
    "matrix-readback-changed": "Refresh the exact proposal and repeat readback.",
}


PAIR_ACTIONS = {
    "neutral-identity-mismatch": "Compare the neutral upload ID, digest and protected producer run; regenerate the exact pair if they differ.",
    "technical-identity-mismatch": "Compare the technical artifact with the exact HEAD collector inventory; do not substitute by name or time.",
    "neutral-unavailable": "Check GitHub read access or expiration for the protected neutral packet; rerun only its preparation if needed.",
    "technical-unavailable": "Check GitHub read access or expiration for the exact-HEAD technical artifact and its official JUnit.",
}


class PairReadbackProblem(ValueError):
    """Safe disposition from this run's reread, not from the collector log."""

    def __init__(self, protected_kind, reason, requested_id):
        self.code = f"{protected_kind}-{reason}"
        self.artifact_id = requested_id
        super().__init__(f"{protected_kind} artifact readback: {reason}")


def read_artifact(get, endpoint, kind, artifact_id):
    try:
        row = get(endpoint)
    except (OSError, ValueError, KeyError, RuntimeError):
        raise PairReadbackProblem(kind, "unavailable", artifact_id) from None
    if not isinstance(row, dict) or (row.get("id") == artifact_id and row.get("expired") is True):
        raise PairReadbackProblem(kind, "unavailable", artifact_id)
    return row


def summarize_readback_failure(problem):
    # Never echo GitHub errors, response strings, name, digest or producer data.
    # The ID is only the positive exact locator requested by the local caller.
    action = PAIR_ACTIONS[problem.code]
    if not positive(problem.artifact_id):
        return "## Advisory audit packet preflight\n\nOfficial pair not confirmed. Check the protected runs. No readiness or approval asserted.\n"
    return ("## Advisory audit packet preflight\n\n"
            f"Official pair not confirmed. `{problem.code}` for requested artifact "
            f"{problem.artifact_id}. {action} No readiness or approval asserted.\n")


def advisory_details(items, *, heading, limit=12):
    rows = []
    if items:
        rows.append(f"  - {heading}:")
    for item in items[:limit]:
        scope = item.get("obligation", "inventory")
        source_line = item.get("source_line")
        location = f" (issue line {source_line})" if type(source_line) is int else ""
        rows.append(f"    - {scope}{location} · `{item['code']}`: {item['next_step']}")
    if len(items) > limit:
        rows.append(f"    - {len(items) - limit} more; run the advisory CLI for the complete list.")
    return rows


def matrix_status(get, repo, pr, packet):
    try:
        proposed, locator = matrix_from_pr(get, repo, pr, packet["identity"])
        report = review_matrix(packet, packet, proposed)
    except (OSError, KeyError, ValueError, TypeError, AttributeError, RuntimeError):
        return ["- Proposed matrix could not be checked; use the advisory CLI with the exact pair."]
    if proposed is None:
        action = MATRIX_ACTIONS.get(locator, "Recover the proposal or check it with the advisory CLI.")
        return [f"- Proposed matrix pending (`{locator}`), technical artifact {packet['artifact_id']}. {action}"]
    return [
        f"- Advisory matrix: `{report['state']}`, technical artifact {packet['artifact_id']}.",
        *advisory_details(report["issues"], heading="Required fixes"),
        *advisory_details(report["audit_notes"], heading="Historical notes (non-blocking here)"),
    ]


def links(root, repo, neutral_run, neutral_attempt, neutral_artifact, neutral_digest, get, *, producer_sha):
    require(all(positive(x) for x in (neutral_run, neutral_attempt, neutral_artifact))
            and ARTIFACT_DIGEST.fullmatch(neutral_digest) is not None, "invalid neutral evidence locator")
    packets = sorted(root.glob("pr-*/review-packet.json"))
    require(bool(packets), "no protected packet found")
    endpoint = f"/repos/{repo}/actions/artifacts/{neutral_artifact}"
    uploaded = read_artifact(get, endpoint, "neutral", neutral_artifact)
    producer = uploaded.get("workflow_run")
    if not (isinstance(producer, dict) and uploaded.get("id") == neutral_artifact
            and uploaded.get("digest") == neutral_digest
            and uploaded.get("name") == "neutral-independent-audit-packet"
            and uploaded.get("expired") is False and producer.get("id") == neutral_run
            and producer.get("head_sha") == producer_sha):
        raise PairReadbackProblem("neutral", "identity-mismatch", neutral_artifact)
    neutral_job = job_attribution(get, repo, neutral_run, neutral_artifact, uploaded["name"],
                                  producer_sha, attempt=neutral_attempt)
    rows = []
    for path in packets:
        packet = read_object(path)
        require(review_matrix(packet, packet)["state"] == "awaiting-proposed-matrix",
                "trusted collector did not produce a complete inventory")
        identity = packet["identity"]
        validate_identity(identity)
        pr, issue = identity["pull_request"], identity["issue"]
        require(path.parent.name == f"pr-{pr}" and identity["repository"] == repo
                and packet["disposition"] == "RAW_INPUT_ONLY_NOT_REVIEW_APPROVAL",
                "packet source and requested repository disagree")
        artifact_id = packet["artifact_id"]
        require(positive(artifact_id) and isinstance(packet["artifact_digest"], str)
                and ARTIFACT_DIGEST.fullmatch(packet["artifact_digest"]) is not None
                and bool(packet["passed_tests"]), "packet does not identify official JUnit evidence")
        official = read_artifact(get, f"/repos/{repo}/actions/artifacts/{artifact_id}",
                                 "technical", artifact_id)
        run = official.get("workflow_run")
        expected_name = f"handoff-evidence-{pr}-{identity['head_sha']}"
        if not (isinstance(run, dict) and official.get("id") == artifact_id
                and official.get("expired") is False and official.get("digest") == packet["artifact_digest"]
                and run.get("head_sha") == identity["head_sha"] and positive(run.get("id"))
                and official.get("name") == expected_name
                and run.get("repository_id") == producer.get("repository_id")
                and run.get("head_repository_id") == run.get("repository_id")
                and positive(run.get("repository_id"))):
            raise PairReadbackProblem("technical", "identity-mismatch", artifact_id)
        technical_job = job_attribution(get, repo, run["id"], artifact_id, expected_name, identity["head_sha"])
        github = f"https://github.com/{repo}"
        rows.extend([
            f"### PR #{pr} / issue #{issue}",
            f"- Subject: `{identity['head_sha']}`; base `{identity['base_sha']}`; "
            f"preview `{identity['merge_preview_sha']}`; issue SHA-256 `{identity['issue_sha256']}`.",
            f"- [Official technical evidence and JUnit]({github}/actions/runs/{run['id']}/artifacts/{artifact_id}) "
            f"({label(technical_job)}, `{packet['artifact_digest']}`).",
            f"- [Neutral packet]({github}/actions/runs/{neutral_run}/artifacts/{neutral_artifact}) "
            f"({label(neutral_job)}, `{neutral_digest}`).",
            "- Use a GitHub connection with read access to retrieve both artifacts. "
            "Do not route downloadable official artifacts through the operator.",
            *matrix_status(get, repo, pr, packet),
            "- No review, approval or separation of context is established here.",
        ])
    return "\n".join(["## Advisory audit packet preflight", "", *rows]) + "\n"


def summarize_collection_failure(log_path):
    remedies = (
        ("required exact-HEAD check pending:", "Wait for the required check, then retry only this packet."),
        ("exact-SHA evidence artifact missing or ambiguous", "Inspect the protected run's artifact inventory. "
         "Do not select a same-name artifact by time or delete historical attempts."),
        ("canonical issue changed since certification", "Regenerate evidence against the current issue digest."),
        ("pytest-exact-head.xml", "Check the official exact-SHA collector for a missing or invalid JUnit."),
    )
    try:
        with log_path.open("rb") as handle:
            log = handle.read(256 * 1024).decode("utf-8", errors="replace")
    except OSError:
        log = ""
    action = next((remedy for marker, remedy in remedies if marker in log),
                  "Check the exact-SHA collector and the protected packet run.")
    return ("## Advisory audit packet preflight\n\n"
            f"Official pair not confirmed. {action} No readiness or approval asserted.\n")


def main():
    from verify_session_review import api

    checksum = os.environ["NEUTRAL_DIGEST"].removeprefix("sha256:")
    summary = Path(os.environ["GITHUB_STEP_SUMMARY"])
    try:
        result = links(Path(os.environ["PACKET_ROOT"]), os.environ["GITHUB_REPOSITORY"],
                       int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"]),
                       int(os.environ["NEUTRAL_ID"]), f"sha256:{checksum}", api,
                       producer_sha=os.environ["NEUTRAL_PRODUCER_SHA"])
    except PairReadbackProblem as problem:
        result = summarize_readback_failure(problem)
    except (OSError, KeyError, ValueError, TypeError, AttributeError, RuntimeError):
        # Advisory only: the authoritative collector/artifact status is unchanged.
        result = summarize_collection_failure(Path(os.environ["COLLECTION_LOG"]))
    with summary.open("a", encoding="utf-8") as target:
        target.write(result)


if __name__ == "__main__":
    main()
