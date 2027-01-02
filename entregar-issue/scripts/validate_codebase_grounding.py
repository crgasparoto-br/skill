#!/usr/bin/env python3
"""Validate codebase-grounding.json against the exact Git contents of the candidate.

Exit codes: 0 READY, 2 BLOCK, 3 UNKNOWN (no usable checkout; never an approval).
"""
from __future__ import annotations

import argparse
import configparser
import hashlib
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

from plan_execution import (
    CODE_SUFFIXES,
    is_generated_path,
    is_test_path,
    pytest_discovery_configs,
)
from schema_validation import validate_against_schema

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "schemas" / "codebase-grounding.schema.json"


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repo), *args], check=False, capture_output=True, text=True)


def diff_fields(
    repo: Path, base: str, head: str, errors: list[str], *options: str,
) -> list[str]:
    """Read Git's binary path protocol; never interpret its display quoting."""
    result = subprocess.run(
        ["git", "-C", str(repo), "diff", *options, "--no-ext-diff", "-z", base, head, "--"],
        check=False, capture_output=True,
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        errors.append(f"cannot inspect Git diff {base}..{head}: {detail}")
        return []
    if not result.stdout:
        return []
    if not result.stdout.endswith(b"\0"):
        errors.append("Git diff did not return complete NUL-delimited fields")
        return []
    try:
        fields = result.stdout[:-1].decode("utf-8").split("\0")
    except UnicodeDecodeError:
        errors.append("Git diff contains a path that is not valid UTF-8")
        return []
    if any(not field or any(ord(char) < 32 or ord(char) == 127 for char in field) for field in fields):
        errors.append("Git diff contains an empty field or a path with unsupported control characters")
        return []
    if any("\\" in field for field in fields):
        errors.append("Git diff contains a path with unsupported literal backslash")
        return []
    return fields


def diff_name_status(
    repo: Path, base: str, head: str, errors: list[str],
) -> list[tuple[str, str, str | None]]:
    fields = diff_fields(repo, base, head, errors, "--name-status", "--find-renames")
    records = []
    offset = 0
    while offset < len(fields):
        status = fields[offset]
        arity = 2 if status.startswith(("R", "C")) else 1
        if (not re.fullmatch(r"(?:[ADTUXB]|M[0-9]{0,3}|[RC][0-9]{1,3})", status)
                or (len(status) > 1 and int(status[1:]) > 100)
                or offset + arity >= len(fields)):
            errors.append("Git diff returned an invalid or incomplete name-status record")
            return []
        previous = fields[offset + 1] if arity == 2 else None
        records.append((status, fields[offset + arity], previous))
        offset += arity + 1
    return records


def read_at(repo: Path, sha: str, path: str) -> str | None:
    result = git(repo, "show", f"{sha}:{path}")
    return result.stdout if result.returncode == 0 else None


def mentions(text: str, token: str, *, package: bool = False) -> bool:
    """Whole-token match, so a prefix of a longer name is not accepted as proof."""
    boundary = "A-Za-z0-9_-" if package else "A-Za-z0-9_"
    return re.search(rf"(?<![{boundary}]){re.escape(token)}(?![{boundary}])", text) is not None


def requires_search_record(
    path: str, pytest_configs: dict[str, tuple[str, ...]],
) -> bool:
    return (path.lower().endswith(CODE_SUFFIXES)
            and not is_test_path(path, pytest_configs=pytest_configs)
            and not is_generated_path(path))


MODULE_FIELDS = frozenset(('type', 'main', 'module', 'exports', 'imports', 'browser', 'sideEffects'))
TOOLCHAIN_FIELDS = ('packageManager', 'engines', 'devEngines', 'types', 'typings', 'typesVersions',
                    'jest', 'vitest', 'cypress', 'playwright')
RUNNER_DEPENDENCIES = ('pytest', 'jest', 'vitest', 'cypress', 'playwright', 'mocha', 'chai')


def package_manifest_aspects(raw: str | None) -> dict | None:
    """Use one material projection for discovery and the required reviewed roles."""
    if raw is None:
        return None
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get('scripts', {}), dict):
        raise ValueError("invalid package.json object or scripts")
    toolchain = {key: data[key] for key in TOOLCHAIN_FIELDS if key in data}
    scripts = {key: value for key, value in data.get('scripts', {}).items()
               if key.lower().startswith(('test', 'spec', 'e2e', 'cypress', 'playwright'))}
    if scripts:
        toolchain['scripts'] = scripts
    for section in ('dependencies', 'devDependencies', 'peerDependencies', 'optionalDependencies'):
        deps = data.get(section, {})
        if not isinstance(deps, dict):
            raise ValueError("invalid package.json dependency section")
        relevant = {key: value for key, value in deps.items()
                    if key.lower() in {'typescript', 'ts-node', 'tsx'}
                    or any(term in key.lower() for term in RUNNER_DEPENDENCIES)}
        if relevant:
            toolchain[section] = relevant
    return {'module-semantics': {key: data[key] for key in MODULE_FIELDS if key in data},
            'toolchain': toolchain}


def runner_manifest_affects_tests(repo: Path, base: str, head: str, path: str) -> bool:
    """Treat test runner manifest edits as tests only for test-relevant changes.

    Unparseable manifests stay conservative: the caller must investigate.
    """
    name = Path(path).name.lower()
    if name not in {'package.json', 'pyproject.toml'}:
        return True

    def relevant(sha: str) -> Any:
        raw = read_at(repo, sha, path)
        if name == 'package.json':
            return package_manifest_aspects(raw)
        if raw is None:
            return None
        data = tomllib.loads(raw)
        tool = data.get('tool', {})
        return {
            'pytest': tool.get('pytest') if isinstance(tool, dict) else tool,
            'test_groups': {key: value for key, value in data.get('dependency-groups', {}).items()
                            if key in {'test', 'tests', 'dev'}}
                           if isinstance(data.get('dependency-groups'), dict) else {},
        }

    try:
        return relevant(base) != relevant(head)
    except (ValueError, TypeError, AttributeError):
        return True


def load_pytest_configs(
    repo: Path, sha: str, paths: list[str], unknown: list[str],
) -> dict[str, tuple[str, ...]]:
    try:
        return pytest_discovery_configs(paths, lambda path: read_at(repo, sha, path))
    except (ValueError, TypeError, configparser.Error) as exc:
        unknown.append(f'GROUND-TEST-001: runner discovery UNKNOWN at {sha}: {exc}')
        return {}


def check_creations(report: dict[str, Any], repo: Path, base: str, head: str, errors: list[str],
                    pytest_configs: dict[str, tuple[str, ...]]) -> None:
    added_paths = diff_fields(repo, base, head, errors, "--name-only", "--diff-filter=A")
    recorded = {item["path"]: item for item in report["creations"]}
    for path in sorted(path for path in added_paths if requires_search_record(path, pytest_configs)):
        if path not in recorded:
            errors.append(f"GROUND-REUSE-001: added code file without search record: {path}")
        elif recorded[path]["decision"] != "create":
            errors.append(f"GROUND-REUSE-001: {path} was added but decision is {recorded[path]['decision']}")
    for item in report["creations"]:
        for candidate in item["search"]["candidates"]:
            if read_at(repo, head, candidate["path"]) is None:
                errors.append(f"GROUND-REUSE-001: candidate does not exist at head: {candidate['path']}")


def changed_tests(
    repo: Path, base: str, head: str, errors: list[str],
    diff: list[tuple[str, str, str | None]], base_configs: dict[str, tuple[str, ...]],
    head_configs: dict[str, tuple[str, ...]],
) -> dict[str, tuple[str, str | None]]:
    """Git name-status covers additions, modifications, deletions and detected renames."""
    changes: dict[str, tuple[str, str | None]] = {}
    for status_code, path, previous in diff:
        status = status_code[0]
        if not (is_test_path(path, pytest_configs=head_configs)
                or is_test_path(path, pytest_configs=base_configs)
                or (previous and (is_test_path(previous, pytest_configs=base_configs)
                                  or is_test_path(previous, pytest_configs=head_configs)))):
            continue
        if (Path(path).name.lower() in {'package.json', 'pyproject.toml'}
                and not runner_manifest_affects_tests(repo, base, head, path)):
            continue
        operation = {"A": "added", "M": "modified", "D": "deleted", "R": "renamed", "C": "renamed"}.get(status)
        if operation is None:
            errors.append(f"unhandled test diff operation {status_code} for {path}")
            continue
        changes[path] = (operation, previous)
    return changes


def check_deleted_test_decision(
    item: dict[str, Any], repo: Path, base: str, head: str,
    path: str, errors: list[str], pytest_configs: dict[str, tuple[str, ...]],
) -> None:
    if read_at(repo, base, path) is None:
        errors.append(f"GROUND-TEST-001: deleted test absent at base: {path}")
    if not item.get("coverage_before") or not item.get("coverage_after"):
        errors.append(f"GROUND-TEST-001: deletion requires before/after controls: {path}")
    if item["disposition"] not in {"refactor/consolidate", "remove-candidate"}:
        errors.append(f"GROUND-TEST-001: deletion requires reasoned removal disposition: {path}")
    if item["verification"]["status"] != "passed":
        errors.append(f"GROUND-TEST-001: deletion lacks passed replacement control: {path}")
    before, after = set(item.get("coverage_before") or []), set(item.get("coverage_after") or [])
    if before - after:
        errors.append(f"GROUND-TEST-001: deleted test loses documented control IDs: {path}")
    replacements = item.get("replacement_tests") or []
    if not replacements:
        errors.append(f"GROUND-TEST-001: deletion has no surviving replacement test: {path}")
    for replacement in replacements:
        if replacement == path or not is_test_path(replacement, pytest_configs=pytest_configs) or read_at(repo, head, replacement) is None:
            errors.append(f"GROUND-TEST-001: replacement not found as test at head: {replacement}")
    command = item["verification"].get("command") or ""
    if path in command and not any(replacement in command for replacement in replacements):
        errors.append(f"GROUND-TEST-001: command targets only deleted test: {path}")


def check_passed_test_evidence(
    item: dict[str, Any], repo: Path, head: str, errors: list[str], *, selection=None,
) -> None:
    """Verify formal execution identity; only independent audit proves runner provenance."""
    proof = item["verification"]
    if proof["status"] != "passed":
        return
    path = item["path"]
    if proof.get("subject_sha") != head:
        errors.append(f"GROUND-TEST-001: execution not bound to head: {path}")
    command = proof.get("command") or ""
    reached = proof.get("reached_tests") or []
    from bind_grounding_execution import expected_test_paths, manifest_control_entries
    try:
        expected = expected_test_paths(item) or []
        manifest_controls = manifest_control_entries(item)
        if (Path(path).name == "package.json" and item["operation"] in {"added", "modified"}
                and manifest_controls is None):
            raise ValueError("package.json needs explicit reviewed manifest controls")
        if manifest_controls is not None and set(reached) != set(manifest_controls):
            raise ValueError("manifest grounding must reach exactly the reviewed cases")
    except ValueError as exc:
        errors.append(f"GROUND-TEST-001: {exc}: {path}")
        return
    for test_path in expected:
        if not any(case == test_path or case.startswith(test_path + "::") for case in reached):
            detail = ("replacement tests not recorded as reached"
                      if item["operation"] == "deleted" else "changed test not recorded as reached")
            errors.append(f"GROUND-TEST-001: {detail}: {path}")
    if not reached:
        errors.append(f"GROUND-TEST-001: passed test has no reached cases: {path}")
    proof_path = proof.get("evidence_path")
    proof_sha = proof.get("evidence_sha256")
    if not proof_path or not proof_sha:
        errors.append(f"GROUND-TEST-001: execution lacks raw hashed evidence: {path}")
        return
    if selection is not None:
        from bind_grounding_execution import execution_path
        try:
            location = execution_path(repo, proof_path, selection=selection)
        except ValueError as exc:
            errors.append(f"GROUND-TEST-001: {exc}: {path}")
            return
    else:
        location = (repo / proof_path).resolve()
    if not location.is_relative_to(repo.resolve()) or not location.is_file():
        errors.append(f"GROUND-TEST-001: execution evidence file unavailable: {path}")
        return
    raw = location.read_bytes()
    if hashlib.sha256(raw).hexdigest() != proof_sha:
        errors.append(f"GROUND-TEST-001: evidence hash mismatch: {path}")
        return
    markers = [f"HEAD: {head}", f"COMMAND: {command}", "EXIT_CODE: 0"]
    markers.extend(f"REACHED: {case}" for case in reached)
    lines = raw.splitlines()
    if not all(marker.encode("utf-8") in lines for marker in markers):
        errors.append(f"GROUND-TEST-001: raw evidence missing exact head/command/exit/reach: {path}")



def check_existing_test_decision(
    item: dict[str, Any], repo: Path, base: str, operation: str, path: str,
    errors: list[str], unknown: list[str],
    base_configs: dict[str, tuple[str, ...]],
) -> None:
    """Check that claimed existing coverage/extension was discoverable before the change."""
    decision = item["decision"]
    if decision == "extend-existing":
        # An unavailable search can remain UNKNOWN; only a passed extension
        # claims that an identifiable pre-existing test has been extended.
        if operation not in {"added", "modified"} or item["verification"]["status"] != "passed":
            return
    elif decision != "covered-by-existing":
        return
    candidates = item["search"]["candidates"]
    if operation in {"added", "modified"} and not candidates:
        errors.append(f"GROUND-TEST-001: {decision} lacks an identified existing test: {path}")
    if operation == "added" and decision == "covered-by-existing":
        errors.append(f"GROUND-TEST-001: added test cannot be classified covered-by-existing: {path}")
        return
    if operation not in {"added", "modified"}:
        return
    for candidate in candidates:
        existing = candidate["path"]
        if read_at(repo, base, existing) is None:
            errors.append(f"GROUND-TEST-001: {decision} candidate absent at base: {existing}")
        elif not is_test_path(existing, pytest_configs=base_configs):
            # A HEAD-only runner setting cannot prove that the candidate was
            # discoverable before the change. Preserve UNKNOWN rather than
            # backdating coverage from the candidate's new configuration.
            unknown.append(
                f"GROUND-TEST-001: candidate test discovery UNKNOWN at base for {existing}; "
                f"verify base runner discovery before claiming coverage of {path}"
            )


def check_manifest_controls(item: dict, repo: Path, base: str, head: str, errors: list[str]) -> None:
    from bind_grounding_execution import expected_test_paths, manifest_control_entries
    path = item["path"]
    try:
        controls = manifest_control_entries(item)
        if controls is None:
            return
        before = package_manifest_aspects(read_at(repo, base, path))
        after = package_manifest_aspects(read_at(repo, head, path))
        if after is None:
            raise ValueError("manifest controls require valid package.json objects")
        required = {aspect for aspect, value in after.items()
                    if value != (before or {}).get(aspect, {})}
        if before is None and not required:
            required = {"toolchain"}  # A new package still needs explicit reviewed setup.
        if not required or set(item["manifest_test_controls"]) != required:
            raise ValueError("manifest controls do not distinguish changed module semantics and toolchain metadata")
        for test_path in expected_test_paths(item):
            # A genuine case is further verified through original execution sources, not this name check.
            tree = git(repo, "ls-tree", head, "--", test_path)
            if tree.returncode or not tree.stdout.startswith(("100644 blob ", "100755 blob ")):
                raise ValueError("manifest executable source is not a regular tracked blob at material HEAD")
            if read_at(repo, head, test_path) is None:
                raise ValueError("manifest executable source absent at material HEAD")
    except (ValueError, TypeError) as exc:
        errors.append(f"GROUND-TEST-001: {exc}: {path}")


def check_test_decisions(
    report: dict[str, Any], repo: Path, base: str, head: str,
    errors: list[str], unknown: list[str],
) -> None:
    diff = diff_name_status(repo, base, head, errors)
    changed_paths = sorted({path for _, target, previous in diff for path in (target, previous) if path})
    base_configs = load_pytest_configs(repo, base, changed_paths, unknown)
    head_configs = load_pytest_configs(repo, head, changed_paths, unknown)
    changes = changed_tests(repo, base, head, errors, diff, base_configs, head_configs)
    if not changes:
        if report.get("test_decisions"):
            errors.append("GROUND-TEST-001: test_decisions without test changes in issue-local diff")
        return
    if report["schema_version"] == 1:
        errors.append("GROUND-TEST-001: test diff needs schema_version 2 and test_decisions; legacy v1 accepted only without test changes")
        return
    records: dict[str, list[dict[str, Any]]] = {}
    for item in report["test_decisions"]:
        records.setdefault(item["path"], []).append(item)
    for path, (operation, previous) in changes.items():
        if path not in records:
            errors.append(f"GROUND-TEST-001: test diff lacks decision: {path}")
        for item in records.get(path, []):
            if item["operation"] != operation or item.get("prior_path") != previous:
                errors.append(f"GROUND-TEST-001: test operation/prior_path mismatch: {path}")
            if operation == "deleted":
                check_deleted_test_decision(item, repo, base, head, path, errors, head_configs)
            elif read_at(repo, head, path) is None:
                errors.append(f"GROUND-TEST-001: test absent at head: {path}")
            if previous and read_at(repo, base, previous) is None:
                errors.append(f"GROUND-TEST-001: renamed source absent at base: {previous}")
            for candidate in item["search"]["candidates"]:
                if read_at(repo, head, candidate["path"]) is None and read_at(repo, base, candidate["path"]) is None:
                    errors.append(f"GROUND-TEST-001: candidate absent in both revisions: {candidate['path']}")
            check_existing_test_decision(
                item, repo, base, operation, path, errors, unknown,
                base_configs,
            )
            check = item["verification"]
            if check["status"] == "passed" and (not check.get("command") or check.get("exit_code") != 0):
                errors.append(f"GROUND-TEST-001: passed check lacks command/exit_code=0: {path}")
            check_manifest_controls(item, repo, base, head, errors)
            check_passed_test_evidence(item, repo, head, errors)
            if check["status"] != "passed":
                if not check.get("reason"):
                    errors.append(f"GROUND-TEST-001: {check['status']} lacks reason: {path}")
                else:
                    unknown.append(f"GROUND-TEST-001: {path} {check['status']}: {check['reason']}")
            if item["decision"] == "not-testable/blocked" and check["status"] == "passed":
                errors.append(f"GROUND-TEST-001: blocked scenario cannot claim passed: {path}")
            if item["decision"] == "not-testable/blocked" and not check.get("reason"):
                errors.append(f"GROUND-TEST-001: blocked scenario needs alternative/limitation: {path}")
    for path in records.keys() - changes.keys():
        errors.append(f"GROUND-TEST-001: decision path not changed in test diff: {path}")


def check_references(report: dict[str, Any], repo: Path, head: str, errors: list[str]) -> None:
    for item in report["references"]:
        symbol = item["symbol"]
        consumer = read_at(repo, head, item["used_in"])
        if consumer is None:
            errors.append(f"GROUND-EXIST-001: consumer does not exist at head: {item['used_in']}")
        elif not mentions(consumer, symbol):
            errors.append(f"GROUND-EXIST-001: {item['used_in']} does not reference {symbol}")
        if item["kind"] == "local":
            where = item["defined_at"]
            source = read_at(repo, head, where["path"])
            lines = source.splitlines() if source is not None else []
            if source is None:
                errors.append(f"GROUND-EXIST-001: definition file does not exist at head: {where['path']}")
            elif where["line"] > len(lines) or not mentions(lines[where["line"] - 1], symbol):
                errors.append(f"GROUND-EXIST-001: {symbol} is not defined at {where['path']}:{where['line']}")
        else:
            manifest = item["manifest"]
            source = read_at(repo, head, manifest["path"])
            if source is None:
                errors.append(f"GROUND-EXIST-001: manifest does not exist at head: {manifest['path']}")
            elif not mentions(source, manifest["name"], package=True):
                errors.append(f"GROUND-EXIST-001: {manifest['name']} is not declared in {manifest['path']}")


def check_replacements(report: dict[str, Any], repo: Path, head: str, errors: list[str]) -> None:
    for item in report["replacements"]:
        old = read_at(repo, head, item["old_path"])
        symbol = item.get("old_symbol")
        if item["disposition"] == "removed":
            if old is not None and (symbol is None or mentions(old, symbol)):
                errors.append(f"GROUND-DEAD-001: declared removed but still present: {item['old_path']} {symbol or ''}".rstrip())
            continue
        consumer = read_at(repo, head, item["consumer"])
        if old is None or not mentions(old, symbol):
            errors.append(f"GROUND-DEAD-001: declared kept but absent at head: {item['old_path']} {symbol}")
        if consumer is None or not mentions(consumer, symbol) or item["consumer"] == item["old_path"]:
            errors.append(f"GROUND-DEAD-001: kept symbol has no real consumer: {symbol} in {item['consumer']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--report", required=True)
    parser.add_argument("--base-sha", required=True)
    parser.add_argument("--head-sha", required=True)
    args = parser.parse_args()
    repo = Path(args.repo).resolve()

    for sha in (args.base_sha, args.head_sha):
        if git(repo, "cat-file", "-e", f"{sha}^{{commit}}").returncode != 0:
            print(f"UNKNOWN: commit {sha} is not available in checkout {repo}")
            return 3
    try:
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"BLOCK: invalid codebase-grounding report: {exc}")
        return 2

    errors: list[str] = []
    unknown: list[str] = []
    validate_against_schema(report, SCHEMA, "codebase-grounding", errors)
    if not errors:
        if report["subject_sha"] != args.head_sha:
            errors.append("codebase-grounding evidence is stale for material head")
        if report["base_sha"] != args.base_sha:
            errors.append("codebase-grounding base does not match work item start")
        discovery_paths = diff_fields(repo, args.base_sha, args.head_sha, errors, "--name-only")
        head_configs = load_pytest_configs(repo, args.head_sha, discovery_paths, unknown)
        check_creations(report, repo, args.base_sha, args.head_sha, errors, head_configs)
        check_test_decisions(report, repo, args.base_sha, args.head_sha, errors, unknown)
        check_references(report, repo, args.head_sha, errors)
        check_replacements(report, repo, args.head_sha, errors)
    if errors:
        for error in errors:
            print(f"BLOCK: {error}")
        return 2
    if unknown:
        for item in unknown:
            print(f"UNKNOWN: {item}")
        return 3
    print(f"READY: codebase grounding verified at {args.head_sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
