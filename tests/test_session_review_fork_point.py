"""Fork-point provenance: a base advance must not invalidate a verified material chain.

The neutral packet records the fork point where the PR's linear material
chain starts instead of the base recorded at packet generation. A later base
advance is tolerated only when the fork point is still an authenticated
ancestor of the live base, the material chain is unchanged, and the certified
preview reconciliation still names the preview the reviewer approved.
"""
from __future__ import annotations

import copy
import importlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
facts = importlib.import_module("session_review_github")
gate = importlib.import_module("session_review")
runner = importlib.import_module("verify_session_review")

from tests.test_session_review import recovered_fixture  # noqa: E402 - imports after sys.path insertion

REPO = "owner/repo"
OLD_BASE = "b" * 40
NEW_BASE = "c" * 40
DIVERGED = "d" * 40
HEAD = "a" * 40
FIRST = "1" * 40
OLD_PREVIEW = "e" * 40
NEW_PREVIEW = "f" * 40
METADATA = {"artifact_id": 42, "artifact_digest": "a" * 64}


def chain_facts(fork, commits, *, parents=None):
    """Fake pages/api for a linear chain starting at ``fork``.

    The compare endpoint only authenticates the known fork point as an
    ancestor of the new base; every other pair is diverged.
    """
    objects = {}
    previous = fork
    for sha in commits:
        parent_list = parents[sha] if parents else [{"sha": previous}]
        objects[sha] = {"sha": sha, "parents": parent_list, "tree": {"sha": "7" * 40}}
        previous = sha

    def pages(repo, path):
        assert repo == REPO
        return [{"sha": sha} for sha in commits]

    def api(path):
        if path.startswith(f"/repos/{REPO}/compare/"):
            ref = path.rsplit("/", 1)[-1]
            fork_point, base = ref.split("...")
            if fork_point == OLD_BASE and base == NEW_BASE:
                return {"merge_base_commit": {"sha": OLD_BASE}, "status": "ahead"}
            return {"merge_base_commit": {"sha": "0" * 40}, "status": "diverged"}
        return copy.deepcopy(objects[path.rsplit("/", 1)[-1]])

    return pages, api


def identity(base_sha=NEW_BASE, head_sha=HEAD, preview=NEW_PREVIEW):
    return {"repository": REPO, "pull_request": 10, "issue": 9, "base_ref": "develop",
            "base_sha": base_sha, "head_sha": head_sha, "merge_preview_sha": preview,
            "issue_sha256": "d" * 64}


def test_chain_from_old_base_accepted_when_current_base_is_descendant():
    pages, api = chain_facts(OLD_BASE, [FIRST, HEAD])
    proof = facts.authenticated_implementation_provenance(identity(), METADATA, pages, api)
    assert proof["provenance_base_sha"] == OLD_BASE
    assert "base_sha" not in proof
    assert proof["head_sha"] == HEAD
    assert proof["commits"] == [FIRST, HEAD]
    assert proof["handoff"] == {"artifact_id": 42, "digest": "a" * 64}


def test_diverged_fork_point_rejected():
    pages, api = chain_facts(DIVERGED, [FIRST, HEAD])
    with pytest.raises(ValueError, match="linear material chain"):
        facts.authenticated_implementation_provenance(identity(), METADATA, pages, api)


def test_fork_point_equal_to_current_base_accepted_without_compare():
    objects = {FIRST: {"sha": FIRST, "parents": [{"sha": OLD_BASE}], "tree": {"sha": "7" * 40}},
               HEAD: {"sha": HEAD, "parents": [{"sha": FIRST}], "tree": {"sha": "7" * 40}}}

    def pages(repo, path):
        return [{"sha": FIRST}, {"sha": HEAD}]

    def api(path):
        assert "/compare/" not in path, "fork point equal to base must not call compare"
        return copy.deepcopy(objects[path.rsplit("/", 1)[-1]])

    proof = facts.authenticated_implementation_provenance(
        identity(base_sha=OLD_BASE), METADATA, pages, api)
    assert proof["provenance_base_sha"] == OLD_BASE


def test_recorded_fork_point_mismatch_rejected():
    pages, api = chain_facts(OLD_BASE, [FIRST, HEAD])
    with pytest.raises(ValueError, match="linear material chain"):
        facts.authenticated_implementation_provenance(
            identity(), METADATA, pages, api, provenance_base_sha=NEW_BASE)


def test_merge_commit_rejected():
    pages, api = chain_facts(OLD_BASE, [FIRST, HEAD],
                             parents={FIRST: [{"sha": OLD_BASE}],
                                      HEAD: [{"sha": FIRST}, {"sha": OLD_BASE}]})
    with pytest.raises(ValueError, match="linear material chain"):
        facts.authenticated_implementation_provenance(identity(), METADATA, pages, api)


def test_chain_not_terminating_at_head_rejected():
    pages, api = chain_facts(OLD_BASE, [FIRST, HEAD])
    with pytest.raises(ValueError, match="do not terminate at material HEAD"):
        facts.authenticated_implementation_provenance(
            identity(head_sha="9" * 40), METADATA, pages, api)


def test_api_compare_path_allowed_and_dotdot_segment_rejected(monkeypatch):
    def succeeded(args, **kwargs):
        return runner.subprocess.CompletedProcess(args, 0, b'{"checked": true}', b"")

    monkeypatch.setattr(runner.subprocess, "run", succeeded)
    assert runner.api(f"/repos/{REPO}/compare/{OLD_BASE}...{NEW_BASE}") == {"checked": True}
    with pytest.raises(ValueError, match="unexpected GitHub endpoint"):
        runner.api(f"/repos/{REPO}/../compare/{OLD_BASE}...{NEW_BASE}")
    with pytest.raises(ValueError, match="unexpected GitHub endpoint"):
        runner.api("/repos/owner/repo/contents/../secret")


def reconcile_helpers():
    pages, api = chain_facts(OLD_BASE, [FIRST, HEAD])
    proof = facts.authenticated_implementation_provenance(identity(), METADATA, pages, api)
    packet = {"identity": identity(base_sha=OLD_BASE, preview=OLD_PREVIEW),
              "implementation_provenance": proof,
              "merge_preview_reconciliation": {"certified_sha": OLD_PREVIEW}}
    seen = {}

    def certificate_event(live_identity):
        seen["certificate_event"] = live_identity["base_sha"]

    def preview_reconciliation(live_identity, certified_sha, *, recorded_base_sha=None):
        seen["recorded_base_sha"] = recorded_base_sha
        return {"certified_sha": certified_sha, "current_sha": live_identity["merge_preview_sha"],
                "mode": "equivalent-ordered-parents-and-tree"}

    return packet, api, seen, certificate_event, preview_reconciliation


def test_reconcile_target_tolerates_base_advance_only_with_fork_point_proof():
    packet, api, seen, certificate_event, preview_reconciliation = reconcile_helpers()
    live = identity(base_sha=NEW_BASE, preview=NEW_PREVIEW)
    proof = facts.reconcile_target(packet, live, certificate_event, preview_reconciliation, api=api)
    assert proof["certified_sha"] == OLD_PREVIEW
    assert seen["recorded_base_sha"] == OLD_BASE
    assert seen["certificate_event"] == NEW_BASE


@pytest.mark.parametrize("mutation", ["head", "base-and-head", "missing-proof"])
def test_reconcile_target_rejects_anything_but_a_base_advance(mutation):
    packet, api, _seen, certificate_event, preview_reconciliation = reconcile_helpers()
    live = identity(base_sha=NEW_BASE, preview=NEW_PREVIEW)
    if mutation == "head":
        live["base_sha"] = OLD_BASE
        live["merge_preview_sha"] = OLD_PREVIEW
        live["head_sha"] = "9" * 40
    elif mutation == "base-and-head":
        live["head_sha"] = "9" * 40
    elif mutation == "missing-proof":
        del packet["implementation_provenance"]
    with pytest.raises(ValueError, match="base/HEAD"):
        facts.reconcile_target(packet, live, certificate_event, preview_reconciliation, api=api)


def test_reconcile_target_requires_transport_for_base_advance():
    packet, _api, _seen, certificate_event, preview_reconciliation = reconcile_helpers()
    live = identity(base_sha=NEW_BASE, preview=NEW_PREVIEW)
    with pytest.raises(ValueError, match="cannot be authenticated without a GitHub transport"):
        facts.reconcile_target(packet, live, certificate_event, preview_reconciliation)


def reviewed_packet():
    """Packet rebuilt from the live PR after a base advance; report written against the raw packet."""
    packet, report, comment, files, tests, active = recovered_fixture()
    packet["identity"]["base_sha"] = NEW_BASE
    packet["identity"]["merge_preview_sha"] = NEW_PREVIEW
    packet["certification_event_sha256"] = "a" * 64
    packet["merge_preview_reconciliation"] = {
        "certified_sha": report["identity"]["merge_preview_sha"],
        "current_sha": NEW_PREVIEW, "mode": "equivalent-ordered-parents-and-tree"}
    return packet, report, comment, files, tests, active


def test_verify_review_tolerates_base_and_preview_advance_with_provenance():
    packet, report, comment, files, tests, active = reviewed_packet()
    comment["body"] = gate.PREFIX + json.dumps(report)
    receipt = gate.verify_review(comment, packet, active, files, tests)
    assert receipt["implementation_provenance_type"] == gate.PROVENANCE_TYPE


def test_verify_review_rejects_preview_not_named_by_reconciliation():
    packet, report, comment, files, tests, active = reviewed_packet()
    packet["merge_preview_reconciliation"] = {"certified_sha": NEW_PREVIEW,
                                              "current_sha": NEW_PREVIEW, "mode": "exact"}
    comment["body"] = gate.PREFIX + json.dumps(report)
    with pytest.raises(ValueError, match="stale or belongs to another delivery"):
        gate.verify_review(comment, packet, active, files, tests)


def test_verify_review_rejects_head_change_even_with_provenance():
    packet, report, comment, files, tests, active = reviewed_packet()
    packet["identity"]["head_sha"] = "9" * 40
    comment["body"] = gate.PREFIX + json.dumps(report)
    with pytest.raises(ValueError, match="stale or belongs to another delivery"):
        gate.verify_review(comment, packet, active, files, tests)


def test_verify_review_rejects_base_advance_without_provenance_route():
    packet, report, comment, files, tests, active = reviewed_packet()
    del packet["implementation_provenance"]
    report["sessions"]["implementation"] = "operator-supplied-implementation"
    comment["body"] = gate.PREFIX + json.dumps(report)
    with pytest.raises(ValueError, match="stale or belongs to another delivery"):
        gate.verify_review(comment, packet, active, files, tests)
