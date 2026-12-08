"""Attempt-bound technical evidence tests. No GitHub or check writes."""
from __future__ import annotations

import copy

import pytest

from tests.test_session_review_runner import runner

REPO = "crgasparoto-br/skill"
HEAD = "b" * 40
RUN = 46963637543
SUITE = 399
REPO_ID = 1382436741
PR = 254
ARTIFACTS = {1: (15650820878, "ccff8fba04a0a74dcce71f5c92fd42f02a36c840ff43e53085b7877af73bed49"),
             2: (15659271676, "a81dd579b287e2112f7d3d8bf0e72920b14e7fd26ab256b8110b15c00e44b805")}
JOBS = {1: (143758337399, 143762627862), 2: (143815879342, 143819692807)}


def fixture(attempt=1, qualified=False, base="develop"):
    """First attempt verification and two attempts have independent metadata."""
    identity = {"repository": REPO, "head_sha": HEAD, "base_ref": base, "pull_request": PR}
    root = f"/repos/{REPO}/actions/runs/{RUN}"
    urls = {}
    repo = {"id": REPO_ID, "full_name": REPO}
    urls[root] = {"id": RUN, "event": "pull_request", "head_sha": HEAD, "run_attempt": attempt,
                  "status": "completed", "conclusion": "success", "repository": repo, "head_repository": repo,
                  "check_suite_id": SUITE}

    def rows(count, values):
        return {"total_count": count, values[0]: values[1]}

    producer, upload, verifier = (
        ("collect / Collect exact-SHA technical evidence", "Upload evidence and blocking diagnostics",
         "collect / Require native GitHub audit evidence (exact SHA)") if base == "develop" else
        ("Collect main technical tests", "Upload exact opaque technical evidence",
         "Require main native audit evidence (exact SHA)"))
    inventory = []
    for number in range(1, attempt + 1):
        producer_id, verifier_id = JOBS[number]
        common = {"status": "completed", "conclusion": "success", "run_id": RUN, "run_attempt": number, "head_sha": HEAD}
        urls[f"{root}/attempts/{number}/jobs?per_page=100"] = rows(2, ("jobs", [
            dict(common, id=producer_id, name=producer,
                 steps=[{"name": upload, "status": "completed", "conclusion": "success"}]),
            dict(common, id=verifier_id, name=verifier,
                 check_run_url=f"{runner.github_facts.technical_api_root()}/repos/{REPO}/check-runs/{verifier_id}"),
        ]))
        artifact_id, digest = ARTIFACTS[number]
        name = f"handoff-evidence-{PR}-{HEAD}"
        if qualified:
            name += f"-attempt-{number}"
        record = {"id": artifact_id, "name": name, "digest": f"sha256:{digest}", "expired": False,
                  "workflow_run": {"id": RUN, "head_sha": HEAD, "repository_id": REPO_ID, "head_repository_id": REPO_ID}}
        inventory.append(record)
        urls[f"/repos/{REPO}/actions/artifacts/{artifact_id}"] = copy.deepcopy(record)
    urls[f"{root}/artifacts?per_page=100"] = rows(attempt, ("artifacts", inventory))
    producer_id, verifier_id = JOBS[attempt]
    artifact_id, digest = ARTIFACTS[attempt]
    check = {"id": verifier_id, "name": verifier,
             "details_url": f"{runner.github_facts.technical_web_root()}/{REPO}/actions/runs/{RUN}/job/{verifier_id}",
             "head_sha": HEAD, "status": "completed", "conclusion": "success",
             "app": {"id": 15368}, "check_suite": {"id": SUITE}}
    receipt = {"run_id": RUN, "run_attempt": attempt, "producer_attempt": attempt, "producer_job_id": producer_id,
               "verifier_job_id": verifier_id, "artifact_id": artifact_id, "artifact_digest": f"sha256:{digest}"}
    return identity, check, urls, root, receipt


def official_api(rows):
    return lambda endpoint: copy.deepcopy(rows[endpoint])


@pytest.mark.parametrize("base", ["develop", "main"])
def test_single_attempt_legacy_requires_all_binding_facts(base):
    identity, check, rows, _, expected = fixture(base=base)
    artifact, origin = runner.github_facts.bind_technical_artifact(identity, check, official_api(rows))
    assert artifact["id"] == expected["artifact_id"]
    assert artifact["digest"] == expected["artifact_digest"]
    assert origin == expected


def test_unqualified_same_name_history_cannot_supply_second_attempt():
    identity, check, rows, root, _ = fixture(2)
    for _ in range(2):
        with pytest.raises(ValueError, match=r"legacy.*authenticated producer attempt"):
            runner.github_facts.bind_technical_artifact(identity, check, official_api(rows))
        # Absence/expiration of older ZIPs cannot authenticate the remaining one.
        rows[f"{root}/artifacts?per_page=100"]["artifacts"][0]["expired"] = True


def test_bound_attempt_names_and_receipts_select_different_ids_and_digests():
    bind = runner.github_facts.bind_technical_artifact
    id1, check1, history1, _, receipt1 = fixture(1, qualified=True)
    id2, check2, history2, _, receipt2 = fixture(2, qualified=True)
    a1, origin1 = bind(id1, check1, official_api(history1), protected_origin=receipt1)
    a2, origin2 = bind(id2, check2, official_api(history2), protected_origin=receipt2)
    assert (a1["id"], a2["id"]) == tuple(item[0] for item in ARTIFACTS.values())
    assert (a1["digest"], a2["digest"]) == tuple("sha256:" + item[1] for item in ARTIFACTS.values())
    assert (origin1, origin2) == (receipt1, receipt2)
    with pytest.raises(ValueError, match="another run, attempt or check job"):
        bind(id2, check2, official_api(history2), protected_origin=receipt1)
    with pytest.raises(ValueError, match=r"legacy.*authenticated producer attempt"):
        bind(id2, check2, official_api(history2))
    wrong_zip = dict(receipt2, artifact_id=receipt1["artifact_id"], artifact_digest=receipt1["artifact_digest"])
    with pytest.raises(ValueError, match="another artifact or digest"):
        bind(id2, check2, official_api(history2), protected_origin=wrong_zip)


@pytest.mark.parametrize("fault,pattern", [
    ("duplicate", "missing or ambiguous"),
    ("wrong_producer", "another producer job"),
    ("wrong_verifier", "another run, attempt or check job"),
    ("wrong_readback", "changed between inventory and direct read"),
    ("foreign_run", "does not match its protected identity"),
    ("bad_check_link", "no unique verifier"),
    ("failed_uploader", "did not prove a successful upload"),
    ("missing_attempt_job", "no unique verifier and producer"),
    ("truncated_inventory", "inventory unavailable or truncated"),
])
def test_attempt_receipt_cannot_weaken_producer_or_artifact_checks(fault, pattern):
    identity, check, rows, root, origin = fixture(2, qualified=True)
    art_key = f"/repos/{REPO}/actions/artifacts/{origin['artifact_id']}"
    artifacts = rows[f"{root}/artifacts?per_page=100"]
    jobs = rows[f"{root}/attempts/2/jobs?per_page=100"]
    if fault == "duplicate":
        artifacts["artifacts"].append(dict(artifacts["artifacts"][1], id=998877))
        artifacts["total_count"] += 1
    elif fault == "wrong_producer":
        origin["producer_job_id"] = JOBS[1][0]
    elif fault == "wrong_verifier":
        origin["verifier_job_id"] = JOBS[1][1]
    elif fault == "wrong_readback":
        rows[art_key]["digest"] = "sha256:" + "f" * 64
    elif fault == "foreign_run":
        rows[art_key]["workflow_run"]["id"] = RUN + 1
    elif fault == "bad_check_link":
        jobs["jobs"][1]["check_run_url"] = f"{runner.github_facts.technical_api_root()}/repos/{REPO}/check-runs/1"
    elif fault == "failed_uploader":
        jobs["jobs"][0]["steps"][0]["conclusion"] = "failure"
    elif fault == "missing_attempt_job":
        jobs["jobs"].pop(0)
        jobs["total_count"] -= 1
    else:
        artifacts["total_count"] += 1
    with pytest.raises(ValueError, match=pattern):
        runner.github_facts.bind_technical_artifact(identity, check, official_api(rows), protected_origin=origin)



@pytest.mark.parametrize("base,stage", [
    ("develop", "draft"), ("develop", "ready"), ("develop", "push"),
    ("main", "draft"), ("main", "ready"), ("main", "push"),
])
def test_live_pr_stage_cannot_turn_draft_or_push_into_exact_ready_evidence(monkeypatch, base, stage):
    identity, check, rows, root, expected = fixture(base=base)
    pr = {"number": PR, "state": "open", "draft": stage == "draft", "body": "Refs #253",
          "head": {"sha": HEAD, "repo": {"full_name": REPO}},
          "base": {"ref": base, "sha": "c" * 40, "repo": {"full_name": REPO}}, "merge_commit_sha": "d" * 40}
    kwargs = {"repository": {"full_name": REPO}, "workflow_run": {
        "event": "push" if stage == "push" else "pull_request",
        "head_repository": {"full_name": REPO}, "head_sha": HEAD,
        "pull_requests": [{"number": PR}],
    }}

    events_read = []

    def api(path):
        events_read.append(path)
        if path == f"/repos/{REPO}/pulls/{PR}":
            return pr
        if path == f"/repos/{REPO}/git/commits/{HEAD}":
            return {"sha": HEAD, "tree": {"sha": "7" * 40}}
        assert path == f"/repos/{REPO}/issues/253"
        return {"number": 253, "body": "Frozen criteria."}

    def pages(repo, path):
        assert repo == REPO and path == f"commits/{HEAD}/pulls"
        return [pr]

    monkeypatch.setattr(runner, "api", api)
    monkeypatch.setattr(runner, "pages", pages)
    bind = runner.github_facts.bind_technical_artifact
    if stage == "push":
        with pytest.raises(ValueError, match="not a PR technical workflow"):
            runner.resolve_targets(REPO, kwargs)
        assert events_read == []
        rows[root]["event"] = "push"
        with pytest.raises(ValueError, match="trusted technical run identity is unavailable"):
            bind(identity, check, official_api(rows))
    elif stage == "draft":
        assert runner.resolve_targets(REPO, kwargs) == []
        # Even an explicit packet request cannot use the draft as an audit subject.
        with pytest.raises(ValueError, match="open, non-draft PR required"):
            runner.target(REPO, PR, 253, b"{}", pr=pr)
    else:
        assert runner.resolve_targets(REPO, kwargs) == [(PR, 253)]
        subject, _ = runner.target(REPO, PR, 253, b"{}", pr=pr)
        assert all(subject[key] == value for key, value in identity.items())
        artifact, origin = bind(subject, check, official_api(rows))
        assert origin == expected and artifact["id"] == expected["artifact_id"]


def test_verifier_only_rerun_requires_its_authenticated_earlier_producer():
    bind = runner.github_facts.bind_technical_artifact
    identity, check, history, root, receipt = fixture(2, qualified=True)
    attempt2 = history[f"{root}/attempts/2/jobs?per_page=100"]
    attempt2["jobs"] = attempt2["jobs"][1:]
    attempt2["total_count"] = 1
    earlier_id, earlier_digest = ARTIFACTS[1]
    inherited = dict(receipt, producer_attempt=1, producer_job_id=JOBS[1][0],
                     artifact_id=earlier_id, artifact_digest="sha256:" + earlier_digest)
    artifact, actual = bind(identity, check, official_api(history), protected_origin=inherited)
    assert artifact["id"] == earlier_id and actual == inherited
    with pytest.raises(ValueError, match=r"legacy.*authenticated producer attempt"):
        bind(identity, check, official_api(history))
    with pytest.raises(ValueError, match="no unique verifier and producer"):
        bind(identity, check, official_api(history), protected_origin=receipt)
    artifact2_id, artifact2_digest = ARTIFACTS[2]
    stale = dict(inherited, artifact_id=artifact2_id, artifact_digest="sha256:" + artifact2_digest)
    with pytest.raises(ValueError, match="another artifact or digest"):
        bind(identity, check, official_api(history), protected_origin=stale)
