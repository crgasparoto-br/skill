#!/usr/bin/env python3
"""Bind reviewed test decisions to an authenticated exact-SHA pytest execution.

Only execution fields are produced. Scenarios, oracles, dispositions and coverage
remain reviewed inputs; a passing test does not establish semantic equivalence.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path, PurePosixPath

PENDING_REASON = "awaiting-exact-SHA-JUnit"
EXECUTION_PREFIX = ".audit/entregar-issue/execution/"
MAX_EXECUTION_PROOF_BYTES = 2 * 1024 * 1024
MAX_EXECUTION_BYTES = 16 * 1024 * 1024
RESULT_LINE = re.compile(r"^(?P<case>.+\.py::.+) (?P<status>PASSED|FAILED|SKIPPED|ERROR|XFAIL|XPASS)(?:\s+\[\s*\d+%\])?\s*$")


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def canonical_path(value: object) -> str:
    if (not isinstance(value, str) or not value or "\\" in value
            or any(ord(char) < 32 for char in value)):
        raise ValueError("invalid reviewed test or execution path")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or path.as_posix() != value:
        raise ValueError("noncanonical reviewed test or execution path")
    return value


def execution_prefix(selection=None) -> str:
    """Only an externally selected issue delivery may change the legacy namespace."""
    if selection is None:
        return EXECUTION_PREFIX
    from action_handoff_selection import Profile, TrustedSelection
    if not isinstance(selection, TrustedSelection) or selection.profile is not Profile.ISSUE_DELIVERY:
        raise ValueError("grounding requires trusted issue delivery selection")
    return selection.prefix + "/execution/"


def execution_path(root: Path, relative: str, *, selection=None) -> Path:
    """Resolve only a canonical result file, without following any symlinks."""
    canonical_path(relative)
    prefix = execution_prefix(selection)
    if not relative.startswith(prefix) or relative == prefix:
        raise ValueError("grounding proof must remain under the execution prefix")
    if not re.fullmatch(r"[A-Za-z0-9_./+-]+", relative):
        raise ValueError("grounding proof is not an allowed result path")
    if selection is not None:
        return selection.path_in(root, relative)
    current = root
    for part in ("", *PurePosixPath(relative).parts):
        current /= part
        if current.is_symlink():
            raise ValueError("grounding execution path contains a symlink")
    if not current.resolve().is_relative_to(root.resolve()):
        raise ValueError("grounding execution path escapes its root")
    return current


def junit_identity(case: str) -> tuple[str, str]:
    """Match pytest's default nodeid-to-JUnit spelling, including parameters."""
    if not isinstance(case, str) or any(ord(char) < 32 for char in case):
        raise ValueError("invalid reviewed pytest case")
    address, bracket, parameters = case.partition("[")
    parts = address.split("::")
    path = canonical_path(parts[0])
    if len(parts) < 2 or not path.endswith(".py") or not all(parts):
        raise ValueError("reviewed binding must identify a pytest test case")
    parts[0] = path.removesuffix(".py").replace("/", ".")
    parts[-1] += bracket + parameters
    return path, f"{'.'.join(parts[:-1])}::{parts[-1]}"


def execution_sources(out: Path, head: str, index: dict) -> tuple[dict, bytes, str]:
    sources = {}
    for name in ("test-execution-facts.json", "pytest-exact-head.log", "pytest-exact-head.xml"):
        path = out / name
        if path.is_symlink() or not path.is_file() or path.resolve().parent != out.resolve():
            raise ValueError("missing or unsafe exact-SHA execution source")
        sources[name] = path.read_bytes()
    facts = json.loads(sources["test-execution-facts.json"])
    execution = facts.get("execution") or {}
    command = execution.get("command")
    if (not re.fullmatch(r"[0-9a-f]{40}", head) or facts.get("subject_sha") != head
            or index.get("subject_sha") != head or facts.get("verification") != "passed"
            or type(execution.get("exit_code")) is not int or execution["exit_code"] != 0
            or not isinstance(command, str) or not command.strip()
            or any(ord(char) < 32 for char in command)
            or sha256(sources["pytest-exact-head.log"]) != execution.get("log_sha256")
            or sha256(sources["pytest-exact-head.xml"]) != index.get("source", {}).get("sha256")
            or index.get("requirement_mapping") != "UNKNOWN"):
        raise ValueError("grounding execution sources are not authenticated at the exact SHA")
    # The caller already rebuilt this index from JUnit; its digest binds these bytes.
    source_markers = "".join(f"SOURCE_SHA256: {name} {sha256(raw)}\n" for name, raw in sources.items())
    return execution, sources["pytest-exact-head.log"], source_markers


MANIFEST_ROLES = {"positive", "negative", "regression"}
MANIFEST_ASPECTS = {"toolchain", "module-semantics"}


def manifest_control_entries(item: dict) -> dict[str, dict[str, str]] | None:
    """Only explicit controls for added/modified package.json, never path aliases."""
    if "manifest_test_controls" not in item:
        return None
    path = canonical_path(item["path"])
    controls = item["manifest_test_controls"]
    if (PurePosixPath(path).name != "package.json" or item["operation"] not in {"added", "modified"}
            or not isinstance(controls, dict) or not controls or not set(controls) <= MANIFEST_ASPECTS):
        raise ValueError("manifest controls require an added or modified package.json")
    entries, all_identities = {}, set()
    for roles in controls.values():
        if not isinstance(roles, dict) or set(roles) != MANIFEST_ROLES:
            raise ValueError("manifest controls require explicit positive, negative and regression roles")
        for entry in roles.values():
            if (not isinstance(entry, dict) or set(entry) != {"case", "test_case_id"}
                    or not all(isinstance(value, str) and value for value in entry.values())):
                raise ValueError("invalid manifest control identity")
            case, identity = entry["case"], entry["test_case_id"]
            test_path, separator, remainder = case.partition("::")
            canonical_path(test_path)
            if not separator or not remainder or test_path == path or identity in all_identities:
                raise ValueError("manifest controls require distinct executable cases")
            all_identities.add(identity)
            if case in entries and entries[case] != entry:
                raise ValueError("ambiguous manifest control identity")
            entries[case] = entry
    if len({entry["test_case_id"] for entry in entries.values()}) != len(entries):
        raise ValueError("manifest controls cannot alias an executed case")
    return entries


def expected_test_paths(item: dict) -> list[str]:
    controls = manifest_control_entries(item)
    if controls is not None:
        return sorted({case.partition("::")[0] for case in controls})
    return item.get("replacement_tests") if item["operation"] == "deleted" else [item["path"]]


def require_reviewed_manifest_controls(item: dict, entries: object, obligation_bindings: object) -> None:
    controls = manifest_control_entries(item)
    if controls is None:
        return
    if (not isinstance(entries, list) or len(entries) != len(controls)
            or any(not isinstance(entry, dict) or controls.get(entry.get("case")) != entry
                   for entry in entries)
            or len({entry["case"] for entry in entries}) != len(controls)):
        raise ValueError("manifest grounding must bind exactly its reviewed executable cases")
    requirement = item.get("requirement")
    reviewed = obligation_bindings.get(requirement) if isinstance(obligation_bindings, dict) else None
    if not isinstance(reviewed, dict) or set(reviewed) != MANIFEST_ROLES:
        raise ValueError("manifest grounding requires the exact reviewed obligation")
    for roles in item["manifest_test_controls"].values():
        for role, entry in roles.items():
            if not isinstance(reviewed[role], list) or entry["test_case_id"] not in reviewed[role]:
                raise ValueError("manifest grounding case lacks the reviewed obligation role")


def require_pending_manifest_controls(item: dict, entries: object, obligation_bindings: object) -> None:
    if (PurePosixPath(item["path"]).name == "package.json"
            and item["operation"] in {"added", "modified"}
            and manifest_control_entries(item) is None):
        raise ValueError("package.json needs explicit reviewed manifest controls")
    require_reviewed_manifest_controls(item, entries, obligation_bindings)


def verified_reached_cases(root: Path, item: dict, entries: object,
                           observed: dict, statuses: dict, *,
                           runner_inventory: dict | None = None) -> dict[str, str]:
    """Confirm one reviewed decision and every required replacement path."""
    canonical_path(item["path"])
    if item.get("decision") in {"not-testable", "blocked", "not-testable/blocked"}:
        raise ValueError("a blocked or not-testable decision cannot acquire passed execution")
    expected = expected_test_paths(item)
    if not isinstance(expected, list) or not expected:
        raise ValueError("deleted test requires explicit replacement test paths")
    expected = {canonical_path(value) for value in expected}
    if not isinstance(entries, list) or not entries:
        raise ValueError("pending test decision lacks reviewed case bindings")
    cases, covered_paths = {}, set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"case", "test_case_id"}:
            raise ValueError("invalid reviewed grounding case binding")
        case, identity = entry["case"], entry["test_case_id"]
        if runner_inventory is not None and isinstance(identity, str) and identity in runner_inventory:
            from runner_grounding_execution import require_runner_binding
            row = require_runner_binding(runner_inventory, case=case, test_case_id=identity,
                                         expected_paths=expected)
            test_path, actual_identity = row["path"], row["id"]
            if case in cases:
                raise ValueError("duplicate reviewed runner case binding")
        else:
            test_path, actual_identity = junit_identity(case)
            if (test_path not in expected or identity != actual_identity or case in cases
                    or observed.get(case) != "PASSED" or statuses.get(identity) != "passed"):
                raise ValueError("grounding binding is absent, ambiguous, skipped, nonpassing or mismatched")
        source = root / test_path
        if source.is_symlink() or not source.is_file() or source.resolve() != root.resolve() / test_path:
            raise ValueError("reviewed reached test path is missing or unsafe")
        cases[case] = actual_identity
        covered_paths.add(test_path)
    if covered_paths != expected:
        raise ValueError("grounding binding does not reach every replacement test path")
    return dict(sorted(cases.items()))


def bind_grounding_execution(root: Path, out: Path, report: dict,
                             bindings: object, head: str, index: dict, *,
                             authenticated_runner_context: dict | None = None,
                             obligation_bindings: object = None,
                             write: bool = True, selection=None) -> dict:
    """Fill only explicitly requested execution facts after source verification.

    The optional runner context is supplied by a trusted caller, never by the
    reviewed manifest. The receipt and all original reports are revalidated
    against that context before any decision can acquire passing evidence.
    """
    prefix = execution_prefix(selection)
    bound = copy.deepcopy(report)
    pending = [item for item in bound.get("test_decisions", [])
               if item.get("verification") == {"status": "unknown", "reason": PENDING_REASON}]
    if not pending and bindings in (None, {}):
        return bound  # Preserve attested reports and unrelated UNKNOWN decisions.
    if (not isinstance(bindings, dict) or set(bindings) != {item["path"] for item in pending}
            or len(pending) != len(bindings)):
        raise ValueError("reviewed grounding bindings must cover exactly the pending test decisions")
    execution, log, source_markers = execution_sources(out, head, index)
    statuses = {item["id"]: item["status"] for item in index["tests"]}
    observed = {}
    for line in log.decode("utf-8").splitlines():
        match = RESULT_LINE.fullmatch(line)
        if match:
            case, status = match.group("case", "status")
            if case in observed:
                raise ValueError("ambiguous repeated pytest case in execution log")
            observed[case] = status
    runner_inventory = None
    if authenticated_runner_context is not None:
        from build_test_candidate_index import collect_original_pytest_lane, extend_runner_index
        from runner_grounding_execution import load_runner_execution

        runner_inventory, runner_markers = load_runner_execution(
            root, out, head, authenticated_runner_context)
        junit = out / "pytest-exact-head.xml"
        legacy = collect_original_pytest_lane(root, junit, head, authenticated_runner_context)
        if extend_runner_index(legacy, runner_inventory, authenticated_runner_context) != index:
            raise ValueError("grounding requires the reconstructed original runner index")
        source_markers += runner_markers
    elif index.get("schema_version") == 2:
        raise ValueError("runner grounding requires externally authenticated collection context")
    for item in pending:
        require_pending_manifest_controls(item, bindings[item["path"]], obligation_bindings)
    reached = {item["path"]: verified_reached_cases(
        root, item, bindings[item["path"]], observed, statuses,
        runner_inventory=runner_inventory) for item in pending}
    cases = {case: identity for values in reached.values() for case, identity in values.items()}
    raw = (f"HEAD: {head}\nCOMMAND: {execution['command']}\nEXIT_CODE: 0\n" + source_markers
           + "".join(f"REACHED: {case}\nJUNIT: {cases[case]}\nRESULT: PASSED\n"
                     for case in sorted(cases))).encode()
    proof_hash = sha256(raw)
    relative = f"{prefix}ground-tests-{head[:12]}-{proof_hash[:16]}.log"
    destinations = {execution_path(root, relative, selection=selection), execution_path(out, relative, selection=selection)}
    for destination in destinations:
        if destination.exists() and (not destination.is_file() or destination.read_bytes() != raw):
            raise ValueError("grounding proof destination already contains different evidence")
    # Validate all mappings and destinations before writing any proof or status.
    if write:
        for destination in destinations:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(raw)
    for item in pending:
        item["verification"] = {
            "status": "passed", "command": execution["command"], "exit_code": 0,
            "subject_sha": head, "reached_tests": list(reached[item["path"]]),
            "evidence_path": relative, "evidence_sha256": proof_hash,
        }
    return bound


def grounding_result_paths(root: Path, out: Path, report: dict, *, selection=None) -> list[str]:
    """Authorize only already validated execution proofs with identical copies."""
    prefix = execution_prefix(selection)
    paths = set()
    for item in report.get("test_decisions", []):
        proof = item.get("verification") or {}
        if proof.get("status") != "passed":
            continue
        relative = proof.get("evidence_path")
        if not isinstance(relative, str) or not relative.startswith(prefix):
            if selection is not None:
                raise ValueError("scoped grounding proof is outside selected execution prefix")
            continue  # Existing attested evidence outside this producer keeps its contract.
        source = execution_path(root, relative, selection=selection)
        artifact = execution_path(out, relative, selection=selection)
        if not source.is_file() or not artifact.is_file():
            raise ValueError("grounding execution proof is missing from checkout or artifact")
        raw = source.read_bytes()
        if artifact.read_bytes() != raw or sha256(raw) != proof.get("evidence_sha256"):
            raise ValueError("grounding execution proof digest differs between checkout and artifact")
        paths.add(relative)
    return sorted(paths)
