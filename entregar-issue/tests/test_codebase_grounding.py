from __future__ import annotations

import copy
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "validate_codebase_grounding.py"


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        capture_output=True, text=True, check=True,
    )
    return result.stdout.strip()


def write(repo: Path, path: str, text: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def passed_verification(repo: Path, head: str, test_path: str) -> dict:
    command = f"python -m pytest -q {test_path}"
    check = subprocess.run([sys.executable, "-m", "pytest", "-q", test_path],
                           cwd=repo, capture_output=True, text=True, check=False)
    assert check.returncode == 0, check.stdout + check.stderr
    proof = (f"HEAD: {head}\nCOMMAND: {command}\nEXIT_CODE: 0\n"
             f"REACHED: {test_path}\n" + check.stdout + check.stderr)
    write(repo, "verification.log", proof)
    return {"status": "passed", "command": command, "exit_code": 0,
            "subject_sha": head, "reached_tests": [test_path],
            "evidence_path": "verification.log",
            "evidence_sha256": hashlib.sha256(proof.encode()).hexdigest()}


@pytest.fixture(scope="module")
def candidate_template(tmp_path_factory: pytest.TempPathFactory) -> dict:
    # Reuse only the synthetic setup, with its real proof on this exact HEAD.
    return build_candidate(tmp_path_factory.mktemp("grounding-template"))


def copy_candidate(template: dict, tmp_path: Path) -> dict:
    repo = tmp_path / "repo"
    shutil.copytree(template["repo"], repo, ignore=shutil.ignore_patterns(".pytest_cache", "__pycache__", "*.pyc"))
    copied = copy.deepcopy(template)
    copied.update(repo=repo, tmp=tmp_path)
    return copied


@pytest.fixture()
def candidate(tmp_path: Path, candidate_template: dict) -> dict:
    return copy_candidate(candidate_template, tmp_path)


def build_candidate(tmp_path: Path, *, trusted_session_policy: bytes | None = None) -> dict:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    write(repo, "src/money.py", "def format_money(value):\n    return f'{value:.2f}'\n")
    write(repo, "src/legacy_report.py", "def old_total(rows):\n    return sum(rows)\n")
    write(repo, "requirements.txt", "requests>=2\n")
    write(repo, ".gitignore", "__pycache__/\n.pytest_cache/\n*.pyc\nverification.log\n")
    git(repo, "add", "-A")
    if trusted_session_policy is not None:
        policy = repo / ".github/session-review-policy.json"
        policy.parent.mkdir()
        policy.write_bytes(trusted_session_policy)
        git(repo, "add", "--", ".github/session-review-policy.json")
    git(repo, "commit", "-q", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "src/report.py", "import requests\nfrom money import format_money\n\n\ndef total(rows):\n    return format_money(sum(rows))\n")
    write(repo, "tests/test_report.py",
          "import sys, types\nfrom pathlib import Path\n"
          "sys.modules.setdefault('requests', types.ModuleType('requests'))\n"
          "sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))\n"
          "from report import total\n\ndef test_formatted_total():\n"
          "    assert total([1, 2]) == '3.00'\n")
    git(repo, "rm", "-q", "src/legacy_report.py")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "candidate")
    head = git(repo, "rev-parse", "HEAD")
    check = {"command": "pytest tests/test_report.py", "exit_code": 0}
    report = {
        "schema_version": 2,
        "subject_sha": head,
        "base_sha": base,
        "creations": [{
            "path": "src/report.py",
            "kind": "file",
            "search": {
                "queries": ["rg -n 'def .*total' src", "rg -n report src"],
                "scope": "src/",
                "candidates": [{"path": "src/money.py", "reason_not_reused": "formata valor; nao agrega linhas"}],
            },
            "decision": "create",
            "justification": "substitui legacy_report.py usando o formatador existente",
        }],
        "references": [
            {"symbol": "format_money", "kind": "local", "used_in": "src/report.py",
             "defined_at": {"path": "src/money.py", "line": 1}, "verified_by": check},
            {"symbol": "requests", "kind": "dependency", "used_in": "src/report.py",
             "manifest": {"path": "requirements.txt", "name": "requests"}, "verified_by": check},
        ],
        "replacements": [{"old_path": "src/legacy_report.py", "old_symbol": "old_total", "disposition": "removed"}],
        "test_decisions": [{
            "path": "tests/test_report.py", "operation": "added",
            "scenario": "formatacao de somatorio", "requirement": "somatorio formatado",
            "search": {"queries": ["rg -n total tests"], "scope": "tests/",
                       "runner": "pytest", "candidates": []},
            "decision": "new-test-required", "justification": "novo comportamento agregado sem cenario previo",
            "disposition": "keep",
            "verification": passed_verification(repo, head, "tests/test_report.py"),
        }],
    }
    return {"repo": repo, "base": base, "head": head, "report": report, "tmp": tmp_path}


def run(candidate: dict, report: dict | None = None, head: str | None = None):
    path = candidate["tmp"] / "codebase-grounding.json"
    path.write_text(json.dumps(candidate["report"] if report is None else report), encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", str(candidate["repo"]), "--report", str(path),
         "--base-sha", candidate["base"], "--head-sha", head or candidate["head"]],
        check=False, capture_output=True, text=True,
    )


def mutated(candidate: dict, change) -> dict:
    report = copy.deepcopy(candidate["report"])
    change(report)
    return report


def test_grounded_candidate_is_ready(candidate):
    result = run(candidate)
    assert result.returncode == 0, result.stdout
    assert result.stdout.startswith("READY")


def test_candidate_copies_isolate_git_proof_and_report(candidate_template, tmp_path):
    first = copy_candidate(candidate_template, tmp_path / "first")
    sibling = copy_candidate(candidate_template, tmp_path / "sibling")
    expected_report = copy.deepcopy(candidate_template["report"])
    original_log = (candidate_template["repo"] / "verification.log").read_bytes()
    identity = git(candidate_template["repo"], "rev-parse", "HEAD", "HEAD^", "HEAD^{tree}")
    git(first["repo"], "commit", "--allow-empty", "-q", "-m", "isolated mutation")
    changed_head = git(first["repo"], "rev-parse", "HEAD")
    assert changed_head != first["head"]
    assert git(first["repo"], "rev-parse", "HEAD^{tree}") == identity.splitlines()[2]
    stale = run(first, head=changed_head)
    assert stale.returncode == 2 and "stale for material head" in stale.stdout
    write(first["repo"], "verification.log", "isolated mutation\n")
    first["report"]["test_decisions"][0]["verification"]["reached_tests"].clear()
    late = copy_candidate(candidate_template, tmp_path / "late")
    assert len({item["repo"] for item in (first, sibling, late, candidate_template)}) == 4
    for witness in (candidate_template, sibling, late):
        assert git(witness["repo"], "rev-parse", "HEAD", "HEAD^", "HEAD^{tree}") == identity
        assert (witness["repo"] / "verification.log").read_bytes() == original_log
        assert witness["report"] == expected_report
        assert not (first["repo"] / "verification.log").samefile(witness["repo"] / "verification.log")
    verification = expected_report["test_decisions"][0]["verification"]
    assert verification["subject_sha"] == identity.splitlines()[0]
    assert verification["evidence_sha256"] == hashlib.sha256(original_log).hexdigest()
    for witness in (sibling, late):
        ready = run(witness)
        assert ready.returncode == 0 and ready.stdout.startswith("READY")


def test_added_code_file_without_search_record_blocks(candidate):
    result = run(candidate, mutated(candidate, lambda r: r["creations"].clear()))
    assert result.returncode == 2
    assert "added code file without search record: src/report.py" in result.stdout
    assert "tests/test_report.py" not in result.stdout


def test_invented_candidate_blocks(candidate):
    def change(report):
        report["creations"][0]["search"]["candidates"][0]["path"] = "src/totals.py"
    result = run(candidate, mutated(candidate, change))
    assert result.returncode == 2
    assert "candidate does not exist at head: src/totals.py" in result.stdout


def test_hallucinated_local_symbol_blocks(candidate):
    def change(report):
        report["references"][0]["defined_at"]["line"] = 2
    result = run(candidate, mutated(candidate, change))
    assert result.returncode == 2
    assert "format_money is not defined at src/money.py:2" in result.stdout


def test_symbol_not_used_by_declared_consumer_blocks(candidate):
    def change(report):
        report["references"][0]["used_in"] = "requirements.txt"
    result = run(candidate, mutated(candidate, change))
    assert result.returncode == 2
    assert "requirements.txt does not reference format_money" in result.stdout


def test_undeclared_dependency_blocks(candidate):
    def change(report):
        report["references"][1]["manifest"]["name"] = "httpx"
    result = run(candidate, mutated(candidate, change))
    assert result.returncode == 2
    assert "httpx is not declared in requirements.txt" in result.stdout


def test_name_prefix_is_not_proof_of_existence(candidate):
    def dependency(report):
        report["references"][1]["manifest"]["name"] = "request"
    def symbol(report):
        report["references"][0]["symbol"] = "format_mone"
    for change in (dependency, symbol):
        assert run(candidate, mutated(candidate, change)).returncode == 2


def test_replacement_declared_removed_but_present_blocks(candidate):
    def change(report):
        report["replacements"][0] = {"old_path": "src/money.py", "old_symbol": "format_money", "disposition": "removed"}
    result = run(candidate, mutated(candidate, change))
    assert result.returncode == 2
    assert "declared removed but still present: src/money.py format_money" in result.stdout


def test_kept_symbol_requires_real_consumer(candidate):
    def keep(consumer):
        def change(report):
            report["replacements"][0] = {"old_path": "src/money.py", "old_symbol": "format_money",
                                         "disposition": "kept", "consumer": consumer}
        return change
    assert run(candidate, mutated(candidate, keep("src/report.py"))).returncode == 0
    for consumer in ("src/money.py", "requirements.txt"):
        result = run(candidate, mutated(candidate, keep(consumer)))
        assert result.returncode == 2
        assert "kept symbol has no real consumer" in result.stdout


def test_stale_subject_sha_blocks(candidate):
    result = run(candidate, mutated(candidate, lambda r: r.update(subject_sha=candidate["base"])))
    assert result.returncode == 2
    assert "stale for material head" in result.stdout


def test_unverified_reference_is_schema_violation(candidate):
    def change(report):
        report["references"][0]["verified_by"]["exit_code"] = 1
    result = run(candidate, mutated(candidate, change))
    assert result.returncode == 2
    assert "schema violation" in result.stdout


def test_missing_commit_is_unknown_not_approval(candidate):
    result = run(candidate, head="0" * 40)
    assert result.returncode == 3
    assert result.stdout.startswith("UNKNOWN")


def test_gate_is_registered_and_loaded_progressively():
    registry = json.loads((ROOT / "contracts" / "gate-registry.json").read_text(encoding="utf-8"))
    gate = next(item for item in registry["gates"] if item["id"] == "codebase-grounding")
    assert gate["activate_when"]["kind"] == "any"
    assert {rule["field"] for rule in gate["activate_when"]["rules"]} == {"code_touched", "tests_touched"}
    assert gate["controls"] == ["GROUND-REUSE-001", "GROUND-EXIST-001", "GROUND-DEAD-001", "GROUND-TEST-001"]
    skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    assert "references/codebase-grounding-gate.md" in skill
    assert "scripts/validate_codebase_grounding.py" in skill
    reference = (ROOT / "references" / "codebase-grounding-gate.md").read_text(encoding="utf-8")
    for control in gate["controls"]:
        assert control in reference


def test_planner_requires_gate_for_code_or_test_changes():
    from plan_execution import required_gates_from_registry
    registry = json.loads((ROOT / "contracts" / "gate-registry.json").read_text(encoding="utf-8"))
    def gates(code_touched, tests_touched=False):
        return required_gates_from_registry(
            registry, profile="standard", signals=set(),
            classification={"code_touched": code_touched, "tests_touched": tests_touched, "behavioral_change": code_touched},
        )
    assert "codebase-grounding" in gates(True)
    assert "codebase-grounding" not in gates(False)
    assert "codebase-grounding" in gates(False, True)


def test_missing_test_decision_blocks_even_for_test_only_diff(candidate):
    result = run(candidate, mutated(candidate, lambda r: r["test_decisions"].clear()))
    assert result.returncode == 2
    assert "test diff lacks decision: tests/test_report.py" in result.stdout


def test_legacy_v1_is_explicitly_rejected_for_test_diff(candidate):
    def change(report):
        report["schema_version"] = 1
        report.pop("test_decisions")
    result = run(candidate, mutated(candidate, change))
    assert result.returncode == 2
    assert "legacy v1 accepted only without test changes" in result.stdout


@pytest.mark.parametrize("claim", ["schema-v3", "red-green-field"])
def test_prospective_effectiveness_policy_cannot_be_activated_by_candidate(candidate, claim):
    def change(report):
        if claim == "schema-v3":
            report["schema_version"] = 3
        else:
            report["test_decisions"][0]["red_green"] = {"status": "passed"}
    result = run(candidate, mutated(candidate, change))
    assert result.returncode == 2, result.stdout
    assert "schema violation" in result.stdout
    assert "READY:" not in result.stdout


def test_distinct_oracle_is_not_rejected_by_nominal_similarity(candidate):
    repo = candidate["repo"]
    # Seed a genuine unit test in the base of this disposable Git fixture.
    # The original candidate commit still introduces its integration test.
    git(repo, "reset", "--hard", candidate["base"])
    unit = "tests/test_money.py"
    write(repo, unit,
          "import sys\nfrom pathlib import Path\n"
          "sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))\n"
          "from money import format_money\n\ndef test_format_money():\n"
          "    assert format_money(1.25) == '1.25'\n")
    git(repo, "add", "--", unit)
    git(repo, "commit", "-q", "-m", "existing scalar formatting unit test")
    base = git(repo, "rev-parse", "HEAD")
    base_proof = passed_verification(repo, base, unit)
    assert base_proof["reached_tests"] == [unit]

    git(repo, "cherry-pick", candidate["head"])
    head = git(repo, "rev-parse", "HEAD")
    integration = "tests/test_report.py"
    assert not git(repo, "ls-tree", base, "--", integration)
    assert not git(repo, "diff", "--name-only", base, head, "--", unit)
    report = copy.deepcopy(candidate["report"])
    report.update(base_sha=base, subject_sha=head)
    record = report["test_decisions"][0]
    record["verification"] = passed_verification(repo, head, integration)
    record["search"]["candidates"] = [{
        "path": unit, "case": "test_format_money",
        "oracle": "format_money formats a scalar to two decimals",
        "comparison": "unit formatting does not exercise total over multiple rows",
    }]
    record["justification"] = "independent aggregation integration oracle"
    assert record["decision"] == "new-test-required"
    scope = {**candidate, "base": base, "head": head}
    result = run(scope, report)
    assert result.returncode == 0, result.stdout

    record["decision"] = "covered-by-existing"
    invalid = run(scope, report)
    assert invalid.returncode == 2, invalid.stdout
    assert "added test cannot be classified covered-by-existing" in invalid.stdout


def test_added_test_cannot_claim_covered_by_existing_without_any_candidate(candidate):
    def change(report):
        record = report["test_decisions"][0]
        record["decision"] = "covered-by-existing"
        record["search"]["candidates"] = []
    result = run(candidate, mutated(candidate, change))
    assert result.returncode == 2
    assert "covered-by-existing lacks an identified existing test" in result.stdout
    assert "added test cannot be classified covered-by-existing" in result.stdout


def test_added_test_cannot_claim_covered_by_existing_with_real_candidate(candidate):
    def change(report):
        record = report["test_decisions"][0]
        record["decision"] = "covered-by-existing"
        record["search"]["candidates"] = [{
            "path": "src/money.py", "case": "unit formatting",
            "oracle": "format_money decimals", "comparison": "unit does not cover aggregate"
        }]
    result = run(candidate, mutated(candidate, change))
    assert result.returncode == 2
    assert "added test cannot be classified covered-by-existing" in result.stdout


def test_modified_test_coverage_requires_existing_test_candidate(candidate):
    repo = candidate["repo"]
    old_head = candidate["head"]
    path = "tests/test_report.py"
    write(repo, path, (repo / path).read_text(encoding="utf-8")
          + "\n\ndef test_empty_total():\n    assert total([]) == '0.00'\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "extend existing test")
    head = git(repo, "rev-parse", "HEAD")
    report = copy.deepcopy(candidate["report"])
    report.update(subject_sha=head, base_sha=old_head,
                  creations=[], references=[], replacements=[])
    decision = report["test_decisions"][0]
    decision.update(operation="modified", decision="covered-by-existing",
                    justification="reuse existing pytest scenario",
                    verification=passed_verification(repo, head, path))
    decision["search"]["candidates"] = [{
        "path": path, "case": "test_formatted_total",
        "oracle": "total formats the aggregate",
        "comparison": "existing test extended with empty aggregate"
    }]
    scenario = {**candidate, "base": old_head, "head": head}
    valid = run(scenario, report)
    assert valid.returncode == 0, valid.stdout

    # A production module exists, but is not a verified existing test.
    decision["search"]["candidates"][0]["path"] = "src/money.py"
    unknown = run(scenario, report)
    assert unknown.returncode == 3, unknown.stdout
    assert "candidate test discovery UNKNOWN at base for src/money.py" in unknown.stdout

    # A test added only at HEAD cannot be evidence of pre-existing coverage.
    decision["search"]["candidates"][0]["path"] = "tests/test_new.py"
    missing = run(scenario, report)
    assert missing.returncode == 2, missing.stdout
    assert "covered-by-existing candidate absent at base" in missing.stdout

    # A passed extension has the same base-discovery requirement. Retain
    # the existing test identity and all earlier covered-by-existing controls.
    decision["decision"] = "extend-existing"
    decision["search"]["candidates"][0]["path"] = path
    extended = run(scenario, report)
    assert extended.returncode == 0, extended.stdout

    no_candidate = copy.deepcopy(report)
    no_candidate["test_decisions"][0]["search"]["candidates"] = []
    missing = run(scenario, no_candidate)
    assert missing.returncode == 2, missing.stdout
    assert "extend-existing lacks an identified existing test" in missing.stdout

    decision["search"]["candidates"][0]["path"] = "src/money.py"
    unknown = run(scenario, report)
    assert unknown.returncode == 3, unknown.stdout
    assert "candidate test discovery UNKNOWN at base for src/money.py" in unknown.stdout

    decision["search"]["candidates"][0]["path"] = "tests/test_new.py"
    missing = run(scenario, report)
    assert missing.returncode == 2, missing.stdout
    assert "extend-existing candidate absent at base" in missing.stdout


def test_passed_added_extension_requires_existing_candidate_but_unknown_stays_unknown(candidate):
    report = copy.deepcopy(candidate["report"])
    decision = report["test_decisions"][0]
    decision["decision"] = "extend-existing"
    invalid = run(candidate, report)
    assert invalid.returncode == 2, invalid.stdout
    assert "extend-existing lacks an identified existing test" in invalid.stdout

    decision["verification"] = {"status": "unknown", "reason": "runner search unavailable"}
    unresolved = run(candidate, report)
    assert unresolved.returncode == 3, unresolved.stdout
    assert "runner search unavailable" in unresolved.stdout


def test_added_extension_with_real_candidate_at_base_is_allowed(candidate):
    repo = candidate["repo"]
    base = candidate["head"]
    existing = "tests/test_report.py"
    path = "tests/test_empty_total.py"
    content = (repo / existing).read_text(encoding="utf-8")
    write(repo, path, content.replace("test_formatted_total", "test_empty_total")
          .replace("total([1, 2]) == '3.00'", "total([]) == '0.00'"))
    git(repo, "add", "--", path)
    git(repo, "commit", "-q", "-m", "extend aggregate coverage in separate file")
    head = git(repo, "rev-parse", "HEAD")
    scope = {**candidate, "base": base, "head": head}
    report = copy.deepcopy(candidate["report"])
    report.update(subject_sha=head, base_sha=base, creations=[], references=[], replacements=[])
    decision = report["test_decisions"][0]
    decision.update(path=path, decision="extend-existing", scenario="empty aggregate",
                    justification="extend existing aggregate scenario with empty input",
                    verification=passed_verification(repo, head, path))
    decision["search"]["candidates"] = [{
        "path": existing, "case": "test_formatted_total", "oracle": "total formats the aggregate",
        "comparison": "new file adds empty-aggregate case to the existing aggregate contract",
    }]
    valid = run(scope, report)
    assert valid.returncode == 0, valid.stdout

    decision["search"]["candidates"][0]["path"] = path
    missing = run(scope, report)
    assert missing.returncode == 2, missing.stdout
    assert "extend-existing candidate absent at base" in missing.stdout


def test_head_only_runner_configuration_cannot_prove_existing_test_coverage(tmp_path):
    """Runner discovery introduced at HEAD does not prove BASE test coverage."""
    from plan_execution import is_test_path
    from validate_codebase_grounding import (
        check_existing_test_decision,
        load_pytest_configs,
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    write(repo, "src/smoke.py", "def smoke():\n    assert True\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "baseline with undiscovered file")
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "pytest.ini", "[pytest]\npython_files = smoke.py\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "enable test discovery only at head")
    head = git(repo, "rev-parse", "HEAD")
    paths = ["pytest.ini", "src/smoke.py"]
    base_configs = load_pytest_configs(repo, base, paths, [])
    head_configs = load_pytest_configs(repo, head, paths, [])
    assert not is_test_path("src/smoke.py", pytest_configs=base_configs)
    assert is_test_path("src/smoke.py", pytest_configs=head_configs)

    item = {"decision": "covered-by-existing",
            "search": {"candidates": [{"path": "src/smoke.py"}]}}
    errors, unknown = [], []
    check_existing_test_decision(
        item, repo, base, "modified", "tests/test_report.py", errors, unknown,
        base_configs,
    )
    assert not errors
    assert len(unknown) == 1
    assert "discovery UNKNOWN at base" in unknown[0]

    # When BASE itself discovers the test, the mechanical check can accept
    # provenance; semantic oracle equivalence remains independent.
    errors, unknown = [], []
    check_existing_test_decision(
        item, repo, base, "modified", "tests/test_report.py", errors, unknown,
        head_configs,
    )
    assert errors == [] and unknown == []


def test_dynamic_runner_unavailable_is_unknown_not_ready(candidate):
    def change(report):
        record = report["test_decisions"][0]
        record["search"]["runner"] = "dynamic plugin discovery"
        record["verification"] = {"status": "unknown", "reason": "runtime runner not accessible"}
    result = run(candidate, mutated(candidate, change))
    assert result.returncode == 3
    assert "UNKNOWN" in result.stdout


def test_deleted_test_requires_preserved_controls(candidate):
    repo = candidate["repo"]
    write(repo, "tests/test_replacement.py", "def test_preserved_control():\n    assert 1 + 2 == 3\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "seed replacement")
    deletion_base = git(repo, "rev-parse", "HEAD")
    git(repo, "rm", "-q", "tests/test_report.py")
    git(repo, "commit", "-q", "-m", "remove test")
    new_head = git(repo, "rev-parse", "HEAD")
    scenario = {**candidate, "base": deletion_base, "head": new_head}
    report = copy.deepcopy(candidate["report"])
    report.update(subject_sha=new_head, base_sha=deletion_base, creations=[], references=[], replacements=[])
    record = report["test_decisions"][0]
    record.update(operation="deleted", decision="covered-by-existing", disposition="remove-candidate")
    assert "coverage_before" in run(scenario, report).stdout
    record.update(coverage_before=["positive", "negative"], coverage_after=["positive", "negative"],
                  replacement_tests=["tests/test_replacement.py"])
    record["verification"] = passed_verification(repo, new_head, "tests/test_replacement.py")
    assert run(scenario, report).returncode == 0
    invalid = copy.deepcopy(report)
    invalid["test_decisions"][0]["verification"]["command"] = "pytest tests/test_report.py"
    assert "command targets only deleted test" in run(scenario, invalid).stdout
    invalid = copy.deepcopy(report)
    invalid["test_decisions"][0]["coverage_after"] = ["positive"]
    assert "loses documented control IDs" in run(scenario, invalid).stdout
    invalid = copy.deepcopy(report)
    invalid["test_decisions"][0]["verification"]["subject_sha"] = candidate["head"]
    assert "not bound to head" in run(scenario, invalid).stdout
    invalid = copy.deepcopy(report)
    invalid["test_decisions"][0]["verification"]["evidence_sha256"] = "f" * 64
    assert "evidence hash mismatch" in run(scenario, invalid).stdout


def test_renamed_test_requires_source_at_base(candidate):
    repo = candidate["repo"]
    git(repo, "mv", "tests/test_report.py", "tests/test_totals.py")
    git(repo, "commit", "-q", "-m", "rename test")
    head = git(repo, "rev-parse", "HEAD")
    scenario = {**candidate, "base": candidate["head"], "head": head}
    report = copy.deepcopy(candidate["report"])
    report.update(subject_sha=head, base_sha=candidate["head"], creations=[], references=[], replacements=[])
    record = report["test_decisions"][0]
    record.update(path="tests/test_totals.py", operation="renamed", prior_path="tests/test_report.py",
                  decision="covered-by-existing", justification="only renamed, assertions unchanged")
    record["verification"] = passed_verification(repo, head, "tests/test_totals.py")
    assert run(scenario, report).returncode == 0


def test_git_preserves_unicode_test_path_and_rename(candidate):
    repo = candidate["repo"]
    git(repo, "config", "core.quotePath", "true")
    original = "test_consulta_ação.py"
    write(repo, original, "def test_consulta():\n    assert sum((2, 3)) == 5\n")
    git(repo, "add", "--", original)
    git(repo, "commit", "-q", "-m", "add test with a Portuguese path")
    head = git(repo, "rev-parse", "HEAD")
    scenario = {**candidate, "base": candidate["head"], "head": head}
    report = {
        "schema_version": 1, "subject_sha": head, "base_sha": scenario["base"],
        "creations": [], "references": [], "replacements": [],
    }
    result = run(scenario, report)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "test diff needs schema_version 2" in result.stdout

    report["schema_version"] = 2
    report["test_decisions"] = []
    result = run(scenario, report)
    assert result.returncode == 2, result.stdout + result.stderr
    assert f"test diff lacks decision: {original}" in result.stdout
    record = copy.deepcopy(candidate["report"]["test_decisions"][0])
    record.update(path=original, scenario="consulta", requirement="somatório da consulta",
                  justification="oráculo distinto da formatação de relatório",
                  verification=passed_verification(repo, head, original))
    report["test_decisions"] = [record]
    result = run(scenario, report)
    assert result.returncode == 0, result.stdout + result.stderr

    renamed = "tests/test_consulta_revisão.py"
    git(repo, "mv", "--", original, renamed)
    git(repo, "commit", "-q", "-m", "rename test without changing its oracle")
    new_head = git(repo, "rev-parse", "HEAD")
    scenario.update(base=head, head=new_head)
    report.update(base_sha=head, subject_sha=new_head)
    record.update(path=renamed, operation="renamed", prior_path=renamed,
                  decision="covered-by-existing", justification="same scenario and assertions",
                  verification=passed_verification(repo, new_head, renamed))
    result = run(scenario, report)
    assert result.returncode == 2, result.stdout + result.stderr
    assert f"test operation/prior_path mismatch: {renamed}" in result.stdout
    record["prior_path"] = original
    result = run(scenario, report)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="requires Git paths with nonportable POSIX bytes")
@pytest.mark.parametrize(
    ("separator", "diagnostic"),
    [("\t", "unsupported control characters"), ("\n", "unsupported control characters"),
     ("\udcff", "not valid UTF-8")],
    ids=["tab", "newline", "invalid-utf8"],
)
def test_git_control_character_path_blocks_instead_of_disappearing(candidate, separator, diagnostic):
    repo = candidate["repo"]
    path = f"test_consulta{separator}local.py"
    write(repo, path, "def test_local():\n    assert sum((2, 3)) == 5\n")
    git(repo, "add", "--", path)
    git(repo, "commit", "-q", "-m", "add test with unsupported path")
    head = git(repo, "rev-parse", "HEAD")
    scenario = {**candidate, "base": candidate["head"], "head": head}
    report = {
        "schema_version": 1, "subject_sha": head, "base_sha": scenario["base"],
        "creations": [], "references": [], "replacements": [],
    }
    result = run(scenario, report)
    assert result.returncode == 2, result.stdout + result.stderr
    assert diagnostic in result.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="requires literal backslash in POSIX Git path")
def test_git_literal_backslash_modified_test_path_blocks_before_classification(candidate):
    repo = candidate["repo"]
    path = r"test_example\suffix.py"
    write(repo, path, "def test_example():\n    assert 1 == 1\n")
    git(repo, "add", "--", path)
    git(repo, "commit", "-q", "-m", "base test with literal backslash")
    base = git(repo, "rev-parse", "HEAD")
    write(repo, path, "def test_example():\n    assert 2 == 2\n")
    git(repo, "add", "--", path)
    git(repo, "commit", "-q", "-m", "modify test with literal backslash")
    head = git(repo, "rev-parse", "HEAD")
    scenario = {**candidate, "base": base, "head": head}
    report = {
        "schema_version": 1, "subject_sha": head, "base_sha": base,
        "creations": [], "references": [], "replacements": [],
    }
    result = run(scenario, report)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "unsupported literal backslash" in result.stdout


def test_name_status_rejects_malformed_scores_and_records(monkeypatch, tmp_path):
    import validate_codebase_grounding as grounding

    for fields in (["R", "old", "new"], ["C", "old", "new"], ["R101", "old", "new"],
                   ["C999", "old", "new"], ["M101", "path"], ["R100", "old"]):
        monkeypatch.setattr(grounding, "diff_fields", lambda *args, fields=fields, **kwargs: fields)
        errors = []
        assert grounding.diff_name_status(tmp_path, "base", "head", errors) == []
        assert "invalid or incomplete name-status record" in errors[0]

    valid = ["R000", "old", "new", "C100", "source", "copy", "M", "path", "M099", "rewritten"]
    monkeypatch.setattr(grounding, "diff_fields", lambda *args, **kwargs: valid)
    errors = []
    assert grounding.diff_name_status(tmp_path, "base", "head", errors) == [
        ("R000", "new", "old"), ("C100", "copy", "source"), ("M", "path", None),
        ("M099", "rewritten", None),
    ]
    assert not errors


def test_test_only_feature_diff_triggers_gate_without_global_hygiene():
    from plan_execution import classify_changes
    classification = classify_changes(["features/checkout.feature"], set())
    assert classification["tests_touched"]
    assert not classification["hygiene_applicable"]
    assert not classification["code_touched"]


def test_test_scope_and_handoff_match_for_non_code_conventions():
    from plan_execution import is_test_path
    from validate_handoff_certificate import scope_touches_code, scope_touches_tests

    examples = [
        "spec/cases.json",
        "tests/fixtures/report.json",
        "features/payment.feature",
        "e2e/smoke.robot",
        "pytest.ini",
        "vitest.config.ts",
        "src/report.test.json",
        "src/payment.cy.ts",
        "src/login.e2e.ts",
    ]
    for path in examples:
        assert is_test_path(path), path
        assert scope_touches_tests([path]), path
    for path in ("docs/guide.md", "src/README.txt", "pytest.ini.backup"):
        assert not is_test_path(path)
        assert not scope_touches_tests([path])
    assert not scope_touches_code(["spec/cases.json"])


def test_go_test_only_and_runner_manifests_activate_gate():
    from plan_execution import classify_changes, is_test_path
    for filename in ("pkg/payment_test.go", "pkg/payment_test.py", "e2e/smoke.ts",
                     "cypress/login.cy.ts", "src/payment.cy.ts", "src/login.e2e.ts"):
        classification = classify_changes([filename], set())
        assert is_test_path(filename)
        assert classification["tests_touched"]
        assert classification["test_only"]
        assert not classification["hygiene_applicable"]
    for manifest in ("pyproject.toml", "package.json"):
        classification = classify_changes([manifest], set())
        assert classification["tests_touched"]
        assert not classification["test_only"]
    from validate_handoff_certificate import scope_touches_tests
    assert scope_touches_tests(["pkg/payment_test.go", "package.json", "pyproject.toml"])


def test_blocked_scenario_cannot_report_passed(candidate):
    report = copy.deepcopy(candidate["report"])
    report["test_decisions"][0]["decision"] = "not-testable/blocked"
    report["test_decisions"][0]["verification"]["reason"] = "runner unavailable"
    result = run(candidate, report)
    assert result.returncode == 2
    assert "blocked scenario cannot claim passed" in result.stdout


@pytest.mark.parametrize("field", ["subject_sha", "reached_tests", "evidence_path", "evidence_sha256"])
def test_passed_test_requires_execution_proof_fields(candidate, field):
    report = copy.deepcopy(candidate["report"])
    report["test_decisions"][0]["verification"].pop(field)
    assert run(candidate, report).returncode == 2


def test_non_deleted_test_rejects_stale_head_even_with_valid_log_hash(candidate):
    report = copy.deepcopy(candidate["report"])
    report["test_decisions"][0]["verification"]["subject_sha"] = candidate["base"]
    result = run(candidate, report)
    assert result.returncode == 2
    assert "execution not bound to head" in result.stdout


def test_non_deleted_test_rejects_unreached_case(candidate):
    report = copy.deepcopy(candidate["report"])
    report["test_decisions"][0]["verification"]["reached_tests"] = ["tests/test_other.py"]
    result = run(candidate, report)
    assert result.returncode == 2
    assert "changed test not recorded as reached" in result.stdout


def test_non_deleted_test_rejects_rehashed_log_with_stale_head(candidate):
    report = copy.deepcopy(candidate["report"])
    record = report["test_decisions"][0]["verification"]
    proof = (candidate["repo"] / "verification.log").read_text()
    proof = proof.replace(f"HEAD: {candidate['head']}", "HEAD: " + candidate["base"])
    write(candidate["repo"], "verification.log", proof)
    record["evidence_sha256"] = hashlib.sha256(proof.encode()).hexdigest()
    result = run(candidate, report)
    assert result.returncode == 2
    assert "raw evidence missing exact head" in result.stdout


def test_test_only_cypress_outside_conventional_folder_triggers_gate(candidate):
    repo = candidate["repo"]
    write(repo, "src/payment.cy.ts", "describe('payment', () => { it('works', () => {}) })\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "test-only custom location")
    head = git(repo, "rev-parse", "HEAD")
    scenario = {**candidate, "base": candidate["head"], "head": head}
    report = copy.deepcopy(candidate["report"])
    report.update(subject_sha=head, base_sha=candidate["head"], creations=[],
                  references=[], replacements=[])
    record = report["test_decisions"][0]
    record.update(path="src/payment.cy.ts", operation="added",
                  verification={"status": "unknown", "reason": "Cypress runner unavailable"})
    result = run(scenario, report)
    assert result.returncode == 3
    assert "src/payment.cy.ts" in result.stdout


@pytest.mark.parametrize(("path", "runner"), [
    ("scripts/report.test.mjs", "node:test"),
    ("server/report.test.ts", "vitest"),
])
def test_changed_node_or_vitest_file_requires_exact_decision(candidate, path, runner):
    repo = candidate["repo"]
    base = candidate["head"]
    write(repo, path, "// Original file under the candidate Git revision.\n")
    git(repo, "add", "--", path)
    git(repo, "commit", "-q", "-m", "add runner test")
    head = git(repo, "rev-parse", "HEAD")
    (repo / path).unlink()
    scope = {**candidate, "base": base, "head": head}
    report = {"schema_version": 2, "base_sha": base, "subject_sha": head,
              "creations": [], "references": [], "replacements": [], "test_decisions": []}
    missing = run(scope, report)
    assert missing.returncode == 2, missing.stdout
    assert f"test diff lacks decision: {path}" in missing.stdout

    record = copy.deepcopy(candidate["report"]["test_decisions"][0])
    record.update(path=path, operation="added",
                  verification={"status": "unknown", "reason": "runner evidence unavailable"})
    record["search"]["runner"] = runner
    report["test_decisions"].append(record)
    unresolved = run(scope, report)
    assert unresolved.returncode == 3, unresolved.stdout
    assert path in unresolved.stdout
    assert "test diff lacks decision" not in unresolved.stdout


@pytest.mark.parametrize("config_path,config_body", [
    ("pytest.ini", "[pytest]\\npython_files = smoke.py\\n"),
    ("pyproject.toml", '[tool.pytest.ini_options]\\npython_files = ["smoke.py"]\\n'),
    ("tox.ini", "[pytest]\\npython_files = smoke.py\\n"),
    ("setup.cfg", "[tool:pytest]\\npython_files = smoke.py\\n"),
    ("checks/pytest.ini", "[pytest]\\npython_files = smoke.py\\n"),
])
def test_configured_pytest_filename_is_a_test(candidate, config_path, config_body):
    from plan_execution import classify_changes, is_test_path, pytest_discovery_configs

    repo = candidate["repo"]
    write(repo, config_path, config_body.replace("\\n", "\n"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "configure pytest filename discovery")
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "checks/smoke.py", "def test_smoke():\\n    assert 2 + 2 == 4\\n".replace("\\n", "\n"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "add discovered test")
    head = git(repo, "rev-parse", "HEAD")

    pytest_configs = pytest_discovery_configs(
        ["checks/smoke.py"],
        lambda path: (repo / path).read_text() if (repo / path).is_file() else None,
    )
    assert is_test_path("checks/smoke.py", pytest_configs=pytest_configs)
    classified = classify_changes(["checks/smoke.py"], set(), pytest_configs=pytest_configs)
    assert classified["tests_touched"] and classified["test_only"]
    assert not classified["hygiene_applicable"]

    collection = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "checks"],
        cwd=repo, capture_output=True, text=True, check=False,
    )
    assert collection.returncode == 0, collection.stdout + collection.stderr
    assert "smoke.py::test_smoke" in collection.stdout

    scenario = {**candidate, "base": base, "head": head}
    report = copy.deepcopy(candidate["report"])
    report.update(subject_sha=head, base_sha=base, creations=[], references=[], replacements=[])
    report["test_decisions"][0].update(
        path="checks/smoke.py", operation="added", scenario="runner configured filename",
        requirement="configured test discovery", search={
            "queries": ["pytest --collect-only -q checks/smoke.py"], "scope": "checks/",
            "runner": "pytest", "candidates": [],
        },
        verification=passed_verification(repo, head, "checks/smoke.py"),
    )
    assert run(scenario, report).returncode == 0
    report["test_decisions"] = []
    result = run(scenario, report)
    assert result.returncode == 2
    assert "test diff lacks decision: checks/smoke.py" in result.stdout


def test_non_test_package_metadata_change_does_not_require_test_decision(candidate):
    repo = candidate["repo"]
    write(repo, "package.json", '{"name":"sample","version":"1.0.0","scripts":{"test":"vitest"}}\\n'.replace("\\n", "\n"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "seed package manifest")
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "package.json", '{"name":"sample","version":"1.0.1","scripts":{"test":"vitest"}}\\n'.replace("\\n", "\n"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change unrelated package metadata")
    head = git(repo, "rev-parse", "HEAD")
    report = {
        "schema_version": 1,
        "subject_sha": head, "base_sha": base,
        "creations": [], "references": [], "replacements": [],
    }
    result = run({**candidate, "base": base, "head": head}, report)
    assert result.returncode == 0, result.stdout


def test_package_test_script_change_requires_decision(candidate):
    repo = candidate["repo"]
    write(repo, "package.json", '{"scripts":{"test":"vitest"}}\\n'.replace("\\n", "\n"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "seed test command")
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "package.json", '{"scripts":{"test":"vitest run"}}\\n'.replace("\\n", "\n"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "modify test command")
    head = git(repo, "rev-parse", "HEAD")
    report = {
        "schema_version": 2, "subject_sha": head, "base_sha": base,
        "creations": [], "references": [], "replacements": [], "test_decisions": [],
    }
    result = run({**candidate, "base": base, "head": head}, report)
    assert result.returncode == 2
    assert "test diff lacks decision: package.json" in result.stdout


def test_runner_pattern_is_scoped_to_config_directory():
    from plan_execution import is_test_path, pytest_discovery_configs
    configs = pytest_discovery_configs(
        ["checks/smoke.py", "src/smoke.py"],
        lambda path: "[pytest]\\npython_files = smoke.py\\n".replace("\\n", "\n")
        if path == "checks/pytest.ini" else None,
    )
    assert is_test_path("checks/smoke.py", pytest_configs=configs)
    assert not is_test_path("src/smoke.py", pytest_configs=configs)


def test_unparseable_pytest_discovery_is_unknown(candidate):
    repo = candidate["repo"]
    write(repo, "pytest.ini", "[pytest\\npython_files = smoke.py\\n".replace("\\n", "\n"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "seed invalid test config")
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "src/money.py", "def format_money(value):\\n    return f'{value:.3f}'\\n".replace("\\n", "\n"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change implementation with unknown test discovery")
    head = git(repo, "rev-parse", "HEAD")
    report = {
        "schema_version": 1, "subject_sha": head, "base_sha": base,
        "creations": [], "references": [], "replacements": [],
    }
    result = run({**candidate, "base": base, "head": head}, report)
    assert result.returncode == 3, result.stdout
    assert "runner discovery UNKNOWN" in result.stdout
