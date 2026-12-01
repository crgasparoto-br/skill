"""Resolve runner provenance from protected Git and authenticated Actions facts.

A policy describes the expected collector and shard inventory; it does not
itself prove an invocation. Only an isolated, pinned collector may create
the receipt that is subsequently bound to the authenticated artifact.
"""
from __future__ import annotations

import hashlib
import io
import re
import stat
from typing import TYPE_CHECKING
from urllib.parse import urlsplit
from zipfile import ZipFile

from acceptance_publication_provenance import positive, strict_json
from authenticated_runner_git_snapshot import AuthenticatedRunnerGitSnapshot
from git_tree_snapshot import material_parent_blob
from runner_grounding_execution import canonical_source

if TYPE_CHECKING:
    from pathlib import Path

POLICY_PATH = ".github/runner-grounding-policy.json"
REUSABLE_WORKFLOW = ".github/workflows/reusable-handoff.yml"
POLICY_KEYS = {"schema_version", "tooling_repository", "tooling_sha", "caller_path",
               "caller_sha256", "collector_contract", "shards", "runtime"}
COLLECTOR_CONTRACT = "isolated-native-runner-v1"
COLLECTOR_COMMAND = ('python "$HANDOFF_TOOLING/entregar-issue/scripts/collect_runner_grounding_execution.py" '
                     '--root . --out "$EVIDENCE_DIR" --event "$GITHUB_EVENT_PATH"')
PRODUCER_COMMAND = ('python "$HANDOFF_TOOLING/entregar-issue/scripts/produce_actions_handoff_evidence.py" '
                    '--root . --out "$EVIDENCE_DIR" --event "$GITHUB_EVENT_PATH" --base-ref "$BASE_REF"')
HEX_SHA = re.compile(r"[0-9a-f]{40}\Z")
HEX_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def valid_selector(value: object) -> bool:
    if not isinstance(value, str) or value.startswith("-"):
        return False
    try:
        canonical_source(value)
    except ValueError:
        return False
    return re.fullmatch(r"[A-Za-z0-9_./+@-]+", value) is not None


def validate_runtime_plan(runtime: object, shards: dict) -> None:
    keys = {"node_image", "package_manager", "package_manager_version",
            "environment", "pytest_selectors", "invocations"}
    if not isinstance(runtime, dict) or set(runtime) != keys:
        raise ValueError("invalid protected runner runtime plan")
    validate_runtime_installation(runtime)
    validate_runtime_environment(runtime["environment"])
    selectors = runtime["pytest_selectors"]
    if not isinstance(selectors, list) or any(not valid_selector(value) for value in selectors):
        raise ValueError("invalid protected pytest selectors")
    invocations = runtime["invocations"]
    if not isinstance(invocations, dict) or set(invocations) != set(shards):
        raise ValueError("runner invocations must match the exact protected shard inventory")
    for key, item in invocations.items():
        validate_invocation(item, shards[key])


def validate_runtime_installation(runtime: dict) -> None:
    image = runtime["node_image"]
    if not isinstance(image, str) or not re.fullmatch(
            r"[A-Za-z0-9_./:-]+@sha256:[0-9a-f]{64}", image):
        raise ValueError("runner runtime requires immutable OCI image digest")
    manager = runtime["package_manager"]
    version = runtime["package_manager_version"]
    if manager not in {"none", "npm", "pnpm"} or (
            manager == "none" and version != "") or (
            manager != "none" and (not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version))):
        raise ValueError("runner package manager must be explicitly pinned")


def validate_runtime_environment(environment: object) -> None:
    if not isinstance(environment, dict) or any(
            not re.fullmatch(r"[A-Z][A-Z0-9_]*", key)
            or key.startswith(("GITHUB_", "ACTIONS_", "RUNNER_", "LD_", "PYTHON", "NODE_OPTIONS"))
            or key in {"PATH", "HOME", "SHELL", "BASH_ENV", "ENV"}
            or not isinstance(value, str) or any(ord(char) < 32 for char in value)
            for key, value in environment.items()):
        raise ValueError("unsafe protected runner environment")



def validate_invocation(item: object, shard: dict) -> None:
    if not isinstance(item, dict) or set(item) != {"selectors", "partition"}:
        raise ValueError("invalid runner invocation")
    selectors, partition = item["selectors"], item["partition"]
    if not isinstance(selectors, list) or any(not valid_selector(value) for value in selectors):
        raise ValueError("invalid runner selectors")
    if shard["workspace"] != "/work/repo":
        raise ValueError("runner workspace must be the isolated material workspace")
    if partition is not None and (shard["runner"] != "vitest" or not isinstance(partition, list)
            or len(partition) != 2 or not all(positive(value) for value in partition)
            or not 1 <= partition[0] <= partition[1] <= 256):
        raise ValueError("invalid Vitest shard partition")


def parse_policy(raw: bytes) -> dict:
    policy = strict_json(raw.decode("utf-8"), limit=65536)
    if (set(policy) != POLICY_KEYS or type(policy["schema_version"]) is not int
            or policy["schema_version"] != 1
            or policy["collector_contract"] != COLLECTOR_CONTRACT):
        raise ValueError("unsupported protected runner collection policy")
    for key, pattern in (("tooling_repository", r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"),
                         ("tooling_sha", HEX_SHA), ("caller_sha256", HEX_DIGEST),
                         ("caller_path", r"\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml")):
        if not isinstance(policy[key], str) or not re.fullmatch(pattern, policy[key]):
            raise ValueError("invalid protected runner collection source")
    shards = policy["shards"]
    if not isinstance(shards, dict) or not 0 < len(shards) <= 256:
        raise ValueError("invalid protected runner shard inventory")
    for name, item in shards.items():
        if (not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or not isinstance(item, dict)
                or set(item) != {"runner", "version", "workspace"}
                or item["runner"] not in {"node:test", "vitest"}
                or not isinstance(item["version"], str)
                or not isinstance(item["workspace"], str)
                or not re.fullmatch(r"/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", item["workspace"])
                or any(part in {".", ".."} for part in item["workspace"].split("/"))):
            raise ValueError("invalid protected runner shard")
    validate_runtime_plan(policy["runtime"], shards)
    return policy


def require_collector_caller(raw: bytes, policy: dict) -> None:
    """Reject legacy caller commands and additional jobs that execute material on the host."""
    import yaml

    document = yaml.safe_load(raw)
    jobs = document.get("jobs") if isinstance(document, dict) else None
    if not isinstance(jobs, dict) or len(jobs) != 1 or "env" in document:
        raise ValueError("runner collection requires one protected reusable caller job")
    job = next(iter(jobs.values()))
    expected = f"{policy['tooling_repository']}/{REUSABLE_WORKFLOW}@{policy['tooling_sha']}"
    if not isinstance(job, dict) or job.get("uses") != expected or any(key in job for key in ("steps", "secrets", "env")):
        raise ValueError("runner collection caller is not pinned to the trusted workflow")
    settings = job.get("with")
    if (not isinstance(settings, dict)
            or settings.get("tooling-repository") != policy["tooling_repository"]
            or settings.get("test-command") != COLLECTOR_COMMAND
            or settings.get("evidence-command") != PRODUCER_COMMAND
            or settings.get("install-command", "") != ""):
        raise ValueError("runner collection caller permits an untrusted host command")


def protected_runner_policy(root: Path, base: str, head: str, *, read_blob=None) -> dict | None:
    """Only an installed base policy can select the new evidence transport."""
    if read_blob is None:
        def read_blob(commit, path):
            return material_parent_blob(root, commit, path)
    original = read_blob(base, POLICY_PATH)
    if original is None:
        return None
    if read_blob(head, POLICY_PATH) != original:
        raise ValueError("runner policy differs from protected base")
    policy = parse_policy(original)
    path = policy["caller_path"]
    workflow = read_blob(base, path)
    if (workflow is None or read_blob(head, path) != workflow
            or hashlib.sha256(workflow).hexdigest() != policy["caller_sha256"]):
        raise ValueError("runner collector caller differs from protected base")
    require_collector_caller(workflow, policy)
    return policy


def validate_run_identity(run: dict, *, repository: str, number: int, head: str,
                          base: str, run_id: int, attempt: int, policy: dict) -> dict:
    """Require authenticated Actions metadata, never identity copied from receipt."""
    if not positive(run_id) or not positive(attempt) or not positive(number):
        raise ValueError("invalid authenticated Actions identity")
    if (run.get("id") != run_id or run.get("run_attempt") != attempt
            or run.get("head_sha") != head or run.get("event") != "pull_request"
            or run.get("status") != "completed" or run.get("conclusion") != "success"
            or run.get("path") != policy["caller_path"]
            or (run.get("repository") or {}).get("full_name") != repository):
        raise ValueError("runner collection does not match authenticated Actions run")
    links = run.get("pull_requests")
    if not isinstance(links, list) or sum(
            isinstance(pr, dict) and pr.get("number") == number
            and (pr.get("base") or {}).get("sha") == base
            and (pr.get("head") or {}).get("sha") == head for pr in links) != 1:
        raise ValueError("runner collection does not match exact PR base and head")
    pinned = policy["tooling_sha"]
    expected = f"{policy['tooling_repository']}/{REUSABLE_WORKFLOW}@{pinned}"
    workflows = run.get("referenced_workflows")
    if not isinstance(workflows, list) or sum(
            isinstance(workflow, dict) and workflow.get("path") == expected
            and workflow.get("sha") == pinned for workflow in workflows) != 1:
        raise ValueError("runner collection lacks authenticated immutable reusable workflow pin")
    return {"repository": repository, "pull_request_number": number, "subject_sha": head,
            "run_id": run_id, "run_attempt": attempt, "tooling_sha": pinned}


def context_from_authenticated_receipt(policy: dict, identity: dict,
                                       receipt_bytes: bytes) -> dict:
    """The bytes must be exported by the trusted collector or verified artifact.

    This helper is not an authentication transport; a caller that reads
    arbitrary candidate-produced bytes does not satisfy this precondition.
    """
    if not isinstance(receipt_bytes, bytes) or not 0 < len(receipt_bytes) <= 16 * 1024 * 1024:
        raise ValueError("invalid authenticated runner receipt size")
    return {"identity": identity, "shards": policy["shards"],
            "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
            "pytest_lane": "required" if policy["runtime"]["pytest_selectors"] else "none"}


MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_EXPANDED_BYTES = 128 * 1024 * 1024
RECEIPT = "runner-execution-receipt.json"


def verify_artifact_metadata(artifact: dict, *, run_id: int, head: str, raw: bytes) -> None:
    run = artifact.get("workflow_run") or {}
    digest = artifact.get("digest")
    if (not positive(artifact.get("id")) or artifact.get("expired") is not False
            or run.get("id") != run_id or run.get("head_sha") != head
            or not isinstance(digest, str) or not digest.startswith("sha256:")
            or not HEX_DIGEST.fullmatch(digest[7:]) or type(artifact.get("size_in_bytes")) is not int
            or artifact["size_in_bytes"] != len(raw) or not 0 < len(raw) <= MAX_ARCHIVE_BYTES
            or hashlib.sha256(raw).hexdigest() != digest[7:]):
        raise ValueError("runner artifact identity or authenticated binary digest mismatch")


def compare_archive_to_bundle(raw: bytes, bundle: Path) -> bytes:
    """Compare the extracted data to the exact authenticated archive before using it."""
    seen, files = set(), set()
    total = 0
    with ZipFile(io.BytesIO(raw)) as archive:
        for info in archive.infolist():
            name = canonical_source(info.filename.rstrip("/") if info.is_dir() else info.filename)
            mode = stat.S_IFMT(info.external_attr >> 16)
            if name in seen or mode not in {0, stat.S_IFREG, stat.S_IFDIR}:
                raise ValueError("unsafe or duplicate runner artifact member")
            seen.add(name)
            if info.is_dir():
                continue
            total += info.file_size
            if total > MAX_EXPANDED_BYTES or len(seen) > 4096:
                raise ValueError("runner artifact expanded size exceeds limit")
            location = bundle
            for part in name.split("/"):
                location /= part
                if location.is_symlink():
                    raise ValueError("runner artifact contains symlink")
            if (not location.is_file() or location.stat().st_size != info.file_size
                    or archive.read(info) != location.read_bytes()):
                raise ValueError("runner artifact extraction differs from authenticated bytes")
            files.add(name)
    if RECEIPT not in files:
        raise ValueError("authenticated archive lacks original runner receipt")
    observed = {path.relative_to(bundle).as_posix() for path in bundle.rglob("*")
                if path.is_file() or path.is_symlink()}
    if observed != files:
        raise ValueError("runner artifact extraction has unexpected members")
    return (bundle / RECEIPT).read_bytes()


def _current_session_evidence_job(api, repo, run_id, attempt, job_id, name, head):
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
    if not isinstance(details, str) or details != details.strip():
        raise ValueError("selected runner evidence job lacks an exact GitHub Actions identity")
    link = urlsplit(details)
    match = re.fullmatch(
        r"/" + re.escape(repo) + r"/actions/runs/([1-9][0-9]*)/job/([1-9][0-9]*)", link.path)
    if (link.scheme != "https" or link.netloc != "github.com" or link.query or link.fragment
            or not match or link.geturl() != details):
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
    _current_session_evidence_job(api, repo, run_id, attempt, job_id, chosen.get("name"), head)
    verify_artifact_metadata(artifact, run_id=run_id, head=head, raw=raw)
    receipt = compare_archive_to_bundle(raw, directory)
    return context_from_authenticated_receipt(policy, origin, receipt), snapshot
