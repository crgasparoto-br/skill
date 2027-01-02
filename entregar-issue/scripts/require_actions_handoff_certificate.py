#!/usr/bin/env python3
"""Independently enforce that a collected Actions artifact is *certified*.

A successful technical collection is never interpreted as certified handoff.
The privileged publisher performs a separate trusted revalidation before writing.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from action_handoff_selection import DIGEST, LEGACY_CERT, Profile, TrustedSelection
from audit_artifact_io import strict_json_loads
from handoff_merge_preview import (
    require_equivalent_merge_previews,
    require_event_merge_preview,
)
from handoff_postcondition import require_final_phase
from handoff_rejection_inputs import check_certificate_history

SHA = re.compile(r"[0-9a-f]{40}\Z")


def load(directory: Path, name: str) -> dict:
    path = directory / name
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        raise ValueError(f"missing or unsafe certified artifact: {name}")
    result = strict_json_loads(path.read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise ValueError(f"certified artifact must be a JSON object: {name}")
    return result


def verify_open_parent_issue(repository: str, issue: int) -> None:
    """Confirm current parent state using the trusted GitHub token, never PR data."""
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise ValueError("partial handoff requires authenticated parent issue read")
    api_url = os.environ.get("GITHUB_API_URL", "")
    if not api_url.startswith("https://") or api_url.rstrip("/") != api_url:
        raise ValueError("partial handoff requires the trusted GitHub Actions HTTPS API endpoint")
    request = urllib.request.Request(
        f"{api_url}/repos/{repository}/issues/{issue}",
        headers={"Accept": "application/vnd.github+json",
                 "Authorization": f"Bearer {token}",
                 "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(request, timeout=20) as response:
        parent = json.load(response)
    if parent.get("state") != "open" or parent.get("pull_request"):
        raise ValueError("partial handoff parent issue is not verifiably open")


def verify_partial_completion(evidence: Path, cert: dict, identity: dict, *,
                              scoped_closure: dict | None = None) -> None:
    """Validate the deferred ledger and current open parent at the trusted gate."""
    closure = (load(evidence, ".audit/entregar-issue/requirement-closure.json")
               if scoped_closure is None else scoped_closure)
    deferred = sorted(str(item.get("id")) for item in closure.get("obligations", [])
                      if isinstance(item, dict) and item.get("disposition") == "deferred")
    completion = cert.get("completion")
    if deferred:
        expected = {"issue_completion": "partial", "deferred_obligation_ids": deferred,
                    "remaining_issue_ids": [identity["issue_number"]],
                    "parent_issue_must_remain_open": True}
        if completion != expected:
            raise ValueError("partial handoff does not bind every deferred obligation and parent")
        verify_open_parent_issue(identity["repository"], identity["issue_number"])
    elif completion is not None and completion != {
            "issue_completion": "complete", "deferred_obligation_ids": [],
            "remaining_issue_ids": [], "parent_issue_must_remain_open": False}:
        raise ValueError("certificate claims unsupported partial completion")


def mixed_runner_marker(evidence: Path) -> bool:
    receipt = evidence / "runner-execution-receipt.json"
    index = evidence / "test-candidate-index.json"
    return (receipt.exists() or receipt.is_symlink() or
            ((index.exists() or index.is_symlink()) and
             load(evidence, index.name).get("schema_version") == 2))


def trusted_runner_api(path: str) -> dict:
    from verify_github_completion import github

    token = os.environ.get("GITHUB_TOKEN", "")
    api_url = os.environ.get("GITHUB_API_URL", "")
    origin = urlsplit(api_url)
    # Accept only the exact public GitHub HTTPS origin; never forward credentials
    # to a host, path, port, userinfo or query supplied by the caller.
    if (not token or origin.scheme != "https" or origin.netloc != "api.github.com"
            or origin.path or origin.query or origin.fragment or origin.geturl() != api_url):
        raise ValueError("runner certificate gate requires trusted GitHub read credential")
    result = github(path, token)
    if not isinstance(result, dict):
        raise ValueError("runner certificate gate received invalid GitHub response")
    return result


def trusted_runner_download(path: str, limit: int) -> bytes:
    if not os.environ.get("GITHUB_TOKEN") or not path.startswith("/repos/"):
        raise ValueError("runner certificate gate requires trusted artifact read")
    # Same read-only GitHub CLI transport as the terminal publisher.
    result = subprocess.run(["gh", "api", "--hostname", "github.com", "--method", "GET", path],
                            capture_output=True, check=True, timeout=90,
                            env={**os.environ, "GH_TOKEN": os.environ["GITHUB_TOKEN"]})
    if not 0 < len(result.stdout) <= limit:
        raise ValueError("runner certificate gate artifact exceeds authenticated size bound")
    return result.stdout


def verify_runner_inputs(evidence: Path, event: dict, root: Path | None, base_ref: str) -> None:
    mixed = mixed_runner_marker(evidence)
    if root is None:
        if mixed:
            raise ValueError("mixed runner certification requires authenticated gate integration")
        return
    from prepare_actions_handoff import check_checkout
    from runner_grounding_provenance import (
        authenticate_current_certificate_gate,
        protected_runner_policy,
    )

    pr = event["pull_request"]
    repository, number = event["repository"]["full_name"], pr["number"]
    head, base = pr["head"]["sha"], pr["base"]["sha"]
    if not SHA.fullmatch(str(base)) or type(number) is not int or number <= 0:
        raise ValueError("runner certificate gate requires exact PR base identity")
    check_checkout(root, head)
    policy = protected_runner_policy(root, base, head)
    if policy is None:
        if mixed:
            raise ValueError("mixed runner certification requires an installed protected runner plan")
        return
    if not mixed or base_ref != "develop":
        raise ValueError("installed runner collection cannot downgrade to a legacy certificate")
    issue = None
    if "pytest_context" in policy["runtime"]:
        from runner_pytest_context import canonical_event_subject

        issue = canonical_event_subject(event, repository=repository, number=number, head=head,
                                        base=base, base_ref=base_ref)
    context, snapshot = authenticate_current_certificate_gate(
        root, evidence, repository=repository, number=number, head=head, base=base,
        policy=policy, env=os.environ, api=trusted_runner_api, download=trusted_runner_download,
        issue=issue, base_ref=base_ref)
    from produce_actions_handoff_evidence import collect_exact_tests

    _, index = collect_exact_tests(evidence, head, root=root,
                                  authenticated_runner_context=context, verify_source=snapshot.require_regular)
    if index.get("schema_version") != 2 or any(index["counts"][key] for key in ("failure", "error", "skipped")):
        raise ValueError("mixed runner certificate has failed, errored or skipped original controls")


def verify(evidence: Path, event_path: Path, base_ref: str, *,
           selection: TrustedSelection | None = None, root: Path | None = None) -> None:
    event = strict_json_loads(event_path.read_text(encoding="utf-8"))
    pr = event.get("pull_request") or {}
    head = (pr.get("head") or {}).get("sha")
    if (not SHA.fullmatch(str(head)) or (pr.get("base") or {}).get("ref") != base_ref
            or (pr.get("head") or {}).get("repo", {}).get("full_name")
            != (event.get("repository") or {}).get("full_name")):
        raise ValueError("event does not identify a same-repository exact-SHA PR")
    verify_runner_inputs(evidence, event, root, base_ref)
    identity = load(evidence, "handoff-preflight.json").get("identity") or {}
    if (identity.get("material_head_sha") != head
            or identity.get("pull_request_number") != pr.get("number")
            or identity.get("repository") != event["repository"]["full_name"]):
        raise ValueError("evidence identity is not bound to this PR and SHA")
    if selection is not None:
        if not isinstance(selection, TrustedSelection):
            raise ValueError("handoff selection must be produced by trusted context")
        selection.check_bound(identity, pr, event["repository"]["full_name"])
    scoped = selection is not None and selection.profile is Profile.ISSUE_DELIVERY
    certificate_path = selection.certificate_path if scoped else LEGACY_CERT
    status = load(evidence, "handoff-certification-status.json")
    if status.get("material_head_sha") != head:
        raise ValueError("certificate receipt belongs to a different material SHA")
    if status.get("status") != "certificate-generated":
        raise ValueError(f"semantic certification BLOCKED: {status.get('reason', 'unverified')}")
    if status.get("terminal_ready") is not False or status.get("certificate_published") is not False:
        raise ValueError("certificate receipt falsely claims final publication")
    cert = (selection.load_scoped(evidence, "handoff-ready.json", expected_sha256=selection.certificate_sha256)
            if scoped else load(evidence, certificate_path))
    require_final_phase(cert)
    expected_preview = require_event_merge_preview(
        event_path, identity["repository"], pr["number"], head, pr["base"]["sha"])
    # The candidate may not choose a preview after tests. First bind the
    # immutable pre-test event to its original source snapshot; then admit a
    # regenerated merge only after authenticating all three Git commit objects.
    cert_identity = cert.get("identity") or {}
    certified_preview = cert_identity.get("material_merge_preview_sha")
    if (not isinstance(certified_preview, str) or SHA.fullmatch(certified_preview) is None
            or cert_identity.get("merge_preview_sha") != certified_preview):
        raise ValueError("certificate merge preview differs from authenticated PR event")
    if os.environ.get("SOLVERIT_REQUIRE_LIVE_MERGE_PREVIEW") == "1":
        original_preview = identity.get("merge_preview_sha")
        if not isinstance(original_preview, str) or SHA.fullmatch(original_preview) is None:
            raise ValueError("authenticated pre-test merge preview missing from source identity")
        recorded = load(evidence, "certification-event.json")
        original_pr = {
            "number": pr["number"], "title": pr.get("title") or "",
            "body": pr.get("body") or "", "merge_commit_sha": original_preview,
            "head": {"sha": head, "repo": {"full_name": identity["repository"]}},
            "base": {"sha": pr["base"]["sha"], "ref": base_ref},
        }
        if recorded != {"repository": {"full_name": identity["repository"]},
                        "pull_request": original_pr}:
            raise ValueError("pre-test normalized event differs from authenticated PR event")
        require_equivalent_merge_previews(
            identity["repository"], pr["base"]["sha"], head,
            (original_preview, certified_preview, expected_preview))
    elif certified_preview != expected_preview:
        raise ValueError("certificate merge preview differs from authenticated PR event")
    subject = cert.get("subject") or {}
    if (cert.get("schema_version") != 2 or cert.get("status") != "ready"
            or (cert.get("identity") or {}).get("material_head_sha") != head
            or subject.get("repository") != identity["repository"]
            or subject.get("issue_number") != identity["issue_number"]
            or subject.get("pull_request_number") != identity["pull_request_number"]
            or subject.get("base_ref") != base_ref):
        raise ValueError("certificate body does not bind the canonical issue and material SHA")
    if scoped:
        selection.require_supported_phase(cert)
        selection.check_issue_subject(subject)
        base = pr["base"]["sha"]
        if (cert.get("phase") != "final" or identity.get("base_sha") != base
                or cert_identity.get("base_sha") != base or cert_identity.get("head_sha") != head):
            raise ValueError("namespaced certificate must bind exact base/head and final phase")
    if (cert.get("certificate_commit_policy") or {}).get("mode") != "result-only-child":
        raise ValueError("certificate does not require result-only publication")
    if cert.get("phase") == "final":
        artifacts = cert.get("artifacts")
        paths = cert["certificate_commit_policy"].get("allowed_paths")
        if (not isinstance(artifacts, dict) or not {"specification_snapshot", "requirement_closure"} <= set(artifacts)
                or not isinstance(paths, list) or certificate_path not in paths):
            raise ValueError("final certificate lacks artifacts or publication inventory")
    if scoped:
        selection.check_artifacts(evidence, cert)
    check_certificate_history(
        cert, directory=evidence / (selection.prefix if scoped else ".audit/entregar-issue"),
        root=root, repository=identity["repository"], issue=identity["issue_number"],
        pr=identity["pull_request_number"], material=head, base=pr.get("base", {}).get("sha"))
    if cert.get("previous_independent_rejection") or "postcondition_proof" in cert:
        from handoff_postcondition import verify_finalization
        verify_finalization(cert, evidence / ".audit/entregar-issue", root,
                            expected_base=pr["base"]["sha"], require_repository=True)
    closure = None
    if scoped:
        meta = artifacts["requirement_closure"]
        if (not isinstance(meta, dict) or meta.get("name") != "requirement-closure.json"
                or not isinstance(meta.get("sha256"), str) or not DIGEST.fullmatch(meta["sha256"])
                or (meta.get("artifact_transport") or {}).get("format", "plain-json") != "plain-json"):
            raise ValueError("scoped requirement closure lacks supported authenticated transport")
        closure = selection.load_scoped(evidence, "requirement-closure.json", expected_sha256=meta["sha256"])
        if not isinstance(closure.get("obligations"), list) or not closure["obligations"]:
            raise ValueError("scoped requirement closure lacks its obligation ledger")
    verify_partial_completion(evidence, cert, identity, scoped_closure=closure)



def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--event", type=Path, required=True)
    parser.add_argument("--base-ref", default="develop")
    parser.add_argument("--root", type=Path, help="Exact material checkout; trusted reusable gate only")
    args = parser.parse_args()
    try:
        verify(args.evidence_dir.resolve(), args.event, args.base_ref,
               root=args.root.resolve() if args.root is not None else None)
    except (ValueError, KeyError, TypeError, OSError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        print(f"BLOCK: {exc}", file=sys.stderr)
        return 2
    print("CERTIFICATE VERIFIED: candidate prepared; trusted publication and independent audit still required")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
