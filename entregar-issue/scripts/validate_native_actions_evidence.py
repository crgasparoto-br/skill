#!/usr/bin/env python3
"""Trusted native evidence gate: test facts, Git identities, issue and JUnit, not approval."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from build_test_candidate_index import collect
from handoff_merge_preview import _read_json as read_live_pr
from handoff_merge_preview import require_equivalent_merge_previews, require_event_merge_preview
from prepare_actions_handoff import issue_body, read_event
from resolve_trusted_audit_transport import resolve

SHA = re.compile(r"[0-9a-f]{40}\Z")


def _unique_json_fields(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate native evidence JSON field")
        result[key] = value
    return result


def record(path: Path) -> dict:
    if (path.is_symlink() or not path.is_file() or not path.stat().st_size
            or path.stat().st_size > 16 * 1024 * 1024):
        raise ValueError(f"required native evidence is missing or oversized: {path.name}")
    value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_json_fields)
    if not isinstance(value, dict):
        raise ValueError(f"required native evidence must be JSON object: {path.name}")
    return value


def check_issue_source(evidence: Path, repository: str, issue: int,
                       head: str, base: str, number: int, base_ref: str) -> str:
    body = issue_body(repository, issue, os.environ.get("GITHUB_TOKEN", ""))
    raw_body = body.encode("utf-8")
    source = evidence / "issue-body.md"
    if source.is_symlink() or not source.is_file() or source.read_bytes() != raw_body:
        raise ValueError("canonical GitHub issue body differs from technical snapshot")
    digest = hashlib.sha256(raw_body).hexdigest()
    preflight = record(evidence / "handoff-preflight.json")
    identity = preflight.get("identity")
    expected = {"repository": repository, "issue_number": issue, "pull_request_number": number,
                "material_head_sha": head, "base_sha": base}
    if (not isinstance(identity, dict)
            or any(identity.get(key) != value for key, value in expected.items())
            or preflight.get("base_ref") != base_ref
            or preflight.get("source", {}).get("issue_body_sha256") != digest):
        raise ValueError("technical preflight identity or issue source differs from GitHub")
    return digest


def check_recorded_event(evidence: Path, event: Path, repository: str,
                         number: int, head: str, base: str, base_ref: str) -> None:
    recorded = record(evidence / "certification-event.json")
    recorded_pr = recorded.get("pull_request")
    original_pr = record(event).get("pull_request")
    if not isinstance(recorded_pr, dict) or not isinstance(original_pr, dict):
        raise ValueError("technical event identity is malformed")
    expected_pr = {
        "number": number, "title": original_pr.get("title") or "",
        "body": original_pr.get("body") or "",
        "head": {"sha": head, "repo": {"full_name": repository}},
        "base": {"ref": base_ref, "sha": base},
    }
    if (recorded.get("repository") != {"full_name": repository}
            or set(recorded) != {"repository", "pull_request"}
            or set(recorded_pr) != {*expected_pr, "merge_commit_sha"}
            or any(recorded_pr.get(key) != value for key, value in expected_pr.items())):
        raise ValueError("technical event differs from authenticated PR inputs")
    live_pr = read_live_pr(f"repos/{repository}/pulls/{number}")
    if (not isinstance(live_pr, dict)
            or (live_pr.get("title") or "") != expected_pr["title"]
            or (live_pr.get("body") or "") != expected_pr["body"]):
        raise ValueError("live GitHub PR title/body changed after exact-SHA evidence collection")
    recorded_preview = recorded_pr.get("merge_commit_sha")
    preflight = record(evidence / "handoff-preflight.json")
    if (not isinstance(recorded_preview, str) or SHA.fullmatch(recorded_preview) is None
            or preflight["identity"].get("merge_preview_sha") != recorded_preview):
        raise ValueError("pre-test merge preview identity differs from GitHub")
    live_preview = require_event_merge_preview(event, repository, number, head, base)
    require_equivalent_merge_previews(repository, base, head, (recorded_preview, live_preview))


def reconstruct_technical_index(evidence: Path, head: str, *, root: Path, event: Path,
                                base_ref: str, repository: str, number: int, base: str) -> dict:
    from build_test_candidate_index import collect_with_runner_execution

    junit = evidence / "pytest-exact-head.xml"
    declared = record(evidence / "test-candidate-index.json")
    receipt = evidence / "runner-execution-receipt.json"
    if not receipt.exists() and not receipt.is_symlink() and declared.get("schema_version") != 2:
        return collect(junit, head)
    if (base_ref != "develop" or os.environ.get("GITHUB_EVENT_NAME") != "pull_request"
            or not receipt.is_file() or receipt.is_symlink() or declared.get("schema_version") != 2):
        raise ValueError("mixed evidence requires an intact native develop collection")
    from collect_runner_grounding_execution import actions_runner_context
    from runner_grounding_provenance import protected_runner_policy

    policy = protected_runner_policy(root, base, head)
    if policy is None:
        raise ValueError("mixed evidence requires an installed protected collection caller")
    expected_ref = f"{repository}/{policy['caller_path']}@refs/pull/{number}/merge"
    if os.environ.get("GITHUB_WORKFLOW_REF") != expected_ref:
        raise ValueError("mixed evidence was not downloaded in its protected same-run caller")
    # The native job is downstream of the successful collector and uses the
    # pinned same-run digest-verifying download action, not an artifact chosen
    # by candidate names or a new API query. Bind its independent Actions
    # attempt identity and reviewed plan before interpreting any report bytes.
    context = actions_runner_context(root, evidence, event, head)
    if context is None:
        raise ValueError("protected same-run runner execution context missing")
    return collect_with_runner_execution(
        junit, head, root=root, authenticated_runner_context=context)


def check_test_execution(evidence: Path, head: str, *, root: Path | None = None,
                         event: Path | None = None, base_ref: str = "", repository: str = "",
                         number: int = 0, base: str = "") -> int:
    facts = record(evidence / "test-execution-facts.json")
    execution = facts.get("execution")
    log = evidence / "pytest-exact-head.log"
    if (not isinstance(execution, dict) or facts.get("subject_sha") != head
            or facts.get("verification") != "passed"
            or execution.get("exit_code") != 0
            or not isinstance(execution.get("command"), str)
            or not execution["command"].strip()
            or execution.get("log_path") != log.name
            or log.is_symlink() or not log.is_file() or not log.stat().st_size
            or hashlib.sha256(log.read_bytes()).hexdigest() != execution.get("log_sha256")):
        raise ValueError("test execution did not pass on the exact material SHA")

    junit = evidence / "pytest-exact-head.xml"
    if junit.is_symlink() or not junit.is_file() or not junit.stat().st_size:
        raise ValueError("exact-SHA JUnit file is missing")
    xml = junit.read_bytes()
    if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
        raise ValueError("unsafe JUnit XML with document type or entity")
    if root is None or event is None:
        raw_index = record(evidence / "test-candidate-index.json")
        runner_receipt = evidence / "runner-execution-receipt.json"
        if raw_index.get("schema_version") == 2 or runner_receipt.exists() or runner_receipt.is_symlink():
            raise ValueError("mixed evidence lacks protected Actions context")
        index = collect(junit, head)
    else:
        index = reconstruct_technical_index(evidence, head, root=root, event=event,
            base_ref=base_ref, repository=repository, number=number, base=base)
    if any(index["counts"][kind] for kind in ("failure", "error", "skipped")):
        raise ValueError("JUnit contains failed, errored or skipped controls")
    if record(evidence / "test-candidate-index.json") != index:
        raise ValueError("test candidate index differs from authentic JUnit bytes")
    return index["counts"]["passed"]


def verify(root: Path, evidence: Path, event: Path, base_ref: str) -> dict:
    repository, number, issue, head, base = read_event(event, base_ref)
    actual = resolve(root, repository, base_ref, base, head)
    if actual["mode"] != "native-github-audit":
        raise ValueError("native evidence cannot replace required legacy certification")
    if record(evidence / "audit-transport.json") != actual:
        raise ValueError("native transport claim differs from authenticated base contract")

    issue_digest = check_issue_source(evidence, repository, issue, head, base, number, base_ref)
    check_recorded_event(evidence, event, repository, number, head, base, base_ref)
    passed = check_test_execution(
        evidence, head, root=root, event=event, base_ref=base_ref,
        repository=repository, number=number, base=base)
    return {
        "schema_version": 1, "status": "verified-technical-evidence",
        "audit_transport": "native-github-audit", "repository": repository,
        "pull_request_number": number, "issue_number": issue,
        "material_head_sha": head, "base_sha": base,
        "issue_body_sha256": issue_digest, "test_count": passed,
        "semantic_certification": "NOT_ASSERTED", "independent_review": "NOT_ASSERTED",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--event", type=Path, required=True)
    parser.add_argument("--base-ref", default="develop")
    args = parser.parse_args()
    try:
        value = verify(args.root.resolve(), args.evidence_dir.resolve(),
                       args.event, args.base_ref)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"BLOCK: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(value, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
