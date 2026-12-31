"""Separation contract: technical evidence is never a certification receipt."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import handoff_merge_preview as previews
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "require_actions_handoff_certificate.py"
spec = importlib.util.spec_from_file_location("require_actions_handoff_certificate", SCRIPT)
assert spec and spec.loader
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
HEAD = "a" * 40
MERGE = "c" * 40


def put(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def fixture(tmp_path: Path, *, state: str = "blocked") -> tuple[Path, Path]:
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    event = tmp_path / "event.json"
    put(event, {"repository": {"full_name": "team/repo"}, "pull_request": {
        "number": 113, "merge_commit_sha": MERGE,
        "head": {"sha": HEAD, "repo": {"full_name": "team/repo"}},
        "base": {"ref": "develop", "sha": "b" * 40},
    }})
    put(evidence / "handoff-preflight.json", {"identity": {
        "repository": "team/repo", "pull_request_number": 113,
        "issue_number": 112, "material_head_sha": HEAD,
        "merge_preview_sha": MERGE,
    }})
    put(evidence / "handoff-certification-status.json", {
        "status": state, "reason": "semantic closures have not been supplied",
        "material_head_sha": HEAD, "terminal_ready": False, "certificate_published": False,
    })
    if state == "certificate-generated":
        put(evidence / ".audit/entregar-issue/handoff-ready.json", {
            "schema_version": 2, "status": "ready",
            "identity": {"material_head_sha": HEAD, "merge_preview_sha": MERGE,
                         "material_merge_preview_sha": MERGE},
            "subject": {"repository": "team/repo", "issue_number": 112,
                        "pull_request_number": 113, "base_ref": "develop"},
            "certificate_commit_policy": {"mode": "result-only-child"},
        })
    if state == "certificate-generated":
        put(evidence / ".audit/entregar-issue/requirement-closure.json",
            {"obligations": []})
    return evidence, event


def test_missing_semantic_closure_is_blocked_even_when_technical_facts_exist(tmp_path):
    evidence, event = fixture(tmp_path)
    with pytest.raises(ValueError, match="semantic certification BLOCKED"):
        gate.verify(evidence, event, "develop")


def test_certificate_generated_requires_exact_issue_head_and_result_only_policy(tmp_path):
    evidence, event = fixture(tmp_path, state="certificate-generated")
    gate.verify(evidence, event, "develop")
    certificate = evidence / ".audit/entregar-issue/handoff-ready.json"
    value = json.loads(certificate.read_text())
    value["subject"]["issue_number"] = 113
    put(certificate, value)
    with pytest.raises(ValueError, match="certificate body"):
        gate.verify(evidence, event, "develop")


def test_stale_or_misleading_receipt_fails_closed(tmp_path):
    evidence, event = fixture(tmp_path, state="certificate-generated")
    receipt = evidence / "handoff-certification-status.json"
    value = json.loads(receipt.read_text())
    value["material_head_sha"] = "b" * 40
    put(receipt, value)
    with pytest.raises(ValueError, match="different material SHA"):
        gate.verify(evidence, event, "develop")
    value["material_head_sha"] = HEAD
    value["certificate_published"] = True
    put(receipt, value)
    with pytest.raises(ValueError, match="falsely claims"):
        gate.verify(evidence, event, "develop")


def test_partial_handoff_requires_exact_deferred_ledger_and_live_parent(tmp_path, monkeypatch):
    evidence, event = fixture(tmp_path, state="certificate-generated")
    certificate = evidence / ".audit/entregar-issue/handoff-ready.json"
    closure_path = evidence / ".audit/entregar-issue/requirement-closure.json"
    cert = json.loads(certificate.read_text())
    cert["completion"] = {
        "issue_completion": "partial",
        "deferred_obligation_ids": ["OBL-040"],
        "remaining_issue_ids": [112],
        "parent_issue_must_remain_open": True,
    }
    put(certificate, cert)
    put(closure_path, {"obligations": [{"id": "OBL-040", "disposition": "deferred"}]})
    observed = []
    monkeypatch.setattr(gate, "verify_open_parent_issue",
                        lambda repo, issue: observed.append((repo, issue)))
    gate.verify(evidence, event, "develop")
    assert observed == [("team/repo", 112)]
    cert["completion"]["deferred_obligation_ids"] = ["OBL-044"]
    put(certificate, cert)
    with pytest.raises(ValueError, match="every deferred obligation"):
        gate.verify(evidence, event, "develop")
    cert["completion"]["deferred_obligation_ids"] = ["OBL-040"]
    cert["completion"]["remaining_issue_ids"] = []
    put(certificate, cert)
    with pytest.raises(ValueError, match="every deferred obligation"):
        gate.verify(evidence, event, "develop")


def test_partial_handoff_parent_state_requires_authenticated_read(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    with pytest.raises(ValueError, match="authenticated parent issue read"):
        gate.verify_open_parent_issue("team/repo", 112)


def test_workflow_separates_collecting_and_certifying_without_publish_bypass():
    workflow = yaml.safe_load((ROOT.parents[0] / ".github/workflows/reusable-handoff.yml").read_text())
    jobs = workflow["jobs"]
    collecting = jobs["evidence"]
    certifying = jobs["certification"]
    assert certifying["needs"] == "evidence"
    assert certifying["permissions"] == {"contents": "read", "issues": "read",
                                         "pull-requests": "read", "actions": "read"}
    assert "actions" not in collecting.get("permissions", workflow["permissions"])
    material = next(step for step in certifying["steps"] if step.get("with", {}).get("path") == ".trusted-material")
    assert material["with"]["persist-credentials"] is False
    assert material["with"]["fetch-depth"] == 0
    assert all(".trusted-material" not in step.get("run", "") or
               "--root .trusted-material" in step["run"] for step in certifying["steps"])
    assert "technical evidence" in collecting["name"].lower()
    assert "certified semantic" in certifying["name"].lower()
    upload = next(step for step in collecting["steps"] if "upload-artifact@" in step.get("uses", ""))
    assert upload["id"] == "evidence_artifact"
    assert collecting["outputs"]["artifact_id"] == "${{ steps.evidence_artifact.outputs.artifact-id }}"
    download = next(step for step in certifying["steps"] if "download-artifact@" in step.get("uses", ""))
    assert download["with"]["artifact-ids"] == "${{ needs.evidence.outputs.artifact_id }}"
    assert "name" not in download["with"]
    preceding = certifying["steps"][certifying["steps"].index(download) - 1]
    assert preceding["env"]["PREDECESSOR_ARTIFACT_ID"] == "${{ needs.evidence.outputs.artifact_id }}"
    assert "^[1-9][0-9]*$" in preceding["run"]
    require = next(step for step in certifying["steps"] if "require_actions_handoff_certificate.py" in step.get("run", ""))
    assert require["env"]["PREDECESSOR_ARTIFACT_ID"] == "${{ needs.evidence.outputs.artifact_id }}"
    assert any("require_actions_handoff_certificate.py" in step.get("run", "")
               for step in certifying["steps"])
    assert not any("Require full certification" in step.get("name", "")
                   for step in collecting["steps"])
    # Entire producer workflow still fails if the required certificate gate fails.
    publish = yaml.safe_load((ROOT.parents[0] / ".github/workflows/publish-handoff.yml").read_text())
    assert publish["jobs"]["publish"]["if"] .find("conclusion == 'success'") >= 0

@pytest.mark.parametrize("field", ["merge_preview_sha", "material_merge_preview_sha"])
def test_certificate_refuses_missing_or_stale_merge_preview_field(tmp_path, field):
    evidence, event = fixture(tmp_path, state="certificate-generated")
    cert_path = evidence / ".audit/entregar-issue/handoff-ready.json"
    cert = json.loads(cert_path.read_text())
    cert["identity"][field] = None
    put(cert_path, cert)
    with pytest.raises(ValueError, match="certificate merge preview differs"):
        gate.verify(evidence, event, "develop")


@pytest.mark.parametrize("preview", [None, "g" * 40, "f" * 39])
def test_certificate_refuses_event_without_valid_merge_preview(tmp_path, preview):
    evidence, event = fixture(tmp_path, state="certificate-generated")
    payload = json.loads(event.read_text())
    payload["pull_request"]["merge_commit_sha"] = preview
    put(event, payload)
    with pytest.raises(ValueError, match="authenticated PR event lacks"):
        gate.verify(evidence, event, "develop")


@pytest.mark.parametrize("tamper", ["title", "body", "head", "base", "preview"])
def test_trusted_gate_rejects_changed_pretest_event(tmp_path, monkeypatch, tamper):
    evidence, event = fixture(tmp_path, state="certificate-generated")
    # The actual live-parent oracle is exercised in test_handoff_merge_preview;
    # this test isolates the event snapshot binding in the trusted job.
    monkeypatch.setenv("SOLVERIT_REQUIRE_LIVE_MERGE_PREVIEW", "1")
    monkeypatch.setattr(gate, "require_event_merge_preview", lambda *_: MERGE)
    recorded = {"repository": {"full_name": "team/repo"},
                "pull_request": {
                    "number": 113, "title": "", "body": "",
                    "merge_commit_sha": MERGE,
                    "head": {"sha": HEAD, "repo": {"full_name": "team/repo"}},
                    "base": {"sha": "b" * 40, "ref": "develop"}}}
    path = evidence / "certification-event.json"
    put(path, recorded)
    gate.verify(evidence, event, "develop")
    candidate = json.loads(path.read_text())
    if tamper == "title":
        candidate["pull_request"]["title"] = "Issue #999"
    elif tamper == "body":
        candidate["pull_request"]["body"] = "Refs #999"
    elif tamper == "head":
        candidate["pull_request"]["head"]["sha"] = "d" * 40
    elif tamper == "base":
        candidate["pull_request"]["base"]["sha"] = "d" * 40
    else:
        candidate["pull_request"]["merge_commit_sha"] = "d" * 40
    put(path, candidate)
    with pytest.raises(ValueError, match="normalized event differs"):
        gate.verify(evidence, event, "develop")


@pytest.mark.parametrize("mutation", [
    "equivalent", "divergent-tree", "reversed-parents", "foreign-head",
    "missing-object", "wrong-object-sha", "missing-tree",
])
def test_trusted_certificate_accepts_only_authenticated_equivalent_previews(
        tmp_path, monkeypatch, mutation):
    """Independent certifier preserves original artifact when two rotations occur."""
    evidence, event = fixture(tmp_path, state="certificate-generated")
    recorded = {"repository": {"full_name": "team/repo"}, "pull_request": {
        "number": 113, "title": "", "body": "", "merge_commit_sha": MERGE,
        "head": {"sha": HEAD, "repo": {"full_name": "team/repo"}},
        "base": {"sha": "b" * 40, "ref": "develop"}}}
    put(evidence / "certification-event.json", recorded)
    certified, current = "d" * 40, "e" * 40
    cert_path = evidence / ".audit/entregar-issue/handoff-ready.json"
    certificate = json.loads(cert_path.read_text())
    certificate["identity"]["merge_preview_sha"] = certified
    certificate["identity"]["material_merge_preview_sha"] = certified
    put(cert_path, certificate)
    monkeypatch.setenv("SOLVERIT_REQUIRE_LIVE_MERGE_PREVIEW", "1")
    monkeypatch.setattr(gate, "require_event_merge_preview", lambda *_: current)

    def read(path):
        sha = path.rsplit("/", 1)[-1]
        if mutation == "missing-object" and sha == certified:
            raise ValueError("authenticated Git object unavailable")
        parents = [{"sha": "b" * 40}, {"sha": HEAD}]
        if mutation == "reversed-parents" and sha == certified:
            parents.reverse()
        if mutation == "foreign-head" and sha == certified:
            parents[1]["sha"] = "f" * 40
        tree = "f" * 40 if mutation == "divergent-tree" and sha == current else "1" * 40
        value = {"sha": sha, "parents": parents, "tree": {"sha": tree}}
        if mutation == "wrong-object-sha" and sha == certified:
            value["sha"] = "f" * 40
        if mutation == "missing-tree" and sha == certified:
            del value["tree"]
        return value

    monkeypatch.setattr(previews, "_read_json", read)
    if mutation == "equivalent":
        gate.verify(evidence, event, "develop")
    else:
        with pytest.raises(ValueError):
            gate.verify(evidence, event, "develop")


def test_trusted_certificate_does_not_accept_forged_original_preview(tmp_path, monkeypatch):
    evidence, event = fixture(tmp_path, state="certificate-generated")
    recorded = {"repository": {"full_name": "team/repo"}, "pull_request": {
        "number": 113, "title": "", "body": "", "merge_commit_sha": "f" * 40,
        "head": {"sha": HEAD, "repo": {"full_name": "team/repo"}},
        "base": {"sha": "b" * 40, "ref": "develop"}}}
    put(evidence / "certification-event.json", recorded)
    monkeypatch.setenv("SOLVERIT_REQUIRE_LIVE_MERGE_PREVIEW", "1")
    monkeypatch.setattr(gate, "require_event_merge_preview", lambda *_: MERGE)
    monkeypatch.setattr(previews, "_read_json", lambda *_: pytest.fail("forged preview must fail before Git lookup"))
    with pytest.raises(ValueError, match="normalized event differs"):
        gate.verify(evidence, event, "develop")

@pytest.fixture()
def issue_scoped_gate(tmp_path):
    evidence, event = fixture(tmp_path, state="certificate-generated")
    preflight = evidence / "handoff-preflight.json"
    record = json.loads(preflight.read_text())
    record["identity"]["base_sha"] = "b" * 40
    put(preflight, record)
    cert = json.loads((evidence / gate.LEGACY_CERT).read_text())
    scope = ".audit/entregar-issue/handoffs/issue-112/pr-113/"
    closure = evidence / (scope + "requirement-closure.json")
    put(closure, {"obligations": [{"id": "OBL-001", "disposition": "passed"}]})
    cert["identity"].update({"head_sha": HEAD, "base_sha": "b" * 40})
    cert["subject"].update({"work_item_kind": "issue", "work_item_number": 112,
                            "pull_request": 113})
    snapshot = evidence / (scope + "specification-snapshot.json")
    put(snapshot, {"repository": "team/repo", "issue": 112})
    cert.update(phase="final", artifacts={"specification_snapshot": {
        "name": snapshot.name, "sha256": hashlib.sha256(snapshot.read_bytes()).hexdigest(),
    }, "requirement_closure": {
        "name": closure.name, "sha256": hashlib.sha256(closure.read_bytes()).hexdigest(),
    }})
    cert["certificate_commit_policy"]["allowed_paths"] = [scope + "handoff-ready.json",
                                                            scope + "requirement-closure.json",
                                                            scope + snapshot.name]
    return evidence, event, cert, evidence / (scope + "handoff-ready.json"), closure


def scoped_gate_selection(cert_path):
    return gate.TrustedSelection("team/repo", 112, 113, gate.Profile.ISSUE_DELIVERY,
                                 hashlib.sha256(cert_path.read_bytes()).hexdigest())


def test_issue_scoped_gate_accepts_only_current_raw_bytes(issue_scoped_gate):
    evidence, event, cert, path, closure = issue_scoped_gate
    legacy = evidence / gate.LEGACY_CERT
    original = legacy.read_bytes()
    put(path, cert)
    selection = scoped_gate_selection(path)
    gate.verify(evidence, event, "develop", selection=selection)
    assert legacy.read_bytes() == original
    raw = path.read_bytes()
    path.write_bytes(raw + b"\n")
    with pytest.raises(ValueError, match="authenticated original bytes"):
        gate.verify(evidence, event, "develop", selection=selection)
    path.write_bytes(raw)
    closure.write_bytes(closure.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="authenticated original bytes"):
        gate.verify(evidence, event, "develop", selection=selection)
    path.unlink()
    with pytest.raises(ValueError, match="missing or unsafe"):
        gate.verify(evidence, event, "develop", selection=selection)
    gate.verify(evidence, event, "develop")


@pytest.mark.parametrize(("case", "reason"), [
    ("foreign", "canonical issue subject"),
    ("legacy-path", "duplicate or non-current"),
    ("replay", "without replay"),
])
def test_issue_scoped_gate_refuses_authenticated_wrong_semantics(issue_scoped_gate, case, reason):
    evidence, event, cert, path, _ = issue_scoped_gate
    if case == "foreign":
        cert["subject"]["work_item_number"] = 114
    elif case == "legacy-path":
        cert["certificate_commit_policy"]["allowed_paths"].append(gate.LEGACY_CERT)
    else:
        cert["postcondition_proof"] = {}
    put(path, cert)
    with pytest.raises(ValueError, match=reason):
        gate.verify(evidence, event, "develop", selection=scoped_gate_selection(path))

@pytest.mark.parametrize("mutation", ["absent", "unlisted", "foreign", "traversal", "symlink",
                                      "part-unlisted", "part-traversal", "part-symlink"])
def test_scoped_gate_rejects_unsafe_consumed_artifacts(issue_scoped_gate, mutation):
    from audit_artifact_io import pack_json_artifact

    evidence, event, cert, path, _ = issue_scoped_gate
    prefix = path.parent.relative_to(evidence).as_posix() + "/"
    allowed = cert["certificate_commit_policy"]["allowed_paths"]
    snapshot = path.parent / "specification-snapshot.json"
    item = cert["artifacts"]["specification_snapshot"]
    if mutation.startswith("part-"):
        item.update(pack_json_artifact(snapshot, force=True, shard_bytes=16))
        manifest = json.loads(snapshot.read_bytes())
        for part in manifest["parts"]:
            allowed.append(prefix + part["path"])
        first = manifest["parts"][0]
        shard = snapshot.parent / first["path"]
        if mutation == "part-unlisted":
            allowed.remove(prefix + first["path"])
        elif mutation == "part-symlink":
            old = shard.read_bytes()
            shard.unlink()
            foreign = evidence / "other-shard.b64"
            foreign.write_bytes(old)
            shard.symlink_to(foreign)
        else:
            first["path"] = "../foreign.b64"
            put(snapshot, manifest)
            item["sha256"] = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    elif mutation == "absent":
        snapshot.unlink()
    elif mutation == "unlisted":
        allowed.remove(prefix + snapshot.name)
    elif mutation == "foreign":
        item["name"] = ".audit/entregar-issue/specification-snapshot.json"
    elif mutation == "traversal":
        item["name"] = "../specification-snapshot.json"
    else:
        old = snapshot.read_bytes()
        snapshot.unlink()
        foreign = evidence / "foreign-snapshot.json"
        foreign.write_bytes(old)
        snapshot.symlink_to(foreign)
    put(path, cert)
    with pytest.raises(ValueError, match="selected"):
        gate.verify(evidence, event, "develop", selection=scoped_gate_selection(path))


def test_scoped_gate_accepts_exact_transport_inventory(issue_scoped_gate):
    from audit_artifact_io import pack_json_artifact

    evidence, event, cert, path, _ = issue_scoped_gate
    prefix = path.parent.relative_to(evidence).as_posix() + "/"
    meta = pack_json_artifact(path.parent / "specification-snapshot.json", force=True, shard_bytes=16)
    cert["artifacts"]["specification_snapshot"] = meta
    cert["certificate_commit_policy"]["allowed_paths"].extend(
        prefix + item["path"] for item in meta["artifact_transport"]["parts"])
    put(path, cert)
    gate.verify(evidence, event, "develop", selection=scoped_gate_selection(path))

def test_mixed_gate_keeps_legacy_refusal_without_trusted_checkout(tmp_path):
    evidence, event = fixture(tmp_path, state="certificate-generated")
    put(evidence / "runner-execution-receipt.json", {"untrusted": True})
    with pytest.raises(ValueError, match="authenticated gate integration"):
        gate.verify(evidence, event, "develop")

@pytest.mark.parametrize("origin_parts", [
    ("http", "api.github.com", "", "", ""),
    ("https", "example.invalid", "", "", ""),
    ("https", "api.github.com@example.invalid", "", "", ""),
    ("https", "api.github.com:443", "", "", ""),
    ("https", "api.github.com", "/", "", ""),
    ("https", "api.github.com", "", "x=1", ""),
    ("https", "api.github.com", "", "", "fragment"),
])
def test_trusted_runner_api_refuses_noncanonical_origin_before_read(monkeypatch, origin_parts):
    from urllib.parse import urlunsplit

    import verify_github_completion

    def unexpected(*args):
        pytest.fail("a credential must not reach a noncanonical origin")

    monkeypatch.setenv("GITHUB_TOKEN", "synthetic-token")
    monkeypatch.setenv("GITHUB_API_URL", urlunsplit(origin_parts))
    monkeypatch.setattr(verify_github_completion, "github", unexpected)
    with pytest.raises(ValueError, match="trusted GitHub read"):
        gate.trusted_runner_api("/repos/team/repo/actions/runs/1")


def test_trusted_runner_api_uses_exact_public_origin_with_read_only_helper(monkeypatch):
    from urllib.parse import urlunsplit

    import verify_github_completion

    observed = []
    monkeypatch.setenv("GITHUB_TOKEN", "synthetic-token")
    monkeypatch.setenv("GITHUB_API_URL", urlunsplit(("https", "api.github.com", "", "", "")))

    def read(path, token):
        observed.append((path, token))
        return {"id": 1}

    monkeypatch.setattr(verify_github_completion, "github", read)
    assert gate.trusted_runner_api("/repos/team/repo/actions/runs/1") == {"id": 1}
    assert observed == [("/repos/team/repo/actions/runs/1", "synthetic-token")]
