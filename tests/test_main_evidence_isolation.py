"""Local discriminants for the host evidence boundary (no Docker daemon required)."""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/run_main_evidence_tests.py"
sys.path.insert(0, str(SCRIPT.parent))
runner = importlib.import_module("run_main_evidence_tests")
HEAD = "1" * 40


def test_forced_network_privilege_and_mount_boundary(tmp_path):
    inputs = [tmp_path / name for name in ("material", "locks", "wheelhouse", "result")]
    args = runner.docker_args(*inputs, HEAD)

    def options(flag):
        return [args[i + 1] for i, item in enumerate(args) if item == flag]

    assert options("--network") == ["none"]
    assert options("--user") == ["65534:65534"]
    assert "--read-only" in args and options("--cap-drop") == ["ALL"]
    assert options("--security-opt") == ["no-new-privileges"]
    assert options("--pull") == ["never"]
    assert options("--tmpfs") == ["/work:rw,exec,nosuid,nodev,size=1600m,mode=1777",
                                 "/tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777"]
    assert runner.MAX_CONTAINER_FILE_BYTES > runner.MAX_BYTES
    assert len(options("--mount")) == 4
    assert [mount.split("dst=")[1] for mount in options("--mount")] == [
        "/source,readonly", "/locks,readonly", "/wheelhouse,readonly", "/result",
    ]
    assert {x.split("=")[0] for x in options("--env")} == {"HOME", "MATERIAL_SHA", "CONTAINMENT_PROBE"}
    assert runner.IMAGE in args and runner.TEST_COMMAND in args[-1]
    assert "test_semantic_mutation_saturation_gate.py" not in runner.TEST_COMMAND


@pytest.mark.parametrize("layout", [
    "absent", "both", "first-only", "second-only", "symlink", "directory", "hardlink", "parent-symlink",
])
def test_main_m1_lane_admits_only_exact_ordinary_pair(tmp_path, layout):
    if layout == "parent-symlink":
        other = tmp_path / "other"
        other.mkdir()
        (tmp_path / "tests").symlink_to(other, target_is_directory=True)
    else:
        (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_external_homologation_other.py").write_text("unrelated fixture")
    first, second = (tmp_path / target for target in runner.M1_TEST_TARGETS)
    if layout in {"both", "first-only", "symlink", "directory", "hardlink"}:
        first.write_text("fixture")
    if layout in {"both", "second-only"}:
        second.write_text("fixture")
    elif layout == "symlink":
        second.symlink_to(first)
    elif layout == "directory":
        second.mkdir()
    elif layout == "hardlink":
        second.hardlink_to(first)

    if layout in {"absent", "both"}:
        targets = runner.select_test_targets(tmp_path)
        expected = runner.EXTENDED_TEST_TARGETS if layout == "both" else runner.TEST_TARGETS
        assert targets == expected
        args = runner.docker_args(*(tmp_path,) * 4, HEAD, targets=targets)
        assert args[-1].endswith("exec " + runner.test_command(targets))
        assert "test_external_homologation_other.py" not in args[-1]
        assert all((name in args[-1]) == (layout == "both") for name in runner.M1_TEST_TARGETS)
    else:
        with pytest.raises(ValueError, match=r"protected (?:main|M1) test"):
            runner.select_test_targets(tmp_path)


def test_main_m1_receipt_must_match_the_independently_selected_lane(tmp_path):
    (tmp_path / runner.LOG).write_bytes(b"test fixture")
    (tmp_path / runner.XML).write_bytes(b"<testsuite/>")
    receipt_file = tmp_path / "main-test-containment.json"
    lane = runner.EXTENDED_TEST_TARGETS
    extended = runner.receipt(tmp_path, HEAD, targets=lane)
    assert extended["schema_version"] == 2
    assert extended["command"] == runner.test_command(lane)
    receipt_file.write_text(json.dumps(extended, sort_keys=True))
    runner.require_receipt(tmp_path, HEAD, targets=lane)
    with pytest.raises(ValueError, match="receipt differs"):
        runner.require_receipt(tmp_path, HEAD)

    legacy = runner.receipt(tmp_path, HEAD)
    assert legacy["schema_version"] == 1 and "command" not in legacy
    for invalid in (legacy, {**extended, "command": runner.TEST_COMMAND}, {**extended, "lane": list(lane[:-1])}):
        receipt_file.write_text(json.dumps(invalid, sort_keys=True))
        with pytest.raises(ValueError, match="receipt differs"):
            runner.require_receipt(tmp_path, HEAD, targets=lane)


@pytest.mark.parametrize("kind", ["ordinary", "symlink", "large"])
def test_only_bounded_ordinary_result_crosses_boundary(tmp_path, monkeypatch, kind):
    source, destination = tmp_path / "result.xml", tmp_path / "host.xml"
    monkeypatch.setattr(runner, "MAX_BYTES", 19)
    if kind == "symlink":
        other = tmp_path / "private"
        other.write_bytes(b"internal")
        source.symlink_to(other)
    else:
        source.write_bytes(b"fixture" if kind == "ordinary" else b"X" * 20)
    if kind == "ordinary":
        runner.export_xml(source, destination)
        assert destination.read_bytes() == b"fixture"
    else:
        with pytest.raises((ValueError, OSError)):
            runner.export_xml(source, destination)
        assert not destination.exists()


@pytest.mark.parametrize("change", [None, "log", "lane", "number", "head", "missing",
                                    "facts-command", "verify-head", "workflow-head", "wrong-workspace",
                                    "M1-valid", "M1-downgrade", "M1-controls"])
def test_host_receipt_validation_through_workflow_cli(tmp_path, change):
    material = tmp_path / "material"
    material.mkdir()
    subprocess.run(["git", "init", "-q", str(material)], check=True)
    wanted = runner.EXTENDED_TEST_TARGETS if str(change).startswith("M1-") else runner.TEST_TARGETS
    if wanted == runner.EXTENDED_TEST_TARGETS:
        (material / "tests").mkdir()
        for target in runner.M1_TEST_TARGETS:
            (material / target).write_text("fixture")
        subprocess.run(["git", "-C", str(material), "add", "--", *runner.M1_TEST_TARGETS], check=True)
    subprocess.run(["git", "-C", str(material), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "commit", "-q", "--allow-empty", "-m", "fixture"], check=True)
    head = subprocess.check_output(["git", "-C", str(material), "rev-parse", "HEAD"], text=True).strip()
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    (evidence / runner.LOG).write_bytes(b"pytest fixture, not independent evidence")
    (evidence / runner.XML).write_bytes(b"<testsuite/>")
    metadata = runner.receipt(evidence, head, targets=wanted)
    if change == "log":
        (evidence / runner.LOG).write_bytes(b"different")
    elif change == "lane":
        metadata["lane"] = ["different"]
    elif change == "number":
        metadata["exit_code"] = 0.0
    elif change == "head":
        metadata["material_head_sha"] = "3" * 40
    elif change == "M1-downgrade":
        metadata = runner.receipt(evidence, head)
    if change != "missing":
        (evidence / "main-test-containment.json").write_text(json.dumps(metadata, sort_keys=True), encoding="utf-8")

    observed_head = "4" * 40 if change == "verify-head" else head
    workspace = tmp_path / "missing" if change == "wrong-workspace" else tmp_path
    workflow_head = "5" * 40 if change == "workflow-head" else head
    env = {**os.environ, "GITHUB_WORKSPACE": str(workspace), "MATERIAL_SHA": workflow_head}
    # Keep the exact runpy and verify entrypoints of installed main-native-evidence.yml.
    exported = 'import runpy,sys; print(runpy.run_path(sys.argv[1])["TEST_COMMAND"])'
    record = subprocess.run([sys.executable, "-I", "-c", exported, str(SCRIPT)],
                            env=env, capture_output=True, text=True, check=False)
    if change in {"workflow-head", "wrong-workspace"}:
        assert record.returncode != 0
    else:
        assert record.returncode == 0 and record.stdout.strip() == runner.test_command(wanted)
    command = "different" if change == "facts-command" else record.stdout.strip()
    (evidence / "test-execution-facts.json").write_text(json.dumps({
        "subject_sha": head, "execution": {"command": command},
    }))
    accepted = runner.M1_TEST_TARGETS if wanted == runner.EXTENDED_TEST_TARGETS else ()
    if change == "M1-controls":
        accepted = accepted[:1]
    (evidence / "test-candidate-index.json").write_text(json.dumps({
        "subject_sha": head,
        "tests": [{"id": f"tests.{Path(item).stem}::test_fixture", "status": "passed"} for item in accepted],
    }))
    common = [sys.executable, "-I", str(SCRIPT), "--head", observed_head, "--evidence", str(evidence)]
    observed = subprocess.run([*common, "--verify"], env=env, capture_output=True, text=True, check=False)
    assert observed.returncode == (0 if change in {None, "M1-valid"} else 2)


_M1_DOC_MODULE = "tests.test_external_homologation_documentation"
_M1_DOC_CLASS = f"{_M1_DOC_MODULE}.TestExternalHomologationDocumentation"


@pytest.mark.parametrize(("suite", "status", "expected"), [
    (_M1_DOC_CLASS, "passed", True),
    (_M1_DOC_MODULE, "passed", True),
    ("test_external_homologation_documentation", "passed", True),
    (f"{_M1_DOC_MODULE}.Nested.TestExternalHomologationDocumentation", "passed", False),
    (f"{_M1_DOC_MODULE}_lookalike.TestExternalHomologationDocumentation", "passed", False),
    (f"{_M1_DOC_MODULE}.OtherClass", "passed", False),
    (_M1_DOC_CLASS, "skipped", False),
    (_M1_DOC_CLASS, "failure", False),
])
def test_recorded_main_m1_lane_matches_only_fixed_junit_classname(suite, status, expected):
    head = "1" * 40
    targets = runner.EXTENDED_TEST_TARGETS
    facts = {"subject_sha": head, "execution": {"command": runner.test_command(targets)}}
    index = {"subject_sha": head, "tests": [
        {"id": "tests.test_external_homologation::test_fixture", "status": "passed"},
        {"id": f"{suite}::test_appended_early_activation_exception_does_not_preserve_protected_bootstrap",
         "status": status},
    ]}
    if expected:
        runner.require_recorded_lane(facts, index, head, targets)
        return
    with pytest.raises(ValueError, match="omits a required suite"):
        runner.require_recorded_lane(facts, index, head, targets)


@pytest.mark.parametrize("case", ["absent", "both", "partial", "duplicate", "truncated", "wrong-tree",
                                  "wrong-commit", "symlink", "gitlink", "unsafe-tests", "not-a-list"])
def test_authenticated_main_m1_lane_uses_only_complete_exact_git_inventory(case):
    root_sha, tests_sha, blob_sha = "2" * 40, "3" * 40, "4" * 40
    names = [Path(name).name for name in runner.M1_TEST_TARGETS]
    suite_entries = [{"path": name, "type": "blob", "mode": "100644", "sha": blob_sha} for name in names]
    if case == "absent":
        suite_entries = [{"path": "test_external_homologation_extra.py", "type": "blob",
                          "mode": "100644", "sha": blob_sha}]
    elif case == "partial":
        suite_entries.pop()
    elif case == "duplicate":
        suite_entries.append(suite_entries[0])
    elif case == "symlink":
        suite_entries[0]["mode"] = "120000"
    elif case == "gitlink":
        suite_entries[0].update(type="commit", mode="160000")
    tests = {"path": "tests", "type": "tree", "mode": "040000", "sha": tests_sha}
    if case == "unsafe-tests":
        tests.update(type="blob", mode="120000")
    repo = "/repos/team/skill"
    answers = {
        f"{repo}/git/commits/{HEAD}": {"sha": "5" * 40 if case == "wrong-commit" else HEAD,
                                      "tree": {"sha": root_sha}},
        f"{repo}/git/trees/{root_sha}": {"sha": root_sha, "truncated": False, "tree": [tests]},
        f"{repo}/git/trees/{tests_sha}": {"sha": "5" * 40 if case == "wrong-tree" else tests_sha,
                                        "truncated": case == "truncated",
                                        "tree": None if case == "not-a-list" else suite_entries},
    }
    paths = []

    def api(path):
        paths.append(path)
        return answers[path]

    if case in {"absent", "both"}:
        selected = runner.authenticated_test_targets("team/skill", HEAD, api)
        assert selected == (runner.EXTENDED_TEST_TARGETS if case == "both" else runner.TEST_TARGETS)
        assert paths == list(answers)
    else:
        with pytest.raises(ValueError, match=r"protected (?:main|M1)"):
            runner.authenticated_test_targets("team/skill", HEAD, api)


@pytest.mark.parametrize("state", ["exact", "failed", "oom", "launcher"])
def test_host_requires_runner_exit_and_engine_exit_before_packaging(tmp_path, monkeypatch, state):
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    container_id = "a" * 64
    calls = []

    def create(args, **_):
        result = next(value for value in args if value.endswith("dst=/result"))
        path = result.split("src=")[1].split(",dst=")[0]
        (Path(path) / runner.XML).write_bytes(b"<testsuite><testcase name='control'/></testsuite>")
        return container_id

    def capture(subject, log):
        assert subject == container_id
        log.write_bytes(b"offline host-exit fixture")
        return 1 if state == "launcher" else 0

    def engine(*args):
        calls.append(args[0])
        assert args[-1] == container_id
        return json.dumps({
            "ExitCode": 1 if state == "failed" else 0, "Status": "exited", "OOMKilled": state == "oom",
        })

    monkeypatch.setattr(runner, "result_mount", lambda _: nullcontext())
    monkeypatch.setattr(runner.subprocess, "check_output", create)
    monkeypatch.setattr(runner, "capture", capture)
    monkeypatch.setattr(runner, "docker", engine)
    if state == "exact":
        runner.run(tmp_path, tmp_path, tmp_path, evidence, HEAD)
        runner.require_receipt(evidence, HEAD)
    else:
        with pytest.raises(ValueError, match="did not exit successfully"):
            runner.run(tmp_path, tmp_path, tmp_path, evidence, HEAD)
        assert not (evidence / "main-test-containment.json").exists()
    assert calls == ["inspect", "rm"]


@pytest.mark.parametrize("state", ["bounded", "large", "wide", "wrong-filesystem", "exec"])
def test_result_mount_probe_checks_aggregate_bounds_and_flags(tmp_path, monkeypatch, state):
    from types import SimpleNamespace

    kind = "ext4" if state == "wrong-filesystem" else "tmpfs"
    flags = "rw,nosuid,nodev" if state == "exec" else "rw,nosuid,nodev,noexec"
    blocks = runner.MAX_RESULT_BYTES // 4096 + (state == "large")
    files = runner.MAX_RESULT_INODES + (state == "wide")
    monkeypatch.setattr(runner.os, "statvfs", lambda _: SimpleNamespace(
        f_frsize=4096, f_blocks=blocks, f_files=files))
    monkeypatch.setattr(runner.subprocess, "check_output", lambda *_args, **_opts: f"{kind} {flags}")
    if state == "bounded":
        runner.verify_result_mount(tmp_path)
    else:
        with pytest.raises(ValueError, match="not aggregate-bounded"):
            runner.verify_result_mount(tmp_path)


def test_result_mount_cleanup_survives_rejected_probe(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(runner.subprocess, "run", lambda command, **_: calls.append(command))

    def reject(_):
        raise ValueError("bounded result mount required")

    monkeypatch.setattr(runner, "verify_result_mount", reject)
    with pytest.raises(ValueError, match="bounded result"), runner.result_mount(tmp_path):
        pytest.fail("must not run material on an unbounded result filesystem")
    assert calls[0][0:5] == ["/usr/bin/sudo", "-n", "/usr/bin/mount", "-t", "tmpfs"]
    assert calls[1] == ["/usr/bin/sudo", "-n", "/usr/bin/umount", str(tmp_path)]


AUDITOR_MANIFEST_NAMES = ("requirements.txt", "requirements-dev.txt")


def _prepare_auditor_lock_case(tmp_path):
    tool = importlib.import_module("validate_dependency_locks")
    directory = tmp_path / "auditar-issue"
    directory.mkdir()
    for name in AUDITOR_MANIFEST_NAMES:
        for filename in (name, name.replace(".txt", ".lock.txt")):
            path = ROOT / "auditar-issue" / filename
            (directory / filename).write_bytes(path.read_bytes())
    return tool, directory


def test_candidate_auditor_locks_validate_and_share_cryptography_wheel(tmp_path):
    tool, directory = _prepare_auditor_lock_case(tmp_path)
    results = []
    for name in AUDITOR_MANIFEST_NAMES:
        assert tool.validate_manifest(tmp_path, directory / name) == []
        lock = directory / name.replace(".txt", ".lock.txt")
        entries, faults = tool.parse_lock(lock.read_text(encoding="utf-8"))
        assert faults == []
        pin = entries["cryptography"]
        results.append((pin["version"], pin["artifact"], pin["hashes"]))
    assert results[0] == results[1]
    assert len(results[0][2]) == 1


def test_candidate_auditor_lock_validation_rejects_mismatched_wheel(tmp_path):
    tool, directory = _prepare_auditor_lock_case(tmp_path)
    lock = directory / "requirements-dev.lock.txt"
    prior = lock.read_text(encoding="utf-8")
    pin = tool.parse_lock(prior)[0]["cryptography"]
    wrong_name = pin["artifact"].replace("cryptography-" + pin["version"],
                                         "cryptography-0.0.0", 1)
    assert wrong_name != pin["artifact"]
    lock.write_text(prior.replace(pin["artifact"], wrong_name, 1), encoding="utf-8")
    issues = tool.validate_manifest(tmp_path, directory / "requirements-dev.txt")
    assert any("cryptography" in e and "artefato incompativel" in e for e in issues)
    assert tool.validate_manifest(tmp_path, directory / "requirements.txt") == []


def test_candidate_auditor_lock_validation_preserves_rejection_without_digest(tmp_path):
    tool, directory = _prepare_auditor_lock_case(tmp_path)
    lock = directory / "requirements.lock.txt"
    prior = lock.read_text(encoding="utf-8")
    pin = tool.parse_lock(prior)[0]["cryptography"]
    release_line = "cryptography==" + pin["version"]
    rows = prior.splitlines(keepends=True)
    i = next(i for i, line in enumerate(rows) if line.startswith(release_line + " "))
    assert "--hash=sha256:" in rows[i + 1]
    rows[i:i + 2] = [release_line + "\n"]
    lock.write_text("".join(rows), encoding="utf-8")
    issues = tool.validate_manifest(tmp_path, directory / "requirements.txt")
    assert any("cryptography sem hash sha256" in e for e in issues)
    assert tool.validate_manifest(tmp_path, directory / "requirements-dev.txt") == []
# Deployed selection contract carried to develop by #238. Only the synthetic
# filesystem and pytest invocation below are new; no host collector setting
# or workflow authority is derived from the test driver.
_REQUIRED_MAIN_TARGETS = (
    "tests/test_main_native_session_route.py",
    "tests/test_session_review_runner.py",
    "tests/test_verify_independent_pr_audit.py",
    "tests/test_native_audit_workflows.py",
    "tests/test_session_review_workflows.py",
    "tests/test_versioning.py",
    "entregar-issue/tests/test_validate_native_actions_evidence.py",
    "tests/test_main_evidence_isolation.py",
    "tests/test_session_review_parity_dispatch.py",
)
_PUBLISHER_PATH = "entregar-issue/tests/test_publish_actions_handoff.py"
_RECONCILIATION_PATH = "entregar-issue/tests/test_issue_acceptance_criteria_reconciliation.py"


def _select_main_fixture(root, monkeypatch, *, publisher=True):
    """Use the production argv on a disposable, synthetic pytest tree."""
    import shlex

    args = shlex.split(runner.TEST_COMMAND)
    assert args[:3] == ["python", "-m", "pytest"]
    assert args[3:6] == ["-vv", "--basetemp=/work/pytest", "--junitxml=/result/pytest-exact-head.xml"]
    argv = args[6:]

    def write(path, content):
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        return file

    for path in _REQUIRED_MAIN_TARGETS:
        write(path, "def test_previous_native_target(): pass\n")
    for path, names in (
        ("tests/test_catalog_governance.py", (
            "test_catalog_is_valid_and_matches_skill_metadata",
            "test_documentation_references_are_current",
            "test_shared_files_are_byte_identical_to_canonical",
            "test_shared_file_drift_is_detected",
        )),
        ("tests/test_context_budget.py", (
            "test_shipped_context_budget_is_valid",
            "test_shipped_allowance_blocks_growth",
        )),
    ):
        write(path, "".join(f"def {name}(): pass\n" for name in names))
    # This target was also present in the earlier main promotion; absence
    # is optional for name-discovered targets, not for explicit ones.
    write("auditar-issue/tests/test_controller_audit_result.py", "def test_controller(): pass\n")
    write(_RECONCILIATION_PATH, "def test_reconciliation(): pass\n")
    if publisher:
        write(_PUBLISHER_PATH, "def test_exactly_here(): pass\n")
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.delenv("PYTEST_PLUGINS", raising=False)

    def collect():
        return subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", *argv],
            cwd=root, capture_output=True, text=True, timeout=20, check=False,
        )

    return argv, write, collect


def _selection_cases(result):
    assert result.returncode == 0, result.stdout + result.stderr
    return [line for line in result.stdout.splitlines() if ".py::" in line]


def test_main_evidence_selection_collects_the_exact_publisher(tmp_path, monkeypatch):
    _, _, collect = _select_main_fixture(tmp_path, monkeypatch)
    assert _selection_cases(collect()).count(_PUBLISHER_PATH + "::test_exactly_here") == 1


def test_main_evidence_selection_accepts_absent_optional_publisher(tmp_path, monkeypatch):
    _, _, collect = _select_main_fixture(tmp_path, monkeypatch, publisher=False)
    cases = _selection_cases(collect())
    assert all(not case.startswith(_PUBLISHER_PATH + "::") for case in cases)
    assert _RECONCILIATION_PATH + "::test_reconciliation" in cases


def test_main_evidence_selection_retains_all_original_targets_once(tmp_path, monkeypatch):
    argv, _, collect = _select_main_fixture(tmp_path, monkeypatch)
    assert tuple(argv[:len(_REQUIRED_MAIN_TARGETS)]) == _REQUIRED_MAIN_TARGETS
    cases = _selection_cases(collect())
    assert len(cases) == len(set(cases))
    assert all(cases.count(path + "::test_previous_native_target") == 1 for path in _REQUIRED_MAIN_TARGETS)


@pytest.mark.parametrize("target", _REQUIRED_MAIN_TARGETS)
def test_main_evidence_selection_fails_when_any_original_target_is_missing(tmp_path, monkeypatch, target):
    _, _, collect = _select_main_fixture(tmp_path, monkeypatch)
    (tmp_path / target).unlink()
    result = collect()
    assert result.returncode == 4
    assert "file or directory not found: " + target in result.stderr


@pytest.mark.parametrize("intruder", [
    "test_unrelated_publisher.py",
    "fixture_child/test_publish_actions_handoff.py",
    "test_publish_actions_handoff_extra.py",
])
def test_main_evidence_selection_never_imports_unlisted_or_nested_files(tmp_path, monkeypatch, intruder):
    _, write, collect = _select_main_fixture(tmp_path, monkeypatch)
    baseline = _selection_cases(collect())
    write("entregar-issue/tests/" + intruder, "raise AssertionError('unrelated test was imported')\n")
    assert _selection_cases(collect()) == baseline
