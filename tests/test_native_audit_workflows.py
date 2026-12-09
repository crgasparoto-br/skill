"""Native audit bootstrap preserves distinct technical and human approval gates."""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
HANDOFF = ROOT / ".github/workflows/reusable-handoff.yml"
CALLER = ROOT / ".github/workflows/handoff-evidence.yml"
PUBLISHER = ROOT / ".github/workflows/publish-handoff.yml"
SESSION = ROOT / ".github/workflows/session-review.yml"


def workflow(path: Path) -> dict:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def test_native_and_legacy_routes_have_separate_real_validation_jobs():
    jobs = workflow(HANDOFF)["jobs"]
    collector, legacy, native = (jobs[key] for key in ("evidence", "certification", "native_audit_evidence"))
    assert collector["outputs"]["audit_transport"] == "${{ steps.transport.outputs.mode }}"
    assert legacy["needs"] == native["needs"] == "evidence"
    assert "needs.evidence.outputs.audit_transport == 'certified-handoff'" in legacy["if"]
    assert "needs.evidence.outputs.audit_transport == 'native-github-audit'" in native["if"]
    assert legacy["name"] != native["name"]
    assert not any("require_actions_handoff_certificate.py" in step.get("run", "")
                   for step in native["steps"])
    assert any("validate_native_actions_evidence.py" in step.get("run", "")
               for step in native["steps"])
    assert any("require_actions_handoff_certificate.py" in step.get("run", "")
               for step in legacy["steps"])


def test_native_verifier_runs_trusted_base_tooling_with_live_merge_authentication():
    steps = workflow(HANDOFF)["jobs"]["native_audit_evidence"]["steps"]
    validator = next(s for s in steps if "validate_native_actions_evidence.py" in s.get("run", ""))
    checkout = next(s for s in steps if s.get("name") == "Checkout trusted official native evidence validator")
    assert "github.event.pull_request.base.sha" in checkout["with"]["ref"]
    assert "github.event.pull_request.head.sha" not in checkout["with"]["ref"]
    assert checkout["with"]["persist-credentials"] == "false"
    assert validator["env"]["SOLVERIT_REQUIRE_LIVE_MERGE_PREVIEW"] == "1"
    assert validator["env"]["GITHUB_TOKEN"] == "${{ github.token }}"
    assert "--event \"$GITHUB_EVENT_PATH\"" in validator["run"]


def test_collector_does_not_replace_junit_with_certificate_or_candidate_test_claims():
    steps = workflow(HANDOFF)["jobs"]["evidence"]["steps"]
    transport = next(s for s in steps if s.get("id") == "transport")
    assert "resolve_trusted_audit_transport.py" in transport["run"]
    assert "--base-sha" in transport["run"] and "--head-sha" in transport["run"]
    assert transport["env"]["BASE_SHA"] == "${{ github.event.pull_request.base.sha }}"
    tests = next(s for s in steps if s.get("id") == "exact_tests")
    assert 'exit "$code"' in tests["run"]
    assert "pytest-exact-head.log" in tests["run"]
    assert any("build_test_candidate_index.py" in s.get("run", "") for s in steps)
    assert any(s.get("name") == "Upload evidence and blocking diagnostics"
               and s.get("if") == "always()" for s in steps)
    assert "certified-handoff" in next(
        s for s in steps if s.get("name") == "Validate evidence and build handoff certificate, fail closed"
    )["if"]


def test_trusted_publish_and_review_hooks_cannot_use_skipped_check_as_success():
    publisher = workflow(PUBLISHER)["jobs"]["publish"]
    assert "conclusion == 'success'" in publisher["if"]
    assert "--skip-native-publication" in " ".join(s.get("run", "") for s in publisher["steps"])
    caller = workflow(CALLER)
    assert caller["jobs"]["collect"]["uses"] == "./.github/workflows/reusable-handoff.yml"
    assert "branches: [develop]" in CALLER.read_text(encoding="utf-8")
    policy = workflow(SESSION)
    assert "Collect and certify exact-SHA handoff" in policy["on"]["workflow_run"]["workflows"]
    assert "checks: write" in SESSION.read_text(encoding="utf-8")


def test_official_native_jobs_fail_closed_before_using_artifacts():
    import os
    import subprocess

    main = workflow(ROOT / ".github/workflows/main-native-evidence.yml")["jobs"]["verify"]
    native = workflow(HANDOFF)["jobs"]["native_audit_evidence"]
    assert main["needs"] == "collect" and "always()" in main["if"]
    assert "github.event.pull_request.base.ref == 'main'" in main["if"]
    assert "github.event.pull_request.head.repo" not in main["if"]
    assert "always()" in native["if"]
    assert "github.repository == 'crgasparoto-br/skill' && inputs.base-ref == 'develop'" in native["if"]
    assert "needs.evidence.result == 'success' && needs.evidence.outputs.audit_transport == 'native-github-audit'" in native["if"]
    assert main["steps"][0]["env"]["COLLECT_RESULT"] == "${{ needs.collect.result }}"
    assert native["steps"][0]["env"]["COLLECT_RESULT"] == "${{ needs.evidence.result }}"
    assert native["steps"][0]["env"]["AUDIT_TRANSPORT"] == "${{ needs.evidence.outputs.audit_transport }}"
    assert "if" not in main["steps"][0] and "if" not in native["steps"][0]
    assert "continue-on-error" not in main and "continue-on-error" not in native
    assert "continue-on-error" not in main["steps"][0] and "continue-on-error" not in native["steps"][0]
    same = "crgasparoto-br/skill"
    for job, branch in ((main, "main"), (native, "develop")):
        guard = job["steps"][0]["run"]
        cases = [
            ("success", "native-github-audit", same, 0),
            ("failure", "native-github-audit", same, 1),
            ("cancelled", "native-github-audit", same, 1),
            ("skipped", "", same, 1),
            ("", "", same, 1),
            ("success", "native-github-audit", "another/fork", 1),
        ]
        if branch == "develop":
            cases.extend([("success", "certified-handoff", same, 1),
                          ("success", "", same, 1)])
        for result, mode, head_repo, code in cases:
            env = dict(os.environ, GITHUB_REPOSITORY=same, BASE_REF=branch,
                       COLLECT_RESULT=result, AUDIT_TRANSPORT=mode, HEAD_REPOSITORY=head_repo)
            proc = subprocess.run(["bash", "-c", guard], env=env, capture_output=True, text=True, check=False)
            assert proc.returncode == code, (branch, result, mode, head_repo, proc.stdout, proc.stderr)
    ext = dict(os.environ, GITHUB_REPOSITORY="example/consumer", BASE_REF="develop",
               COLLECT_RESULT="success", AUDIT_TRANSPORT="native-github-audit",
               HEAD_REPOSITORY="example/fork")
    assert subprocess.run(["bash", "-c", native["steps"][0]["run"]], env=ext, check=False).returncode == 0
