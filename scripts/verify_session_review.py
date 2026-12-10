#!/usr/bin/env python3
"""Trusted GitHub-hosted review reader/publisher. Never executes candidate code."""
from __future__ import annotations

import argparse
import base64
import difflib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import zipfile
from contextlib import suppress
from pathlib import Path
from urllib.parse import quote

import session_review_github as github_facts
from session_review import (
    ASSURANCE,
    CHECK_NAME,
    POLICY_PATH,
    PREFIX,
    PROVENANCE_TYPE,
    SHA,
    allowed,
    canonical,
    digest,
    latest_review,
    require,
    review_snapshot,
    safe_path,
    strict_json,
    validate_policy,
    verify_review,
)
from verify_independent_pr_audit import RequiredChecksNotReadyError

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 32 * 1024 * 1024
# Advisory packet-only result; not a session check conclusion.
PACKET_PENDING = 75
WORKFLOW = ".github/workflows/session-review.yml"
# Both the emitter and its verification policy must already exist in trusted base.
TRUSTED_PATHS = (WORKFLOW, POLICY_PATH, ".github/workflows/reusable-handoff.yml",
                 "entregar-issue/scripts/resolve_trusted_audit_transport.py",
                 "entregar-issue/scripts/validate_native_actions_evidence.py",
                 "scripts/session_review.py", "scripts/session_review_github.py",
                 "scripts/verify_session_review.py",
                 "scripts/verify_independent_pr_audit.py", "entregar-issue/scripts/specification.py",
                 "entregar-issue/scripts/require_actions_handoff_certificate.py",
                 "entregar-issue/scripts/handoff_merge_preview.py",
                 "entregar-issue/scripts/handoff_postcondition.py", "entregar-issue/scripts/handoff_postcondition_records.py",
                 "entregar-issue/scripts/certificate_postcondition_replay.py", "entregar-issue/scripts/certificate_replay_io.py",
                 "entregar-issue/scripts/certificate_replay_source.py", "entregar-issue/scripts/audit_artifact_io.py",
                 "entregar-issue/scripts/certificate_replay_inputs.py",
                 "entregar-issue/scripts/build_test_candidate_index.py")


def api(path: str, *, method: str = "GET", data: dict | None = None, binary: bool = False):
    """gh is used only for authenticated GitHub calls, never model inference."""
    require(path.startswith("/repos/") and all(part != ".." for part in path.split("/")),
            "unexpected GitHub endpoint")
    command = ["gh", "api", "--method", method, path]
    if data is not None:
        command.extend(["--input", "-"])
    result = subprocess.run(command, input=canonical(data) if data is not None else None,
                            capture_output=True, check=False, timeout=90)
    if result.returncode != 0:
        # GitHub CLI reports HTTP status on stderr. Never print stderr, which
        # could contain sensitive response data, or query parameters.
        match = re.search(rb"\bHTTP\s+([1-5][0-9]{2})\b", result.stderr, re.IGNORECASE)
        status = f"HTTP {match.group(1).decode('ascii')}" if match else "HTTP status unavailable"
        resource = path.split("?", 1)[0]
        raise ValueError(f"authenticated GitHub {method} {resource} request failed ({status})")
    require(len(result.stdout) <= MAX_BYTES, "GitHub response exceeds size limit")
    return result.stdout if binary else json.loads(result.stdout)


def pages(repo: str, endpoint: str, *, field: str | None = None) -> list[dict]:
    output = []
    total = None
    for page in range(1, 26):
        separator = "&" if "?" in endpoint else "?"
        batch = api(f"/repos/{repo}/{endpoint}{separator}per_page=100&page={page}")
        if field:
            count = batch.get("total_count") if isinstance(batch, dict) else None
            require(type(count) is int and count >= 0 and (total is None or total == count),
                    "paginated inventory changed or is malformed")
            total, batch = count, batch.get(field)
        require(isinstance(batch, list) and all(isinstance(x, dict) for x in batch), "invalid paginated response")
        output.extend(batch)
        if total is not None:
            require(len(output) <= total, "paginated inventory exceeds declared total")
            if len(output) == total:
                return output
        if len(batch) < 100:
            require(total is None, "paginated inventory truncated")
            return output
    raise ValueError("incomplete paginated inventory")


def content(repo: str, path: str, sha: str) -> tuple[bytes, str]:
    require(safe_path(path), "unsafe source path")
    obj = api(f"/repos/{repo}/contents/{quote(path, safe='/')}?ref={sha}")
    require(isinstance(obj, dict) and obj.get("type") == "file" and obj.get("encoding") == "base64",
            "source must be a complete regular file")
    raw = base64.b64decode("".join(obj["content"].split()), validate=True)
    require(len(raw) <= 2 * 1024 * 1024, "source exceeds audit size limit")
    return raw, obj["sha"]


def commit_tree_sha(repo: str, head: str) -> str:
    """Read the authenticated material tree of a HEAD commit.

    The opinion binds to this tree: a rebase that preserves it does not void
    the review, while any content change produces a new tree and does.
    """
    obj = api(f"/repos/{repo}/git/commits/{head}")
    tree = obj.get("tree") if isinstance(obj, dict) else None
    require(isinstance(obj, dict) and obj.get("sha") == head
            and isinstance(tree, dict) and isinstance(tree.get("sha"), str)
            and SHA.fullmatch(tree["sha"]), "authenticated material tree is missing")
    return tree["sha"]


def target(repo: str, number: int, issue_number: int, policy_raw: bytes, *, pr: dict | None = None) -> tuple[dict, dict]:
    pr = api(f"/repos/{repo}/pulls/{number}") if pr is None else pr
    issue = api(f"/repos/{repo}/issues/{issue_number}")
    require(pr.get("state") == "open" and not pr.get("draft"), "open, non-draft PR required")
    require(pr["head"]["repo"]["full_name"] == repo and pr["base"]["repo"]["full_name"] == repo,
            "cross-repository candidate requires separate policy")
    require(issue.get("number") == issue_number and "pull_request" not in issue and isinstance(issue.get("body"), str),
            "canonical issue is missing")
    refs = {int(x) for x in re.findall(r"(?im)^\s*(?:closes|fixes|refs)\s+#([1-9][0-9]*)\s*$", pr.get("body") or "")}
    require(refs == {issue_number}, "canonical issue reference missing or ambiguous")
    identity = {"repository": repo, "pull_request": number, "issue": issue_number,
                "base_ref": pr["base"]["ref"], "base_sha": pr["base"]["sha"], "head_sha": pr["head"]["sha"],
                "tree_sha": commit_tree_sha(repo, pr["head"]["sha"]),
                "merge_preview_sha": pr.get("merge_commit_sha"), "issue_sha256": digest(issue["body"].encode()),
                "policy_sha256": digest(policy_raw)}
    return identity, issue


def requirements(repo: str, issue: dict) -> list[dict]:
    # Reuse the canonical parser, with LIVE issue bytes, not a candidate-supplied list.
    sys.path.insert(0, str(ROOT / "entregar-issue/scripts"))
    from specification import extract_candidates
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        source = directory / "issue.txt"
        source.write_text(issue["body"], encoding="utf-8")
        sid = f"SRC-ISSUE-{issue['number']}"
        snapshot = {"schema_version": 1, "repository": repo, "issue": issue["number"],
                    "primary_source_id": sid, "sources": [{"id": sid, "kind": "issue-body", "textual": True,
                    "path": "issue.txt", "sha256": digest(source.read_bytes())}]}
        path = directory / "snapshot.json"
        path.write_bytes(canonical(snapshot))
        errors = []
        _, _, rows = extract_candidates(path, errors)
        require(not errors and bool(rows), "canonical obligation extraction failed")
    return rows


def unpack(raw: bytes, directory: Path) -> None:
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        names = set()
        total = 0
        for info in archive.infolist():
            total += info.file_size
            require(safe_path(info.filename) and info.filename not in names and total <= MAX_BYTES,
                    "unsafe, duplicated or oversized evidence archive")
            require(not stat.S_ISLNK(info.external_attr >> 16), "symlink in evidence archive")
            names.add(info.filename)
        archive.extractall(directory)


def authenticated_certificate_event(identity: dict) -> dict:
    return github_facts.authenticated_certificate_event(identity, api)


def authenticated_preview_reconciliation(identity: dict, certified_sha: str, *,
                                         recorded_base_sha: str | None = None) -> dict:
    return github_facts.authenticated_preview_reconciliation(
        identity, certified_sha, api, recorded_base_sha=recorded_base_sha)


def reconcile_target(packet: dict, live_identity: dict) -> dict | None:
    return github_facts.reconcile_target(
        packet, live_identity, authenticated_certificate_event, authenticated_preview_reconciliation,
        api=api)


def authenticated_implementation_provenance(identity: dict, metadata: dict, *,
                                            provenance_base_sha: str | None = None) -> dict:
    return github_facts.authenticated_implementation_provenance(
        identity, metadata, pages, api, provenance_base_sha=provenance_base_sha)



def enrich_neutral_packet(packet: dict, policy: dict) -> None:
    """Do not require Git fallback for main when real release session links exist."""
    if policy.get("implementation_provenance") != {"mode": "enabled", "type": PROVENANCE_TYPE}:
        return
    try:
        proof = authenticated_implementation_provenance(packet["identity"], packet)
    except (ValueError, OSError):
        if packet["identity"]["base_ref"] != "main":
            raise
        # Optional on main: a DAG/absent proof cannot certify Git provenance.
        # The ordinary real-session route is still valid and independently verified.
        return
    packet["implementation_provenance"] = proof


def trusted_audit_transport(identity: dict) -> dict:
    """Native policy is read from authenticated immutable base bytes, never PR HEAD."""
    sys.path.insert(0, str(ROOT / "entregar-issue" / "scripts"))
    from resolve_trusted_audit_transport import (
        native_contract_path,
        validate_native_contract_blob,
    )

    base_ref = identity["base_ref"]
    contract_path = native_contract_path(base_ref)
    try:
        raw, git_blob = content(identity["repository"], contract_path, identity["base_sha"])
    except ValueError as exc:
        if "(HTTP 404)" in str(exc):
            if base_ref == "main":
                raise ValueError("trusted main native audit contract unavailable") from exc
            # Missing on develop is stricter legacy.
            return {"mode": "certified-handoff", "contract_sha256": None}
        raise
    validate_native_contract_blob(raw, git_blob, identity["repository"], identity["base_ref"])
    return {"mode": "native-github-audit", "contract_sha256": digest(raw)}


def certified_evidence(identity: dict, checks: dict, directory: Path,
                       transport: dict | None = None) -> tuple[dict, set[str]]:
    # Direct legacy callers never authorize native mode implicitly.
    transport = {"mode": "certified-handoff", "contract_sha256": None} if transport is None else transport
    return github_facts.certified_evidence(
        identity, checks, directory, api=api, unpack=unpack,
        authenticated_certificate_event=authenticated_certificate_event,
        authenticated_preview_reconciliation=authenticated_preview_reconciliation,
        audit_transport=transport, root=ROOT)


def freeze_files(repo: str, changed: list[dict], base: str, head: str) -> tuple[dict, dict]:
    files, diffs = {}, {}
    total = 0
    for item in changed:
        status, path = item.get("status"), item["filename"]
        require(status in {"added", "removed", "modified", "renamed"}, "unsupported file change requires separate evidence")
        old_path = item.get("previous_filename", path)
        before = b"" if status == "added" else content(repo, old_path, base)[0]
        after = b"" if status == "removed" else content(repo, path, head)[0]
        total += len(before) + len(after)
        require(total <= MAX_BYTES, "source inventory exceeds audit budget; no silent truncation")
        before_text, after_text = before.decode("utf-8"), after.decode("utf-8")
        if status != "added":
            files["base/" + old_path] = before_text
        if status != "removed":
            files["head/" + path] = after_text
        diffs[path] = "".join(difflib.unified_diff(before_text.splitlines(keepends=True),
            after_text.splitlines(keepends=True), fromfile="base/" + old_path, tofile="head/" + path))
    return files, diffs


def authorized_operator(repo: str, user: dict) -> bool:
    repository = api(f"/repos/{repo}")
    owner = repository.get("owner") or {}
    if owner.get("type") == "User" and owner.get("id") == user.get("id") and owner.get("login") == user.get("login"):
        return True
    from verify_independent_pr_audit import is_authorized_reviewer
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    return is_authorized_reviewer(repo, user["login"], token)


def prepare(repo: str, number: int, issue_number: int, *, require_enabled: bool) -> tuple[dict, dict, dict, set[str]]:
    pr = api(f"/repos/{repo}/pulls/{number}")
    base = pr["base"]["sha"]
    policy_raw, _ = content(repo, POLICY_PATH, base)
    policy = strict_json(policy_raw.decode())
    if require_enabled:
        validate_policy(policy)
    main_paths = (".github/workflows/main-native-evidence.yml", "scripts/run_main_evidence_tests.py",
                  "entregar-issue/scripts/classify_audit_transport.py",
                  "entregar-issue/scripts/prepare_actions_handoff.py")
    trusted_paths = (*TRUSTED_PATHS, *main_paths) if pr["base"]["ref"] == "main" else TRUSTED_PATHS
    for path in trusted_paths:
        trusted, _ = content(repo, path, base)
        require((ROOT / path).read_bytes() == trusted, "execution policy differs from trusted base")
    identity, issue = target(repo, number, issue_number, policy_raw)
    require(identity["base_sha"] == base and identity["head_sha"] == pr["head"]["sha"],
            "PR changed before source collection")
    changed = pages(repo, f"pulls/{number}/files")
    require(len(changed) == pr["changed_files"] and bool(changed), "changed-file inventory incomplete")
    files, diffs = freeze_files(repo, changed, base, identity["head_sha"])
    checks = api(f"/repos/{repo}/commits/{identity['head_sha']}/check-runs?per_page=100")
    transport = trusted_audit_transport(identity)
    with tempfile.TemporaryDirectory() as temporary:
        metadata, passed = certified_evidence(identity, checks, Path(temporary), transport)
    # The material SHA and base are fixed. The certified synthetic merge
    # remains the stable review identity even when GitHub recreates its commit.
    stable = {**identity, "merge_preview_sha": metadata["merge_preview_reconciliation"]["certified_sha"]}
    packet = {"schema_version": 1, "identity": stable, "requirements": requirements(repo, issue), **metadata,
              "allowed_assurance": ASSURANCE, "sources": files, "diffs": diffs, "passed_tests": sorted(passed),
              "canonical_issue": {k: issue[k] for k in ("number", "title", "body")},
              "disposition": "RAW_INPUT_ONLY_NOT_REVIEW_APPROVAL"}
    current, _ = target(repo, number, issue_number, policy_raw)
    reconcile_target(packet, current)
    return packet, policy, files, passed


def review_journal(repo: str, sha: str) -> tuple[int, list[dict]]:
    watermark = 0
    entries = []
    checks = pages(repo, f"commits/{sha}/check-runs?check_name={quote(CHECK_NAME)}&filter=all", field="check_runs")
    require(len({check.get("id") for check in checks}) == len(checks), "duplicated review journal entry")
    for check in checks:
        if check.get("name") != CHECK_NAME or (check.get("app") or {}).get("id") != 15368:
            continue
        require(type(check.get("id")) is int and check["id"] > 0 and check.get("head_sha") == sha,
                "review journal check identity mismatch")
        try:
            receipt = strict_json((check.get("output") or {}).get("text") or "{}")
        except (ValueError, RecursionError):
            raise ValueError("invalid prior review receipt") from None
        value = receipt.get("review_comment_id", 0)
        minimum = receipt.get("minimum_comment_id", 0)
        require(type(value) is int and value >= 0 and type(minimum) is int and minimum >= 0, "invalid review watermark")
        watermark = max(watermark, value, minimum)
        entries.append(check)
    return watermark, entries


def begin_check(repo: str, sha: str, receipt: dict, previous: list[dict]) -> int:
    """The workflow serializes writers; retain the watermark when reusing its check."""
    latest = max(previous, key=lambda item: item["id"]) if previous else None
    body = {"name": CHECK_NAME, "status": "in_progress",
            "output": {"title": "Revalidating session review", "text": json.dumps(receipt, sort_keys=True),
                       "summary": "Approval is withheld until live evidence is verified."}}
    if latest:
        result = api(f"/repos/{repo}/check-runs/{latest['id']}", method="PATCH", data=body)
        require(result.get("head_sha") == sha and result.get("id") == latest["id"]
                and result.get("name") == CHECK_NAME, "existing check identity changed during revalidation")
        if result.get("status") == "completed":
            # GitHub can retain a terminal status instead of reopening the old check.
            # Start a new pending check so a stale approved result cannot remain latest.
            result = api(f"/repos/{repo}/check-runs", method="POST", data={**body, "head_sha": sha})
    else:
        result = api(f"/repos/{repo}/check-runs", method="POST", data={**body, "head_sha": sha})
    # GitHub can finalize a POST immediately. The verification may continue only
    # if the observed state cannot satisfy a required check without this review.
    status, conclusion = result.get("status"), result.get("conclusion")
    blocked = ((status in {"queued", "in_progress"} and conclusion is None)
               or (status == "completed" and conclusion == "failure"))
    observed = status if status in {"queued", "in_progress", "completed"} else "unexpected"
    require(result.get("head_sha") == sha and type(result.get("id")) is int
            and result["id"] > 0 and blocked,
            f"check identity or fail-closed state not confirmed ({observed})")
    return result["id"]


def event_review_id(policy: dict) -> int:
    path = os.environ.get("GITHUB_EVENT_PATH")
    if not path:
        return 0
    event = json.loads(Path(path).read_bytes())
    comment = event.get("comment") or {}
    previous = (event.get("changes", {}).get("body") or {}).get("from", "")
    is_review = str(comment.get("body", "")).startswith(PREFIX) or str(previous).startswith(PREFIX)
    if allowed(comment, policy) and is_review:
        return int(comment["id"]) + (1 if event.get("action") in {"edited", "deleted"} else 0)
    return 0


def recheck_inputs(packet: dict, workflow_change: object = None) -> None:
    from verify_independent_pr_audit import (
        required_checks_green,
        trusted_workflow_check,
    )
    ident = packet["identity"]
    repo, head, base = ident["repository"], ident["head_sha"], ident["base_sha"]
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    checks = api(f"/repos/{repo}/commits/{head}/check-runs?per_page=100")
    transport = trusted_audit_transport(ident)
    require(transport["mode"] == packet["audit_transport"]
            and transport["contract_sha256"] == packet.get("native_contract_sha256"),
            "trusted audit transport changed during review")
    evidence_check = github_facts.session_evidence_check(ident["base_ref"], transport["mode"])
    required_checks_green(checks, head, ident["base_ref"], lambda name, check: trusted_workflow_check(
        repo, ident["pull_request"], name, check, head, base, token,
        review_workflow_change=workflow_change),
        audit_transport=transport["mode"])
    ids = sorted(c["id"] for c in checks["check_runs"] if c.get("name") in {
        "Structure and tests", "Offline authorization tests", evidence_check})
    require(ids == packet["technical_check_ids"], "technical evidence changed during verification")
    origin = packet["technical_evidence_origin"]
    exact = [c for c in checks["check_runs"] if c.get("name") == evidence_check and c.get("head_sha") == head
             and c.get("details_url") ==
             f"{github_facts.technical_web_root()}/{repo}/actions/runs/{origin['run_id']}/job/{origin['verifier_job_id']}"]
    require(len(exact) == 1, "certified artifact lost its exact technical check")
    _artifact, current_origin = github_facts.bind_technical_artifact(ident, exact[0], api)
    require(current_origin == origin and origin["artifact_id"] == packet["artifact_id"]
            and origin["artifact_digest"] == packet["artifact_digest"],
            "certified artifact, producer or attempt changed")
    observed, _ = target(repo, ident["pull_request"], ident["issue"], (ROOT / POLICY_PATH).read_bytes())
    reconcile_target(packet, observed)
    if "implementation_provenance" in packet:
        recorded = packet["implementation_provenance"]
        recorded_base = recorded.get("provenance_base_sha") if isinstance(recorded, dict) else None
        verified = authenticated_implementation_provenance(
            ident, packet, provenance_base_sha=recorded_base)
        require(verified == packet["implementation_provenance"],
                "GitHub implementation history changed during review")


def exact_actions_check(row: dict, check_id: int) -> bool:
    observed_id = row.get("id")
    app_id = (row.get("app") or {}).get("id")
    return (type(check_id) is int and check_id > 0
            and type(observed_id) is int and observed_id == check_id
            and type(app_id) is int and app_id == 15368)


def publication_body(repo: str, sha: str, conclusion: str, summary: str, receipt: dict,
                     run_id: str) -> dict:
    require(run_id.isdecimal(), "authenticated Actions run required for publication")
    require(conclusion in {"success", "failure"}, "invalid check conclusion")
    require(conclusion != "success" or (receipt.get("identity") or {}).get("head_sha") == sha,
            "approved evidence does not authorize this check SHA")
    return {"name": CHECK_NAME, "head_sha": sha, "status": "completed", "conclusion": conclusion,
            "external_id": receipt.get("fingerprint", "blocked"),
            "details_url": f"https://github.com/{repo}/actions/runs/{run_id}",
            "output": {"title": "Operator-attested session review", "summary": summary,
                       "text": json.dumps(receipt, sort_keys=True)}}


def matches_publication_target(row: object, sha: str, check_id: int) -> bool:
    return (isinstance(row, dict) and isinstance(row.get("app"), dict)
            and exact_actions_check(row, check_id)
            and row.get("head_sha") == sha and row.get("name") == CHECK_NAME)


def authenticate_publication_target(repo: str, sha: str, check_id: int) -> None:
    require(type(check_id) is int and check_id > 0, "existing check id is not an integer")
    current = api(f"/repos/{repo}/check-runs/{check_id}")
    require(matches_publication_target(current, sha, check_id),
            "existing check belongs to another target or publisher")


def publish(repo: str, sha: str, conclusion: str, summary: str, receipt: dict, run_id: str,
            check_id: int | None = None) -> dict:
    body = publication_body(repo, sha, conclusion, summary, receipt, run_id)
    # Failure publication must remain possible when reading the journal failed.
    if check_id is None:
        result = api(f"/repos/{repo}/check-runs", method="POST", data=body)
    else:
        authenticate_publication_target(repo, sha, check_id)
        body.pop("head_sha")
        result = api(f"/repos/{repo}/check-runs/{check_id}", method="PATCH", data=body)
    require(result.get("head_sha") == sha and result.get("conclusion") == conclusion,
            "check publication was not confirmed")
    return result


def review_rest_presentation_differences(listed: dict, individual: dict) -> dict[str, bool]:
    """Summarize only three presentation fields, never their underlying values."""
    def differs(left: dict, right: dict, key: str) -> bool:
        return (key in left) != (key in right) or left.get(key) != right.get(key)

    return {
        "pin": differs(listed, individual, "pin"),
        "avatar_url": differs(listed["user"], individual["user"], "avatar_url"),
        "performed_via_github_app": differs(listed, individual, "performed_via_github_app"),
    }


def publish_review_success(repo: str, sha: str, summary: str, receipt: dict,
                           check_id: int | None) -> dict | None:
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    artifact_dir = os.environ.get("SESSION_REVIEW_ORIGIN_DIR")
    if not artifact_dir:
        publish(repo, sha, "success", summary, receipt, run_id, check_id)
        return None

    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    require(run_id.isascii() and run_id.isdecimal() and int(run_id) > 0
            and attempt.isascii() and attempt.isdecimal() and int(attempt) > 0,
            "authenticated Actions run and attempt required for publication proof")
    origin = {"schema_version": 2, "run_id": int(run_id), "run_attempt": int(attempt)}
    receipt["publication_origin"] = origin
    receipt["fingerprint"] = digest(canonical({k: v for k, v in receipt.items() if k != "fingerprint"}))
    # V2 uses the existing preflight check. Authenticate its immutable ID and
    # target before any success PATCH; never select a recovery target from a
    # malformed terminal response or create a competing check.
    require(check_id is not None, "existing preflight check required for V2 publication")
    authenticate_publication_target(repo, sha, check_id)
    body = publication_body(repo, sha, "success", summary, receipt, run_id)
    body.pop("head_sha")
    reason = "terminal review check could not be authenticated"
    try:
        try:
            result = api(f"/repos/{repo}/check-runs/{check_id}", method="PATCH", data=body)
        except (ValueError, TypeError, OSError, subprocess.SubprocessError, RecursionError):
            raise ValueError(f"{reason} (success-patch-api)") from None
        require(matches_publication_target(result, sha, check_id)
                and result.get("conclusion") == "success", f"{reason} (success-patch-response)")
        proof = terminal_review_origin(repo, sha, receipt, origin, check_id)
        persist_review_origin(artifact_dir, check_id, proof)
    except ValueError as exc:
        # The success PATCH may have taken effect even when its response was
        # lost. A GET-dependent failure publication is unsafe here. The ID was
        # authenticated before the write, under the serialized trusted writer.
        # Use exactly one failure PATCH, never another POST or a blind retry.
        disposition = revoke_terminal_publication(repo, sha, receipt, run_id, check_id, str(exc))
        raise TerminalPublicationBlocked(f"{exc}; {disposition}") from None
    return proof


class TerminalPublicationBlocked(ValueError):
    """The terminal publication failed; its single compensation has been attempted."""


def terminal_review_origin(repo: str, sha: str, receipt: dict, origin: dict, check_id: int) -> dict:
    # Fixed field names only: never expose raw API values, receipt or credentials.
    reason = "terminal review check could not be authenticated"
    try:
        observed = api(f"/repos/{repo}/check-runs/{check_id}")
    except (ValueError, TypeError, OSError, subprocess.SubprocessError, RecursionError):
        raise ValueError(f"{reason} (readback-api)") from None
    require(isinstance(observed, dict), f"{reason} (response-shape)")
    observed_id = observed.get("id")
    require(type(observed_id) is int and observed_id == check_id, f"{reason} (check-id)")
    require(isinstance(observed.get("app"), dict) and exact_actions_check(observed, check_id),
            f"{reason} (app-id)")
    for field, expected in (("name", CHECK_NAME), ("head_sha", sha), ("status", "completed"),
                            ("conclusion", "success"), ("external_id", receipt["fingerprint"])):
        require(observed.get(field) == expected, f"{reason} ({field})")
    output = observed.get("output")
    raw_receipt = output.get("text") if isinstance(output, dict) else None
    require(isinstance(raw_receipt, str), f"{reason} (receipt)")
    try:
        observed_receipt = canonical(strict_json(raw_receipt))
    except (ValueError, TypeError, RecursionError):
        raise ValueError(f"{reason} (receipt)") from None
    require(observed_receipt == canonical(receipt), f"{reason} (receipt)")
    check_suite = observed.get("check_suite")
    suite = check_suite.get("id") if isinstance(check_suite, dict) else None
    require(type(suite) is int and suite > 0, f"{reason} (suite)")
    return {**origin, "check_id": check_id, "check_suite_id": suite,
            "receipt_sha256": digest(observed_receipt)}


def persist_review_origin(artifact_dir: str, check_id: int, proof: dict) -> None:
    destination = Path(artifact_dir)
    path = destination / f"{check_id}.json"
    created = False
    try:
        destination.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as record:
            created = True
            record.write(canonical(proof))
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            output.write("review_origin_present=true\n")
    except (ValueError, KeyError, TypeError, OSError):
        if created:
            with suppress(OSError):
                path.unlink()
        raise ValueError("terminal review check could not be authenticated (origin-storage)") from None


def revoke_terminal_publication(repo: str, sha: str, receipt: dict, run_id: str,
                                check_id: int, reason: str) -> str:
    """Compensate only the previously authenticated check, without a dependent GET.

    A failed or ambiguous write cannot prove that GitHub removed the green check.
    Report UNKNOWN rather than assert enforcement; no automatic retry.
    """
    body = publication_body(repo, sha, "failure", f"BLOCK: {reason}", receipt, run_id)
    body.pop("head_sha")
    try:
        result = api(f"/repos/{repo}/check-runs/{check_id}", method="PATCH", data=body)
        require(matches_publication_target(result, sha, check_id)
                and result.get("status") == "completed" and result.get("conclusion") == "failure"
                and result.get("external_id") == receipt["fingerprint"],
                "revocation response not authenticated")
        output = result.get("output")
        raw_receipt = output.get("text") if isinstance(output, dict) else None
        require(isinstance(raw_receipt, str) and canonical(strict_json(raw_receipt)) == canonical(receipt),
                "revocation receipt not authenticated")
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, RecursionError):
        return "revocation-unknown"
    return "revocation-patch-confirmed"


def write_advisory_line(message: str) -> None:
    # CPython can defer both text and binary stdout buffers until shutdown,
    # where an advisory write error would turn a successful exit into 120.
    # For a real buffered console, write the complete UTF-8 line directly to
    # its unbuffered file stream: do not change or close process stdout.
    stdout = sys.stdout
    if isinstance(stdout, io.TextIOWrapper) and isinstance(stdout.buffer, io.BufferedWriter):
        raw = stdout.buffer.raw
        if isinstance(raw, io.FileIO):
            raw.write((message + "\n").encode("utf-8"))
            return
    print(message, flush=True)


def log_successful_review(summary: str, proof: dict | None, comment_id: int,
                          listed: dict, individual: dict) -> None:
    # Both emissions are advisory, outside the authoritative publication path.
    # Errors from diagnostic calculation, serialization or a closed stream do
    # not revoke a check that has already completed authenticated publication.
    if proof is not None:
        with suppress(Exception):
            observation = {
                "run_id": proof["run_id"], "run_attempt": proof["run_attempt"],
                "check_id": proof["check_id"], "review_comment_id": comment_id,
                "semantic_snapshot_equal": True,
                "presentation_differences": review_rest_presentation_differences(listed, individual),
            }
            write_advisory_line("SESSION_REVIEW_REST_OBSERVATION " + canonical(observation).decode("utf-8"))
    with suppress(Exception):
        write_advisory_line(summary)


def evaluate(repo: str, number: int, issue_number: int, packet_out: Path | None = None,
             preflight: tuple[str, int] | None = None, *, defer_pending_packet: bool = False) -> int:
    receipt = {"third_party_identity_proven": False}
    head = preflight[0] if preflight else None
    check_id = preflight[1] if preflight else None
    try:
        pr = api(f"/repos/{repo}/pulls/{number}")
        live_head = pr["head"]["sha"]
        require(isinstance(live_head, str) and SHA.fullmatch(live_head), "invalid live pull request HEAD")
        if head is None:
            head = live_head
        require(live_head == head, "target HEAD changed after the event preflight")
        watermark, previous = review_journal(repo, head) if not packet_out else (0, [])
        receipt["minimum_comment_id"] = watermark
        if not packet_out and check_id is None:
            check_id = begin_check(repo, head, receipt, previous)
        if not packet_out:
            require_unique_open_head(repo, number, head)
        policy_raw = (ROOT / POLICY_PATH).read_bytes()
        local_policy = strict_json(policy_raw.decode())
        watermark = max(watermark, event_review_id(local_policy)) if not packet_out else watermark
        receipt["minimum_comment_id"] = watermark
        require(type(issue_number) is int and issue_number > 0, "canonical issue reference missing or ambiguous")
        initial, _ = target(repo, number, issue_number, policy_raw, pr=pr)
        packet, policy, files, passed = prepare(repo, number, issue_number, require_enabled=not packet_out)
        try:
            reconcile_target(packet, initial)
        except ValueError as exc:
            raise ValueError("target changed between initial observation and evidence collection") from exc
        require(initial["head_sha"] == head, "target changed between initial observation and evidence collection")
        if packet_out:
            enrich_neutral_packet(packet, policy)
            packet_out.parent.mkdir(parents=True, exist_ok=True)
            packet_out.write_bytes(canonical(packet) + b"\n")
            print("RAW PACKET: no reviewer identity or approval is asserted")
            return 0
        comments = pages(repo, f"issues/{number}/comments")
        watermark = max(watermark, event_review_id(policy))
        receipt["minimum_comment_id"] = watermark
        selected = latest_review(comments, policy, watermark=watermark)
        # Historical v1 reviews do not depend on the optional GitHub recovery
        # capability, even when the trusted policy has opted into that feature.
        report_hint = strict_json(selected["body"][len(PREFIX):])
        declared = report_hint.get("sessions")
        wants_provenance = isinstance(declared, dict) and isinstance(declared.get("implementation"), dict)
        if wants_provenance and policy.get("implementation_provenance") == {
                "mode": "enabled", "type": PROVENANCE_TYPE}:
            recorded = packet.get("implementation_provenance")
            recorded_base = recorded.get("provenance_base_sha") if isinstance(recorded, dict) else None
            packet["implementation_provenance"] = authenticated_implementation_provenance(
                packet["identity"], packet, provenance_base_sha=recorded_base)
        snapshot = review_snapshot(selected, repo, number)
        receipt["review_comment_id"] = selected["id"]
        # A write-capable, currently authorized operator is required in addition to
        # the numeric account allowlist. The PR author's account may be that operator.
        require(authorized_operator(repo, selected["user"]), "reviewer's permission was revoked")
        receipt = verify_review(selected, packet, policy, files, passed)
        # Re-read every mutable authority and input after verifying the review.
        latest = api(f"/repos/{repo}/issues/comments/{selected['id']}")
        require(review_snapshot(latest, repo, number) == snapshot, "review changed during verification")
        selected_now = latest_review(pages(repo, f"issues/{number}/comments"), policy, watermark=selected["id"])
        require(review_snapshot(selected_now, repo, number) == snapshot,
                "a newer review superseded this approval")
        recheck_inputs(packet, report_hint.get("workflow_change"))
        refreshed, _ = target(repo, number, issue_number, (ROOT / POLICY_PATH).read_bytes())
        try:
            proof = reconcile_target(packet, refreshed)
        except ValueError as exc:
            raise ValueError("target changed before publication") from exc
        if proof is not None:
            receipt["merge_preview_reconciliation"] = proof
            receipt["fingerprint"] = digest(canonical({k: v for k, v in receipt.items() if k != "fingerprint"}))
        require(authorized_operator(repo, selected["user"]), "reviewer permission changed")
        # Repeat the mutable-review check after every other revalidation. A review
        # edited, deleted, rejected or superseded while the target/evidence checks
        # were running must never leave a stale success behind.
        final_review = api(f"/repos/{repo}/issues/comments/{selected['id']}")
        require(review_snapshot(final_review, repo, number) == snapshot,
                "review changed during final publication revalidation")
        final_selected = latest_review(
            pages(repo, f"issues/{number}/comments"), policy, watermark=selected["id"]
        )
        require(review_snapshot(final_selected, repo, number) == snapshot,
                "a newer review superseded this approval during final publication revalidation")
        # Last live authority check after the final comment read. GitHub may
        # regenerate its test merge during the review, or concurrently mutate
        # the base/HEAD; neither change may silently authorize publication.
        terminal, _ = target(repo, number, issue_number, (ROOT / POLICY_PATH).read_bytes())
        terminal_proof = reconcile_target(packet, terminal)
        if terminal_proof is not None:
            receipt["merge_preview_reconciliation"] = terminal_proof
            receipt["fingerprint"] = digest(canonical({k: v for k, v in receipt.items() if k != "fingerprint"}))
        require_unique_open_head(repo, number, head)
        summary = "Verified evidence-bound session review. Session separation is operator-attested, NOT third-party identity."
        publication = publish_review_success(repo, head, summary, receipt, check_id)
    except RequiredChecksNotReadyError as exc:
        if packet_out:
            if defer_pending_packet:
                print(f"DEFERRED: {exc}; no neutral packet or readiness asserted", file=sys.stderr)
                return PACKET_PENDING
            print(f"BLOCK: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
        # begin_check already left the trusted exact-SHA check in progress. A
        # later workflow_run will re-evaluate when all required jobs are terminal.
        print(f"DEFERRED: {exc}; exact-SHA review remains in progress")
        return 0
    except TerminalPublicationBlocked as exc:
        # Already compensated once using the authenticated check ID. Do not
        # re-enter the generic publisher or conceal an uncertain remote state.
        print(f"BLOCK: {exc}", file=sys.stderr)
        return 2
    except (ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        reason = f"BLOCK: {type(exc).__name__}: {exc}"
        if not packet_out and head is not None:
            publish(repo, head, "failure", reason[:4000], receipt, os.environ.get("GITHUB_RUN_ID", ""), check_id)
        print(reason, file=sys.stderr)
        return 2
    else:
        log_successful_review(summary, publication, selected["id"], final_selected, final_review)
        return 0


def linked_issue(pr: dict) -> int:
    refs = {int(x) for x in re.findall(r"(?im)^\s*(?:closes|fixes|refs)\s+#([1-9][0-9]*)\s*$", pr.get("body") or "")}
    require(len(refs) == 1, "PR must reference exactly one canonical issue")
    return next(iter(refs))


def require_unique_open_head(repo: str, number: int, head: str) -> None:
    associations = pages(repo, f"commits/{head}/pulls")
    matching = []
    for pr in associations:
        state = pr.get("state")
        require(state in {"open", "closed"}, "invalid pull request association state")
        if state != "open":
            continue
        candidate_number = pr.get("number")
        candidate_head = (pr.get("head") or {}).get("sha")
        require(type(candidate_number) is int and candidate_number > 0
                and isinstance(candidate_head, str) and SHA.fullmatch(candidate_head),
                "invalid open pull request association")
        if candidate_head == head:
            matching.append(candidate_number)
    require(sorted(set(matching)) == [number],
            "multiple open pull requests share this HEAD; per-PR review is ambiguous")


def preflight_pull_request_check(repo: str, event: dict) -> tuple[str, int] | None:
    """Block stale same-SHA checks before live PR discovery can fail or stall."""

    def begin_preflight(head: str) -> tuple[str, int]:
        receipt = {"third_party_identity_proven": False}
        try:
            watermark, previous = review_journal(repo, head)
        except Exception as exc:
            check_id = begin_check(repo, head, receipt, [])
            reason = f"Prior exact-SHA review journal unavailable ({type(exc).__name__}); blocked."
            try:
                publish(repo, head, "failure", reason, receipt,
                        os.environ.get("GITHUB_RUN_ID", ""), check_id)
            except Exception as publish_exc:
                raise ValueError(
                    "prior review journal unavailable and fail-closed publication failed"
                ) from publish_exc
            raise ValueError("prior exact-SHA review journal unavailable; review blocked") from exc
        receipt["minimum_comment_id"] = watermark
        return head, begin_check(repo, head, receipt, previous)

    pr = event.get("pull_request")
    if isinstance(pr, dict):
        require(event.get("repository", {}).get("full_name") == repo, "event repository mismatch")
        require(((pr.get("head") or {}).get("repo") or {}).get("full_name") == repo,
                "pull_request head repository mismatch before review check")
        head = (pr.get("head") or {}).get("sha")
        number = pr.get("number")
        require(type(number) is int and number > 0 and isinstance(head, str) and SHA.fullmatch(head),
                "invalid pull_request event identity before review check")
        return begin_preflight(head)

    run = event.get("workflow_run")
    if not isinstance(run, dict) or run.get("event") != "pull_request":
        return None
    require(event.get("repository", {}).get("full_name") == repo, "event repository mismatch")
    require((run.get("head_repository") or {}).get("full_name") == repo,
            "workflow_run head repository mismatch before review check")
    head = run.get("head_sha")
    require(isinstance(head, str) and SHA.fullmatch(head),
            "invalid workflow_run event identity before review check")
    return begin_preflight(head)


def _event_target_numbers(repo: str, event: dict) -> tuple[list[int], str | None]:
    numbers = []
    event_head = None
    pull_request = event.get("pull_request")
    if isinstance(pull_request, dict):
        require(((pull_request.get("head") or {}).get("repo") or {}).get("full_name") == repo,
                "pull_request head repository mismatch")
        event_head = (pull_request.get("head") or {}).get("sha")
        require(isinstance(event_head, str) and SHA.fullmatch(event_head), "invalid pull_request head SHA")
        number = pull_request.get("number")
        require(type(number) is int and number > 0, "invalid pull_request number")
        numbers = [number]
    elif event.get("issue", {}).get("pull_request"):
        numbers = [event["issue"]["number"]]
    elif event.get("inputs", {}).get("pull_request"):
        numbers = [int(event["inputs"]["pull_request"])]
    elif event.get("workflow_run"):
        run = event["workflow_run"]
        require(run.get("event") == "pull_request", "not a PR technical workflow")
        require((run.get("head_repository") or {}).get("full_name") == repo,
                "workflow_run head repository mismatch")
        event_head = run.get("head_sha")
        require(isinstance(event_head, str) and SHA.fullmatch(event_head), "invalid workflow_run head SHA")
        pull_requests = run.get("pull_requests", [])
        require(isinstance(pull_requests, list)
                and all(isinstance(pr, dict) and type(pr.get("number")) is int and pr["number"] > 0
                        for pr in pull_requests), "invalid workflow_run pull request associations")
        numbers = [pr["number"] for pr in pull_requests]
    else:
        numbers = [p["number"] for p in pages(repo, "pulls?state=open")]
    return numbers, event_head


def _associated_open_pull_numbers(repo: str, event_head: str) -> list[int]:
    numbers = []
    for associated in pages(repo, f"commits/{event_head}/pulls"):
        state = associated.get("state")
        require(state in {"open", "closed"}, "invalid pull request association state")
        if state != "open":
            continue
        candidate_head = (associated.get("head") or {}).get("sha")
        candidate_number = associated.get("number")
        require(type(candidate_number) is int and candidate_number > 0
                and isinstance(candidate_head, str) and SHA.fullmatch(candidate_head),
                "invalid open pull request association")
        if candidate_head == event_head:
            numbers.append(candidate_number)
    return numbers


def _live_target(
    repo: str, number: int, event_head: str | None, background: bool, event: dict
) -> tuple[int, int] | None:
    pr = api(f"/repos/{repo}/pulls/{number}")
    if event_head is not None and (pr.get("head") or {}).get("sha") != event_head:
        return None
    if (pr.get("state") != "open"
            or pr.get("base", {}).get("ref") not in {"develop", "main"}
            or (background and pr.get("draft") is not False)):
        return None
    try:
        issue = linked_issue(pr)
    except ValueError:
        issue = 0  # Keep the PR target so evaluate revokes a previous approval.
    if issue and event.get("issue") and not event["issue"].get("pull_request") and event["issue"]["number"] != issue:
        return None
    return number, issue


def resolve_targets(repo: str, event: dict) -> list[tuple[int, int]]:
    require(event.get("repository", {}).get("full_name") == repo, "event repository mismatch")
    # A background sweep must not turn unrelated draft PRs into failed push CI.
    # Explicit PR/issue events still reach evaluate() and can revoke approvals.
    background = set(event).isdisjoint({"pull_request", "issue", "inputs"})
    numbers, event_head = _event_target_numbers(repo, event)
    if event_head is not None:
        numbers.extend(_associated_open_pull_numbers(repo, event_head))
    result = []
    for number in sorted(set(numbers)):
        target = _live_target(repo, number, event_head, background, event)
        if target is not None:
            result.append(target)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", type=int)
    parser.add_argument("--issue", type=int)
    parser.add_argument("--event", type=Path)
    parser.add_argument("--packet-out", type=Path)
    args = parser.parse_args()
    require(bool(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo)), "invalid repository")
    if args.event:
        require(not args.pr and not args.issue and not args.packet_out, "event mode does not take explicit targets")
        event = json.loads(args.event.read_bytes())
        try:
            preflight = preflight_pull_request_check(args.repo, event)
        except Exception as exc:
            print(f"BLOCK: {type(exc).__name__}: event preflight rejected before target evaluation", file=sys.stderr)
            return 2
        try:
            targets = resolve_targets(args.repo, event)
        except Exception as exc:
            if preflight is not None:
                head, check_id = preflight
                try:
                    publish(args.repo, head, "failure", f"Live target discovery failed: {type(exc).__name__}",
                            {"third_party_identity_proven": False}, os.environ.get("GITHUB_RUN_ID", ""), check_id)
                except Exception as publish_exc:
                    print(f"BLOCK: target discovery and preflight finalization failed: {type(publish_exc).__name__}",
                          file=sys.stderr)
            print(f"BLOCK: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
        if not targets and preflight is not None:
            head, check_id = preflight
            publish(args.repo, head, "failure", "No applicable target was found; approval is withheld.",
                    {"third_party_identity_proven": False}, os.environ.get("GITHUB_RUN_ID", ""), check_id)
            print("BLOCK: no applicable session-review target; exact-SHA approval withheld")
            return 0
        if preflight is not None and len(targets) != 1:
            head, check_id = preflight
            publish(args.repo, head, "failure", "Multiple live PR targets share this event SHA; approval is withheld.",
                    {"third_party_identity_proven": False}, os.environ.get("GITHUB_RUN_ID", ""), check_id)
            print("BLOCK: multiple live PR targets share the event SHA", file=sys.stderr)
            return 2
    else:
        require(type(args.pr) is int and args.pr > 0 and type(args.issue) is int and args.issue > 0,
                "positive PR and issue required")
        targets = [(args.pr, args.issue)]
    results = []
    for number, issue in targets:
        try:
            results.append(evaluate(args.repo, number, issue, args.packet_out, preflight=preflight if args.event else None))
        except Exception as exc:
            if args.event and preflight is not None:
                head, check_id = preflight
                try:
                    publish(args.repo, head, "failure", f"Evaluation failed: {type(exc).__name__}",
                            {"third_party_identity_proven": False}, os.environ.get("GITHUB_RUN_ID", ""), check_id)
                except Exception as publish_exc:
                    print(f"BLOCK: evaluation and preflight finalization failed: {type(publish_exc).__name__}",
                          file=sys.stderr)
            print(f"BLOCK: evaluation failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
    return max(results, default=0)


if __name__ == "__main__":
    raise SystemExit(main())
