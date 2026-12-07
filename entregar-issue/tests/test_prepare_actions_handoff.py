"""Fail-closed checks for GitHub-hosted handoff evidence preparation."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "prepare_actions_handoff.py"
spec = importlib.util.spec_from_file_location("prepare_actions_handoff", SCRIPT)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
HEAD = "a" * 40
BASE = "b" * 40
MERGE = "c" * 40


def event(*, title="Issue #112: test policy", body="Related to Issue #112",
          head=HEAD, fork=False, base="develop"):
    return {"repository": {"full_name": "team/skill"}, "pull_request": {
        "number": 113, "title": title, "body": body, "merge_commit_sha": MERGE,
        "head": {"sha": head, "ref": "feat/112-lifecycle", "repo": {"full_name": "other/fork" if fork else "team/skill"}},
        "base": {"sha": BASE, "ref": base}}}


def test_resolves_one_issue_and_parenthesized_pr_title(tmp_path):
    p = tmp_path / "event.json"
    p.write_text(json.dumps(event()))
    assert mod.read_event(p) == ("team/skill", 113, 112, HEAD, BASE)
    p.write_text(json.dumps(event(title="feat: governance (#112)", body="")))
    assert mod.read_event(p)[2] == 112
    p.write_text(json.dumps(event(title="Issue #112", body="Issue #77")))
    with pytest.raises(ValueError, match="exactly one"):
        mod.read_event(p)


def test_primary_title_issue_allows_related_issue_mentions_in_description(tmp_path):
    path = tmp_path / "event.json"
    path.write_text(json.dumps(event(
        title="fix: strengthen semantic certification (#112)",
        body="Issue #112 is the delivery target. Related branch-ruleset Issue #119 stays open.",
    )))
    assert mod.read_event(path)[2] == 112


def test_primary_title_issue_rejects_conflicting_closing_reference(tmp_path):
    path = tmp_path / "event.json"
    path.write_text(json.dumps(event(
        title="fix: strengthen semantic certification (#112)",
        body="Related Issue #119. Fixes #119.",
    )))
    with pytest.raises(ValueError, match="closing reference conflicts"):
        mod.read_event(path)


@pytest.mark.parametrize("change,expected", [
    ({"fork": True}, "forked"),
    ({"head": "short"}, "exact SHA"),
    ({"base": "main"}, "base ref"),
    ({"title": "test", "body": ""}, "exactly one"),
])
def test_untrusted_or_ambiguous_metadata_fails_closed(tmp_path, change, expected):
    p = tmp_path / "event.json"
    p.write_text(json.dumps(event(**change)))
    with pytest.raises(ValueError, match=expected):
        mod.read_event(p)


def test_actual_git_sha_must_match(tmp_path):
    with (
        patch.object(mod.subprocess, "run", return_value=SimpleNamespace(stdout=BASE + "\n")),
        pytest.raises(ValueError, match="differs"),
    ):
        mod.check_checkout(tmp_path, HEAD)


def test_prepare_preserves_pending_and_never_builds_certificate(tmp_path, monkeypatch):
    ev = tmp_path / "event.json"
    ev.write_text(json.dumps(event()))
    monkeypatch.setenv("GITHUB_TOKEN", "dummy")
    monkeypatch.setattr(mod, "issue_body", lambda *a: "## Escopo\n- Executar teste negativo.\n")
    monkeypatch.setattr(mod, "check_checkout", lambda *a: None)

    def fake_script(script, *args):
        path = Path(args[args.index("--out") + 1])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"status": "pending", "script": script}))

    monkeypatch.setattr(mod, "run_script", fake_script)
    out = tmp_path / "out"
    mod.prepare(SimpleNamespace(event=ev, root=tmp_path, out=out, base_ref="develop"))
    status = json.loads((out / "handoff-preflight.json").read_text())
    closure = json.loads((out / ".audit/entregar-issue/requirement-closure.json").read_text())
    assert status["status"] == "blocked"
    assert status["identity"]["material_head_sha"] == HEAD
    assert status["identity"]["merge_preview_sha"] == MERGE
    recorded = json.loads((out / "certification-event.json").read_text())
    assert recorded["pull_request"]["merge_commit_sha"] == MERGE
    assert recorded["pull_request"]["head"]["sha"] == HEAD
    assert recorded["pull_request"]["head"] == {"sha": HEAD, "repo": {"full_name": "team/skill"}}
    import validate_native_actions_evidence as native

    monkeypatch.setattr(native, "read_live_pr", lambda _: event()["pull_request"])
    monkeypatch.setattr(native, "require_equivalent_merge_previews", lambda *a: None)
    native.check_recorded_event(out, ev, "team/skill", 113, HEAD, BASE, "develop")
    assert recorded["pull_request"]["base"]["sha"] == BASE
    assert "handoff-certificate" in status["unverified"]
    assert closure["status"] == "pending"
    assert not (out / ".audit/entregar-issue/handoff-ready.json").exists()


@pytest.mark.parametrize("head_ref", [None, "", " feat/112-lifecycle", 112])
def test_prepare_rejects_missing_or_invalid_authenticated_head_ref(tmp_path, monkeypatch, head_ref):
    ev = tmp_path / "event.json"
    payload = event()
    if head_ref is None:
        del payload["pull_request"]["head"]["ref"]
    else:
        payload["pull_request"]["head"]["ref"] = head_ref
    ev.write_text(json.dumps(payload))
    monkeypatch.setattr(mod, "issue_body", lambda *a: "fixture")
    monkeypatch.setattr(mod, "check_checkout", lambda *a: None)
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="missing or invalid pull_request head ref"):
        mod.prepare(SimpleNamespace(event=ev, root=tmp_path, out=out, base_ref="develop"))
    assert not (out / "certification-event.json").exists()


@pytest.mark.parametrize(("drift", "error"), [
    ("absent", "head ref is unavailable"),
    ("sha", "differs from normalized certification identity"),
    ("ref", "head ref differs from certification inputs"),
])
def test_certification_never_uses_unbound_runner_head_ref(tmp_path, monkeypatch, drift, error):
    original = event()
    normalized = event()
    del normalized["pull_request"]["head"]["ref"]
    candidate = tmp_path / "certification-event.json"
    candidate.write_text(json.dumps(normalized))
    raw = tmp_path / "github-event.json"
    if drift == "absent":
        monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    else:
        key = "sha" if drift == "sha" else "ref"
        original["pull_request"]["head"][key] = "d" * 40 if drift == "sha" else "different-branch"
        raw.write_text(json.dumps(original))
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(raw))
    with pytest.raises(ValueError, match=error):
        mod.certification_dossier_event(candidate, "develop", "feat/112-lifecycle")


def test_test_execution_records_real_digest_but_not_semantic_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "check_checkout", lambda *a: None)
    out = tmp_path / "out"
    out.mkdir()
    (out / "handoff-preflight.json").write_text(json.dumps({"identity": {"material_head_sha": HEAD}}))
    (out / "pytest-exact-head.log").write_text("1 passed\n")
    mod.record_tests(SimpleNamespace(out=out, root=tmp_path, exit_code=0, test_command="python -m pytest"))
    facts = json.loads((out / "test-execution-facts.json").read_text())
    assert facts["subject_sha"] == HEAD
    assert facts["verification"] == "passed"
    assert facts["semantic_control_mapping"] == "UNKNOWN"
    assert len(facts["execution"]["log_sha256"]) == 64
    with pytest.raises(ValueError, match="missing exact exit"):
        mod.record_tests(SimpleNamespace(out=out, root=tmp_path, exit_code=-1, test_command="python -m pytest"))

def _certification_fixture(tmp_path, monkeypatch):
    import hashlib

    monkeypatch.setattr(mod, "check_checkout", lambda *a: None)
    ev = tmp_path / "event.json"
    ev.write_text(json.dumps(event(title="feat: governance (#112)", body="")))
    out = tmp_path / "out"
    audit = out / ".audit" / "entregar-issue"
    audit.mkdir(parents=True)
    (out / "handoff-preflight.json").write_text(json.dumps({"identity": {
        "repository": "team/skill", "issue_number": 112, "pull_request_number": 113,
        "material_head_sha": HEAD, "base_sha": BASE,
    }}))
    log = out / "pytest-exact-head.log"
    log.write_bytes(b"test facts from exact SHA")
    (out / "pytest-exact-head.xml").write_text("<testsuite/>")
    (out / "test-execution-facts.json").write_text(json.dumps({
        "subject_sha": HEAD,
        "execution": {"exit_code": 0, "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest()},
    }))
    args = SimpleNamespace(event=ev, out=out, root=tmp_path, base_ref="develop")
    return args, audit


def test_certification_missing_semantic_inputs_fails_closed(tmp_path, monkeypatch):
    args, _audit = _certification_fixture(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match=r"certification-inputs\.json absent"):
        mod.certify(args)
    status = json.loads((args.out / "handoff-certification-status.json").read_text())
    assert status["status"] == "blocked"
    assert status["certificate_published"] is False


def test_certification_rejects_tampered_test_log(tmp_path, monkeypatch):
    args, audit = _certification_fixture(tmp_path, monkeypatch)
    (args.out / "pytest-exact-head.log").write_text("tampered")
    (args.out / "certification-inputs.json").write_text(json.dumps({"subject_sha": HEAD}))
    with pytest.raises(ValueError, match="log digest"):
        mod.certify(args)
    assert not (audit / "handoff-ready.json").exists()


@pytest.mark.parametrize("invalid", [
    {"subject_sha": BASE}, {"subject_sha": HEAD, "evidence_profile": "none"},
    {"subject_sha": HEAD, "evidence_profile": "critical", "work_item_start_sha": BASE,
     "audit_history": "UNKNOWN"},
])
def test_certification_rejects_invalid_provenance(tmp_path, monkeypatch, invalid):
    args, audit = _certification_fixture(tmp_path, monkeypatch)
    (args.out / "certification-inputs.json").write_text(json.dumps(invalid))
    with pytest.raises(ValueError):
        mod.certify(args)
    assert not (audit / "handoff-ready.json").exists()


def test_certification_requires_real_closure_and_calls_official_gates(tmp_path, monkeypatch):
    args, audit = _certification_fixture(tmp_path, monkeypatch)
    cfg = {"subject_sha": HEAD, "evidence_profile": "light",
           "work_item_start_sha": BASE, "audit_history": "verified-no-rejection",
           "head_ref": "feat/112-lifecycle", "base_ref": "develop"}
    (args.out / "certification-inputs.json").write_text(json.dumps(cfg))
    monkeypatch.setattr(mod, "issue_body", lambda *a: "## Escopo\n- Validar a seleção do dossiê.\n")
    monkeypatch.setattr(mod, "run_script", lambda *a: None)
    mod.prepare(args)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(args.event))
    args.event = args.out / "certification-event.json"
    dossier = args.root / ".github/handoff-evidence/issue-112/pr-113"
    dossier.mkdir(parents=True)
    (dossier / "manifest.json").write_text(json.dumps({
        "schema_version": 1, "repository": "team/skill", "issue_number": 112,
        "pull_request_number": 113, "base_ref": "develop", "head_ref": "feat/112-lifecycle",
    }))
    justification = dossier / "code-growth-justifications.json"
    justification.write_text("{}")
    subprocess.run(["git", "init", "-q"], cwd=args.root, check=True)
    subprocess.run(["git", "add", ".github"], cwd=args.root, check=True)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "commit", "-qm", "Track scoped dossier"], cwd=args.root, check=True)
    filenames = ["specification-snapshot.json", "requirement-closure.json",
                 "codebase-grounding.json", "code-growth.json"]
    for filename in filenames:
        (audit / filename).write_text(json.dumps({"subject_sha": HEAD}))
    proof_path = ".audit/entregar-issue/execution/ground-tests-proof.log"
    raw = f"HEAD: {HEAD}\nCOMMAND: python -m pytest\nEXIT_CODE: 0\nREACHED: tests/test_example.py::test_control\n".encode()
    for location in (args.root / proof_path, args.out / proof_path):
        location.parent.mkdir(parents=True, exist_ok=True)
        location.write_bytes(raw)
    (audit / "codebase-grounding.json").write_text(json.dumps({
        "subject_sha": HEAD, "test_decisions": [{"verification": {
            "status": "passed", "evidence_path": proof_path, "evidence_sha256": hashlib.sha256(raw).hexdigest()}}]}))

    real_git = subprocess.run

    def fake_git(cmd, **kwargs):
        if cmd[1] == "-C":
            return real_git(cmd, **kwargs)
        if cmd[1] == "merge-base":
            return SimpleNamespace(returncode=0)
        return SimpleNamespace(stdout="src/service.py", returncode=0)

    monkeypatch.setattr(mod.subprocess, "run", fake_git)
    calls = []

    def capture(script, *argv):
        calls.append((script, list(argv)))
        if script == "build_handoff_certificate.py":
            (audit / "handoff-ready.json").write_text(json.dumps({
                "completion": {
                    "issue_completion": "complete",
                    "deferred_obligation_ids": [],
                    "remaining_issue_ids": [],
                    "parent_issue_must_remain_open": False,
                },
            }), encoding="utf-8")

    monkeypatch.setattr(mod, "run_script", capture)
    mod.certify(args)
    assert [row[0] for row in calls] == [
        "validate_codebase_grounding.py", "check_code_growth.py",
        "build_handoff_certificate.py", "validate_handoff_certificate.py"]
    assert "--codebase-grounding" in calls[2][1]
    assert "--code-growth" in calls[2][1]
    assert "--issue-changed-path" in calls[2][1]
    for args_list in (calls[2][1], calls[3][1]):
        assert args_list[args_list.index("--merge-preview-sha") + 1] == MERGE
    assert calls[2][1][calls[2][1].index("--allow-result-path") + 1] == proof_path
    assert calls[1][1][calls[1][1].index("--comparison-base-sha") + 1] == BASE
    assert calls[1][1][calls[1][1].index("--justifications") + 1] == str(justification)
    result = json.loads((args.out / "handoff-certification-status.json").read_text())
    assert result["status"] == "certificate-generated"
    assert result["terminal_ready"] is False
    assert result["certificate_published"] is False

@pytest.mark.parametrize("audited_sha", [None, "d" * 40], ids=["missing-head-sha", "present-head-sha"])
def test_certification_first_escape_requires_audited_sha_before_replay(tmp_path, monkeypatch, audited_sha):
    args, audit = _certification_fixture(tmp_path, monkeypatch)
    (args.out / "certification-inputs.json").write_text(json.dumps({
        "subject_sha": HEAD, "evidence_profile": "light", "work_item_start_sha": BASE,
        "audit_history": "previous-rejection", "head_ref": "feat/112-lifecycle", "base_ref": "develop",
    }))
    for filename in ("specification-snapshot.json", "requirement-closure.json", "audit-remediation.json",
                     "learning-closure.json", "audit-escape-closure.json"):
        (audit / filename).write_text("{}")
    source = audit / "audit-source-result.json"
    report = {"status": "rejected"}
    if audited_sha is not None:
        report["head_sha"] = audited_sha
    source.write_text(json.dumps(report))

    monkeypatch.setattr(mod.subprocess, "run", lambda *_args, **_kwargs: SimpleNamespace(
        returncode=0, stdout="docs/example.md\n"))
    commands = []
    monkeypatch.setattr(mod, "run_script", lambda script, *argv: commands.append((script, argv)))
    replay_inputs = []

    class ReplayReachedError(Exception):
        pass

    def capture_replay(_args, builder, *_context):
        replay_inputs.append(builder)
        raise ReplayReachedError

    monkeypatch.setitem(mod.sys.modules, "certify_handoff_postcondition",
                        SimpleNamespace(prepare_replay_finalization=capture_replay))
    if audited_sha is None:
        with pytest.raises(ValueError, match=r"^first-escape proof requires exact previous audited SHA; "
                           r"audit-source envelope missing: head_sha$"):
            mod.certify(args)
        assert replay_inputs == []
    else:
        with pytest.raises(ReplayReachedError):
            mod.certify(args)
        (builder,) = replay_inputs
        assert "--previous-independent-rejection" in builder
        assert builder[builder.index("--first-escape-audited-sha") + 1] == audited_sha
        assert builder[builder.index("--audit-source-result") + 1] == str(source)

    assert commands == []
    assert not (audit / "handoff-ready.json").exists()
    status = json.loads((args.out / "handoff-certification-status.json").read_text())
    assert status["status"] == "blocked"
    assert status["terminal_ready"] is status["certificate_published"] is False


def test_allows_explicit_non_develop_branch_without_weakening_default(tmp_path):
    ev = event(base="integration")
    path = tmp_path / "event.json"
    path.write_text(json.dumps(ev))
    with pytest.raises(ValueError, match="base ref"):
        mod.read_event(path)
    assert mod.read_event(path, "integration") == ("team/skill", 113, 112, HEAD, BASE)

def test_reusable_handoff_isolates_tooling_from_consumer_tests(tmp_path):
    """Exercise the actual runner shell steps, not just a filename convention."""
    workflow_path = SCRIPT.parents[2] / ".github" / "workflows" / "reusable-handoff.yml"
    jobs = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))["jobs"]
    steps = jobs["evidence"]["steps"]
    stage = next(step for step in steps if step.get("name") ==
                 "Isolate official Skill checkout outside the consumer tree")
    cleanup = next(step for step in steps if step.get("name") ==
                   "Restore official Skill checkout for Actions post-job cleanup")
    test_step = next(step for step in steps if step.get("name") ==
                     "Run consumer tests against material SHA")
    assert steps.index(stage) < steps.index(test_step) < steps.index(cleanup)
    for step in steps[steps.index(stage) + 1:steps.index(cleanup)]:
        command = step.get("run", "")
        assert "python .handoff-tooling/" not in command

    consumer = tmp_path / "consumer"
    consumer.mkdir()
    checkout = consumer / ".handoff-tooling"
    checkout.mkdir()
    (checkout / "test_duplicate.py").write_text("assert True\\n", encoding="utf-8")
    temporary = tmp_path / "runner-temp"
    temporary.mkdir()
    env_file = tmp_path / "github-env"
    env = {**os.environ, "RUNNER_TEMP": str(temporary), "GITHUB_ENV": str(env_file)}

    subprocess.run(["bash", "-e", "-o", "pipefail", "-c", stage["run"]],
                   cwd=consumer, env=env, capture_output=True, text=True, check=True)
    target = temporary / "solverit-handoff-tooling"
    assert not checkout.exists()
    assert (target / "test_duplicate.py").is_file()
    assert env_file.read_text(encoding="utf-8").strip() == f"HANDOFF_TOOLING={target}"
    assert not list(consumer.rglob("test_duplicate.py"))

    env["HANDOFF_TOOLING"] = str(target)
    subprocess.run(["bash", "-e", "-o", "pipefail", "-c", cleanup["run"]],
                   cwd=consumer, env=env, capture_output=True, text=True, check=True)
    assert (checkout / "test_duplicate.py").is_file()
    assert not target.exists()

@pytest.mark.parametrize("preview", [None, "short", "f" * 39, 123])
def test_certification_refuses_missing_or_invalid_authenticated_merge_preview(
        tmp_path, monkeypatch, preview):
    args, _audit = _certification_fixture(tmp_path, monkeypatch)
    event_value = json.loads(args.event.read_text())
    event_value["pull_request"]["merge_commit_sha"] = preview
    args.event.write_text(json.dumps(event_value))
    with pytest.raises(ValueError, match="merge preview SHA"):
        mod.require_event_merge_preview(args.event, "team/skill", 113, HEAD, BASE)

@pytest.mark.parametrize("text", ["Refs #112", "refs #112", "Fixes #112"])
def test_canonical_issue_resolution_accepts_standard_issue_reference(tmp_path, text):
    p = tmp_path / "event.json"
    p.write_text(json.dumps(event(title="feat: authorized checklist audit", body=text)))
    assert mod.read_event(p) == ("team/skill", 113, 112, HEAD, BASE)


def test_canonical_issue_resolution_blocks_ambiguous_refs(tmp_path):
    p = tmp_path / "event.json"
    p.write_text(json.dumps(event(title="feat: check", body="Refs #112 and Refs #119")))
    with pytest.raises(ValueError, match="exactly one"):
        mod.read_event(p)

@pytest.mark.parametrize("kind", ["Refs", "Fixes", "Closes", "Resolves"])
def test_canonical_title_never_masks_explicit_conflicting_issue(kind, tmp_path):
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(event(title="fix: trusted issue (#112)",
                                           body=f"{kind} #119")))
    with pytest.raises(ValueError, match="reference conflicts"):
        mod.read_event(event_path)


def test_canonical_title_preserves_unqualified_related_issue_mentions(tmp_path):
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(event(
        title="fix: trusted issue (#112)",
        body="Refs #112\nRelated context: #119 (not a closing/reference directive)")))
    assert mod.read_event(event_path) == ("team/skill", 113, 112, HEAD, BASE)

@pytest.mark.parametrize("kind", ["Refs", "Issue", "Fixes", "Closes", "Resolves"])
def test_canonical_title_accepts_matching_explicit_issue_reference(kind, tmp_path):
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(event(title="fix: same issue (#112)",
                                           body=f"{kind} #112")))
    assert mod.read_event(event_path) == ("team/skill", 113, 112, HEAD, BASE)
