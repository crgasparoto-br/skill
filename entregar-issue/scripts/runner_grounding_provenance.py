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
from datetime import datetime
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
    if not isinstance(runtime, dict) or set(runtime) not in (keys, keys | {"pytest_context"}):
        raise ValueError("invalid protected runner runtime plan")
    validate_runtime_installation(runtime)
    validate_runtime_environment(runtime["environment"])
    selectors = runtime["pytest_selectors"]
    if not isinstance(selectors, list) or any(not valid_selector(value) for value in selectors):
        raise ValueError("invalid protected pytest selectors")
    if "pytest_context" in runtime:
        from runner_pytest_context import NODE_VERSION, reserve_environment, validate_plan

        validate_plan(runtime)
        reserve_environment(runtime["environment"])
        if any(item["runner"] == "node:test" and item["version"] != NODE_VERSION for item in shards.values()):
            raise ValueError("native Node shard differs from protected full Pytest runtime version")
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


def _validate_run_binding(run: dict, *, repository: str, number: int, head: str,
                          base: str, run_id: int, attempt: int, policy: dict) -> dict:
    """Require authenticated Actions metadata, never identity copied from receipt."""
    if not positive(run_id) or not positive(attempt) or not positive(number):
        raise ValueError("invalid authenticated Actions identity")
    if (run.get("id") != run_id or run.get("run_attempt") != attempt
            or run.get("head_sha") != head or run.get("event") != "pull_request"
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


def validate_run_identity(run: dict, *, repository: str, number: int, head: str,
                          base: str, run_id: int, attempt: int, policy: dict) -> dict:
    """The publisher and independent audit require a terminal successful run."""
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        raise ValueError("runner collection is not a successful terminal Actions run")
    return _validate_run_binding(run, repository=repository, number=number, head=head,
                                 base=base, run_id=run_id, attempt=attempt, policy=policy)


def validate_preterminal_run_identity(run: dict, *, repository: str, number: int, head: str,
                                     base: str, run_id: int, attempt: int, policy: dict) -> dict:
    """The required gate is part of this run; its own conclusion cannot exist yet."""
    if run.get("status") != "in_progress" or run.get("conclusion") is not None:
        raise ValueError("runner certificate gate is not in its current preterminal Actions run")
    return _validate_run_binding(run, repository=repository, number=number, head=head,
                                 base=base, run_id=run_id, attempt=attempt, policy=policy)


def protected_gate_job_names(caller: bytes, policy: dict) -> tuple[str, str]:
    import yaml

    require_collector_caller(caller, policy)
    jobs = yaml.safe_load(caller)["jobs"]
    key, job = next(iter(jobs.items()))
    name = job.get("name", key)
    if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9 _./()-]+", name)
            or name != name.strip() or not name or "strategy" in job):
        raise ValueError("runner certificate gate requires one literal protected caller job name")
    return (name + " / Collect exact-SHA technical evidence",
            name + " / Require certified semantic handoff (exact SHA)")


CERTIFICATION_PREDECESSOR_STEPS = {
    "Resolve audit transport from authenticated GitHub PR base",
    "Run consumer tests against material SHA",
    "Record exact SHA test results and test-case index",
    "Produce project-specific semantic evidence (when configured)",
    "Validate evidence and build handoff certificate, fail closed",
    "Upload evidence and blocking diagnostics",
}


def _exact_attempt_job(rows: list, name: str, identity: dict) -> dict:
    matched = [row for row in rows if isinstance(row, dict) and row.get("name") == name]
    if len(matched) != 1:
        raise ValueError("runner certificate gate requires unique exact predecessor and gate jobs")
    row = matched[0]
    if (not positive(row.get("id")) or row.get("run_id") != identity["run_id"]
            or row.get("run_attempt") != identity["run_attempt"]
            or row.get("head_sha") != identity["subject_sha"]):
        raise ValueError("runner certificate gate job differs from authenticated current attempt")
    return row


def validate_preterminal_jobs(inventory: dict, names: tuple[str, str], identity: dict) -> None:
    rows = inventory.get("jobs")
    if (not isinstance(rows, list) or type(inventory.get("total_count")) is not int
            or inventory["total_count"] != len(rows)
            or any(not isinstance(row, dict) or not positive(row.get("id")) for row in rows)
            or len({row["id"] for row in rows}) != len(rows)):
        raise ValueError("runner certificate gate exact attempt job inventory is incomplete")
    upstream, gate = (_exact_attempt_job(rows, name, identity) for name in names)
    if (upstream["id"] == gate["id"] or upstream.get("status") != "completed"
            or upstream.get("conclusion") != "success" or gate.get("status") != "in_progress"
            or gate.get("conclusion") is not None):
        raise ValueError("runner certificate gate requires successful completed predecessor and live gate")
    validate_gate_job_order(upstream, gate)
    steps = upstream.get("steps")
    if not isinstance(steps, list):
        raise ValueError("runner certificate predecessor step inventory is absent")
    for name in CERTIFICATION_PREDECESSOR_STEPS:
        matched = [step for step in steps if isinstance(step, dict) and step.get("name") == name]
        if (len(matched) != 1 or matched[0].get("status") != "completed"
                or matched[0].get("conclusion") != "success"):
            raise ValueError("runner certificate predecessor lacks a successful required step")


def validate_gate_job_order(upstream: dict, gate: dict) -> None:
    try:
        ended = datetime.fromisoformat(upstream["completed_at"])
        started = datetime.fromisoformat(gate["started_at"])
    except (ValueError, TypeError, KeyError) as exc:
        raise ValueError("runner certificate gate requires authenticated job chronology") from exc
    if ended.tzinfo is None or started.tzinfo is None or ended > started:
        raise ValueError("runner certificate gate predecessor did not complete before gate start")


def preterminal_gate_environment(env: dict, repository: str, number: int, policy: dict) -> tuple[int, int, int]:
    run = env.get("GITHUB_RUN_ID", "")
    attempt = env.get("GITHUB_RUN_ATTEMPT", "")
    artifact = env.get("PREDECESSOR_ARTIFACT_ID", "")
    expected_ref = f"{repository}/{policy['caller_path']}@refs/pull/{number}/merge"
    if (env.get("GITHUB_ACTIONS") != "true" or env.get("GITHUB_REPOSITORY") != repository
            or env.get("GITHUB_EVENT_NAME") != "pull_request"
            or env.get("GITHUB_JOB") != "certification" or env.get("GITHUB_WORKFLOW_REF") != expected_ref
            or not re.fullmatch(r"[1-9][0-9]*", run) or not re.fullmatch(r"[1-9][0-9]*", attempt)
            or not re.fullmatch(r"[1-9][0-9]*", artifact)):
        raise ValueError("runner certificate gate lacks protected current Actions caller identity")
    return int(run), int(attempt), int(artifact)


def context_from_authenticated_receipt(policy: dict, identity: dict,
                                       receipt_bytes: bytes, *, base: str | None = None,
                                       issue: int | None = None, base_ref: str | None = None) -> dict:
    """The bytes must be exported by the trusted collector or verified artifact.

    This helper is not an authentication transport; a caller that reads
    arbitrary candidate-produced bytes does not satisfy this precondition.
    """
    if not isinstance(receipt_bytes, bytes) or not 0 < len(receipt_bytes) <= 16 * 1024 * 1024:
        raise ValueError("invalid authenticated runner receipt size")
    full = "pytest_context" in policy["runtime"]
    result = {"identity": identity, "shards": policy["shards"],
              "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
              "pytest_lane": "required" if full or policy["runtime"]["pytest_selectors"] else "none"}
    if full:
        from runner_pytest_context import expected_pytest_context

        result["pytest_context"] = expected_pytest_context(policy, base, issue, base_ref)
    return result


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


def current_gate_artifact(api, download, endpoint: str, run: dict, identity: dict, name: str,
                          predecessor_artifact_id: int, bundle: Path) -> bytes:
    inventory = api(f"{endpoint}/actions/runs/{identity['run_id']}/artifacts?name={name}&per_page=100")
    artifacts = inventory.get("artifacts")
    if (not isinstance(artifacts, list) or type(inventory.get("total_count")) is not int
            or inventory["total_count"] != 1 or len(artifacts) != 1
            or not isinstance(artifacts[0], dict) or artifacts[0].get("name") != name):
        raise ValueError("runner certificate gate requires one authenticated current evidence artifact")
    artifact = artifacts[0]
    identifier, size = artifact.get("id"), artifact.get("size_in_bytes")
    origin = artifact.get("workflow_run") or {}
    repo_id = (run.get("repository") or {}).get("id")
    if not positive(identifier) or not positive(predecessor_artifact_id) or identifier != predecessor_artifact_id:
        raise ValueError("runner certificate gate artifact differs from trusted predecessor upload ID")
    if (not positive(size) or size > MAX_ARCHIVE_BYTES
            or artifact.get("expired") is not False or origin.get("id") != identity["run_id"]
            or origin.get("head_sha") != identity["subject_sha"]
            or not positive(repo_id) or origin.get("repository_id") != repo_id
            or origin.get("head_repository_id") != repo_id):
        raise ValueError("runner certificate gate artifact repository or size is invalid")
    raw = download(f"{endpoint}/actions/artifacts/{identifier}/zip", MAX_ARCHIVE_BYTES)
    verify_artifact_metadata(artifact, run_id=identity["run_id"], head=identity["subject_sha"], raw=raw)
    return compare_archive_to_bundle(raw, bundle)


def authenticate_current_certificate_gate(root: Path, bundle: Path, *, repository: str, number: int,
                                          head: str, base: str, policy: dict, env: dict,
                                          api, download, issue: int | None = None, base_ref: str | None = None):
    """Authenticate downloaded same-attempt evidence; do not infer run success from this job."""
    run_id, attempt, predecessor_artifact_id = preterminal_gate_environment(env, repository, number, policy)
    snapshot = AuthenticatedRunnerGitSnapshot(api, repository, base, head)
    verified = protected_runner_policy(root, base, head, read_blob=snapshot.read_regular)
    if verified != policy:
        raise ValueError("runner certificate gate policy differs from authenticated Git")
    for path in (POLICY_PATH, policy["caller_path"]):
        for sha in (base, head):
            if snapshot.read_regular(sha, path) != material_parent_blob(root, sha, path):
                raise ValueError("runner certificate gate source differs from authenticated Git")
    caller = snapshot.read_regular(base, policy["caller_path"])
    names = protected_gate_job_names(caller, policy)
    endpoint = f"/repos/{repository}"
    run = api(f"{endpoint}/actions/runs/{run_id}")
    identity = validate_preterminal_run_identity(run, repository=repository, number=number, head=head,
                                                 base=base, run_id=run_id, attempt=attempt, policy=policy)
    validate_preterminal_jobs(api(f"{endpoint}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"),
                              names, identity)
    name = f"handoff-evidence-{number}-{head}"
    receipt = current_gate_artifact(api, download, endpoint, run, identity, name, predecessor_artifact_id, bundle)
    return context_from_authenticated_receipt(policy, identity, receipt, base=base,
                                               issue=issue, base_ref=base_ref), snapshot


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
    return context_from_authenticated_receipt(policy, origin, receipt, base=base,
                                               issue=identity.get("issue"), base_ref=identity["base_ref"]), snapshot
