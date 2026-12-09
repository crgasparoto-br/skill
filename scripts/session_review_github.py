#!/usr/bin/env python3
"""Authenticated GitHub facts for session review, evaluated only by trusted code.

The caller injects the GitHub API transport; untrusted candidate code and
operator narratives cannot select the source of authority.
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
from typing import TYPE_CHECKING

from session_review import PROVENANCE_TYPE, SHA, canonical, digest, require, strict_json

if TYPE_CHECKING:
    from pathlib import Path


# An extracted artifact is capped at 32 MiB; no accepted index can exceed it.
MAX_TEST_CANDIDATE_INDEX_BYTES = 32 * 1024 * 1024


def parse_test_candidate_index(raw: str) -> dict:
    """Parse the generated, bounded JUnit index without relaxing review limits."""
    return strict_json(raw, limit=MAX_TEST_CANDIDATE_INDEX_BYTES)


def authenticated_certificate_event(identity: dict, api) -> dict:
    """Rebuild the certificate event using live GitHub PR and ordered merge parents."""
    repo, number = identity["repository"], identity["pull_request"]
    pr = api(f"/repos/{repo}/pulls/{number}")
    require(isinstance(pr, dict), "malformed authenticated PR response")
    head, base = pr.get("head") or {}, pr.get("base") or {}
    require(isinstance(head, dict) and isinstance(base, dict), "malformed PR base/head")
    preview = pr.get("merge_commit_sha")
    require(pr.get("number") == number and pr.get("state") == "open" and pr.get("draft") is False
            and head.get("sha") == identity["head_sha"]
            and base.get("sha") == identity["base_sha"] and base.get("ref") == identity["base_ref"]
            and (head.get("repo") or {}).get("full_name") == repo
            and (base.get("repo") or {}).get("full_name") == repo
            and isinstance(preview, str) and re.fullmatch("[0-9a-f]{40}", preview)
            and preview == identity["merge_preview_sha"], "PR identity/preview drift")
    merge = api(f"/repos/{repo}/git/commits/{preview}")
    parents = merge.get("parents") if isinstance(merge, dict) else None
    require(isinstance(merge, dict) and merge.get("sha") == preview and isinstance(parents, list)
            and len(parents) == 2 and all(isinstance(p, dict) for p in parents)
            and [p.get("sha") for p in parents] == [identity["base_sha"], identity["head_sha"]],
            "merge preview has incorrect ordered base/HEAD parents")
    return {"repository": {"full_name": repo}, "pull_request": {
        "number": number, "title": pr.get("title") or "", "body": pr.get("body") or "",
        "merge_commit_sha": preview, "base": {"ref": identity["base_ref"], "sha": identity["base_sha"]},
        "head": {"sha": identity["head_sha"], "repo": {"full_name": repo}}}}


def authenticated_fork_point_ancestor(repo: str, fork_point: str, base_sha: str, api) -> None:
    """Require the recorded fork point to be an ancestor of (or equal to) the live base.

    The GitHub compare endpoint is the authenticated source: the merge base of
    fork-point...base must be the fork point itself and the base must be ahead
    of (or identical to) it. Any transport failure, divergence or foreign
    history fails closed as an unauthenticated linear chain.
    """
    require(isinstance(fork_point, str) and SHA.fullmatch(fork_point)
            and isinstance(base_sha, str) and SHA.fullmatch(base_sha),
            "invalid fork-point or base identity")
    if fork_point == base_sha:
        return
    try:
        comparison = api(f"/repos/{repo}/compare/{fork_point}...{base_sha}")
    except Exception as exc:
        raise ValueError(
            "recorded fork point is not an authenticated ancestor of the live base "
            "(linear material chain cannot be rebound)"
        ) from exc
    merge_base = comparison.get("merge_base_commit") if isinstance(comparison, dict) else None
    require(isinstance(comparison, dict) and isinstance(merge_base, dict)
            and merge_base.get("sha") == fork_point
            and comparison.get("status") in {"ahead", "identical"},
            "recorded fork point is not an authenticated ancestor of the live base "
            "(linear material chain cannot be rebound)")


def authenticated_preview_reconciliation(identity: dict, certified_sha: str, api, *,
                                         recorded_base_sha: str | None = None) -> dict:
    """Reconcile GitHub synthetic merges only after authenticating both Git commits.

    The certified preview was built against the recorded base; the current
    preview is built against the live base. When the recorded base differs
    from the live base, it must itself be an authenticated ancestor of the
    live base (fork-point tolerance), and both previews must still share the
    same material tree. The recorded base defaults to the live base, which
    preserves the previous exact-base behaviour.
    """
    current = identity["merge_preview_sha"]
    require(isinstance(certified_sha, str) and SHA.fullmatch(certified_sha)
            and isinstance(current, str) and SHA.fullmatch(current),
            "invalid certified or current merge preview identity")
    proof = {"certified_sha": certified_sha, "current_sha": current}
    if certified_sha == current:
        # The authenticated_certificate_event reader already validated parents.
        return {**proof, "mode": "exact"}

    recorded_base = recorded_base_sha if recorded_base_sha is not None else identity["base_sha"]
    require(isinstance(recorded_base, str) and SHA.fullmatch(recorded_base),
            "invalid recorded merge preview base")
    if recorded_base != identity["base_sha"]:
        authenticated_fork_point_ancestor(identity["repository"], recorded_base,
                                          identity["base_sha"], api)

    def checked_commit(sha: str, expected_base: str) -> str:
        obj = api(f"/repos/{identity['repository']}/git/commits/{sha}")
        parents = obj.get("parents") if isinstance(obj, dict) else None
        tree = obj.get("tree") if isinstance(obj, dict) else None
        require(isinstance(obj, dict) and obj.get("sha") == sha
                and isinstance(parents, list) and len(parents) == 2
                and all(isinstance(p, dict) for p in parents)
                and [p.get("sha") for p in parents] == [expected_base, identity["head_sha"]],
                "merge preview has incorrect ordered base/HEAD parents")
        require(isinstance(tree, dict) and isinstance(tree.get("sha"), str)
                and SHA.fullmatch(tree["sha"]), "authenticated merge preview tree is missing")
        return tree["sha"]

    original_tree = checked_commit(certified_sha, recorded_base)
    current_tree = checked_commit(current, identity["base_sha"])
    require(original_tree == current_tree, "merge preview tree differs from certified result")
    return {**proof, "mode": "equivalent-ordered-parents-and-tree", "tree_sha": original_tree,
            "ordered_parents": [identity["base_sha"], identity["head_sha"]]}


def reconcile_target(packet: dict, live_identity: dict,
                     authenticated_certificate_event, authenticated_preview_reconciliation,
                     api=None) -> dict | None:
    """Stabilize the certified preview without weakening the exact base/HEAD checks.

    The recorded base may advance while the packet is being reviewed, but only
    when the packet carries fork-point provenance: the recorded fork point
    must still be an authenticated ancestor of the live base, and every other
    identity field must be unchanged. Any other drift still fails closed.
    """
    original = packet["identity"]
    if "merge_preview_reconciliation" not in packet:
        require(live_identity == original, "PR or issue identity/preview changed")
        return None
    current_fields = {k: v for k, v in live_identity.items() if k != "merge_preview_sha"}
    stable_fields = {k: v for k, v in original.items() if k != "merge_preview_sha"}
    if current_fields != stable_fields:
        differing = {k for k in current_fields if current_fields[k] != stable_fields.get(k)}
        require(differing == {"base_sha"}, "PR or issue base/HEAD/source identity changed")
        proof = packet.get("implementation_provenance")
        require(isinstance(proof, dict) and isinstance(proof.get("provenance_base_sha"), str)
                and SHA.fullmatch(proof["provenance_base_sha"]),
                "PR or issue base/HEAD/source identity changed")
        require(api is not None,
                "recorded fork point cannot be authenticated without a GitHub transport")
        authenticated_fork_point_ancestor(original["repository"], proof["provenance_base_sha"],
                                          live_identity["base_sha"], api)
    authenticated_certificate_event(live_identity)
    proof = authenticated_preview_reconciliation(live_identity, original["merge_preview_sha"],
                                                 recorded_base_sha=original["base_sha"])
    require(packet["merge_preview_reconciliation"]["certified_sha"] == proof["certified_sha"],
            "certification preview identity was replaced")
    return proof


def authenticated_implementation_provenance(identity: dict, metadata: dict, pages, api, *,
                                            provenance_base_sha: str | None = None) -> dict:
    """Rebuild the linear material commit chain using only authenticated GitHub API.

    Fork-point provenance: the chain is anchored at the commit where the
    material history starts (the fork point), not at the PR's current base.
    The fork point must be an authenticated ancestor of the current base, so
    a base advance does not invalidate a chain that was verified against an
    older base. The proof records the fork point instead of the base, which
    keeps it stable across base advances with an unchanged chain. When a
    recorded fork point is supplied (re-verification), the derived chain
    must start exactly there.
    """
    repo, number = identity["repository"], identity["pull_request"]
    commits = pages(repo, f"pulls/{number}/commits")
    require(bool(commits) and len(commits) <= 2500, "material GitHub PR commits missing or truncated")
    seen, shas, head_tree = set(), [], None
    previous = None
    fork_point = None
    for row in commits:
        sha = row.get("sha")
        require(isinstance(sha, str) and SHA.fullmatch(sha) and sha not in seen,
                "invalid or duplicate GitHub PR material commit")
        obj = api(f"/repos/{repo}/git/commits/{sha}")
        parents = obj.get("parents") if isinstance(obj, dict) else None
        require(isinstance(obj, dict) and obj.get("sha") == sha
                and isinstance(parents, list) and len(parents) == 1
                and isinstance(parents[0], dict),
                "GitHub PR commits are not an authenticated linear material chain from the recorded fork point")
        parent_sha = parents[0].get("sha")
        require(isinstance(parent_sha, str) and SHA.fullmatch(parent_sha),
                "GitHub PR material commit has an invalid parent")
        if previous is None:
            fork_point = parent_sha
            if provenance_base_sha is not None:
                require(fork_point == provenance_base_sha,
                        "GitHub PR commits are not an authenticated linear material chain from the recorded fork point")
        else:
            require(parent_sha == previous,
                    "GitHub PR commits are not an authenticated linear material chain from the recorded fork point")
        if sha == identity["head_sha"]:
            tree = obj.get("tree")
            require(isinstance(tree, dict) and isinstance(tree.get("sha"), str)
                    and SHA.fullmatch(tree["sha"]), "authenticated material tree is missing")
            head_tree = tree["sha"]
        seen.add(sha)
        shas.append(sha)
        previous = sha
    require(previous == identity["head_sha"], "GitHub PR commits do not terminate at material HEAD")
    require(isinstance(fork_point, str) and SHA.fullmatch(fork_point),
            "material chain has no authenticated fork point")
    require(head_tree is not None, "authenticated material tree is missing")
    authenticated_fork_point_ancestor(repo, fork_point, identity["base_sha"], api)
    return {"type": PROVENANCE_TYPE, "repository": repo, "pull_request": number,
            "issue": identity["issue"], "provenance_base_sha": fork_point,
            "head_sha": identity["head_sha"], "tree_sha": head_tree, "commits": shas,
            "handoff": {"artifact_id": metadata["artifact_id"], "digest": metadata["artifact_digest"]}}


def _legacy_certificate_proof(directory: Path, identity: dict, recorded: dict,
                              reconcile) -> dict:
    """Keep historical certificate checks isolated from native transport."""
    from require_actions_handoff_certificate import verify

    certificate = strict_json(
        (directory / ".audit/entregar-issue/handoff-ready.json").read_text(encoding="utf-8"))
    certificate_identity = certificate.get("identity") if isinstance(certificate, dict) else None
    require(isinstance(certificate_identity, dict), "certified handoff identity is missing")
    certificate_preview = certificate_identity.get("material_merge_preview_sha")
    require(isinstance(certificate_preview, str) and SHA.fullmatch(certificate_preview)
            and certificate_identity.get("merge_preview_sha") == certificate_preview,
            "certified handoff merge preview is missing or inconsistent")
    reconciliation = reconcile(identity, certificate_preview)
    verified_event = copy.deepcopy(recorded)
    verified_event["pull_request"]["merge_commit_sha"] = certificate_preview
    event_path = directory / "trusted-event.json"
    event_path.write_bytes(canonical(verified_event))
    verify(directory, event_path, identity["base_ref"])
    return reconciliation


def _native_contract_proof(directory: Path, identity: dict, transport: dict) -> None:
    """Bind technical ZIP only to policy authenticated separately on PR base."""
    source = strict_json((directory / "audit-transport.json").read_text(encoding="utf-8"))
    require(isinstance(source, dict), "native technical transport record malformed")
    contract = source.get("contract")
    require(source.get("mode") == "native-github-audit"
            and source.get("repository") == identity["repository"]
            and source.get("trusted_anchor_sha") == identity["base_sha"]
            and source.get("material_head_sha") == identity["head_sha"]
            and isinstance(contract, dict)
            and contract.get("source_sha256") == transport.get("contract_sha256"),
            "native evidence differs from authenticated trusted-base policy")
    if identity["base_ref"] == "main":
        from resolve_trusted_audit_transport import MAIN_CONTRACT_PATH

        require(source.get("base_ref") == "main" and source.get("legacy_handoff_required") is False
                and contract.get("path") == MAIN_CONTRACT_PATH
                and contract.get("observed_at_sha") == identity["base_sha"]
                and contract.get("legacy_handoff_policy") == "forbidden",
                "native main evidence does not bind its protected main policy")


def session_evidence_check(base_ref: str, mode: str) -> str:
    """Session transport never reuses another branch's producer."""
    from verify_independent_pr_audit import (
        HANDOFF,
        MAIN_NATIVE_EVIDENCE,
        NATIVE_EVIDENCE,
    )

    if base_ref == "main":
        require(mode == "native-github-audit", "main requires authenticated native audit transport")
        return MAIN_NATIVE_EVIDENCE
    require(base_ref == "develop", "unsupported session evidence base")
    require(mode in {"certified-handoff", "native-github-audit"}, "unknown audit transport")
    return NATIVE_EVIDENCE if mode == "native-github-audit" else HANDOFF


def check_session_transport(base_ref: str, transport: dict) -> str:
    name = session_evidence_check(base_ref, transport["mode"])
    if base_ref == "main":
        contract_sha256 = transport.get("contract_sha256")
        require(isinstance(contract_sha256, str) and re.fullmatch("[0-9a-f]{64}", contract_sha256),
                "main requires authenticated native audit transport")
    return name


def _complete_inventory(response: dict, name: str) -> list[dict]:
    require(isinstance(response, dict), f"{name} inventory must be an object")
    rows = response.get(name)
    count = response.get("total_count")
    require(isinstance(rows, list) and type(count) is int and 0 <= count <= 100
            and count == len(rows) and all(isinstance(row, dict) for row in rows),
            f"{name} inventory unavailable or truncated")
    ids = [row.get("id") for row in rows]
    require(all(type(item) is int and item > 0 for item in ids) and len(ids) == len(set(ids)),
            f"{name} inventory has invalid or duplicate identities")
    return rows


def _positive_integer(value: object) -> bool:
    return type(value) is int and value > 0


def technical_web_root() -> str:
    return (os.environ.get("GITHUB_SERVER_URL") or "https://github.com").rstrip("/")


def technical_api_root() -> str:
    return (os.environ.get("GITHUB_API_URL") or "https://" + "api." + "github.com").rstrip("/")


def _technical_run(repo, head, check, api):
    url = check.get("details_url")
    match = re.fullmatch(rf"{re.escape(technical_web_root())}/{re.escape(repo)}/actions/runs/([1-9][0-9]*)/job/([1-9][0-9]*)",
                         url) if isinstance(url, str) else None
    suite = check.get("check_suite")
    app = check.get("app")
    require(match is not None and _positive_integer(check.get("id")) and check.get("head_sha") == head
            and isinstance(suite, dict) and _positive_integer(suite.get("id"))
            and isinstance(app, dict) and app.get("id") == 15368
            and check.get("status") == "completed" and check.get("conclusion") == "success",
            "trusted technical check is missing or not successful")
    run_id, verifier_id = (int(value) for value in match.groups())
    endpoint = f"/repos/{repo}/actions/runs/{run_id}"
    run = api(endpoint)
    require(isinstance(run, dict), "trusted technical run must be an object")
    repository = run.get("repository")
    head_repository = run.get("head_repository")
    attempt = run.get("run_attempt")
    require(run.get("id") == run_id and run.get("check_suite_id") == suite["id"]
            and run.get("event") == "pull_request" and run.get("head_sha") == head
            and run.get("status") == "completed" and run.get("conclusion") == "success"
            and _positive_integer(attempt)
            and isinstance(repository, dict) and repository.get("full_name") == repo
            and isinstance(head_repository, dict) and head_repository.get("full_name") == repo
            and _positive_integer(repository.get("id")) and head_repository.get("id") == repository["id"],
            "trusted technical run identity is unavailable")
    repo_id = repository["id"]
    return endpoint, run_id, attempt, verifier_id, repo_id


def _producer_attempt(protected_origin, run_id, attempt, verifier_id):
    if protected_origin is None:
        require(attempt == 1, "legacy technical evidence has no authenticated producer attempt; rerun all technical jobs in a new workflow run")
        producer_attempt = attempt
    else:
        require(isinstance(protected_origin, dict) and set(protected_origin) == {
            "run_id", "run_attempt", "producer_attempt", "producer_job_id", "verifier_job_id", "artifact_id", "artifact_digest",
        } and all(_positive_integer(protected_origin[k]) for k in protected_origin if k != "artifact_digest")
            and protected_origin["run_id"] == run_id and protected_origin["run_attempt"] == attempt
            and protected_origin["verifier_job_id"] == verifier_id and protected_origin["producer_attempt"] <= attempt,
            "protected technical origin identifies another run, attempt or check job")

        producer_attempt = protected_origin["producer_attempt"]
    return producer_attempt


def _exact_technical_jobs(api, endpoint, run_id, head, job_attempt):
    jobs = _complete_inventory(api(f"{endpoint}/attempts/{job_attempt}/jobs?per_page=100"), "jobs")
    require(all(job.get("run_id") == run_id and type(job.get("run_attempt")) is int
                and job["run_attempt"] == job_attempt and job.get("head_sha") == head for job in jobs),
            "technical job inventory has a foreign run, attempt or head")
    return jobs


def _technical_producer(api, endpoint, run_id, head, attempt, producer_attempt, verifier_id,
                        repo, check, producer_name, upload_step, protected_origin):
    jobs = _exact_technical_jobs(api, endpoint, run_id, head, attempt)
    producer_jobs = jobs if producer_attempt == attempt else _exact_technical_jobs(api, endpoint, run_id, head, producer_attempt)
    api_root = technical_api_root()
    check_url = f"{api_root}/repos/{repo}/check-runs/{check['id']}"
    validators = [job for job in jobs if job["id"] == verifier_id and job.get("name") == check.get("name")
                  and job.get("check_run_url") == check_url
                  and job.get("status") == "completed" and job.get("conclusion") == "success"]
    producers = [job for job in producer_jobs if job.get("name") == producer_name]
    require(len(validators) == 1 and len(producers) == 1 and verifier_id != producers[0]["id"],
            "no unique verifier and producer in the exact technical attempt")
    producer = producers[0]
    steps = producer.get("steps")
    uploads = ([step for step in steps if isinstance(step, dict) and step.get("name") == upload_step]
               if isinstance(steps, list) else [])
    upload_error = "trusted technical producer did not prove a successful upload"
    require(producer.get("status") == "completed" and producer.get("conclusion") == "success",
            f"{upload_error} [producer-not-successful]")
    require(len(uploads) == 1, f"{upload_error} [upload-step-not-unique]")
    require(uploads[0].get("status") == "completed", f"{upload_error} [upload-step-not-complete]")
    require(uploads[0].get("conclusion") == "success", f"{upload_error} [upload-step-not-successful]")
    if protected_origin is not None:
        require(protected_origin["producer_job_id"] == producer["id"], "protected origin names another producer job")
    return producer["id"]


def _technical_zip(api, endpoint, repo, repo_id, run_id, head, number, producer_attempt, protected_origin):
    name = f"handoff-evidence-{number}-{head}"
    if protected_origin is not None:
        name += f"-attempt-{producer_attempt}"
    inventory = _complete_inventory(api(f"{endpoint}/artifacts?per_page=100"), "artifacts")
    matches = [row for row in inventory if row.get("name") == name]
    require(len(matches) == 1, "exact-SHA evidence artifact missing or ambiguous")
    artifact = matches[0]
    if protected_origin is not None:
        require(artifact["id"] == protected_origin["artifact_id"]
                and artifact.get("digest") == protected_origin["artifact_digest"],
                "protected origin names another artifact or digest")

    def exact_record(row: dict) -> dict:
        require(isinstance(row, dict), "technical artifact record must be an object")
        digest_value, producer_run = row.get("digest"), row.get("workflow_run")
        require(type(row.get("id")) is int and row["id"] == artifact["id"] and row.get("name") == name
                and row.get("expired") is False and isinstance(digest_value, str)
                and re.fullmatch(r"sha256:[0-9a-f]{64}", digest_value)
                and isinstance(producer_run, dict) and producer_run.get("id") == run_id
                and producer_run.get("repository_id") == repo_id and producer_run.get("head_repository_id") == repo_id
                and producer_run.get("head_sha") == head,
                "technical artifact record does not match its protected identity")
        return {key: row[key] for key in ("id", "name", "expired", "digest")}

    readback = api(f"/repos/{repo}/actions/artifacts/{artifact['id']}")
    require(exact_record(readback) == exact_record(artifact), "technical artifact changed between inventory and direct read")
    return artifact


def bind_technical_artifact(identity: dict, check: dict, api, *, protected_origin: dict | None = None) -> tuple[dict, dict]:
    """Bind the already-authenticated exact technical check to its one upload.

    For a legacy name the GitHub artifact record does not prove which retry
    uploaded it. Refuse all multi-attempt legacy runs, even if only one ZIP
    remains. The optional locator is for an independently authenticated,
    protected uploader receipt; never supply it from a packet, PR, or reviewer.
    No deployed caller supplies this locator until that receipt is installed.
    """
    repo = identity["repository"]
    number, head, base_ref = identity["pull_request"], identity["head_sha"], identity["base_ref"]
    route = {
        "develop": ("collect / Collect exact-SHA technical evidence", "Upload evidence and blocking diagnostics"),
        "main": ("Collect main technical tests", "Upload exact opaque technical evidence"),
    }
    require(base_ref in route, "unsupported technical evidence base")
    producer_name, upload_step = route[base_ref]
    endpoint, run_id, attempt, verifier_id, repo_id = _technical_run(repo, head, check, api)
    producer_attempt = _producer_attempt(protected_origin, run_id, attempt, verifier_id)
    producer_job_id = _technical_producer(
        api, endpoint, run_id, head, attempt, producer_attempt, verifier_id,
        repo, check, producer_name, upload_step, protected_origin,
    )
    artifact = _technical_zip(api, endpoint, repo, repo_id, run_id, head, number, producer_attempt, protected_origin)
    locator = {"run_id": run_id, "run_attempt": attempt, "producer_attempt": producer_attempt, "producer_job_id": producer_job_id,
               "verifier_job_id": verifier_id, "artifact_id": artifact["id"], "artifact_digest": artifact["digest"]}
    return artifact, locator


def reconstruct_session_index(directory: Path, identity: dict, chosen: dict, artifact: dict, raw: bytes,
                              *, mode: str, api, root: Path) -> tuple[dict, set[str]]:
    from build_test_candidate_index import collect, collect_with_runner_execution, passed_case_ids

    receipt = directory / "runner-execution-receipt.json"
    index_path = directory / "test-candidate-index.json"
    require(not index_path.is_symlink(), "unsafe test candidate index")
    declared = parse_test_candidate_index(index_path.read_text(encoding="utf-8")) if index_path.is_file() else None
    mixed = receipt.exists() or receipt.is_symlink() or (declared or {}).get("schema_version") == 2
    junit, head = directory / "pytest-exact-head.xml", identity["head_sha"]
    if not mixed:
        index = collect(junit, head)
        if mode == "native-github-audit":
            require(declared == index, "native test candidate index is stale or altered")
        return index, passed_case_ids(index)

    require(mode == "native-github-audit" and identity["base_ref"] == "develop",
            "mixed runner index requires authenticated original-runner session validation")
    require(receipt.is_file() and not receipt.is_symlink() and declared is not None
            and declared.get("schema_version") == 2, "mixed runner evidence is incomplete")
    from runner_grounding_provenance import authenticate_mixed_session_evidence

    context, snapshot = authenticate_mixed_session_evidence(
        identity, chosen, artifact, raw, directory, api=api, root=root)
    index = collect_with_runner_execution(
        junit, head, root=root, authenticated_runner_context=context, verify_source=snapshot.require_regular)
    require(index == declared, "mixed test candidate index is stale or altered")
    return index, passed_case_ids(index)


def certified_evidence(identity: dict, checks: dict, directory: Path, *, api, unpack,
                       authenticated_certificate_event, authenticated_preview_reconciliation,
                       root: Path, audit_transport: dict | None = None) -> tuple[dict, set[str]]:
    """Technical workflow authentication is reused, not replaced by check-name matching."""
    from verify_independent_pr_audit import (
        APP_ID,
        required_checks_green,
        trusted_workflow_check,
    )
    repo, number = identity["repository"], identity["pull_request"]
    head, base = identity["head_sha"], identity["base_sha"]
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    require(bool(token), "GitHub credential missing")
    # Packet build runs before any review can exist: a workflow change is
    # tolerated here on atomicity alone. The packet is evidence, not
    # certification; verify and audit still require the explicit review block.
    trust = lambda name, check: trusted_workflow_check(
        repo, number, name, check, head, base, token, allow_atomic_workflow_change=True)
    audit_transport = audit_transport or {"mode": "certified-handoff", "contract_sha256": None}
    mode = audit_transport.get("mode")
    require(mode in {"certified-handoff", "native-github-audit"}, "unknown audit transport")
    base_ref = identity["base_ref"]
    evidence_check = check_session_transport(base_ref, audit_transport)
    if mode == "certified-handoff":
        required_checks_green(checks, head, base_ref, trust)
    else:
        required_checks_green(checks, head, base_ref, trust, audit_transport=mode)
    candidates = [c for c in checks["check_runs"] if c.get("name") == evidence_check
                  and c.get("head_sha") == head
                  and (base_ref != "main" or (c.get("app") or {}).get("id") == APP_ID)
                  and trust(evidence_check, c)]
    chosen = max(candidates, key=lambda c: c["id"])
    artifact, technical_origin = bind_technical_artifact(identity, chosen, api)
    raw = api(f"/repos/{repo}/actions/artifacts/{artifact['id']}/zip", binary=True)
    require(artifact.get("digest") == "sha256:" + digest(raw), "artifact transport digest mismatch")
    unpack(raw, directory)
    sys.path.insert(0, str(root / "entregar-issue/scripts"))
    if base_ref == "main":
        from run_main_evidence_tests import authenticated_test_targets, require_receipt, require_recorded_lane

        main_targets = authenticated_test_targets(repo, head, api)
        require_receipt(directory, head, targets=main_targets)
    event = authenticated_certificate_event(identity)
    recorded_raw = (directory / "certification-event.json").read_bytes()
    recorded = strict_json(recorded_raw.decode())
    recorded_pr = recorded.get("pull_request")
    require(isinstance(recorded_pr, dict),
            "certification event altered or stale against authenticated PR")
    certified_sha = recorded_pr.get("merge_commit_sha")
    # The authenticated live event is the template. Only the test-merge object
    # may differ; all other bytes remain bound to the trusted PR/issue.
    expected = copy.deepcopy(event)
    expected["pull_request"]["merge_commit_sha"] = certified_sha
    # Fork-point tolerance: the recorded event may be bound to an older base
    # than the live one. Every other field must match exactly, and the
    # recorded base must be an authenticated ancestor of the live base; a
    # recorded base that is not is the same stale event as before.
    recorded_base = (recorded_pr.get("base") or {}).get("sha")
    live_base = (expected["pull_request"].get("base") or {}).get("sha")
    if recorded_base != live_base:
        try:
            authenticated_fork_point_ancestor(repo, recorded_base, live_base, api)
        except ValueError as exc:
            raise ValueError("certification event altered or stale against authenticated PR") from exc
        normalized_recorded = copy.deepcopy(recorded)
        normalized_recorded["pull_request"]["base"]["sha"] = live_base
        require(normalized_recorded == expected,
                "certification event altered or stale against authenticated PR")
    else:
        require(recorded == expected, "certification event altered or stale against authenticated PR")
    proof = authenticated_preview_reconciliation(identity, certified_sha,
                                                 recorded_base_sha=recorded_base)
    # The original pre-test preview and the preview written into the handoff
    # may differ from GitHub's current synthetic merge without changing code.
    # Authenticate the third commit before giving the strict legacy verifier
    # a temporary event; never rewrite the ZIP or its original-event digest.
    preflight_snapshot = strict_json((directory / "handoff-preflight.json").read_text(encoding="utf-8"))
    original_preview = recorded_pr.get("merge_commit_sha")
    require(isinstance(preflight_snapshot, dict)
            and isinstance(preflight_snapshot.get("identity"), dict)
            and preflight_snapshot["identity"].get("merge_preview_sha") == original_preview,
            "pre-test merge preview differs from authenticated snapshot")
    if mode == "certified-handoff":
        reconcile = lambda ident, sha: authenticated_preview_reconciliation(
            ident, sha, recorded_base_sha=recorded_base)
        certificate_reconciliation = _legacy_certificate_proof(
            directory, identity, recorded, reconcile)
    else:
        _native_contract_proof(directory, identity, audit_transport)
        certificate_reconciliation = None
    preflight = json.loads((directory / "handoff-preflight.json").read_bytes())
    require(preflight["identity"]["issue_number"] == identity["issue"]
            and preflight["identity"]["base_sha"] == base, "certificate issue/base mismatch")
    require(preflight["source"]["issue_body_sha256"] == identity["issue_sha256"], "canonical issue changed since certification")
    facts_raw = (directory / "test-execution-facts.json").read_bytes()
    facts = strict_json(facts_raw.decode()) if base_ref == "main" else json.loads(facts_raw)
    require(facts.get("subject_sha") == head and facts.get("verification") == "passed"
            and facts.get("execution", {}).get("exit_code") == 0, "test execution not proven")
    require(digest((directory / "pytest-exact-head.log").read_bytes()) == facts["execution"]["log_sha256"], "test log digest mismatch")
    junit = directory / "pytest-exact-head.xml"
    require(not any(marker in junit.read_bytes().upper() for marker in (b"<!DOCTYPE", b"<!ENTITY")), "unsafe JUnit XML")
    index, passed = reconstruct_session_index(
        directory, identity, chosen, artifact, raw, mode=mode, api=api, root=root)
    if base_ref == "main":
        require_recorded_lane(facts, index, head, main_targets)
    require(index["counts"]["failure"] == 0 and index["counts"]["error"] == 0, "JUnit contains failing tests")
    if mode == "native-github-audit":
        require(index["counts"]["skipped"] == 0, "native JUnit contains skipped controls")
    metadata = {"artifact_digest": artifact["digest"], "artifact_id": artifact["id"], "certified_at": chosen["completed_at"],
                "audit_transport": mode,
                "native_contract_sha256": audit_transport.get("contract_sha256"),
                "technical_check_ids": sorted(c["id"] for c in checks["check_runs"] if c.get("name") in
                                             {"Structure and tests", "Offline authorization tests", evidence_check})}
    metadata["technical_evidence_origin"] = technical_origin
    metadata["merge_preview_reconciliation"] = proof
    if certificate_reconciliation is not None:
        metadata["certified_handoff_preview_reconciliation"] = certificate_reconciliation
    metadata["certification_event_sha256"] = digest(recorded_raw)
    return metadata, passed
