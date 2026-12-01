"""Trust-boundary and real shell controls for web-only review entrypoints."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

from tests.test_session_review_runner import runner

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ("session-review.yml", "prepare-neutral-audit-packet.yml")


def workflow(name):
    # BaseLoader keeps the GitHub `on` key as text instead of YAML 1.1 boolean.
    return yaml.load((ROOT / ".github/workflows" / name).read_text(), Loader=yaml.BaseLoader)


def trusted_dispatch_step(job):
    matches = [
        step for step in job["steps"]
        if "scripts/dispatch_session_review.py" in step.get("run", "")
    ]
    assert len(matches) == 1
    return matches[0]


@pytest.mark.parametrize("name", WORKFLOWS)
def test_pinned_yaml_is_installed_before_dispatch_without_review_token(name):
    job = next(iter(workflow(name)["jobs"].values()))
    steps = job["steps"]
    installers = [
        step for step in steps
        if "scripts/install_trusted_workflow_yaml.py" in step.get("run", "")
    ]
    assert len(installers) == 1
    installer = installers[0]
    assert installer["run"] == (
        'python -IB "./scripts/install_trusted_workflow_yaml.py" "./requirements.lock.txt"'
    )
    assert "env" not in installer
    assert steps.index(installer) < steps.index(trusted_dispatch_step(job))


@pytest.mark.parametrize("valid_lock", [True, False])
def test_native_install_needs_only_the_existing_trusted_lock(tmp_path, valid_lock):
    steps = workflow("reusable-handoff.yml")["jobs"]["native_audit_evidence"]["steps"]
    installer = next(step for step in steps if step.get("name", "").startswith("Install pinned PyYAML"))
    trusted = tmp_path / ".trusted-native-audit"
    trusted.mkdir()
    lock = (ROOT / "requirements.lock.txt").read_text()
    if not valid_lock:
        lock = lock.replace("pyyaml==6.0.4", "pyyaml==6.0.3")
    (trusted / "requirements.lock.txt").write_text(lock)
    stub = tmp_path / "python"
    stub.write_text('#!/bin/sh\nprintf "%s\\n" "$*" > pip-args\ncat > pip-input\n')
    stub.chmod(0o755)
    result = subprocess.run(
        ["bash", "-c", installer["run"]],
        cwd=tmp_path,
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"},
        check=False,
    )
    assert "env" not in installer
    assert (result.returncode == 0) is valid_lock
    if valid_lock:
        assert (tmp_path / "pip-args").read_text().strip() == (
            "-I -m pip --isolated install --only-binary=:all: --no-deps "
            "--force-reinstall --require-hashes -r /dev/stdin"
        )
        assert (tmp_path / "pip-input").read_text().splitlines() == [
            "pyyaml==6.0.4 "
            "--hash=sha256:93bfb2459195406a518e2f487a9bbf01df240175f31e06f5a252ac6734c7bbf0"
        ]
    else:
        assert not (tmp_path / "pip-args").exists()


@pytest.mark.parametrize("name", WORKFLOWS)
def test_candidate_selected_refs_cannot_start_review_workflows(name):
    config = workflow(name)
    triggers = config["on"]
    # GitHub chooses default/base source for these events. Dispatch, workflow_call
    # and pull_request can select candidate source and must never enter this set.
    assert set(triggers) <= {"issue_comment", "issues", "workflow_run", "push", "pull_request_target"}
    assert not {"workflow_dispatch", "workflow_call", "pull_request"}.intersection(triggers)
    for event in ("push", "pull_request_target"):
        if event in triggers:
            assert set(triggers[event]["branches"]) == {"develop", "main"}
    job = next(iter(config["jobs"].values()))
    assert "(github.ref == 'refs/heads/develop' || github.ref == 'refs/heads/main') &&" in job["if"]
    assert "github.event.workflow_run.head_repository.full_name == github.repository" in job["if"]
    checkouts = [step for step in job["steps"] if step.get("uses", "").startswith("actions/checkout@")]
    assert len(checkouts) == 2
    bridge = checkouts[1]
    assert bridge["with"] == {"ref": "2b93611605dd1b9e905f9eda949333ed22e79cf9",
                              "path": ".trusted-develop-parity", "persist-credentials": "false"}
    assert "'refs/heads/main'" in bridge["if"] and "'crgasparoto-br/skill'" in bridge["if"]
    assert checkouts[0]["with"] == {"ref": "${{ github.workflow_sha }}", "persist-credentials": "false"}
    assert job["steps"].index(checkouts[0]) < next(i for i, step in enumerate(job["steps"]) if "run" in step)
    assert config["permissions"]["checks"] == ("write" if name == "session-review.yml" else "read")


def test_pr_head_changes_start_immediately_and_workflow_run_resumes_readiness():
    triggers = workflow("session-review.yml")["on"]
    pull_request_types = set(triggers["pull_request_target"]["types"])
    assert {"opened", "synchronize", "reopened", "ready_for_review", "edited"} <= pull_request_types
    assert set(triggers["workflow_run"]["workflows"]) == {
        "Validate skills", "Validate GitHub Audit MCP", "Collect and certify exact-SHA handoff",
        "Collect main exact-SHA native evidence",
    }


@pytest.mark.parametrize("name", WORKFLOWS)
def test_trusted_review_jobs_supply_same_authenticated_token_to_partial_handoff_reader(name):
    config = workflow(name)
    job = next(iter(config["jobs"].values()))
    step = trusted_dispatch_step(job)
    # The trusted packet and session-review readers both call the partial
    # handoff validator, which requires GITHUB_TOKEN for a live parent read.
    # This is an alias of the existing job-scoped Actions token, not a new
    # credential, an untrusted PR value or an authorization bypass.
    assert step["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert step["env"]["GITHUB_TOKEN"] == step["env"]["GH_TOKEN"]
    assert "GITHUB_API_URL" not in step["env"]  # Runner-owned endpoint.
    assert "GITHUB_TOKEN" not in job.get("env", {})  # Scoped to trusted step.


def test_packet_request_requires_certified_same_repo_run_or_explicit_pr_comment():
    config = workflow("prepare-neutral-audit-packet.yml")
    assert config["on"]["workflow_run"] == {
        "workflows": ["Collect and certify exact-SHA handoff", "Collect main exact-SHA native evidence"],
        "types": ["completed"]}
    assert config["on"]["issue_comment"] == {"types": ["created"]}
    condition = config["jobs"]["packet"]["if"]
    for required in (
        "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)",
        "github.event.workflow_run.event == 'pull_request'",
        "github.event.workflow_run.conclusion == 'success'",
        "github.event.workflow_run.head_repository.full_name == github.repository",
        "github.event.issue.pull_request",
        "github.event.comment.body == '/solverit-audit-packet'",
    ):
        assert required in condition
    assert set(config["permissions"].values()) == {"read"}


@pytest.mark.parametrize("automatic,targets,codes,expected,state", [
    (False, [[10, 9], [11, 8]], [0, 0], 0, "ready"),
    (True, [[10, 9]], [0], 0, "ready"),
    (True, [[10, 9]], [75], 0, "deferred"),
    (True, [[10, 9], [11, 8]], [0, 75], 0, "deferred"),
    (False, [[10, 9]], [75], 2, None),
    (True, [[10, 9], [11, 8]], [75, 2], 2, None),
    (True, [[10, 9]], [2], 2, None),
    (False, [[10, 9]], [2], 2, None),
    (False, [], [], 1, None),
], ids=["all-live-targets", "automatic-ready", "automatic-pending", "partial-batch-deferred",
        "manual-pending", "failure-is-not-a-deferral", "automatic-block", "manual-block", "no-target"])
def test_packet_shell_routes_live_targets_and_propagates_rejection(
    tmp_path, automatic, targets, codes, expected, state,
):
    job = workflow("prepare-neutral-audit-packet.yml")["jobs"]["packet"]
    step = trusted_dispatch_step(job)
    assert "${{" not in step["run"]  # Event fields are data, never generated shell/code.
    upload = next(item for item in job["steps"] if item.get("id") == "neutral")
    assert upload["if"] == "${{ steps.collect.outputs.state == 'ready' }}"
    trusted = tmp_path / "trusted"
    scripts = trusted / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "dispatch_session_review.py").write_bytes(
        (ROOT / "scripts" / "dispatch_session_review.py").read_bytes())
    (scripts / "verify_session_review.py").write_text(
        "import json, os\n"
        "PACKET_PENDING = 75\n"
        "def api(*args, **kwargs):\n"
        "    raise AssertionError('unrelated packet may not contact the parity proof')\n"
        "pages = linked_issue = None\n"
        "def resolve_targets(repo, event):\n"
        "    assert repo == event['repository']['full_name']\n"
        "    return event['test_targets']\n"
        "def evaluate(repo, number, issue, packet_out, *, defer_pending_packet=False):\n"
        "    assert defer_pending_packet == (os.environ['GITHUB_EVENT_NAME'] == 'workflow_run')\n"
        "    assert packet_out.name == 'review-packet.json'\n"
        "    code = json.loads(os.environ['TEST_CODES'])[str(number)]\n"
        "    if code == 0:\n"
        "        packet_out.parent.mkdir(parents=True, exist_ok=True)\n"
        "        packet_out.write_text(json.dumps({'repository':repo,'pull_request':number,'issue':issue}))\n"
        "    return code if code != 75 or defer_pending_packet else 2\n"
    )
    event = {
        "repository": {"full_name": "owner/repo"}, "test_targets": targets,
        "comment": {"body": "$(touch injected); python candidate/scripts/verify_session_review.py"},
        "inputs": {"ref": "candidate", "pull_request": "$(touch injected)"},
    }
    if automatic:
        event["workflow_run"] = {"event": "pull_request", "head_repository": {"full_name": "owner/repo"},
                                 "path": ".github/workflows/handoff-evidence.yml"}
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(event))
    packets, output, log, summary = (tmp_path / name for name in ("packets", "output", "collection.log", "summary.md"))
    environment = os.environ.copy()
    environment.update(
        REPOSITORY="owner/repo", GITHUB_EVENT_PATH=str(event_path), GITHUB_WORKSPACE=str(trusted),
        GITHUB_EVENT_NAME="workflow_run" if automatic else "issue_comment", GITHUB_STEP_SUMMARY=str(summary),
        PACKET_ROOT=str(packets), GITHUB_OUTPUT=str(output), COLLECTION_LOG=str(log),
        TEST_CODES=json.dumps(dict(zip((str(x[0]) for x in targets), codes, strict=True))),
    )
    completed = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=trusted, env=environment,
                               capture_output=True, text=True, check=False, timeout=15)
    assert completed.returncode == expected, completed.stderr
    assert not (trusted / "injected").exists()
    assert (output.read_text() if output.exists() else None) == (f"state={state}\n" if state else None)
    assert summary.exists() is (state == "deferred")
    if summary.exists():
        assert "No neutral packet was uploaded" in summary.read_text()
        assert "No readiness or approval asserted" in summary.read_text()
    successful = [number for (number, _), code in zip(targets, codes, strict=True) if code == 0]
    assert sorted(p.parent.name for p in packets.glob("*/review-packet.json")) == sorted(
        f"pr-{number}" for number in successful)


@pytest.mark.parametrize("reason,expected", [
    (runner.RequiredChecksNotReadyError("required exact-HEAD check not available: example"), 75),
    (runner.RequiredChecksNotReadyError("required exact-HEAD check pending: example"), 75),
    (ValueError("required exact-HEAD check not green: example"), 2),
    (ValueError("canonical issue changed since certification"), 2),
    (ValueError("trusted audit transport changed during review"), 2),
    (ValueError("exact-SHA evidence artifact missing or ambiguous"), 2),
    (ValueError("artifact transport digest mismatch"), 2),
])
def test_packet_defers_only_typed_pending_without_publishing(monkeypatch, tmp_path, reason, expected):
    head = "a" * 40
    monkeypatch.setattr(runner, "api", lambda *args, **kwargs: {"head": {"sha": head}})
    monkeypatch.setattr(runner, "target", lambda *args, **kwargs: ({}, {}))

    def fail(*args, **kwargs):
        raise reason

    monkeypatch.setattr(runner, "prepare", fail)
    monkeypatch.setattr(runner, "publish", lambda *a, **k: pytest.fail("advisory path cannot write a check"))
    monkeypatch.setattr(runner, "begin_check", lambda *a, **k: pytest.fail("advisory path cannot start a check"))
    packet = tmp_path / "review-packet.json"
    assert runner.evaluate("owner/repo", 1, 2, packet, defer_pending_packet=True) == expected
    assert not packet.exists()
    assert runner.evaluate("owner/repo", 1, 2, packet) == 2
    assert not packet.exists()


@pytest.mark.parametrize("conclusion", ["failure", "success"])
def test_completed_check_that_cannot_reopen_creates_new_pending_check(monkeypatch, conclusion):
    sha = "a" * 40
    previous = [{"id": 88, "head_sha": sha, "name": runner.CHECK_NAME,
                 "status": "completed", "conclusion": conclusion}]
    writes = []

    def api(path, *, method="GET", data=None):
        writes.append((method, path, data))
        if method == "PATCH":
            return dict(previous[0])  # GitHub preserved the terminal state.
        if method == "POST":
            return {"id": 89, "head_sha": sha, "name": runner.CHECK_NAME,
                    "status": "in_progress"}
        raise AssertionError("unexpected GitHub request")

    monkeypatch.setattr(runner, "api", api)
    assert runner.begin_check("owner/repo", sha, {"minimum_comment_id": 100}, previous) == 89
    assert [method for method, _, _ in writes] == ["PATCH", "POST"]
    assert writes[1][2]["head_sha"] == sha
    assert "minimum_comment_id" in writes[1][2]["output"]["text"]


@pytest.mark.parametrize("mutation", ["head_sha", "id", "name"])
def test_reopen_response_identity_drift_is_not_recovered_by_new_check(monkeypatch, mutation):
    sha = "a" * 40
    previous = [{"id": 88, "head_sha": sha, "name": runner.CHECK_NAME,
                 "status": "completed", "conclusion": "failure"}]
    changed = dict(previous[0])
    changed[mutation] = "b" * 40 if mutation == "head_sha" else (99 if mutation == "id" else "other")
    writes = []

    def api(path, *, method="GET", data=None):
        writes.append(method)
        assert method == "PATCH"
        return changed

    monkeypatch.setattr(runner, "api", api)
    with pytest.raises(ValueError, match="existing check identity changed"):
        runner.begin_check("owner/repo", sha, {}, previous)
    assert writes == ["PATCH"]


@pytest.mark.parametrize(("status", "conclusion"), [
    ("queued", None),
    ("in_progress", None),
    ("completed", "failure"),
])
def test_begin_check_accepts_only_non_authorizing_github_states(monkeypatch, status, conclusion):
    head = "a" * 40
    previous = [{"id": 11, "head_sha": head, "name": runner.CHECK_NAME,
                 "status": "completed", "conclusion": "failure"}]
    calls = []

    def api(path, *, method="GET", data=None):
        calls.append(method)
        if method == "PATCH":
            return dict(previous[0])
        if method == "POST":
            return {"id": 12, "name": runner.CHECK_NAME, "head_sha": head,
                    "status": status, "conclusion": conclusion}
        raise AssertionError("unexpected call")

    monkeypatch.setattr(runner, "api", api)
    assert runner.begin_check("owner/repo", head, {}, previous) == 12
    assert calls == ["PATCH", "POST"]


@pytest.mark.parametrize(("status", "conclusion"), [
    ("completed", "success"),
    ("completed", "neutral"),
    ("completed", "skipped"),
    ("completed", None),
    ("in_progress", "success"),
    ("queued", "success"),
    ("in_progress", "failure"),
    ("waiting", None),
])
def test_begin_check_rejects_states_that_could_bypass_review(monkeypatch, status, conclusion):
    head = "a" * 40

    def api(path, *, method="GET", data=None):
        assert method == "POST"
        return {"id": 12, "name": runner.CHECK_NAME, "head_sha": head,
                "status": status, "conclusion": conclusion}

    monkeypatch.setattr(runner, "api", api)
    with pytest.raises(ValueError, match="fail-closed state not confirmed"):
        runner.begin_check("owner/repo", head, {}, [])


def _trusted_publisher_for_routing_tests():
    from importlib import import_module
    return import_module("entregar-issue.tests.test_publish_actions_handoff")


@pytest.mark.parametrize("mode,expected", [("enabled", True), ("disabled", False)])
def test_session_routing_requires_policy_bytes_on_trusted_default_and_base(tmp_path, monkeypatch, mode, expected):
    fixtures = _trusted_publisher_for_routing_tests()
    publisher = fixtures.publisher
    raw = fixtures.session_policy_bytes(mode)
    consumer, base = fixtures.policy_checkout(tmp_path, raw, raw)
    queried = []

    def api(repo, endpoint):
        queried.append(endpoint)
        return fixtures.policy_response(raw)

    monkeypatch.setattr(publisher, "api_get", api)
    assert publisher.session_mode_active("owner/repo", base, consumer) is expected
    assert queried == ["contents/.github/session-review-policy.json?ref=" + base]


@pytest.mark.parametrize("tamper", ["different-base", "invalid-operator", "missing-file", "invalid-ref"])
def test_session_routing_refuses_policy_drift_and_invalid_authority(tmp_path, monkeypatch, tamper):
    fixtures = _trusted_publisher_for_routing_tests()
    publisher = fixtures.publisher
    policy = json.loads(fixtures.session_policy_bytes("enabled"))
    if tamper == "invalid-operator":
        policy["operators"] = [{"id": 0, "login": "invalid"}]
    raw = json.dumps(policy).encode()
    base_raw = raw + b" " if tamper == "different-base" else raw
    consumer, base = fixtures.policy_checkout(tmp_path, base_raw, None if tamper == "missing-file" else raw)
    if tamper == "invalid-ref":
        with pytest.raises(ValueError, match="protected-base SHA"):
            publisher.session_mode_active("owner/repo", "not-a-commit", consumer)
        return
    monkeypatch.setattr(publisher, "api_get", lambda *_: fixtures.policy_response(base_raw))
    with pytest.raises(ValueError, match=r"differs|policy is missing|operator identity"):
        publisher.session_mode_active("owner/repo", base, consumer)


def test_session_routing_preserves_legacy_when_policy_is_absent_on_both_sides(tmp_path, monkeypatch):
    fixtures = _trusted_publisher_for_routing_tests()
    publisher = fixtures.publisher
    from urllib.error import HTTPError

    consumer, base = fixtures.policy_checkout(tmp_path, None, None)

    def missing(*_):
        raise HTTPError("https://example.invalid", 404, "Not Found", None, None)

    monkeypatch.setattr(publisher, "api_get", missing)
    assert publisher.session_mode_active("owner/repo", base, consumer) is False


def test_session_routing_never_silently_downgrades_policy_missing_from_base(tmp_path, monkeypatch):
    fixtures = _trusted_publisher_for_routing_tests()
    publisher = fixtures.publisher
    from urllib.error import HTTPError

    consumer, base = fixtures.policy_checkout(tmp_path, None, fixtures.session_policy_bytes("enabled"))

    def missing(*_):
        raise HTTPError("https://example.invalid", 404, "Not Found", None, None)

    monkeypatch.setattr(publisher, "api_get", missing)
    with pytest.raises(ValueError, match="protected-base session policy unavailable"):
        publisher.session_mode_active("owner/repo", base, consumer)


def test_privileged_publisher_selects_trusted_default_not_pr_checkout():
    config = workflow("publish-handoff.yml")
    assert set(config["on"]) == {"workflow_run"}
    job = config["jobs"]["publish"]
    source_steps = [step for step in job["steps"] if step.get("uses", "").startswith("actions/checkout@")]
    assert len(source_steps) == 1
    assert source_steps[0]["with"]["ref"] == "${{ github.event.repository.default_branch }}"
    publisher = next(step for step in job["steps"] if "GH_TOKEN" in step.get("env", {}))
    assert publisher["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert publisher["run"].strip() == (
        'python entregar-issue/scripts/publish_actions_handoff.py '
        '--event "$GITHUB_EVENT_PATH" --skip-native-publication'
    )


def test_privileged_publisher_routes_require_successful_pr_producer():
    top = workflow("publish-handoff.yml")
    reuse = workflow("reusable-publish-handoff.yml")
    assert top["on"]["workflow_run"] == {
        "workflows": ["Collect and certify exact-SHA handoff"], "types": ["completed"],
    }
    assert set(reuse["on"]) == {"workflow_call"}
    for config in (top, reuse):
        guard = config["jobs"]["publish"]["if"]
        assert "github.event.workflow_run.conclusion == 'success'" in guard
        assert "github.event.workflow_run.event == 'pull_request'" in guard
    assert "github.event_name == 'workflow_run'" in reuse["jobs"]["publish"]["if"]


def test_reusable_privileged_publisher_pins_executed_tooling_and_separates_credentials():
    config = workflow("reusable-publish-handoff.yml")
    steps = config["jobs"]["publish"]["steps"]
    source = [step["with"] for step in steps if step.get("uses", "").startswith("actions/checkout@")]
    assert source == [
        {"ref": "${{ github.event.repository.default_branch }}", "fetch-depth": "0",
         "persist-credentials": "true"},
        {"repository": "${{ inputs.tooling-repository }}", "ref": "${{ job.workflow_sha }}",
         "path": ".handoff-tooling", "persist-credentials": "false"},
    ]
    privileged_steps = [step for step in steps if "GH_TOKEN" in step.get("env", {})]
    assert len(privileged_steps) == 1
    assert privileged_steps[0]["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert privileged_steps[0]["run"].startswith(
        "python .handoff-tooling/entregar-issue/scripts/publish_actions_handoff.py "
    )
