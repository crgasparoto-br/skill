"""Exercise the actual inlined publisher with read-only fixture responses."""

import base64
import hashlib
import json
import runpy
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REPO = "crgasparoto-br/skill"
NATIVE = "collect / Require native GitHub audit evidence (exact SHA)"
LEGACY = "collect / Require certified semantic handoff (exact SHA)"
COLLECT = "collect / Collect exact-SHA technical evidence"


@pytest.mark.parametrize(("draft", "labels"), [(False, ["dot-ci-notify"]), (True, ["dot-ci-notify"]), (True, ["other-label"])])
@pytest.mark.parametrize(
    ("mode", "selected_result", "alternate_result", "expected"),
    [
        ("native", "success", "skipped", "sucesso técnico"),
        ("native", "failure", "skipped", "terminou com ressalva ou falha"),
        ("legacy", "success", "skipped", "sucesso técnico"),
        ("legacy", "failure", "skipped", "terminou com ressalva ou falha"),
        ("legacy", "skipped", "skipped", "terminou com ressalva ou falha"),
        ("native", "success", "success", None),
        ("native", None, "skipped", None),
        ("ambiguous", "success", "skipped", None),
    ],
)
def test_official_handoff_selector_controls_notice(
    tmp_path, monkeypatch, mode, selected_result, alternate_result, expected,
    draft, labels,
):
    _check_advisory(tmp_path, monkeypatch, mode, selected_result, alternate_result, expected, draft, labels)


def _check_advisory(tmp_path, monkeypatch, mode, selected_result, alternate_result, expected, draft, labels, case='baseline'):
    head, base, preview = "1" * 40, "2" * 40, "3" * 40
    trees = ("4" * 40, "5" * 40, "6" * 40)
    context = {
        "number": 42,
        "head": {"sha": head, "repo": {"full_name": REPO}},
        "base": {"sha": base, "ref": "main" if case == "main" else "develop", "repo": {"full_name": REPO}},
    }
    pr = dict(context, state="open", draft=draft, merge_commit_sha=preview,
              labels=[{"name": name} for name in labels])
    if "dot-ci-notify" not in labels:
        expected = None
    contract = {
        "schema_version": 1, "repository": REPO, "base_ref": "develop",
        "canonical": True, "audit_mode": "native-github",
        "legacy_handoff_policy": "not-required", "github_native_identity": True,
        "exact_sha_evidence": True, "independent_review": True, "remote_ci_evidence": True,
    }
    payload = json.dumps(contract).encode()
    blob = hashlib.sha1(f"blob {len(payload)}\0".encode() + payload, usedforsecurity=False).hexdigest()
    entry = {"path": "github-native-contract.json", "mode": "100644", "type": "blob", "sha": blob}
    responses = {
        "pulls/42": pr,
        f"git/commits/{preview}": {"parents": [{"sha": base}, {"sha": head}]},
        f"git/commits/{base}": {"tree": {"sha": trees[0]}},
        f"git/trees/{trees[0]}": {"sha": trees[0], "truncated": False,
                                    "tree": [{"path": "docs", "mode": "040000", "type": "tree", "sha": trees[1]}]},
        f"git/trees/{trees[1]}": {"sha": trees[1], "truncated": False,
                                    "tree": [{"path": "audit", "mode": "040000", "type": "tree", "sha": trees[2]}]},
        f"git/trees/{trees[2]}": {"sha": trees[2], "truncated": False,
                                    "tree": [] if mode == "legacy" else [entry, entry] if mode == "ambiguous" else [entry]},
        f"git/blobs/{blob}": {"sha": blob, "encoding": "base64", "size": len(payload),
                              "content": base64.b64encode(payload).decode()},
        "issues/42/comments?per_page=100": [[]],
        # The separate protected review is pending even when technical CI is green.
        "check-runs/900": {"id": 900, "name": "Verify session review (exact SHA)",
                           "head_sha": preview, "status": "in_progress", "conclusion": None},
    }
    selected, other = (LEGACY, NATIVE) if mode == "legacy" else (NATIVE, LEGACY)
    config = (
        (364667575, [("Structure and tests", "success")]),
        (380184465, [("Offline authorization tests", "success")]),
        (393517739, [(COLLECT, "success"), (selected, selected_result), (other, alternate_result)]),
    )
    if case == "main":
        config = config[:1]
    for rid, (wid, outcomes) in enumerate(config, 10):
        run = {
            "workflow_id": wid, "head_sha": head, "head_repository": {"full_name": REPO},
            "pull_requests": [context], "run_number": 1, "run_attempt": 1, "id": rid,
            "status": "completed", "conclusion": "failure" if rid == 12 and selected_result == "failure" else "success",
        }
        responses[f"actions/workflows/{wid}/runs?head_sha={head}&event=pull_request&per_page=100"] = [
            {"workflow_runs": [run]},
        ]
        jobs = []
        for jid, (name, conclusion) in enumerate(outcomes, rid * 10):
            if conclusion is None:
                continue
            job = {"id": jid, "name": name, "status": "completed", "conclusion": conclusion}
            jobs.append(dict(job, check_run_url=f"https://example.com/repos/{REPO}/check-runs/{jid}"))
            responses[f"check-runs/{jid}"] = dict(job, head_sha=preview, app={"id": 15368})
        responses[f"actions/runs/{rid}/attempts/1/jobs?per_page=100"] = [{"jobs": jobs}]
    active, primary_path, primary = _apply_run_case(case, config, responses, run, context)
    _apply_pr_case(case, pr, head, base, preview, responses)
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"action": "completed", "workflow_run": active}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    workflow = (ROOT / ".github/workflows/dot-ci-advisory.yml").read_text(encoding="utf-8")
    _, _, suite = workflow.partition("python3 - <<'PY'\n")
    code, sep, _ = suite.partition("\n          PY")
    assert sep
    source = tmp_path / "advisory.py"
    source.write_text(textwrap.dedent(code) + "\n", encoding="utf-8")
    posts = []

    calls = {}

    def get_fixture(args, **_options):
        assert args[:2] == ["gh", "api"]
        path = args[-1].removeprefix(f"repos/{REPO}/")
        calls[path] = calls.get(path, 0) + 1
        if case == "ci_changed" and path == primary_path and calls[path] == 2:
            return json.dumps([{"workflow_runs": [dict(primary, run_attempt=2, status="queued", conclusion=None)]}])
        if case == "pr_changed" and path == "pulls/42" and calls[path] == 2:
            return json.dumps(dict(pr, labels=[]))
        return json.dumps(responses[path])

    def capture(args, **_options):
        assert args[:4] == ["gh", "api", "--method", "POST"]
        assert args[4] == f"repos/{REPO}/issues/42/comments"
        posts.append(args[6])

    monkeypatch.setattr(subprocess, "check_output", get_fixture)
    monkeypatch.setattr(subprocess, "run", capture)
    if expected is None:
        with pytest.raises(SystemExit) as refused:
            runpy.run_path(str(source))
        benign = "dot-ci-notify" not in labels or case in {"fork", "closed"}
        assert refused.value.code == (0 if benign else 1)
        assert posts == []
    else:
        runpy.run_path(str(source))
        assert len(posts) == 1
        assert expected in posts[0]
        assert (selected in posts[0]) == (case != "main")
        assert other not in posts[0]
        assert "Auditoria independente: não aferida" in posts[0]
        assert "check-runs/900" not in calls
        assert "Verify session review (exact SHA)" not in posts[0]
        if case == "main":
            semantic = "não aferido neste fluxo"
        elif mode == "native":
            semantic = "não atestado; a política usa evidência nativa do GitHub"
        elif selected_result == "success":
            semantic = "certificado pelo verificador semântico deste commit"
        else:
            semantic = "não certificado neste commit"
        assert f"Handoff semântico: {semantic}." in posts[0]
        if case == "repeated":
            responses["issues/42/comments?per_page=100"] = [[{
                "user": {"login": "github-actions[bot]"}, "body": posts[0],
            }]]
            with pytest.raises(SystemExit, match="0"):
                runpy.run_path(str(source))
            assert len(posts) == 1

        if case == "new_attempt":
            _verify_new_attempt(source, event, primary_path, responses, posts)


def _verify_new_attempt(source, event, primary_path, responses, posts):
    first = posts[0]
    responses["issues/42/comments?per_page=100"] = [[{
        "user": {"login": "github-actions[bot]"}, "body": first,
    }]]
    rerun = dict(responses[primary_path][0]["workflow_runs"][0], run_attempt=2)
    rid = rerun["id"]
    responses[primary_path] = [{"workflow_runs": [rerun]}]
    old_job = responses[f"actions/runs/{rid}/attempts/1/jobs?per_page=100"][0]["jobs"][0]
    new_id = old_job["id"] + 1000
    new_job = dict(old_job, id=new_id, check_run_url=f"https://example.com/repos/{REPO}/check-runs/{new_id}")
    responses[f"actions/runs/{rid}/attempts/2/jobs?per_page=100"] = [{"jobs": [new_job]}]
    responses[f"check-runs/{new_id}"] = dict(responses[f"check-runs/{old_job['id']}"], id=new_id)
    event.write_text(json.dumps({"action": "completed", "workflow_run": rerun}), encoding="utf-8")
    runpy.run_path(str(source))
    assert len(posts) == 2
    second = posts[1]
    first_marker, second_marker = (post.splitlines()[0] for post in posts)
    assert first_marker.startswith("body=<!-- dot-ci-advisory:v1:")
    assert second_marker.startswith("body=<!-- dot-ci-advisory:v1:")
    assert first_marker != second_marker
    old_url = f"https://github.com/{REPO}/actions/runs/{rid}/job/{old_job['id']}"
    new_url = f"https://github.com/{REPO}/actions/runs/{rid}/job/{new_id}"
    assert f"tentativa 1) — {old_url}" in first
    assert f"tentativa 2) — {new_url}" in second
    assert old_url not in second
    responses["issues/42/comments?per_page=100"][0].append({
        "user": {"login": "github-actions[bot]"}, "body": second,
    })
    with pytest.raises(SystemExit, match="0"):
        runpy.run_path(str(source))
    assert len(posts) == 2


def _apply_run_case(case, config, responses, run, context):
    active = run.copy()
    if case == "no_association":
        active["pull_requests"] = []
    if case == "multiple_associations":
        active["pull_requests"] = [context, dict(context, number=43)]
    primary_path = f"actions/workflows/{config[0][0]}/runs?head_sha={context['head']['sha']}&event=pull_request&per_page=100"
    primary = responses[primary_path][0]["workflow_runs"][0]
    base_jobs = responses["actions/runs/10/attempts/1/jobs?per_page=100"][0]["jobs"]
    if case in {"cancelled", "skipped"}:
        primary["conclusion"] = case
        base_jobs[0]["conclusion"] = case
        responses["check-runs/100"]["conclusion"] = case
    if case == "partial":
        primary.update(status="in_progress", conclusion=None)
    if case == "duplicate_job":
        base_jobs.append(base_jobs[0].copy())
    if case == "duplicate_run":
        responses[primary_path][0]["workflow_runs"].append(dict(primary, id=99))
    if case == "old":
        primary["run_attempt"] = 2
        active = dict(primary, run_attempt=1)
    return active, primary_path, primary


def _apply_pr_case(case, pr, head, base, preview, responses):
    if case == "fork":
        pr["head"] = dict(pr["head"], repo={"full_name": "other/skill"})
    if case == "head_changed":
        pr["head"] = dict(pr["head"], sha="7" * 40)
    if case == "base_changed":
        pr["base"] = dict(pr["base"], sha="8" * 40)
    if case == "preview_changed":
        responses[f"git/commits/{preview}"]["parents"].reverse()
    if case == "closed":
        pr["state"] = "closed"


def test_pending_session_review_does_not_block_technical_advisory(tmp_path, monkeypatch):
    _check_advisory(tmp_path, monkeypatch, "native", "success", "skipped",
                    "sucesso técnico", False, ["dot-ci-notify"])


@pytest.mark.parametrize(("case", "expected"), [
    ("main", "sucesso técnico"),
    ("cancelled", "terminou com ressalva ou falha"),
    ("skipped", "terminou com ressalva ou falha"),
    ("partial", None), ("duplicate_job", None), ("duplicate_run", None),
    ("old", None), ("fork", None), ("head_changed", None), ("base_changed", None),
    ("preview_changed", None), ("closed", None), ("ci_changed", None), ("pr_changed", None),
    ("repeated", "sucesso técnico"), ("new_attempt", "sucesso técnico"), ("no_association", None),
    ("multiple_associations", None),
])
def test_advisory_terminal_identity_and_repeat(tmp_path, monkeypatch, case, expected):
    _check_advisory(tmp_path, monkeypatch, "native", "success", "skipped", expected, True, ["dot-ci-notify"], case)

# Verificação ponta a ponta do aviso ao Dot (#253).
