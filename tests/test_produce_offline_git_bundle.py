"""Real offline round-trip and adversarial controls for the existing protected producer."""
from __future__ import annotations

import copy
import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from tests.test_restore_ci_git_bundle import archive, command, fixture, restore
from tests.test_session_review_runner import runner

# Import the existing runner to load the same trusted script path.
assert Path(__file__).resolve().parents[1] == runner.ROOT

producer = importlib.import_module("produce_offline_git_bundle")
ROOT = Path(__file__).resolve().parents[1]
REPO = "org/repository"
BASE = "a" * 40
HEAD = "b" * 40
WORKFLOW_SHA = "c" * 40
PREVIEW = "d" * 40
DIGEST = "sha256:" + "e" * 64


def bare(tmp_path):
    _, base, head, manifest = fixture(tmp_path)
    source = tmp_path / "bare"
    source.mkdir()
    producer.git(source, "init", "--bare", "-q")
    producer.git(source, "fetch", "--no-tags", str(tmp_path / "source"),
                 f"{base}:{producer.REFS[0]}", f"{head}:{producer.REFS[1]}")
    destination = tmp_path / "bundle-files"
    destination.mkdir()
    return source, destination, manifest


def test_real_bundle_restores_without_checkout_or_network(tmp_path):
    source, destination, manifest = bare(tmp_path)
    producer.build_bundle(source, destination, manifest, ["candidate.txt"])
    assert {p.name for p in destination.iterdir()} == {"manifest.json", "repository.bundle"}
    assert json.loads((destination / "manifest.json").read_bytes()) == manifest
    heads = producer.text_git(source, "bundle", "list-heads", str(destination / "repository.bundle"))
    assert set(heads.splitlines()) == {
        f"{manifest['baseSha']} {producer.REFS[0]}",
        f"{manifest['headSha']} {producer.REFS[1]}",
    }


@pytest.mark.parametrize("mutation,match", [
    ("base", "ref or commit"),
    ("head", "ref or commit"),
    ("ref", "unexpected Git refs"),
    ("shallow", "incomplete Git history"),
    ("object", "Git object transport failed"),
    ("diff", "three-dot diff"),
    ("size", "size limit"),
])
def test_rejects_bad_objects_refs_history_or_inventory(tmp_path, monkeypatch, mutation, match):
    source, destination, manifest = bare(tmp_path)
    paths = ["candidate.txt"]
    if mutation == "base":
        manifest["baseSha"] = manifest["headSha"]
    elif mutation == "head":
        manifest["headSha"] = manifest["baseSha"]
    elif mutation == "ref":
        producer.git(source, "update-ref", "refs/heads/extra", manifest["headSha"])
    elif mutation == "shallow":
        (source / "shallow").write_text(manifest["headSha"] + "\n", encoding="utf-8")
    elif mutation == "object":
        # Remove a reachable loose object after fetch, keeping both ref names.
        objects = [p for p in (source / "objects").glob("??/*") if p.is_file()]
        if objects:
            objects[0].unlink()
        else:
            next((source / "objects" / "pack").glob("*.pack")).unlink()
    elif mutation == "diff":
        paths = ["invented.txt"]
    else:
        monkeypatch.setattr(producer, "MAX_BUNDLE", 1)
    with pytest.raises(ValueError, match=match):
        producer.build_bundle(source, destination, manifest, paths)


@pytest.mark.parametrize("limit_offset", [0, -1], ids=["at-limit", "one-byte-over"])
def test_manifest_byte_limit(tmp_path, monkeypatch, limit_offset):
    source, destination, manifest = bare(tmp_path)
    assert producer.MAX_MANIFEST == 64 * 1024
    # Lower the cap to exercise both sides with a valid manifest and real Git objects.
    encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    monkeypatch.setattr(producer, "MAX_MANIFEST", len(encoded) + limit_offset)

    if limit_offset < 0:
        with pytest.raises(ValueError, match=r"^manifest exceeds size limit$"):
            producer.build_bundle(source, destination, manifest, ["candidate.txt"])
        assert not (destination / "manifest.json").exists()
    else:
        producer.build_bundle(source, destination, manifest, ["candidate.txt"])
        assert (destination / "manifest.json").read_bytes() == encoded
        assert {path.name for path in destination.iterdir()} == {"manifest.json", "repository.bundle"}


def test_restorer_refuses_additional_advertised_ref(tmp_path):
    bundle, base, head, manifest = fixture(tmp_path)
    source = tmp_path / "source"
    command("git", "update-ref", "refs/heads/foreign", head, cwd=source)
    command("git", "bundle", "create", str(bundle), *producer.REFS, "refs/heads/foreign", cwd=source)
    result = restore(tmp_path, archive(tmp_path, bundle, manifest), base, head)
    assert result.returncode == 2
    assert "advertised refs" in result.stdout


def fake_source(monkeypatch):
    audit = importlib.import_module("verify_independent_pr_audit")
    facts = importlib.import_module("session_review_github")
    identity = {"repository": REPO, "pull_request": 12, "issue": 13, "base_ref": "develop",
                "base_sha": BASE, "head_sha": HEAD, "merge_preview_sha": PREVIEW}
    technical = {"run_id": 70, "run_attempt": 1, "producer_job_id": 71,
                 "artifact_id": 72, "artifact_digest": DIGEST}
    packet = {"identity": identity, "disposition": "RAW_INPUT_ONLY_NOT_REVIEW_APPROVAL",
              "audit_transport": "native-github-audit", "native_contract_sha256": None,
              "technical_evidence_origin": copy.deepcopy(technical), "artifact_id": 72,
              "artifact_digest": DIGEST, "technical_check_ids": [73]}
    check = {"id": 73, "name": "native", "head_sha": HEAD,
             "status": "completed", "conclusion": "success"}
    prefix = f"/repos/{REPO}"
    responses = {
        f"{prefix}/git/commits/{PREVIEW}": {"sha": PREVIEW, "parents": [{"sha": BASE}, {"sha": HEAD}]},
        f"{prefix}/commits/{HEAD}/check-runs?per_page=100": {"total_count": 1, "check_runs": [check]},
        f"{prefix}/actions/runs/70": {"id": 70, "head_sha": HEAD, "run_attempt": 1,
                                    "event": "pull_request", "status": "completed", "conclusion": "success"},
        f"{prefix}/pulls/12": {"base": {"sha": BASE, "ref": "develop"}, "head": {"sha": HEAD},
                             "state": "open", "draft": False, "changed_files": 1},
    }
    current = copy.deepcopy(identity)
    backend = SimpleNamespace(
        content=lambda *args: (b"policy", None), target=lambda *args: (copy.deepcopy(current), {}),
        trusted_audit_transport=lambda ident: {"mode": "native-github-audit", "contract_sha256": None},
        api=lambda path: copy.deepcopy(responses[path]),
        pages=lambda *args: [{"status": "renamed", "filename": "new", "previous_filename": "old"}],
    )
    monkeypatch.setenv("GH_TOKEN", "fixture-token")
    monkeypatch.setattr(audit, "trusted_workflow_check", lambda *a, **k: True)
    monkeypatch.setattr(audit, "required_checks_green", lambda *a, **k: None)
    monkeypatch.setattr(facts, "session_evidence_check", lambda *a: "native")
    monkeypatch.setattr(facts, "bind_technical_artifact",
                        lambda *a: ({"id": 72, "digest": DIGEST}, copy.deepcopy(technical)))
    return packet, backend, current, responses, technical


def test_manifest_run_is_technical_exact_head_not_producer(monkeypatch):
    packet, backend, _, _, _ = fake_source(monkeypatch)
    manifest, paths, origin = producer.source_identity(packet, REPO, backend)
    assert manifest == {"schemaVersion": 1, "repository": REPO, "baseRef": "develop",
                        "baseSha": BASE, "headSha": HEAD, "runId": "70"}
    assert paths == ["new", "old"] and origin["producer_job_id"] == 71


@pytest.mark.parametrize("mutation", ["head", "base", "ref", "preview", "run", "attempt", "origin", "digest", "check"])
def test_source_refuses_drift_or_wrong_technical_origin(monkeypatch, mutation):
    packet, backend, current, responses, technical = fake_source(monkeypatch)
    prefix = f"/repos/{REPO}"
    if mutation == "head":
        current["head_sha"] = BASE
    elif mutation == "base":
        current["base_sha"] = HEAD
    elif mutation == "ref":
        current["base_ref"] = "main"
    elif mutation == "preview":
        responses[f"{prefix}/git/commits/{PREVIEW}"]["parents"][0]["sha"] = HEAD
    elif mutation == "run":
        responses[f"{prefix}/actions/runs/70"]["head_sha"] = BASE
    elif mutation == "attempt":
        responses[f"{prefix}/actions/runs/70"]["run_attempt"] = 2
    elif mutation == "origin":
        technical["producer_job_id"] = 99
    elif mutation == "digest":
        packet["artifact_digest"] = "sha256:" + "f" * 64
    else:
        responses[f"{prefix}/commits/{HEAD}/check-runs?per_page=100"]["check_runs"][0]["id"] = 99
    with pytest.raises(ValueError):
        producer.source_identity(packet, REPO, backend)


def fake_producer(monkeypatch):
    prefix = f"/repos/{REPO}"
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("GITHUB_WORKFLOW_SHA", WORKFLOW_SHA)
    monkeypatch.setenv("GITHUB_WORKFLOW_REF", f"{REPO}/{producer.WORKFLOW}@refs/heads/main")
    monkeypatch.setenv("GITHUB_RUN_ID", "100")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    monkeypatch.setattr(producer, "text_git", lambda *a: WORKFLOW_SHA)
    job = {"id": 101, "name": producer.JOB, "run_id": 100, "run_attempt": 2,
           "head_sha": WORKFLOW_SHA, "status": "in_progress",
           "steps": [{"name": producer.UPLOAD, "conclusion": "success"}]}
    return {
        prefix: {"full_name": REPO, "default_branch": "main", "id": 1},
        f"{prefix}/branches/main": {"protected": True, "commit": {"sha": WORKFLOW_SHA}},
        f"{prefix}/actions/runs/100": {"id": 100, "run_attempt": 2, "head_sha": WORKFLOW_SHA,
                                     "head_branch": "main", "repository": {"id": 1},
                                     "head_repository": {"id": 1}, "path": producer.WORKFLOW,
                                     "event": "issue_comment", "status": "in_progress"},
        f"{prefix}/actions/runs/100/attempts/2/jobs?per_page=100": {"total_count": 1, "jobs": [job]},
    }


@pytest.mark.parametrize("mutation", [None, "branch", "workflow", "attempt", "job", "upload", "default"])
def test_protected_origin_and_upload_attribution(monkeypatch, mutation):
    rows = fake_producer(monkeypatch)
    prefix = f"/repos/{REPO}"
    run = rows[f"{prefix}/actions/runs/100"]
    job = rows[f"{prefix}/actions/runs/100/attempts/2/jobs?per_page=100"]["jobs"][0]
    if mutation == "branch":
        rows[f"{prefix}/branches/main"]["protected"] = False
    elif mutation == "workflow":
        run["path"] = ".github/workflows/candidate.yml"
    elif mutation == "attempt":
        run["run_attempt"] = 1
    elif mutation == "job":
        job["head_sha"] = HEAD
    elif mutation == "upload":
        job["steps"][0]["conclusion"] = "failure"
    elif mutation == "default":
        rows[prefix]["default_branch"] = "develop"
    if mutation is None:
        assert producer.protected_origin(REPO, rows.__getitem__, uploaded=True)["job_id"] == 101
    else:
        with pytest.raises(ValueError):
            producer.protected_origin(REPO, rows.__getitem__, uploaded=True)


@pytest.mark.parametrize("mutation", [None, "digest", "run", "head", "expired", "name", "duplicate"])
def test_artifact_readback_is_bound_to_protected_run(monkeypatch, mutation):
    rows = fake_producer(monkeypatch)
    origin = producer.protected_origin(REPO, rows.__getitem__, uploaded=True)
    name = producer.artifact_name(12, HEAD, 2)
    row = {"id": 102, "name": name, "digest": DIGEST, "expired": False,
           "workflow_run": {"id": 100, "head_sha": WORKFLOW_SHA, "repository_id": 1,
                            "head_repository_id": 1}}
    inventory = {"total_count": 1, "artifacts": [row]}
    rows[f"/repos/{REPO}/actions/artifacts/102"] = row
    rows[f"/repos/{REPO}/actions/runs/100/artifacts?per_page=100"] = inventory
    if mutation == "digest":
        row["digest"] = "sha256:" + "f" * 64
    elif mutation == "run":
        row["workflow_run"]["id"] = 99
    elif mutation == "head":
        row["workflow_run"]["head_sha"] = HEAD
    elif mutation == "expired":
        row["expired"] = True
    elif mutation == "name":
        row["name"] = "foreign"
    elif mutation == "duplicate":
        inventory["artifacts"].append({**row, "id": 103})
        inventory["total_count"] = 2
    if mutation is None:
        producer.readback(rows.__getitem__, REPO, origin, name, 102, DIGEST)
    else:
        with pytest.raises(ValueError):
            producer.readback(rows.__getitem__, REPO, origin, name, 102, DIGEST)


def test_workflow_preserves_neutral_transport_and_read_only_boundary():
    config = yaml.load((ROOT / producer.WORKFLOW).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    assert set(config["permissions"].values()) == {"read"}
    steps = config["jobs"]["packet"]["steps"]
    neutral = next(s for s in steps if s.get("id") == "neutral")
    prepare = next(s for s in steps if s.get("id") == "bundle")
    upload = next(s for s in steps if s.get("id") == "bundle_upload")
    receipt = next(s for s in steps if s.get("id") == "bundle_receipt")
    assert steps.index(neutral) < steps.index(prepare) < steps.index(upload) < steps.index(receipt)
    assert upload["with"]["retention-days"] == neutral["with"]["retention-days"] == "14"
    assert "steps.bundle.outcome == 'success'" in upload["if"]
    assert "steps.bundle_upload.outcome == 'success'" in receipt["if"]
    assert all(s["continue-on-error"] == "true" for s in (prepare, upload, receipt))
