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
        ("native", "success", "success", None),
        ("native", None, "skipped", None),
        ("ambiguous", "success", "skipped", None),
    ],
)
def test_official_handoff_selector_controls_notice(
    tmp_path, monkeypatch, mode, selected_result, alternate_result, expected,
    draft, labels,
):
    head, base, preview = "1" * 40, "2" * 40, "3" * 40
    trees = ("4" * 40, "5" * 40, "6" * 40)
    context = {
        "number": 42,
        "head": {"sha": head, "repo": {"full_name": REPO}},
        "base": {"sha": base, "ref": "develop", "repo": {"full_name": REPO}},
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
    }
    selected, other = (LEGACY, NATIVE) if mode == "legacy" else (NATIVE, LEGACY)
    config = (
        (364667575, [("Structure and tests", "success")]),
        (380184465, [("Offline authorization tests", "success")]),
        (393517739, [(COLLECT, "success"), (selected, selected_result), (other, alternate_result)]),
    )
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
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"action": "completed", "workflow_run": run}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    workflow = (ROOT / ".github/workflows/dot-ci-advisory.yml").read_text(encoding="utf-8")
    _, _, suite = workflow.partition("python3 - <<'PY'\n")
    code, sep, _ = suite.partition("\n          PY")
    assert sep
    source = tmp_path / "advisory.py"
    source.write_text(textwrap.dedent(code) + "\n", encoding="utf-8")
    posts = []

    def get_fixture(args, **_options):
        assert args[:2] == ["gh", "api"]
        return json.dumps(responses[args[-1].removeprefix(f"repos/{REPO}/")])

    def capture(args, **_options):
        assert args[:4] == ["gh", "api", "--method", "POST"]
        assert args[4] == f"repos/{REPO}/issues/42/comments"
        posts.append(args[6])

    monkeypatch.setattr(subprocess, "check_output", get_fixture)
    monkeypatch.setattr(subprocess, "run", capture)
    if expected is None:
        with pytest.raises(SystemExit, match="0"):
            runpy.run_path(str(source))
        assert posts == []
    else:
        runpy.run_path(str(source))
        assert len(posts) == 1
        assert expected in posts[0]
        assert selected in posts[0]
        assert other not in posts[0]
