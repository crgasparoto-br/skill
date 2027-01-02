#!/usr/bin/env python3
"""Trusted GitHub Actions publisher for a verified certified-handoff artifact.

Run only under workflow_run from the default branch. Never execute PR code
while the privileged GITHUB_TOKEN is available.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path, PurePosixPath
from types import ModuleType

from action_handoff_selection import Profile, TrustedSelection
from bind_grounding_execution import MAX_EXECUTION_BYTES, MAX_EXECUTION_PROOF_BYTES

HEX_SHA = re.compile(r"[0-9a-f]{40}\Z")
REF = re.compile(r"(?:feat|fix|chore|docs)/[A-Za-z0-9_.-]+\Z")
PREFIX = ".audit/entregar-issue/"
CERTIFICATE = PREFIX + "handoff-ready.json"
SCRIPT_ROOT = Path(__file__).resolve().parent


def block(message: str) -> None:
    raise ValueError(message)


def command(*values: str, cwd: Path | None = None) -> str:
    proc = subprocess.run(list(values), cwd=cwd, check=True, text=True, capture_output=True)
    return proc.stdout.strip()


def api_get(repository: str, endpoint: str) -> dict:
    token = os.environ.get("GH_TOKEN")
    api = os.environ.get("GITHUB_API_URL", "")
    if not token or not api.startswith("https://"):
        block("trusted publication requires GH_TOKEN and a valid GitHub API endpoint")
    request = urllib.request.Request(
        f"{api.rstrip('/')}/repos/{repository}/{endpoint.lstrip('/')}",
        headers={"Accept": "application/vnd.github+json",
                 "Authorization": f"Bearer {token}", "X-GitHub-Api-Version": "2022-11-28"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.load(response)
    if not isinstance(result, dict):
        block("GitHub API returned a non-object response")
    return result


def target_from_event(event: dict, base_ref: str = "develop",
                      producer_path: str = ".github/workflows/handoff-evidence.yml", *,
                      require_base_identity: bool = False) -> tuple[str, int, str, str]:
    if not re.fullmatch(r"\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml", producer_path):
        block("producer workflow path must be a GitHub Actions workflow file")
    run = event.get("workflow_run") or {}
    repo = (event.get("repository") or {}).get("full_name")
    prs = run.get("pull_requests") or []
    head = run.get("head_sha")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", str(repo)):
        block("invalid workflow repository identity")
    if (run.get("status") != "completed" or run.get("conclusion") != "success"
            or run.get("event") != "pull_request"
            or run.get("path") != producer_path
            or not HEX_SHA.fullmatch(str(head))
            or len(prs) != 1):
        block("only one completed, successful PR evidence run is eligible")
    pr_number = prs[0].get("number")
    if not isinstance(pr_number, int) or pr_number < 1:
        block("missing PR number in workflow_run event")
    pr = api_get(repo, f"pulls/{pr_number}")
    branch = (pr.get("head") or {}).get("ref")
    actual = (pr.get("head") or {}).get("sha")
    base = (pr.get("base") or {}).get("sha")
    base_repo = (pr.get("base") or {}).get("repo")
    if (pr.get("state") != "open" or actual != head
            or (pr.get("head") or {}).get("repo", {}).get("full_name") != repo
            or (pr.get("base") or {}).get("ref") != base_ref
            or (require_base_identity and (not isinstance(base_repo, dict) or base_repo.get("full_name") != repo))
            or not HEX_SHA.fullmatch(str(base)) or not REF.fullmatch(str(branch))):
        block("PR was closed, moved, forked, or changed identity since CI")
    return repo, pr_number, head, base


def trusted_default_base_ref(event: dict, producer_path: str) -> str:
    """Select only a trusted supported base, not a caller-provided event claim."""
    run = event.get("workflow_run") or {}
    repo = (event.get("repository") or {}).get("full_name")
    prs = run.get("pull_requests") or []
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", str(repo))
            or not re.fullmatch(r"\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml", producer_path)
            or run.get("status") != "completed" or run.get("conclusion") != "success"
            or run.get("event") != "pull_request" or run.get("path") != producer_path
            or not HEX_SHA.fullmatch(str(run.get("head_sha")))
            or not isinstance(prs, list) or len(prs) != 1
            or type(prs[0].get("number")) is not int or prs[0]["number"] < 1):
        block("only one authenticated successful PR evidence event may select the default base")
    pr = api_get(repo, f"pulls/{prs[0]['number']}")
    base_ref = (pr.get("base") or {}).get("ref")
    if base_ref not in {"develop", "main"}:
        block("trusted publisher default base must be develop or main")
    return base_ref


def require_native_run_identity(event: dict, repo: str, base: str, base_ref: str, head: str) -> None:
    run = event["workflow_run"]
    associated = run["pull_requests"][0]
    observed, observed_head = associated.get("base"), associated.get("head")
    head_repo = run.get("head_repository")
    if (not isinstance(observed, dict) or observed.get("ref") != base_ref
            or observed.get("sha") != base or not isinstance(observed_head, dict)
            or observed_head.get("sha") != head or not isinstance(head_repo, dict)
            or head_repo.get("full_name") != repo):
        block("workflow run and live PR base or repository identities differ")


def native_transport_installed(repo: str, base: str, base_ref: str) -> bool:
    """Only a contract from the authenticated immutable base can suppress publication."""
    from resolve_trusted_audit_transport import read_native_contract_api

    return base_ref == "develop" and read_native_contract_api(api_get, repo, base, base_ref)


def allowed_paths(cert: dict, *, selection: TrustedSelection | None = None) -> list[str]:
    from handoff_postcondition import require_final_phase
    require_final_phase(cert)
    policy = cert.get("certificate_commit_policy") or {}
    paths = policy.get("allowed_paths")
    if policy.get("mode") != "result-only-child" or not isinstance(paths, list):
        block("certificate does not authorize a result-only child")
    normalized = set()
    for item in paths:
        if not isinstance(item, str) or not item.startswith(PREFIX):
            block("certificate attempted to authorize a non-audit path")
        p = PurePosixPath(item)
        if ".." in p.parts or str(p) != item or not re.fullmatch(r"[A-Za-z0-9_./+-]+", item):
            block("certificate contains an unsafe or unrecognized audit path")
        normalized.add(item)
    if selection is not None:
        selection.check_inventory(paths)
    if (selection.certificate_path if selection else CERTIFICATE) not in normalized:
        block("certificate is not included in its own allowlist")
    if not normalized:
        block("empty result-only allowlist")
    return sorted(normalized)


def safe_bundle_path(bundle: Path, relative: str) -> Path:
    path = bundle / relative
    if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(bundle.resolve()):
        block(f"missing or unsafe certified artifact: {relative}")
    return path


def requires_native_grounding(item: dict) -> bool:
    from bind_grounding_execution import expected_test_paths
    from runner_grounding_execution import is_runner_source

    paths = expected_test_paths(item) or []
    return any(is_runner_source(path) for path in paths)


def revalidate_native_grounding(source: Path, bundle: Path, head: str, item: dict,
                                raw: bytes, context: dict | None,
                                cache: tuple[dict, str] | None) -> tuple[dict, str] | None:
    from runner_grounding_execution import load_runner_execution, verify_runner_proof

    if not requires_native_grounding(item) and not any(
            line.startswith(b"RUNNER_EXECUTION:") for line in raw.splitlines()):
        return cache
    if context is None:
        block("runner grounding proof lacks externally authenticated collection context")
    if cache is None:
        cache = load_runner_execution(source, bundle, head, context)
    inventory, markers = cache
    verify_runner_proof(inventory, markers, item, raw)
    return cache


def authorized_grounding_proof(item: dict, authorized: set[str], *, selection: TrustedSelection | None = None) -> tuple[dict, str | None]:
    from bind_grounding_execution import execution_prefix

    proof = item.get("verification") or {}
    if not isinstance(proof, dict):
        block("grounding execution proof is malformed")
    relative = proof.get("evidence_path")
    if not isinstance(relative, str) or not relative.startswith(execution_prefix(selection)):
        if proof.get("status") == "passed" and (selection is not None or requires_native_grounding(item) or "manifest_test_controls" in item):
            block("runner grounding proof must be authorized under the execution prefix")
        return proof, None
    if proof.get("status") != "passed" or relative not in authorized:
        block("grounding execution proof is not explicitly authorized by the certificate")
    return proof, relative


def revalidate_manifest_grounding(source: Path, bundle: Path, cert: dict, head: str,
                                  report: dict, context: dict | None, *,
                                  selection: TrustedSelection | None = None) -> None:
    """Delegate the committed manifest reconstruction to the focused validator."""
    from manifest_grounding_publication import revalidate_manifest_grounding as revalidate

    prefix = selection.prefix + "/" if selection else PREFIX

    def resolve_artifact(root: Path, name: str) -> Path:
        if selection:
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.+-]+", name) or name in {".", ".."}:
                block("unsafe selected grounding artifact name")
            selection.path_in(root, prefix + name)
        return safe_bundle_path(root, prefix + name)

    revalidate(source, bundle, cert, head, report, context,
               read_head=lambda root: command("git", "rev-parse", "HEAD", cwd=root),
               resolve_artifact=resolve_artifact, selection=selection)


def materialize_grounding_proofs(source: Path, bundle: Path, cert: dict,
                                 grounded: Path, head: str, *,
                                 authenticated_runner_context: dict | None = None,
                                 selection: TrustedSelection | None = None) -> None:
    """Install only authenticated execution data before the trusted grounding gate."""
    from audit_artifact_io import artifact_metadata, load_json_artifact
    from bind_grounding_execution import execution_path, sha256
    from validate_codebase_grounding import check_passed_test_evidence

    authorized = set(allowed_paths(cert, selection=selection))
    expected = cert["artifacts"]["codebase_grounding"]
    if (selection.prefix + "/" if selection else PREFIX) + expected["name"] not in authorized or artifact_metadata(grounded)["sha256"] != expected["sha256"]:
        block("grounding report is not an authenticated, allowlisted artifact")
    report = load_json_artifact(grounded, require_object=True)
    if report.get("subject_sha") != head:
        block("grounding execution report belongs to another material SHA")
    decisions = report.get("test_decisions", [])
    if not isinstance(decisions, list) or any(not isinstance(item, dict) for item in decisions):
        block("grounding test decision inventory is malformed")
    revalidate_manifest_grounding(source, bundle, cert, head, report, authenticated_runner_context, selection=selection)
    copies = {}
    runner_cache = None
    for item in decisions:
        proof, relative = authorized_grounding_proof(item, authorized, selection=selection)
        if relative is None:
            continue  # Existing non-runner attested evidence stays in the material tree.
        artifact = execution_path(bundle, relative, selection=selection)
        if not artifact.is_file() or artifact.stat().st_size > MAX_EXECUTION_PROOF_BYTES:
            block("grounding execution proof is missing or exceeds its size bound")
        errors = []
        check_passed_test_evidence(item, bundle, head, errors, selection=selection)
        if errors:
            block("; ".join(errors))
        raw = artifact.read_bytes()
        if sha256(raw) != proof.get("evidence_sha256"):
            block("grounding execution proof changed after authentication")
        runner_cache = revalidate_native_grounding(
            source, bundle, head, item, raw, authenticated_runner_context, runner_cache)
        destination = execution_path(source, relative, selection=selection)
        if destination.exists() and (not destination.is_file() or destination.read_bytes() != raw):
            block("grounding execution destination contains conflicting material")
        copies[relative] = (destination, raw)
        if sum(len(data) for _, data in copies.values()) > MAX_EXECUTION_BYTES:
            block("grounding execution proof inventory exceeds its size bound")
    # Do not write a partial set when any later proof fails authentication.
    for destination, raw in copies.values():
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(raw)


def verify_published_runner_index(source: Path, bundle: Path, head: str,
                                  authenticated_runner_context: dict | None) -> None:
    """Never let an untrusted mixed index fall back to a normalized legacy XML."""
    receipt = bundle / "runner-execution-receipt.json"
    index_path = bundle / "test-candidate-index.json"
    if not (receipt.exists() or receipt.is_symlink() or authenticated_runner_context is not None):
        if not index_path.exists():
            return  # Legacy certificate artifacts preserve their existing contract.
        if index_path.is_symlink() or not index_path.is_file():
            block("unsafe test candidate index")
        from produce_actions_handoff_evidence import read_json

        record = read_json(index_path)
        if record.get("schema_version") != 2:
            return
    if authenticated_runner_context is None:
        block("runner index lacks externally authenticated collection context")
    from produce_actions_handoff_evidence import collect_exact_tests

    # Reuse the canonical reconstruction, including original report digests.
    collect_exact_tests(bundle, head, root=source,
                        authenticated_runner_context=authenticated_runner_context)


def validate_certificate(repo: str, pr: int, head: str, base: str, source: Path,
                         bundle: Path, cert: dict, branch: str, base_ref: str = "develop", *,
                         authenticated_runner_context: dict | None = None,
                         selection: TrustedSelection | None = None) -> None:
    subject = cert.get("subject") or {}
    identity = cert.get("identity") or {}
    issue = subject.get("issue_number")
    kind, number = ("issue", selection.issue) if selection else ("pr", pr)
    prefix = selection.prefix + "/" if selection else PREFIX
    certificate = selection.certificate_path if selection else CERTIFICATE
    if selection:
        selection.check_live_target(repo, pr)
        selection.require_supported_phase(cert)
        selection.check_issue_subject(subject)
        selection.check_artifacts(bundle, cert)
    if (subject.get("repository") != repo or subject.get("pull_request_number") != pr
            or subject.get("work_item_kind") != kind or subject.get("work_item_number") != number
            or subject.get("base_ref") != base_ref or subject.get("head_ref") != branch
            or identity.get("material_head_sha") != head or identity.get("base_sha") != base
            or not isinstance(issue, int) or issue < 1):
        block("the certificate subject does not match the live PR")
    scope = cert.get("scope") or {}
    start = scope.get("work_item_start_sha")
    if not HEX_SHA.fullmatch(str(start)):
        block("certificate lacks a valid issue start SHA")
    command("git", "merge-base", "--is-ancestor", start, head, cwd=source)
    diff = set(command("git", "diff", "--name-only", "--no-renames", start, head, cwd=source).splitlines())
    if diff != set(scope.get("issue_changed_paths") or []):
        block("certified material diff differs from the exact Git tree")
    args = [
        "--certificate", str(bundle / certificate), "--artifacts-dir", str(bundle / prefix),
        "--head-sha", head, "--base-sha", base, "--repository", repo,
        "--issue-number", str(issue), "--work-item-kind", kind,
        "--work-item-number", str(number), "--pull-request-number", str(pr),
        "--work-item-start-sha", start, "--base-ref", base_ref, "--head-ref", branch,
        "--source-repository-root", str(source),
    ]
    for path in sorted(diff):
        args.extend(["--issue-changed-path", path])
    command("python", str(SCRIPT_ROOT / "validate_handoff_certificate.py"), *args)
    verify_published_runner_index(source, bundle, head, authenticated_runner_context)
    reports = cert.get("artifacts") or {}
    grounding = reports.get("codebase_grounding")
    if isinstance(grounding, dict) and grounding.get("name"):
        grounded = safe_bundle_path(bundle, prefix + grounding["name"])
        materialize_grounding_proofs(source, bundle, cert, grounded, head,
                                      authenticated_runner_context=authenticated_runner_context,
                                      selection=selection)
        command("python", str(SCRIPT_ROOT / "validate_codebase_grounding.py"),
                "--repo", str(source), "--report", str(grounded),
                "--base-sha", start, "--head-sha", head)
    growth = reports.get("code_growth")
    if isinstance(growth, dict) and growth.get("name"):
        fresh = source.parent / "trusted-code-growth.json"
        command("python", str(SCRIPT_ROOT / "check_code_growth.py"),
                "--repo", str(source), "--base-sha", start, "--head-sha", head,
                "--out", str(fresh))
        report = json.loads(fresh.read_text(encoding="utf-8"))
        if (report.get("status") != "passed" or report.get("subject_sha") != head
                or report.get("blocking_files")):
            block("independent CODE-GROWTH-001 recomputation did not pass")


def terminal_args(cert: dict, repo: str, pr: int, head: str, base: str, published: str,
                  changed: list[str], audit: Path, branch: str, material_parent: Path,
                  base_ref: str = "develop", *, selection: TrustedSelection | None = None,
                  source: Path | None = None) -> list[str]:
    args = [
        "python", str(SCRIPT_ROOT / "validate_terminal_handoff.py"),
        "--certificate", str(audit / "handoff-ready.json"),
        "--artifacts-dir", str(audit), "--repository", repo,
        "--issue-number", str(cert["subject"]["issue_number"]),
        "--work-item-kind", "issue" if selection else "pr",
        "--work-item-number", str(selection.issue if selection else pr),
        "--pull-request-number", str(pr), "--base-ref", base_ref, "--head-ref", branch,
        "--material-head-sha", head, "--published-head-sha", published,
        "--published-parent-sha", head, "--current-head-sha", published,
        "--current-parent-sha", head, "--base-sha", base,
        "--material-parent-repository", str(source if source is not None else audit.parents[1]),
    ]
    if selection:
        args.extend(["--certificate-repo-path", selection.certificate_path, "--scoped-issue-delivery"])
    for path in changed:
        args.extend(["--published-changed-path", path, "--current-changed-path", path])
    if cert.get("previous_independent_rejection"):
        past = audit / "previous-audit-escape-closure.json"
        if not past.is_file() and not cert.get("first_escape_bootstrap"):
            block("previous audit escape snapshot or first-escape Git proof required")
        args.extend(["--previous-audit-escape-closure", str(past)] if past.is_file() else [])
        if cert.get("remediation_mode") in {"systemic-remediation", "mixed-remediation"}:
            previous = audit / "previous-inherited-controls.json"
            if not previous.is_file():
                block("previous inherited controls unavailable")
            args.extend(["--previous-inherited-controls", str(previous)])
    for filename, argument in (
        ("inherited-controls.json", "--material-parent-inherited-controls"),
        ("audit-escape-closure.json", "--material-parent-audit-escape-closure"),
    ):
        historical = material_parent / filename
        if historical.is_file():
            args.extend([argument, str(historical)])
    return args


def material_parent_snapshots(source: Path, temp: Path, head: str, *, prefix: str = PREFIX) -> Path:
    """Capture exact material blobs; absence stays absence until the terminal Git proof."""
    from validate_terminal_handoff import material_parent_blob

    folder = temp / "material-parent-snapshots"
    folder.mkdir()
    for name in ("inherited-controls.json", "audit-escape-closure.json"):
        raw = material_parent_blob(source, head, prefix + name)
        if raw is not None:
            (folder / name).write_bytes(raw)
    return folder


def check_material_ci(repository: str, head: str, pr_number: int,
                      required_checks: set[str] | None = None) -> None:
    """Require terminal success only from the explicitly required PR workflows at this material SHA."""
    result = api_get(repository, f"actions/runs?head_sha={head}&per_page=100")
    observed = [
        row for row in result.get("workflow_runs") or []
        if row.get("head_sha") == head and row.get("event") == "pull_request"
        and any(ref.get("number") == pr_number for ref in row.get("pull_requests") or [])
    ]
    if not observed or result.get("total_count", 0) > 100:
        block("cannot prove complete current material CI inventory")
    latest = {}
    for row in observed:
        identifier = row.get("workflow_id")
        if identifier is None:
            block("CI run without workflow identity")
        if identifier not in latest or row.get("run_number", 0) > latest[identifier].get("run_number", 0):
            latest[identifier] = row
    names = {row.get("name") for row in latest.values()}
    required = required_checks if required_checks is not None else {
        "Validate skills", "Validate GitHub Audit MCP",
        "Collect and certify exact-SHA handoff"}
    if not required or any(not name.strip() for name in required):
        block("at least one explicit CI workflow name is mandatory")
    if not required.issubset(names):
        block("required current material PR checks are not present")
    required_rows = [row for row in latest.values() if row.get("name") in required]
    if any(sum(row.get("name") == name for row in required_rows) != 1 for name in required):
        block("required current material PR checks are not uniquely observable")
    if any(row.get("status") != "completed" or row.get("conclusion") != "success"
           for row in required_rows):
        block("required material PR workflow run is not terminal success")



def ensure_historical_audit_unchanged(source: Path, base: str, head: str,
                                      authorized: list[str]) -> None:
    """Confirm that noncurrent audit files are exactly inherited from trusted base."""
    current = set(command("git", "ls-files", "--", PREFIX, cwd=source).splitlines())
    original = set(command("git", "ls-tree", "-r", "--name-only", base,
                           "--", PREFIX, cwd=source).splitlines())
    modified = set(command("git", "diff", "--name-only", base, head,
                           "--", PREFIX, cwd=source).splitlines())
    if (current - set(authorized)) - original or modified - set(authorized):
        block("material HEAD has changed audit paths outside certificate scope")


def confirm_published_result(repo: str, number: int, head: str, base: str,
                             published: str, changed: list[str]) -> None:
    """Reconcile eventual GitHub PR/commit visibility without authorizing drift."""
    delays = (0.5, 1.0, 2.0, 4.0, 8.0)
    for index in range(len(delays) + 1):
        observed = api_get(repo, f"pulls/{number}")
        metadata = api_get(repo, f"commits/{published}")
        state, current = observed.get("state"), (observed.get("head") or {}).get("sha")
        current_base = (observed.get("base") or {}).get("sha")
        parents = [p.get("sha") for p in metadata.get("parents") or []]
        files = {item.get("filename") for item in metadata.get("files") or []}
        if (state == "open" and current == published and current_base == base
                and parents == [head] and files == set(changed)):
            return
        if state != "open" or current not in {head, published} or current_base != base:
            block("postpublication PR changed to an unexpected target")
        if index < len(delays):
            time.sleep(delays[index])
    block("fresh postpublication GitHub read did not confirm terminal identity after bounded retries")



def authenticated_runner_publication_context(source: Path, bundle: Path, *, repository: str,
                                             number: int, head: str, base: str, event: dict,
                                             artifact: dict, producer_path: str, live_pr: dict | None = None,
                                             base_ref: str | None = None) -> dict | None:
    from acceptance_publication_provenance import github_blob
    from git_tree_snapshot import material_parent_blob
    from runner_grounding_provenance import (
        MAX_ARCHIVE_BYTES,
        POLICY_PATH,
        compare_archive_to_bundle,
        context_from_authenticated_receipt,
        protected_runner_policy,
        validate_run_identity,
        verify_artifact_metadata,
    )

    policy = protected_runner_policy(source, base, head)
    receipt = bundle / "runner-execution-receipt.json"
    if policy is None:
        if receipt.exists() or receipt.is_symlink():
            block("runner receipt has no protected collection policy")
        return None
    if policy["caller_path"] != producer_path:
        block("runner policy selects a different evidence workflow")

    def api(path: str) -> dict:
        prefix = f"/repos/{repository}/"
        if not path.startswith(prefix):
            block("runner policy requested unrelated GitHub source")
        return api_get(repository, path[len(prefix):])

    for path in (POLICY_PATH, policy["caller_path"]):
        for sha in (base, head):
            if github_blob(api, repository, path, sha) != material_parent_blob(source, sha, path):
                block("runner policy or workflow differs between authenticated API and Git")
    run_id = event["workflow_run"]["id"]
    attempt = event["workflow_run"].get("run_attempt")
    run = api_get(repository, f"actions/runs/{run_id}")
    identity = validate_run_identity(run, repository=repository, number=number, head=head,
                                     base=base, run_id=run_id, attempt=attempt, policy=policy)
    size = artifact.get("size_in_bytes")
    identifier = artifact.get("id")
    if type(identifier) is not int or identifier < 1 or type(size) is not int or not 0 < size <= MAX_ARCHIVE_BYTES:
        block("runner artifact lacks bounded authenticated metadata")
    raw = subprocess.run(["gh", "api", f"/repos/{repository}/actions/artifacts/{identifier}/zip"],
                         capture_output=True, check=True, timeout=90).stdout
    verify_artifact_metadata(artifact, run_id=run_id, head=head, raw=raw)
    receipt_bytes = compare_archive_to_bundle(raw, bundle)
    issue = None
    if "pytest_context" in policy["runtime"]:
        from runner_pytest_context import canonical_event_subject

        if not isinstance(live_pr, dict) or live_pr.get("state") != "open":
            block("protected full Pytest context requires the live authenticated PR")
        live_event = {"repository": {"full_name": repository}, "number": live_pr.get("number"),
                      "pull_request": live_pr}
        issue = canonical_event_subject(live_event, repository=repository, number=number,
                                        head=head, base=base, base_ref=base_ref)
    return context_from_authenticated_receipt(policy, identity, receipt_bytes, base=base,
                                               issue=issue, base_ref=base_ref)


def publication_layout(selection: TrustedSelection | None, repo: str, pr: int) -> tuple[str, str]:
    if selection is None:
        return PREFIX, CERTIFICATE
    if not isinstance(selection, TrustedSelection) or selection.profile is not Profile.ISSUE_DELIVERY:
        block("publisher requires a trusted issue delivery selection")
    selection.check_live_target(repo, pr)
    return selection.prefix + "/", selection.certificate_path


def read_publication_certificate(bundle: Path, certificate: str, selection: TrustedSelection | None) -> dict:
    if selection is None:
        return json.loads(safe_bundle_path(bundle, certificate).read_text(encoding="utf-8"))
    cert = selection.load_scoped(bundle, "handoff-ready.json", expected_sha256=selection.certificate_sha256)
    selection.require_supported_phase(cert)
    return cert


def validate_bundle_paths(bundle: Path, paths: list[str], selection: TrustedSelection | None) -> None:
    for path in paths:
        if selection is not None:
            selection.path_in(bundle, path)
        safe_bundle_path(bundle, path)


def verify_result_blob_bytes(source: Path, bundle: Path, published: str, changed: list[str],
                             selection: TrustedSelection | None) -> None:
    if selection is None:
        return
    from git_tree_snapshot import material_parent_blob

    for path in changed:
        expected = safe_bundle_path(bundle, path).read_bytes()
        if material_parent_blob(source, published, path) != expected:
            block("result-only Git blob differs from the authenticated bundle bytes")


def publish(event_path: Path, *, base_ref: str | None = None,
            producer_path: str = ".github/workflows/handoff-evidence.yml",
            required_checks: set[str] | None = None,
            skip_native_publication: bool = False,
            selection: TrustedSelection | None = None) -> str | None:
    event = json.loads(event_path.read_text(encoding="utf-8"))
    selected_base = trusted_default_base_ref(event, producer_path) if base_ref is None else base_ref
    guarded = skip_native_publication and selected_base == "develop"
    repo, pr_number, head, base = target_from_event(
        event, selected_base, producer_path, **({"require_base_identity": True} if guarded else {}),
    )
    base_ref = selected_base
    prefix, certificate = publication_layout(selection, repo, pr_number)
    if guarded:
        require_native_run_identity(event, repo, base, base_ref, head)
        if native_transport_installed(repo, base, base_ref):
            # Native GitHub audit consumes the material HEAD directly.
            # Result-only publication is forbidden.
            return None
    run_id = event["workflow_run"]["id"]
    name = f"handoff-evidence-{pr_number}-{head}"
    listed = api_get(repo, f"actions/runs/{run_id}/artifacts?per_page=100")
    matching = [a for a in listed.get("artifacts") or [] if a.get("name") == name and not a.get("expired")]
    if len(matching) != 1:
        block("expected exactly one non-expired exact-SHA certified artifact")

    with tempfile.TemporaryDirectory(prefix="trusted-handoff-") as work:
        temp = Path(work)
        bundle = temp / "bundle"
        bundle.mkdir()
        command("gh", "run", "download", str(run_id), "--repo", repo,
                "--name", name, "--dir", str(bundle))
        cert = read_publication_certificate(bundle, certificate, selection)
        status = json.loads(safe_bundle_path(bundle, "handoff-certification-status.json").read_text(encoding="utf-8"))
        if (status.get("status") != "certificate-generated" or status.get("material_head_sha") != head
                or status.get("terminal_ready") is not False or status.get("certificate_published") is not False):
            block("untrusted Action artifact is not a valid certificate-generation receipt")
        paths = allowed_paths(cert, selection=selection)
        validate_bundle_paths(bundle, paths, selection)

        # The worktree contains PR SOURCE as data. All executed Python comes
        # from the trusted default-branch checkout, never from the PR worktree.
        trusted = Path.cwd()
        command("git", "fetch", "--no-tags", "origin", head, cwd=trusted)
        source = temp / "source"
        command("git", "worktree", "add", "--detach", str(source), head, cwd=trusted)
        if command("git", "rev-parse", "HEAD", cwd=source) != head:
            block("downloaded material differs from the recorded SHA")
        pr = api_get(repo, f"pulls/{pr_number}")
        branch = pr["head"]["ref"]
        runner_context = authenticated_runner_publication_context(
            source, bundle, repository=repo, number=pr_number, head=head, base=base,
            event=event, artifact=matching[0], producer_path=producer_path, live_pr=pr, base_ref=base_ref)
        validate_certificate(repo, pr_number, head, base, source, bundle, cert, branch, base_ref,
                             authenticated_runner_context=runner_context, selection=selection)
        check_material_ci(repo, head, pr_number, required_checks)

        # Exact-SHA session review uses this certified material HEAD directly;
        # publishing a child here would race the neutral packet and revoke it.
        if session_mode_active(repo, base, trusted):
            return None
        material_parent = material_parent_snapshots(source, temp, head, prefix=prefix)
        ensure_historical_audit_unchanged(source, base, head, paths)
        for path in paths:
            dest = selection.path_in(source, path) if selection else source / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(safe_bundle_path(bundle, path).read_bytes())
        # The repository ignores .audit/ by default; stage only certified allowlisted
        # results explicitly, without changing the repository-wide ignore policy.
        command("git", "add", "-f", "--", *paths, cwd=source)
        changed = command("git", "diff", "--cached", "--name-only", cwd=source).splitlines()
        if not changed or not set(changed).issubset(paths) or certificate not in changed:
            block("result-only candidate differs from the certified allowlist")
        command("git", "-c", "user.name=github-actions[bot]",
                "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                "commit", "-m", f"ci(handoff): certify issue {cert['subject']['issue_number']} PR {pr_number}",
                cwd=source)
        published = command("git", "rev-parse", "HEAD", cwd=source)
        if command("git", "rev-parse", "HEAD^", cwd=source) != head:
            block("the result-only child has an incorrect parent")
        verify_result_blob_bytes(source, bundle, published, changed, selection)
        # Prepublication: synthetic published/current identity on the exact local
        # commit. A failure MUST NOT publish the commit.
        command(*terminal_args(cert, repo, pr_number, head, base, published,
                               changed, source / prefix, branch, material_parent, base_ref,
                               selection=selection, source=source), cwd=trusted)
        fresh = api_get(repo, f"pulls/{pr_number}")
        if fresh.get("state") != "open" or fresh["head"]["sha"] != head or fresh["base"]["sha"] != base:
            block("PR moved before the atomic fast-forward publication")
        command("git", "push", "origin", f"{published}:refs/heads/{branch}", cwd=source)
        confirm_published_result(repo, pr_number, head, base, published, changed)
        command(*terminal_args(cert, repo, pr_number, head, base, published,
                               changed, source / prefix, branch, material_parent, base_ref,
                               selection=selection, source=source), cwd=trusted)
        return published



def load_policy_helper(name: str) -> ModuleType:
    """Load only the two policy helpers from the pinned tooling source tree."""
    paths = {
        "git_tree_snapshot": SCRIPT_ROOT / "git_tree_snapshot.py",
        "session_review": SCRIPT_ROOT.parents[1] / "scripts/session_review.py",
    }
    path = paths[name]
    try:
        if path.resolve(strict=True) != path or not path.is_file():
            block("trusted policy helper is not a regular source at its expected path")
        source = path.read_bytes()
    except (OSError, RuntimeError) as exc:
        raise ValueError("trusted policy helper source is unavailable") from exc
    # Source only: do not resolve by module name or consult ambient module/bytecode caches.
    module = ModuleType(name)
    module.__file__ = str(path)
    exec(compile(source, str(path), "exec", dont_inherit=True), vars(module))
    return module


def session_mode_active(repo: str, base: str, trusted: Path) -> bool:
    """Compare consumer Git trees; the tooling checkout supplies code, not policy."""
    import base64
    import urllib.error

    if not HEX_SHA.fullmatch(base):
        block("invalid protected-base SHA for session routing")
    material_parent_blob = load_policy_helper("git_tree_snapshot").material_parent_blob

    policy_path = ".github/session-review-policy.json"
    default_head = command("git", "rev-parse", "HEAD", cwd=trusted)
    local = material_parent_blob(trusted, default_head, policy_path)
    protected = material_parent_blob(trusted, base, policy_path)
    try:
        response = api_get(repo, f"contents/{policy_path}?ref={base}")
    except urllib.error.HTTPError as exc:
        if exc.code == 404 and local is None and protected is None:
            return False  # Both consumer Git trees prove legacy policy absence.
        block("protected-base session policy unavailable")
    if (local is None or protected is None or response.get("type") != "file"
            or response.get("encoding") != "base64" or not isinstance(response.get("content"), str)):
        block("trusted session policy is missing or malformed")
    try:
        raw = base64.b64decode("".join(response["content"].split()), validate=True)
    except ValueError:
        block("protected-base session policy is not valid base64")
    if raw != local or raw != protected:
        block("session policy differs between trusted default and protected base")
    review = load_policy_helper("session_review")
    policy = review.strict_json(raw.decode("utf-8"))
    review.validate_provenance_policy_option(policy)
    if policy.get("mode") == "enabled":
        review.validate_policy(policy)
        return True
    if (policy.get("mode") != "disabled" or type(policy["schema_version"]) is not int
            or policy["schema_version"] != 1 or policy["assurance"] != review.ASSURANCE
            or policy["acknowledgement"] != review.ACKNOWLEDGEMENT or policy["operators"] != []):
        block("unsupported disabled session policy")
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", required=True, type=Path)
    parser.add_argument("--base-ref", default=None)
    parser.add_argument("--producer-path", default=".github/workflows/handoff-evidence.yml")
    parser.add_argument("--required-checks-csv", default="")
    parser.add_argument("--skip-native-publication", action="store_true")
    args = parser.parse_args()
    names = {name.strip() for name in args.required_checks_csv.split(",") if name.strip()}
    try:
        published = publish(args.event, base_ref=args.base_ref,
                            producer_path=args.producer_path,
                            required_checks=names or None,
                            skip_native_publication=args.skip_native_publication)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        print(f"BLOCK: certified handoff publication aborted: {exc}")
        return 2
    if published is None:
        print("NOT_APPLICABLE: trusted execution preserves the exact material HEAD without result-only publication")
    else:
        print(f"READY: result-only handoff child published and verified {published}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
