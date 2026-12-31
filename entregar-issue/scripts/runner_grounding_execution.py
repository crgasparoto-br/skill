#!/usr/bin/env python3
"""Reconcile original runner reports with externally supplied execution identity.

This is a factual adapter for the existing grounding gate. A receipt is not
authority: callers must supply identity and shard inventory from the trusted
collector and authenticate the artifact before invoking this module.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path, PurePosixPath

from node_grounding_execution import verify_node_reporters
from vitest_execution_reports import collect_vitest_observations

MAX_SOURCE_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 128 * 1024 * 1024
IDENTITY_KEYS = {"repository", "pull_request_number", "subject_sha",
                 "run_id", "run_attempt", "tooling_sha"}
SHARD_KEYS = {"shard", "runner", "version", "workspace", "exit_code",
              "junit", "companion", "log"}
SOURCE_KEYS = {"path", "sha256"}


def canonical_source(value: object) -> str:
    if (not isinstance(value, str) or not value or "\\" in value
            or any(ord(char) < 32 for char in value)):
        raise ValueError("invalid runner source path")
    path = PurePosixPath(value)
    if (path.is_absolute() or path.as_posix() != value
            or value == "." or ".." in path.parts):
        raise ValueError("noncanonical runner source path")
    return value


def read_source(directory: Path, entry: object, seen: set[str]) -> bytes:
    if not isinstance(entry, dict) or set(entry) != SOURCE_KEYS:
        raise ValueError("invalid runner source descriptor")
    relative = canonical_source(entry["path"])
    if relative in seen:
        raise ValueError("runner source reused by more than one report")
    seen.add(relative)
    location = directory
    if location.is_symlink():
        raise ValueError("runner source root is a symlink")
    for component in PurePosixPath(relative).parts:
        location /= component
        if location.is_symlink():
            raise ValueError("runner source path contains a symlink")
    if (not location.is_file() or not location.resolve().is_relative_to(directory.resolve())
            or not 0 < location.stat().st_size <= MAX_SOURCE_BYTES):
        raise ValueError("runner source missing, unsafe or oversized")
    raw = location.read_bytes()
    if (len(raw) > MAX_SOURCE_BYTES
            or hashlib.sha256(raw).hexdigest() != entry["sha256"]):
        raise ValueError("runner source digest mismatch")
    return raw


def verify_identity(receipt: dict, expected: dict) -> str:
    if (set(expected) != IDENTITY_KEYS or receipt.get("identity") != expected
            or type(receipt.get("schema_version")) is not int
            or receipt["schema_version"] != 1):
        raise ValueError("runner receipt differs from authenticated execution identity")
    for field in ("subject_sha", "tooling_sha"):
        if not isinstance(expected[field], str) or not re.fullmatch(r"[0-9a-f]{40}", expected[field]):
            raise ValueError("runner receipt requires immutable source pins")
    for field in ("pull_request_number", "run_id", "run_attempt"):
        if type(expected[field]) is not int or expected[field] < 1:
            raise ValueError("runner receipt requires authenticated positive identifiers")
    if not isinstance(expected["repository"], str) or not re.fullmatch(
            r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", expected["repository"]):
        raise ValueError("runner receipt requires authenticated repository")
    return expected["subject_sha"]


def is_runner_source(path: object) -> bool:
    return isinstance(path, str) and path.endswith(
        (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts"))


def verify_test_file(root: Path, head: str, source: str, *, verify_source=None) -> None:
    """Use the material Git object, not a similarly named file in an artifact."""
    source = canonical_source(source)
    if not is_runner_source(source):
        raise ValueError("runner result is not a JavaScript or TypeScript source")
    if verify_source is not None:
        verify_source(head, source)
        return
    result = subprocess.run(["git", "--literal-pathspecs", "ls-tree", "-z",
                             "--full-tree", head, "--", source],
                            cwd=root, capture_output=True, check=True).stdout
    records = result.rstrip(b"\0").split(b"\0")
    if len(records) != 1 or b"\t" not in records[0]:
        raise ValueError("runner source is absent or ambiguous in material Git tree")
    metadata, path = records[0].split(b"\t", 1)
    if (path.decode("utf-8") != source
            or not re.fullmatch(rb"100(?:644|755) blob [0-9a-f]{40}", metadata)):
        raise ValueError("runner source is not a regular blob in material Git tree")


def canonical_case_id(runner: str, path: str, suite: str, name: str,
                      occurrence: int) -> str:
    """Use an injective serialization of the original reporter identity.

    Do not incorporate a shard into the ID: replaying the same original case
    in a different shard cannot create another semantic control ID.
    """
    return runner + "::" + json.dumps([path, suite, name, occurrence],
                                        ensure_ascii=True, separators=(",", ":"))


def shard_cases(runner: str, workspace: str, junit: bytes, companion: bytes) -> list[tuple]:
    if runner == "node:test":
        return [(path, suite, name, 1, status)
                for (path, suite, name), status
                in verify_node_reporters(workspace, junit, companion).items()]
    if runner == "vitest":
        paired = collect_vitest_observations(junit=junit, runner_json=companion,
                                             runner_root=workspace)
        return [(path, path, name, occurrence, status)
                for (path, name), statuses in paired.items()
                for occurrence, status in enumerate(statuses, 1)]
    raise ValueError("unsupported exact-SHA runner")


def read_shard(directory: Path, shard: dict, expected_shards: dict,
               seen_shards: set[str], seen_sources: set[str]) -> tuple:
    if not isinstance(shard, dict) or set(shard) != SHARD_KEYS:
        raise ValueError("invalid runner shard")
    key = shard["shard"]
    if (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", key)
            or key in seen_shards or key not in expected_shards):
        raise ValueError("unexpected or duplicate runner shard")
    seen_shards.add(key)
    if (expected_shards[key] != {field: shard[field]
                                 for field in ("runner", "version", "workspace")}
            or type(shard["exit_code"]) is not int or shard["exit_code"] != 0):
        raise ValueError("runner version, workspace, plan or exit code mismatch")
    runner = shard["runner"]
    if ((runner == "node:test" and not re.fullmatch(r"24\.\d+\.\d+", str(shard["version"])))
            or (runner == "vitest" and shard["version"] != "2.1.9")):
        raise ValueError("runner version not supported by native report adapter")
    junit, companion, log = (read_source(directory, shard[field], seen_sources)
                             for field in ("junit", "companion", "log"))
    return key, runner, junit, companion, log


def reconcile_runner_shards(root: Path, directory: Path, receipt: dict, *,
                            expected_identity: dict, expected_shards: dict, verify_source=None,
                            expected_pytest_context=None) -> dict[str, dict]:
    """Reconcile every authorized shard; return unique original case identities.

    expected_shards is the trusted execution plan (shard -> runner/version/workspace).
    This function neither establishes provenance of that plan nor changes a
    reviewed decision, a certificate, or a semantic role.
    """
    keys = {"schema_version", "identity", "shards"}
    if expected_pytest_context is not None:
        keys.add("pytest_context")
    if not isinstance(receipt, dict) or set(receipt) != keys:
        raise ValueError("invalid runner receipt")
    head = verify_identity(receipt, expected_identity)
    context_sources = set()
    if expected_pytest_context is not None:
        from runner_pytest_context import validate_context_manifest

        context_sources = validate_context_manifest(directory, receipt, expected_identity, expected_pytest_context)
    shards = receipt["shards"]
    if not isinstance(shards, list) or not 0 < len(shards) <= 256:
        raise ValueError("missing or oversized shard inventory")
    seen_shards, seen_sources, observed, checked_files = set(), {"runner-execution-receipt.json", *context_sources}, {}, set()
    logical_shards = {}
    total_bytes = 0
    for shard in shards:
        key, runner, junit, companion, log = read_shard(
            directory, shard, expected_shards, seen_shards, seen_sources)
        total_bytes += len(junit) + len(companion) + len(log)
        if total_bytes > MAX_TOTAL_BYTES:
            raise ValueError("runner evidence inventory exceeds its size bound")
        cases = shard_cases(runner, shard["workspace"], junit, companion)
        if not cases or not any(case[-1] == "passed" for case in cases):
            raise ValueError("runner shard has no passing original case")
        # A reporter position is factual, not a discriminating test identity.
        # Indistinguishable repeated labels remain inventory only, even when
        # all occurrences passed. Different files/suites retain distinct IDs.
        label_counts: dict[tuple[str, str, str], int] = {}
        for path, suite, name, _, _ in cases:
            label = (path, suite, name)
            label_counts[label] = label_counts.get(label, 0) + 1
        for path, suite, name, occurrence, status in cases:
            logical = (runner, path, suite, name)
            if logical_shards.setdefault(logical, key) != key:
                raise ValueError("original case repeated across runner shards")
            identity = canonical_case_id(runner, path, suite, name, occurrence)
            if identity in observed:
                raise ValueError("duplicate original runner case identity")
            if path not in checked_files:
                verify_test_file(root, head, path, verify_source=verify_source)
                checked_files.add(path)
            if status not in {"passed", "skipped"}:
                raise ValueError("runner shard contains nonpassing execution")
            observed[identity] = {"id": identity, "status": status, "runner": runner,
                                  "path": path, "suite": suite, "name": name,
                                  "occurrence": occurrence, "shard": key,
                                  "binding_eligible": (status == "passed"
                                                       and label_counts[(path, suite, name)] == 1),
                                  "junit_sha256": shard["junit"]["sha256"],
                                  "companion_sha256": shard["companion"]["sha256"],
                                  "log_sha256": shard["log"]["sha256"]}
    if seen_shards != set(expected_shards):
        raise ValueError("runner receipt omitted a required shard")
    return dict(sorted(observed.items()))


def require_runner_binding(inventory: dict[str, dict], *, case: str,
                           test_case_id: str, expected_paths: set[str]) -> dict:
    """Select a unique original passing case without granting semantic authority.

    Inventory must come from reconcile_runner_shards with independently
    authenticated inputs; an arbitrary manifest is not an execution inventory.
    """
    if not isinstance(case, str) or not isinstance(test_case_id, str):
        raise ValueError("invalid runner grounding binding")
    row = inventory.get(test_case_id)
    if not isinstance(row, dict):
        raise ValueError("runner grounding case is absent")
    path = canonical_source(row["path"])
    canonical = canonical_case_id(row["runner"], path, row["suite"], row["name"],
                                  row["occurrence"])
    if (row["id"] != canonical or test_case_id != canonical
            or case != path + "::" + canonical or path not in expected_paths
            or row["status"] != "passed" or row["binding_eligible"] is not True):
        raise ValueError("runner grounding case is ambiguous, nonpassing or mismatched")
    return row


def _strict_receipt_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate runner receipt field")
        result[key] = value
    return result


def load_runner_execution(root: Path, directory: Path, head: str,
                          authenticated_context: dict, *, verify_source=None) -> tuple[dict[str, dict], str]:
    """Rebuild an inventory from original reports and external trust context.

    The caller must obtain the identity, plan and receipt digest from a
    trusted collector or authenticated publication path, not PR metadata.
    """
    required = {"identity", "shards", "receipt_sha256"}
    if (not isinstance(authenticated_context, dict)
            or set(authenticated_context) not in (required, required | {"pytest_lane"},
                                                   required | {"pytest_lane", "pytest_context"})
            or authenticated_context.get("pytest_lane", "required") not in {"required", "none"}):
        raise ValueError("runner execution requires an authenticated context")
    if "pytest_context" in authenticated_context and authenticated_context["pytest_lane"] != "required":
        raise ValueError("full Pytest context cannot disable the original Pytest lane")
    identity = authenticated_context["identity"]
    plan = authenticated_context["shards"]
    digest = authenticated_context["receipt_sha256"]
    if (not isinstance(identity, dict) or identity.get("subject_sha") != head
            or not isinstance(plan, dict) or not isinstance(digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)):
        raise ValueError("runner execution context differs from material SHA or receipt")
    filename = "runner-execution-receipt.json"
    raw = read_source(directory, {"path": filename, "sha256": digest}, set())
    receipt = json.loads(raw.decode("utf-8"), object_pairs_hook=_strict_receipt_object)
    inventory = reconcile_runner_shards(root, directory, receipt,
                                        expected_identity=identity, expected_shards=plan, verify_source=verify_source,
                                        expected_pytest_context=authenticated_context.get("pytest_context"))
    markers = f"RUNNER_EXECUTION: {identity['run_id']}:{identity['run_attempt']}:{identity['tooling_sha']}\n"
    markers += f"SOURCE_SHA256: {filename} {digest}\n"
    sources = {shard[field]["path"]: shard[field]["sha256"]
               for shard in receipt["shards"] for field in ("junit", "companion", "log")}
    markers += "".join(f"SOURCE_SHA256: {path} {value}\n"
                       for path, value in sorted(sources.items()))
    return inventory, markers


def verify_runner_proof(inventory: dict[str, dict], markers: str,
                        item: dict, raw: bytes) -> None:
    """Revalidate original runner bindings before materializing a result proof."""
    lines = raw.decode("utf-8").splitlines()
    expected_markers = markers.splitlines()
    if (any(lines.count(marker) != 1 for marker in expected_markers)
            or sum(line.startswith("RUNNER_EXECUTION:") for line in lines) != 1):
        raise ValueError("runner proof source markers differ from authenticated receipt")
    from bind_grounding_execution import expected_test_paths
    expected = expected_test_paths(item)
    paths = {canonical_source(path) for path in expected if is_runner_source(path)}
    reached = item["verification"]["reached_tests"]
    covered, identities = set(), set()
    for case in reached:
        matching = [path for path in paths if case.startswith(path + "::")]
        if not matching:
            continue  # The existing pytest proof validation remains mandatory.
        if len(matching) != 1:
            raise ValueError("ambiguous runner proof source path")
        path = matching[0]
        identity = case[len(path) + 2:]
        require_runner_binding(inventory, case=case, test_case_id=identity,
                               expected_paths={path})
        block = [f"REACHED: {case}", f"JUNIT: {identity}", "RESULT: PASSED"]
        if identity in identities or sum(lines[i:i + 3] == block
                                         for i in range(len(lines))) != 1:
            raise ValueError("runner proof case is duplicate or mismatched")
        identities.add(identity)
        covered.add(path)
    if covered != paths:
        raise ValueError("runner proof does not cover every required source path")
