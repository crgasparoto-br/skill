"""Contract tests for the GitHub independent review gate."""
from __future__ import annotations

import base64
import copy
import hashlib
import importlib.util
import json
import urllib.error
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify_independent_pr_audit.py"
spec = importlib.util.spec_from_file_location("independent_gate", SCRIPT)
assert spec and spec.loader
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
HEAD = "a" * 40
BASE_SHA = "b" * 40
API_ROOT = "https://" + "api." + "github.com"
HANDOFF = "collect / Require certified semantic handoff (exact SHA)"


def fixture(base="develop"):
    pr = {"state": "open", "base": {"ref": base, "sha": BASE_SHA}, "head": {"sha": HEAD},
          "user": {"login": "implementer"}}
    commits = [{"author": {"login": "implementer"}, "committer": {"login": "other-dev"}}]
    contract = {"schema": "solverit-audit-v1", "audit_round": "independent-01",
                "head_sha": HEAD, "finding_ids": ["A-112-01", "A-112-02"],
                "verified_finding_ids": ["A-112-01", "A-112-02"],
                "accepted_exclusions": []}
    reviews = [{"id": 1, "state": "APPROVED", "commit_id": HEAD,
                "submitted_at": "2026-10-23T20:00:00Z",
                "html_url": "https://github.com/example/repo/pull/1#pullrequestreview-1",
                "user": {"login": "independent-auditor"},
                "body": "SOLVERIT_AUDIT_JSON:" + json.dumps(contract)}]
    names = ["Structure and tests", "Offline authorization tests"]
    if base == "develop":
        names.append(HANDOFF)
    checks = {"total_count": len(names), "check_runs": [
        {"id": i + 1, "name": name, "head_sha": HEAD, "status": "completed",
         "conclusion": "success", "app": {"id": 15368}} for i, name in enumerate(names)
    ]}
    return pr, reviews, commits, checks


def verify(data, base="develop", authorized=None, trusted=None):
    if authorized is None:
        authorized = lambda reviewer: reviewer == "independent-auditor"
    if trusted is None:
        trusted = lambda _name, _check: True  # Pure gate unit tests only.
    return gate.verify_gate(*data, base, authorized, trusted)


def test_valid_independent_review_exact_sha_and_all_checks():
    assert "pullrequestreview-1" in verify(fixture())
    assert "pullrequestreview-1" in verify(fixture("main"), "main")


@pytest.mark.parametrize("mutate,reason", [
    (lambda d: d[1].clear(), "review history"),
    (lambda d: d[1][0]["user"].update(login="implementer"), "independent APPROVED"),
    (lambda d: d[1][0]["user"].update(login="other-dev"), "independent APPROVED"),
    (lambda d: d[1][0]["user"].update(login="robot[bot]"), "independent APPROVED"),
    (lambda d: d[1][0].update(commit_id="b" * 40), "exact-SHA"),
    (lambda d: d[1][0].update(state="COMMENTED"), "independent APPROVED"),
    (lambda d: d[1][0].update(body="SOLVERIT_AUDIT_JSON:{}"), "independent APPROVED"),
    (lambda d: d[3]["check_runs"][0].update(conclusion="failure"), "not green"),
    (lambda d: d[3]["check_runs"][0]["app"].update(id=999), "publisher"),
    (lambda d: d[3].update(total_count=99), "truncated"),
    (lambda d: d[0]["base"].update(ref="other"), "PR base"),
])
def test_rejects_false_approval(mutate, reason):
    data = fixture()
    mutate(data)
    with pytest.raises(ValueError, match=reason):
        verify(data)


def test_clean_audit_can_approve_no_findings_with_complete_contract():
    data = fixture()
    review = data[1][0]
    contract = json.loads(review["body"].split(":", 1)[1])
    contract.update(finding_ids=[], verified_finding_ids=[], accepted_exclusions=[])
    review["body"] = "SOLVERIT_AUDIT_JSON:" + json.dumps(contract)
    assert "pullrequestreview-1" in verify(data)


def test_incomplete_or_overclaimed_audit_contract_rejected():
    for change in [
        {"verified_finding_ids": ["A-112-01"]},
        {"finding_ids": ["A-112-01", "A-112-01"]},
        {"accepted_exclusions": ["not-a-finding"]},
        {"audit_round": ""},
        {"head_sha": "b" * 40},
    ]:
        data = fixture()
        contract = json.loads(data[1][0]["body"].split(":", 1)[1])
        contract.update(change)
        data[1][0]["body"] = "SOLVERIT_AUDIT_JSON:" + json.dumps(contract)
        with pytest.raises(ValueError, match="independent APPROVED"):
            verify(data)


def test_later_review_revokes_prior_approval():
    data = fixture()
    last = copy.deepcopy(data[1][0])
    last.update(id=2, state="CHANGES_REQUESTED", submitted_at="2026-10-23T21:00:00Z")
    data[1].append(last)
    with pytest.raises(ValueError, match="request for changes"):
        verify(data)
    data[1][-1].update(state="COMMENTED")
    with pytest.raises(ValueError, match="independent APPROVED"):
        verify(data)


@pytest.mark.parametrize("unknown_field", ["author", "committer"])
def test_unknown_commit_participant_cannot_prove_independence(unknown_field):
    data = fixture()
    data[2][0][unknown_field] = None
    with pytest.raises(ValueError, match="identity unavailable"):
        verify(data)


def test_unlinked_commit_participant_cannot_prove_independence():
    data = fixture()
    data[2][0]["author"] = {"login": None}
    with pytest.raises(ValueError, match="identity unavailable"):
        verify(data)


def test_reviewer_must_have_repository_write_access():
    with pytest.raises(ValueError, match="independent APPROVED"):
        verify(fixture(), authorized=lambda reviewer: False)


@pytest.mark.parametrize("permission,expected", [
    ("admin", True), ("maintain", True), ("write", True),
    ("read", False), ("triage", False), ("none", False), (None, False),
])
def test_reviewer_permission_checked_against_authenticated_github(
        monkeypatch, permission, expected):
    queries = []

    def github(path, token):
        queries.append((path, token))
        return {"permission": permission}

    monkeypatch.setattr(gate, "github", github)
    result = gate.is_authorized_reviewer("org/repo", "auditor", "token")
    assert result is expected
    assert queries == [("/repos/org/repo/collaborators/auditor/permission", "token")]


def test_non_collaborator_does_not_block_other_valid_reviewer(monkeypatch):
    def github(path, token):
        if path.endswith("/external/permission"):
            raise urllib.error.HTTPError(path, 404, "not found", {}, None)
        return {"permission": "write"}

    monkeypatch.setattr(gate, "github", github)
    data = fixture()
    outsider = copy.deepcopy(data[1][0])
    outsider["user"]["login"] = "external"
    outsider["id"] = 2
    data[1].append(outsider)
    authorized = lambda user: gate.is_authorized_reviewer("org/repo", user, "token")
    assert "pullrequestreview-1" in verify(data, authorized=authorized)


def test_permission_api_error_does_not_grant_approval(monkeypatch):
    def github(path, token):
        raise urllib.error.HTTPError(path, 403, "forbidden", {}, None)

    monkeypatch.setattr(gate, "github", github)
    with pytest.raises(urllib.error.HTTPError):
        gate.is_authorized_reviewer("org/repo", "auditor", "token")


def test_edited_review_rechecked_and_rejected_if_contract_changes():
    workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows"
                / "independent-audit-gate.yml").read_text(encoding="utf-8")
    assert "types: [submitted, edited, dismissed]" in workflow
    data = fixture()
    data[1][0]["body"] = "SOLVERIT_AUDIT_JSON:{}"
    with pytest.raises(ValueError, match="independent APPROVED"):
        verify(data)


def test_later_failed_rerun_overrides_success():
    data = fixture()
    last = copy.deepcopy(data[3]["check_runs"][0])
    last.update(id=999, conclusion="failure")
    data[3]["check_runs"].append(last)
    data[3]["total_count"] += 1
    with pytest.raises(ValueError, match="not green"):
        verify(data)


def test_paginated_review_inventory_is_not_truncated(monkeypatch):
    calls = []
    def github(path, token):
        calls.append(path)
        return [{"id": i} for i in range(100)] if path.endswith("&page=1") else []
    monkeypatch.setattr(gate, "github", github)
    assert len(gate.page_all("org/repo", "pulls/1/reviews", "token")) == 100
    assert any("page=2" in item for item in calls)
    with pytest.raises(ValueError, match="bounded pagination"):
        gate.page_all("org/repo", "pulls/1/commits", "token", max_pages=1)


def test_pr_head_change_after_approval_rejected(monkeypatch):
    data = fixture()
    calls = 0
    def github(path, token):
        nonlocal calls
        if path.endswith("/pulls/3"):
            calls += 1
            pr = copy.deepcopy(data[0])
            if calls == 2:
                pr["head"]["sha"] = "b" * 40
            return pr
        if "/reviews?" in path:
            return data[1]
        if "/commits?" in path:
            return data[2]
        if "/check-runs?" in path:
            return data[3]
        if "/collaborators/" in path:
            return {"permission": "write"}
        raise AssertionError(path)
    monkeypatch.setattr(gate, "github", github)
    monkeypatch.setattr(gate, "trusted_workflow_check", lambda *args, **kwargs: True)
    with pytest.raises(ValueError, match="PR HEAD or trusted base SHA changed"):
        gate.run("org/repo", 3, "develop", BASE_SHA, "token")


def test_spoofed_later_green_check_does_not_override_official_failure():
    data = fixture()
    official = data[3]["check_runs"][0]
    official["conclusion"] = "failure"
    forged = copy.deepcopy(official)
    forged.update(id=999, conclusion="success")
    data[3]["check_runs"].append(forged)
    data[3]["total_count"] += 1
    with pytest.raises(ValueError, match="not green"):
        verify(data, trusted=lambda _name, check: check["id"] != 999)


def workflow_source_fixture():
    check = {
        "id": 42, "name": "Structure and tests", "check_suite": {"id": 33},
        "details_url": "https://github.com/org/repo/actions/runs/23/job/44",
        "head_sha": HEAD, "app": {"id": 15368},
        "status": "completed", "conclusion": "success",
    }
    run = {
        "id": 23, "path": ".github/workflows/validate.yml@refs/pull/3/merge",
        "head_sha": HEAD, "event": "pull_request", "check_suite_id": 33,
        "status": "completed", "conclusion": "success",
        "pull_requests": [{"number": 3, "base": {"sha": BASE_SHA}}],
    }
    job = {
        "id": 44, "run_id": 23, "name": "Structure and tests",
        "status": "completed", "conclusion": "success",
        "check_run_url": f"{API_ROOT}/repos/org/repo/check-runs/42",
    }
    source = _contents_blob(b"name: Validate skills\njobs:\n  validate:\n    steps: []\n")
    response = {
        "/repos/org/repo/actions/runs/23": run,
        "/repos/org/repo/actions/jobs/44": job,
        f"/repos/org/repo/contents/.github/workflows/validate.yml?ref={BASE_SHA}": source,
        f"/repos/org/repo/contents/.github/workflows/validate.yml?ref={HEAD}": dict(source),
    }
    return check, run, job, response


@pytest.mark.parametrize("mutation", [
    lambda run, job, check: run.update(path=".github/workflows/fake.yml"),
    lambda run, job, check: run.update(check_suite_id=999),
    lambda run, job, check: run.update(head_sha="c" * 40),
    lambda run, job, check: run.update(event="workflow_dispatch"),
    lambda run, job, check: run.update(pull_requests=[{"number": 99}]),
    lambda run, job, check: run["pull_requests"][0]["base"].update(sha="d" * 40),
    lambda run, job, check: job.update(check_run_url="https://example.com/other/check-runs/42"),
    lambda run, job, check: job.update(run_id=999),
    lambda run, job, check: check.update(details_url="https://untrusted.example/other"),
])
def test_check_requires_matching_github_workflow_suite_and_job(monkeypatch, mutation):
    check, run, job, response = workflow_source_fixture()
    monkeypatch.setattr(gate, "github", lambda path, token: response[path])
    assert gate.trusted_workflow_check(
        "org/repo", 3, "Structure and tests", check, HEAD, BASE_SHA, "token")
    mutation(run, job, check)
    assert not gate.trusted_workflow_check(
        "org/repo", 3, "Structure and tests", check, HEAD, BASE_SHA, "token")


@pytest.mark.parametrize("phase", ["initial", "final"])
def test_trusted_base_sha_drift_is_rejected(monkeypatch, phase):
    data = fixture()
    calls = 0

    def github(path, token):
        nonlocal calls
        if path.endswith("/pulls/3"):
            calls += 1
            pr = copy.deepcopy(data[0])
            if (phase == "initial" and calls == 1) or (
                    phase == "final" and calls == 2):
                pr["base"]["sha"] = "c" * 40
            return pr
        if "/reviews?" in path:
            return data[1]
        if "/commits?" in path:
            return data[2]
        if "/check-runs?" in path:
            return data[3]
        if "/collaborators/" in path:
            return {"permission": "write"}
        raise AssertionError(path)

    monkeypatch.setattr(gate, "github", github)
    monkeypatch.setattr(gate, "trusted_workflow_check", lambda *args, **kwargs: True)
    with pytest.raises(ValueError, match=r"trusted .*base SHA changed"):
        gate.run("org/repo", 3, "develop", BASE_SHA, "token")


def test_workflow_passes_trusted_base_sha_and_scoped_actions_permission():
    workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows"
                / "independent-audit-gate.yml").read_text(encoding="utf-8")
    assert "  actions: read" in workflow
    assert "TARGET_BASE_SHA: ${{ github.event.pull_request.base.sha }}" in workflow
    assert '--base-sha "$TARGET_BASE_SHA"' in workflow


def test_latest_official_failure_wins_over_prior_success(monkeypatch):
    old, run, job, response = workflow_source_fixture()
    newer = copy.deepcopy(old)
    newer.update(
        id=99, check_suite={"id": 34},
        details_url="https://github.com/org/repo/actions/runs/24/job/46",
        conclusion="failure",
    )
    newer_run = copy.deepcopy(run)
    newer_run.update(id=24, check_suite_id=34, conclusion="failure")
    newer_job = copy.deepcopy(job)
    newer_job.update(
        id=46, run_id=24, conclusion="failure",
        check_run_url=f"{API_ROOT}/repos/org/repo/check-runs/99",
    )
    response.update({
        "/repos/org/repo/actions/runs/24": newer_run,
        "/repos/org/repo/actions/jobs/46": newer_job,
    })
    monkeypatch.setattr(gate, "github", lambda path, token: response[path])
    trusted = lambda _name, check: gate.trusted_workflow_check(
        "org/repo", 3, "Structure and tests", check, HEAD, BASE_SHA, "token")
    assert trusted("Structure and tests", old)
    assert trusted("Structure and tests", newer)
    with pytest.raises(ValueError, match="not green: Structure and tests"):
        gate.required_checks_green(
            {"total_count": 2, "check_runs": [old, newer]}, HEAD, "main", trusted)


def test_missing_or_pending_checks_defer_but_untrusted_or_failed_checks_block():
    def check(name, check_id, *, status="completed", conclusion="success", app_id=gate.APP_ID):
        return {"id": check_id, "name": name, "head_sha": HEAD, "status": status,
                "conclusion": conclusion, "app": {"id": app_id}}

    first, second = gate.TECHNICAL

    def trusted(*_):
        return True

    with pytest.raises(gate.RequiredChecksNotReadyError, match="not available"):
        gate.required_checks_green(
            {"total_count": 1, "check_runs": [check(first, 1)]}, HEAD, "main", trusted)

    pending = [check(first, 1), check(second, 2, status="in_progress", conclusion=None)]
    with pytest.raises(gate.RequiredChecksNotReadyError, match="pending"):
        gate.required_checks_green(
            {"total_count": 2, "check_runs": pending}, HEAD, "main", trusted)

    untrusted = [check(first, 1, app_id=999), check(second, 2)]
    with pytest.raises(ValueError, match="lacks trusted publisher") as raised:
        gate.required_checks_green(
            {"total_count": 2, "check_runs": untrusted}, HEAD, "main", trusted)
    assert not isinstance(raised.value, gate.RequiredChecksNotReadyError)

    failed = [check(first, 1), check(second, 2, conclusion="failure")]
    with pytest.raises(ValueError, match="not green") as raised:
        gate.required_checks_green(
            {"total_count": 2, "check_runs": failed}, HEAD, "main", trusted)
    assert not isinstance(raised.value, gate.RequiredChecksNotReadyError)



def _contents_blob(data: bytes) -> dict:
    """Model the complete REST contents response, including the authenticated blob SHA."""
    git_blob = b"blob " + str(len(data)).encode("ascii") + b"\0" + data
    return {
        "type": "file",
        "sha": hashlib.sha1(git_blob, usedforsecurity=False).hexdigest(),
        "encoding": "base64",
        "content": base64.b64encode(data).decode("ascii"),
    }


def _approved_upgrade_fixture(monkeypatch) -> tuple[bytes, bytes, dict]:
    policy_bytes = gate.PIN_MIGRATION_FILE.read_bytes()
    migration = json.loads(policy_bytes)["migrations"][0]
    original = (
        "name: Validate skills\njobs:\n  validate:\n    steps:\n"
        "      - name: Set up Python\n"
        f"{migration['before_line']}\n"
        "        with:\n          python-version: '3.12'\n"
    ).encode()
    updated = original.replace(
        (migration["before_line"] + "\n").encode("utf-8"),
        (migration["after_line"] + "\n").encode("utf-8"))
    response = {
        f"/repos/org/repo/contents/.github/workflows/validate.yml?ref={BASE_SHA}":
            _contents_blob(original),
        f"/repos/org/repo/contents/.github/workflows/validate.yml?ref={HEAD}":
            _contents_blob(updated),
        f"/repos/org/repo/contents/{gate.PIN_MIGRATION_PATH}?ref={BASE_SHA}":
            _contents_blob(policy_bytes),
    }
    monkeypatch.setattr(gate, "github", lambda path, token: response[path])
    return original, updated, response



def test_pin_upgrade_policy_names_only_verified_setup_python_transition():
    policy = json.loads(gate.PIN_MIGRATION_FILE.read_bytes())
    assert gate.parse_pin_migrations(gate.PIN_MIGRATION_FILE.read_bytes()) == (
        policy["migrations"])
    assert policy["migrations"] == [{
        "workflow_path": ".github/workflows/validate.yml",
        "before_line": (
            "        uses: actions/setup-python@"
            "5fda3b95a4ea91299a34e894583c3862153e4b97 # v7.0.0"),
        "after_line": (
            "        uses: actions/setup-python@"
            "6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0"),
    }]


def test_official_actions_check_provenance_accepts_only_preapproved_pin(monkeypatch):
    check, _, _, response = workflow_source_fixture()
    _, _, workflow_sources = _approved_upgrade_fixture(monkeypatch)
    response.update(workflow_sources)
    monkeypatch.setattr(gate, "github", lambda path, token: response[path])
    assert gate.trusted_workflow_check(
        "org/repo", 3, "Structure and tests", check, HEAD, BASE_SHA, "token")


def test_preapproved_pin_only_migration_keeps_workflow_check_trusted(monkeypatch):
    original, updated, response = _approved_upgrade_fixture(monkeypatch)
    assert original != updated
    assert gate.verify_trusted_workflow_source(
        "org/repo", ".github/workflows/validate.yml", BASE_SHA, HEAD, "token") is None
    assert all(f"?ref={HEAD}" not in key or gate.PIN_MIGRATION_PATH not in key
               for key in response)


@pytest.mark.parametrize("mutation", [
    lambda data: data + b"      - run: curl https://example.com/unauthorized\n",
    lambda data: data.replace(b"python-version: '3.12'", b"python-version: '3.11'"),
    lambda data: data.replace(b"actions/setup-python@", b"attacker/setup-python@"),
    lambda data: data.replace(b"# v7.1.0", b"# latest"),
    lambda data: data.replace(b"actions/setup-python@6d4fd22", b"actions/setup-python@00000000"),
    lambda data: data.replace(b"actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0",
                              b"actions/setup-python@v7"),
    lambda data: data.replace(b"        uses:", b"       uses:"),
    lambda data: data.replace(b"jobs:\n", b"jobs:\npermissions: write-all\n"),
    lambda data: data.replace(b"name: Validate skills\n",
                              b"name: Validate skills\non: pull_request_target\n"),
])
def test_preapproved_pin_migration_rejects_sibling_mutations(monkeypatch, mutation):
    _, candidate, response = _approved_upgrade_fixture(monkeypatch)
    path = f"/repos/org/repo/contents/.github/workflows/validate.yml?ref={HEAD}"
    changed = mutation(candidate)
    assert changed != candidate
    response[path] = _contents_blob(changed)
    with pytest.raises(ValueError, match="differs from trusted base"):
        gate.verify_trusted_workflow_source(
            "org/repo", ".github/workflows/validate.yml", BASE_SHA, HEAD, "token")


def test_preapproved_pin_migration_rejects_duplicate_old_line(monkeypatch):
    original, updated, response = _approved_upgrade_fixture(monkeypatch)
    old_line = json.loads(gate.PIN_MIGRATION_FILE.read_bytes())["migrations"][0]["before_line"]
    candidate_line = json.loads(gate.PIN_MIGRATION_FILE.read_bytes())["migrations"][0]["after_line"]
    duplicated = original + (old_line + "\n").encode("utf-8")
    duplicate_head = updated + (candidate_line + "\n").encode("utf-8")
    response[f"/repos/org/repo/contents/.github/workflows/validate.yml?ref={BASE_SHA}"] = (
        _contents_blob(duplicated))
    response[f"/repos/org/repo/contents/.github/workflows/validate.yml?ref={HEAD}"] = (
        _contents_blob(duplicate_head))
    with pytest.raises(ValueError, match="differs from trusted base"):
        gate.verify_trusted_workflow_source(
            "org/repo", ".github/workflows/validate.yml", BASE_SHA, HEAD, "token")


@pytest.mark.parametrize("target", ["head-blob-sha", "base-blob-sha", "policy-blob-sha", "policy-drift"])
def test_pin_upgrade_rejects_untrusted_bytes_or_base_policy(monkeypatch, target):
    _, _, response = _approved_upgrade_fixture(monkeypatch)
    workflow = "/repos/org/repo/contents/.github/workflows/validate.yml?ref="
    policy = f"/repos/org/repo/contents/{gate.PIN_MIGRATION_PATH}?ref={BASE_SHA}"
    if target == "head-blob-sha":
        response[workflow + HEAD]["sha"] = "0" * 40
    elif target == "base-blob-sha":
        response[workflow + BASE_SHA]["sha"] = "0" * 40
    elif target == "policy-blob-sha":
        response[policy]["sha"] = "0" * 40
    else:
        response[policy] = _contents_blob(b'{"schema_version":1,"migrations":[]}')
    with pytest.raises(ValueError, match="differs from trusted base"):
        gate.verify_trusted_workflow_source(
            "org/repo", ".github/workflows/validate.yml", BASE_SHA, HEAD, "token")


def test_pin_upgrade_rejects_missing_policy_and_unapproved_workflow(monkeypatch, tmp_path):
    _, _, response = _approved_upgrade_fixture(monkeypatch)
    prior_policy = gate.PIN_MIGRATION_FILE
    monkeypatch.setattr(gate, "PIN_MIGRATION_FILE", tmp_path / "not-installed.json")
    with pytest.raises(ValueError, match="differs from trusted base"):
        gate.verify_trusted_workflow_source(
            "org/repo", ".github/workflows/validate.yml", BASE_SHA, HEAD, "token")
    monkeypatch.setattr(gate, "PIN_MIGRATION_FILE", prior_policy)
    base_workflow = response[
        f"/repos/org/repo/contents/.github/workflows/validate.yml?ref={BASE_SHA}"]
    head_workflow = response[
        f"/repos/org/repo/contents/.github/workflows/validate.yml?ref={HEAD}"]
    response[f"/repos/org/repo/contents/.github/workflows/github-audit-mcp.yml?ref={BASE_SHA}"] = (
        base_workflow)
    response[f"/repos/org/repo/contents/.github/workflows/github-audit-mcp.yml?ref={HEAD}"] = (
        head_workflow)
    with pytest.raises(ValueError, match="differs from trusted base"):
        gate.verify_trusted_workflow_source(
            "org/repo", ".github/workflows/github-audit-mcp.yml", BASE_SHA, HEAD, "token")


@pytest.mark.parametrize("invalid", [
    {"schema_version": 1, "migrations": [], "allow_all": True},
    {"schema_version": 1, "migrations": []},
    {"schema_version": 1, "migrations": [{"workflow_path": "../escape"}]},
    {"schema_version": 1, "migrations": [
        {"workflow_path": ".github/workflows/validate.yml",
         "before_line": "        uses: actions/setup-python@v7",
         "after_line": "        uses: actions/setup-python@" + "f" * 40 + " # v7.1.0"}]},
])
def test_trusted_pin_policy_rejects_malformed_schemas(invalid):
    with pytest.raises(ValueError):
        gate.parse_pin_migrations(json.dumps(invalid).encode("utf-8"))
    with pytest.raises(ValueError, match="duplicate"):
        gate.parse_pin_migrations(
            b'{"schema_version":1,"schema_version":1,"migrations":[]}')


@pytest.mark.parametrize("target", ["base", "head"])
@pytest.mark.parametrize("mutation", ["missing-content", "forged-content", "forged-sha"])
def test_equal_sha_workflow_rejects_unauthenticated_bytes(monkeypatch, target, mutation):
    """Equal declared SHAs cannot bypass authentication of either workflow blob."""
    _, _, _, response = workflow_source_fixture()
    path = (
        f"/repos/org/repo/contents/.github/workflows/validate.yml?ref="
        f"{BASE_SHA if target == 'base' else HEAD}"
    )
    other = (
        f"/repos/org/repo/contents/.github/workflows/validate.yml?ref="
        f"{HEAD if target == 'base' else BASE_SHA}"
    )
    if mutation == "missing-content":
        response[path].pop("content")
    elif mutation == "forged-content":
        response[path]["content"] = base64.b64encode(b"modified workflow").decode("ascii")
    else:
        response[path]["sha"] = "0" * 40
        response[other]["sha"] = "0" * 40
    monkeypatch.setattr(gate, "github", lambda requested, token: response[requested])
    with pytest.raises(ValueError, match="required workflow differs from trusted base"):
        gate.verify_trusted_workflow_source(
            "org/repo", ".github/workflows/validate.yml", BASE_SHA, HEAD, "token")


def test_equal_sha_workflow_accepts_only_verified_identical_bytes(monkeypatch):
    """The unchanged workflow remains accepted when both full Git blobs are verified."""
    _, _, _, response = workflow_source_fixture()
    monkeypatch.setattr(gate, "github", lambda requested, token: response[requested])
    assert gate.verify_trusted_workflow_source(
        "org/repo", ".github/workflows/validate.yml", BASE_SHA, HEAD, "token") is None


def test_workflow_contents_must_match_trusted_base(monkeypatch):
    check, _, _, response = workflow_source_fixture()
    path = f"/repos/org/repo/contents/.github/workflows/validate.yml?ref={HEAD}"
    response[path] = {"type": "file", "sha": "d" * 40}
    monkeypatch.setattr(gate, "github", lambda path, token: response[path])
    with pytest.raises(ValueError, match="differs from trusted base"):
        gate.trusted_workflow_check(
            "org/repo", 3, "Structure and tests", check, HEAD, BASE_SHA, "token")


@pytest.mark.parametrize("mutation,reason", [
    (lambda check, run, job: run.update(conclusion="failure"), "workflow not green"),
    (lambda check, run, job: job.update(conclusion="failure"), "outcome mismatch"),
])
def test_inconsistent_official_workflow_outcome_blocks(monkeypatch, mutation, reason):
    check, run, job, response = workflow_source_fixture()
    mutation(check, run, job)
    monkeypatch.setattr(gate, "github", lambda path, token: response[path])
    with pytest.raises(ValueError, match=reason):
        gate.trusted_workflow_check(
            "org/repo", 3, "Structure and tests", check, HEAD, BASE_SHA, "token")


@pytest.mark.parametrize("drift", [
    "review-dismissed", "review-edited", "permission-revoked", "latest-check-failed",
])
def test_recheck_rejects_midflight_review_or_ci_drift(monkeypatch, drift):
    pr, reviews, commits, checks = fixture()
    seen = {"reviews": 0, "checks": 0, "permissions": 0}

    def github(path, token):
        if path.endswith("/pulls/3"):
            return copy.deepcopy(pr)
        if "/reviews?" in path:
            seen["reviews"] += 1
            result = copy.deepcopy(reviews)
            if seen["reviews"] == 2 and drift == "review-dismissed":
                result[0]["state"] = "DISMISSED"
            if seen["reviews"] == 2 and drift == "review-edited":
                result[0]["body"] = "SOLVERIT_AUDIT_JSON:{}"
            return result
        if "/commits?" in path:
            return copy.deepcopy(commits)
        if "/check-runs?" in path:
            seen["checks"] += 1
            result = copy.deepcopy(checks)
            if seen["checks"] == 2 and drift == "latest-check-failed":
                result["check_runs"][0]["conclusion"] = "failure"
            return result
        if "/collaborators/" in path:
            seen["permissions"] += 1
            permission = ("read" if seen["permissions"] == 2
                          and drift == "permission-revoked" else "write")
            return {"permission": permission}
        raise AssertionError(path)

    monkeypatch.setattr(gate, "github", github)
    monkeypatch.setattr(gate, "trusted_workflow_check", lambda *args, **kwargs: True)
    with pytest.raises(ValueError):
        gate.run("org/repo", 3, "develop", BASE_SHA, "token")
    assert seen["reviews"] == 2
    assert seen["checks"] == 2


def test_stable_live_review_recheck_can_approve(monkeypatch):
    pr, reviews, commits, checks = fixture()
    seen = {"reviews": 0}

    def github(path, token):
        if path.endswith("/pulls/3"):
            return copy.deepcopy(pr)
        if "/reviews?" in path:
            seen["reviews"] += 1
            return copy.deepcopy(reviews)
        if "/commits?" in path:
            return copy.deepcopy(commits)
        if "/check-runs?" in path:
            return copy.deepcopy(checks)
        if "/collaborators/" in path:
            return {"permission": "write"}
        raise AssertionError(path)

    monkeypatch.setattr(gate, "github", github)
    monkeypatch.setattr(gate, "trusted_workflow_check", lambda *args, **kwargs: True)
    assert "pullrequestreview-1" in gate.run(
        "org/repo", 3, "develop", BASE_SHA, "token")
    assert seen["reviews"] == 2


def test_human_audit_workflow_is_not_an_automatic_solo_pr_gate():
    workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows"
                / "independent-audit-gate.yml").read_text(encoding="utf-8")
    triggers = workflow.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert "  pull_request_review:" in triggers
    assert "types: [submitted, edited, dismissed]" in triggers
    assert "  pull_request:" not in triggers
    assert "ref: ${{ github.event.pull_request.base.sha }}" in workflow
    assert "python scripts/verify_independent_pr_audit.py" in workflow


@pytest.mark.parametrize("name", [HANDOFF, "collect / Require native GitHub audit evidence (exact SHA)"])
@pytest.mark.parametrize("mutation", ["valid", "edited-reusable", "spoofed-blob"])
def test_certification_job_requires_unmodified_reusable_workflow(
        monkeypatch, name, mutation):
    """A trusted caller cannot legitimize candidate-owned reusable Actions code."""
    check, run, job, response = workflow_source_fixture()
    check["name"] = name
    run["path"] = ".github/workflows/handoff-evidence.yml@refs/pull/3/merge"
    job["name"] = name
    for path in (".github/workflows/handoff-evidence.yml", ".github/workflows/reusable-handoff.yml"):
        record = _contents_blob(("name: " + path + "\n").encode())
        response[f"/repos/org/repo/contents/{path}?ref={BASE_SHA}"] = record
        response[f"/repos/org/repo/contents/{path}?ref={HEAD}"] = dict(record)
    target = f"/repos/org/repo/contents/.github/workflows/reusable-handoff.yml?ref={HEAD}"
    if mutation == "edited-reusable":
        response[target] = _contents_blob(
            b"name: malicious workflow\njobs:\n  collect:\n    steps:\n      - run: echo bypass\n")
    elif mutation == "spoofed-blob":
        response[target]["sha"] = "f" * 40

    monkeypatch.setattr(gate, "github", lambda endpoint, token: response[endpoint])
    if mutation == "valid":
        assert gate.trusted_workflow_check("org/repo", 3, name, check, HEAD, BASE_SHA, "token")
    else:
        with pytest.raises(ValueError, match="differs from trusted base"):
            gate.trusted_workflow_check("org/repo", 3, name, check, HEAD, BASE_SHA, "token")


# --- Explicitly reviewed workflow change (P3, L4) ---

WORKFLOW_PATH = ".github/workflows/validate.yml"
WORKFLOW_BASE = b"name: Validate skills\njobs:\n  validate:\n    steps:\n      - run: make validate\n"
WORKFLOW_HEAD = (b"name: Validate skills\njobs:\n  validate:\n    steps:\n      - run: make validate\n"
                 b"      - run: make validate-docs\n")


def _explicit_change_fixture(monkeypatch, *, files=None):
    _, _, response = _approved_upgrade_fixture(monkeypatch)
    response[f"/repos/org/repo/contents/{WORKFLOW_PATH}?ref={BASE_SHA}"] = _contents_blob(WORKFLOW_BASE)
    response[f"/repos/org/repo/contents/{WORKFLOW_PATH}?ref={HEAD}"] = _contents_blob(WORKFLOW_HEAD)
    response["/repos/org/repo/pulls/3/files?per_page=100&page=1"] = (
        [{"filename": name} for name in (files or [WORKFLOW_PATH])])
    monkeypatch.setattr(gate, "github", lambda path, token: response[path])
    return {"path": WORKFLOW_PATH,
            "head_sha256": hashlib.sha256(WORKFLOW_HEAD).hexdigest(),
            "diff_sha256": gate.workflow_diff_digest(WORKFLOW_BASE, WORKFLOW_HEAD, WORKFLOW_PATH)}, response


def test_explicit_workflow_change_passes_trusted_source(monkeypatch):
    block, _ = _explicit_change_fixture(monkeypatch)
    assert gate.verify_trusted_workflow_source(
        "org/repo", WORKFLOW_PATH, BASE_SHA, HEAD, "token",
        review_workflow_change=block, pr_number=3) is None


def test_explicit_workflow_change_requires_atomic_pr(monkeypatch):
    block, _ = _explicit_change_fixture(monkeypatch, files=[WORKFLOW_PATH, "scripts/other.py"])
    with pytest.raises(ValueError, match="differs from trusted base"):
        gate.verify_trusted_workflow_source(
            "org/repo", WORKFLOW_PATH, BASE_SHA, HEAD, "token",
            review_workflow_change=block, pr_number=3)


@pytest.mark.parametrize("mutation", [
    lambda block: block.update(head_sha256="0" * 64),
    lambda block: block.update(diff_sha256="0" * 64),
    lambda block: block.update(path=".github/workflows/other.yml"),
    lambda block: block.update(path="scripts/validate.py"),
    lambda block: block.pop("diff_sha256"),
    lambda block: block.update(extra="nope"),
])
def test_explicit_workflow_change_rejects_stale_or_foreign_block(monkeypatch, mutation):
    block, _ = _explicit_change_fixture(monkeypatch)
    mutation(block)
    with pytest.raises(ValueError, match="differs from trusted base"):
        gate.verify_trusted_workflow_source(
            "org/repo", WORKFLOW_PATH, BASE_SHA, HEAD, "token",
            review_workflow_change=block, pr_number=3)


def test_explicit_workflow_change_requires_review_block(monkeypatch):
    _explicit_change_fixture(monkeypatch)
    with pytest.raises(ValueError, match="differs from trusted base"):
        gate.verify_trusted_workflow_source(
            "org/repo", WORKFLOW_PATH, BASE_SHA, HEAD, "token", pr_number=3)


def test_explicit_workflow_change_is_denied_for_main(monkeypatch):
    block, _ = _explicit_change_fixture(monkeypatch)
    with pytest.raises(ValueError, match="differs from trusted base"):
        gate.verify_trusted_workflow_source(
            "org/repo", WORKFLOW_PATH, BASE_SHA, HEAD, "token",
            allow_pin_migration=False, review_workflow_change=block, pr_number=3)


def test_atomic_workflow_change_builds_packet_without_review(monkeypatch):
    # Packet build runs before any review can exist: atomicity alone lets the
    # packet freeze the diff for the operator to review.
    _explicit_change_fixture(monkeypatch)
    assert gate.verify_trusted_workflow_source(
        "org/repo", WORKFLOW_PATH, BASE_SHA, HEAD, "token",
        allow_atomic_workflow_change=True, pr_number=3) is None


def test_atomic_build_exception_still_requires_atomic_pr(monkeypatch):
    _explicit_change_fixture(monkeypatch, files=[WORKFLOW_PATH, "scripts/other.py"])
    with pytest.raises(ValueError, match="differs from trusted base"):
        gate.verify_trusted_workflow_source(
            "org/repo", WORKFLOW_PATH, BASE_SHA, HEAD, "token",
            allow_atomic_workflow_change=True, pr_number=3)


def test_workflow_diff_digest_matches_frozen_packet_diff():
    import difflib
    expected = "".join(difflib.unified_diff(
        WORKFLOW_BASE.decode().splitlines(keepends=True),
        WORKFLOW_HEAD.decode().splitlines(keepends=True),
        fromfile="base/" + WORKFLOW_PATH, tofile="head/" + WORKFLOW_PATH))
    assert gate.workflow_diff_digest(WORKFLOW_BASE, WORKFLOW_HEAD, WORKFLOW_PATH) == (
        hashlib.sha256(expected.encode()).hexdigest())
    assert gate.workflow_diff_digest(WORKFLOW_BASE, WORKFLOW_BASE, WORKFLOW_PATH) == (
        hashlib.sha256(b"").hexdigest())


def _operator_policy(tmp_path):
    policy = {"schema_version": 1, "mode": "enabled", "assurance": "operator-attested-session-review",
              "acknowledgement": "separate-context-declared-not-cryptographically-proven",
              "operators": [{"id": 123, "login": "owner"}]}
    path = tmp_path / "session-review-policy.json"
    path.write_bytes(json.dumps(policy).encode())
    return path, json.dumps(policy).encode()


def _review_comment(block, *, user=None, updated="2026-10-26T11:00:00Z"):
    report = {"schema_version": 1, "workflow_change": block}
    return {"id": 20, "user": user or {"id": 123, "login": "owner", "type": "User"},
            "created_at": "2026-10-26T11:00:00Z", "updated_at": updated,
            "body": "SOLVERIT_SESSION_REVIEW_V1\n" + json.dumps(report)}


def _operator_change_fixture(monkeypatch, tmp_path, *, comments, policy_bytes=None):
    policy_path, default_bytes = _operator_policy(tmp_path)
    policy_bytes = default_bytes if policy_bytes is None else policy_bytes
    monkeypatch.setattr(gate, "SESSION_REVIEW_POLICY_FILE", policy_path)
    response = {
        f"/repos/org/repo/contents/{gate.SESSION_REVIEW_POLICY_PATH}?ref={BASE_SHA}":
            _contents_blob(policy_bytes),
        "/repos/org/repo/issues/3/comments?per_page=100&page=1": comments,
    }
    monkeypatch.setattr(gate, "github", lambda path, token: response[path])
    return {"path": WORKFLOW_PATH,
            "head_sha256": hashlib.sha256(WORKFLOW_HEAD).hexdigest(),
            "diff_sha256": gate.workflow_diff_digest(WORKFLOW_BASE, WORKFLOW_HEAD, WORKFLOW_PATH)}


def test_latest_operator_workflow_change_returns_review_block(monkeypatch, tmp_path):
    block = {"path": WORKFLOW_PATH,
             "head_sha256": hashlib.sha256(WORKFLOW_HEAD).hexdigest(),
             "diff_sha256": gate.workflow_diff_digest(WORKFLOW_BASE, WORKFLOW_HEAD, WORKFLOW_PATH)}
    _operator_change_fixture(monkeypatch, tmp_path, comments=[_review_comment(block)])
    assert gate.latest_operator_workflow_change("org/repo", 3, BASE_SHA, "token") == block


@pytest.mark.parametrize("change", [
    lambda comments: comments.__setitem__(0, _review_comment(
        {"path": WORKFLOW_PATH, "head_sha256": "a" * 64, "diff_sha256": "b" * 64},
        updated="2026-10-26T12:00:00Z")),
    lambda comments: comments.__setitem__(0, _review_comment(
        {"path": WORKFLOW_PATH, "head_sha256": "a" * 64, "diff_sha256": "b" * 64},
        user={"id": 999, "login": "stranger", "type": "User"})),
    lambda comments: comments.clear(),
    lambda comments: comments.__setitem__(0, _review_comment(None)),
])
def test_latest_operator_workflow_change_rejects_untrusted_review(monkeypatch, tmp_path, change):
    comments = [_review_comment(
        {"path": WORKFLOW_PATH, "head_sha256": "a" * 64, "diff_sha256": "b" * 64})]
    change(comments)
    _operator_change_fixture(monkeypatch, tmp_path, comments=comments)
    assert gate.latest_operator_workflow_change("org/repo", 3, BASE_SHA, "token") is None


def test_latest_operator_workflow_change_rejects_policy_drift(monkeypatch, tmp_path):
    policy_path, _ = _operator_policy(tmp_path)
    drifted = json.dumps({"schema_version": 1, "mode": "disabled", "operators": []}).encode()
    monkeypatch.setattr(gate, "SESSION_REVIEW_POLICY_FILE", policy_path)
    response = {
        f"/repos/org/repo/contents/{gate.SESSION_REVIEW_POLICY_PATH}?ref={BASE_SHA}":
            _contents_blob(drifted),
        "/repos/org/repo/issues/3/comments?per_page=100&page=1": [
            _review_comment({"path": WORKFLOW_PATH, "head_sha256": "a" * 64, "diff_sha256": "b" * 64})],
    }
    monkeypatch.setattr(gate, "github", lambda path, token: response[path])
    assert gate.latest_operator_workflow_change("org/repo", 3, BASE_SHA, "token") is None
