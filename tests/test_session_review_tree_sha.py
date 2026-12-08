"""Adversarial controls for tree-SHA opinion binding (P2, issue #308).

A rebase that preserves the material tree on the same base does not void the
opinion; only the technical evidence is re-executed on the new HEAD. Any
content change (new tree), base change, or missing tree binding voids it.
"""
from __future__ import annotations

import copy
import importlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
gate = importlib.import_module("session_review")
runner = importlib.import_module("verify_session_review")

from tests.test_session_review import fixtures, verify  # noqa: E402 - sys.path ajustado acima antes do import local


def test_same_tree_rebase_keeps_plain_review_valid():
    receipt = verify(lambda p, r, *_: r["identity"].update(
        head_sha="9" * 40, merge_preview_sha="8" * 40))
    assert receipt["identity"]["head_sha"] == "a" * 40
    assert receipt["identity"]["tree_sha"] == "7" * 40


@pytest.mark.parametrize("field,value", [
    ("tree_sha", "6" * 40), ("base_sha", "6" * 40), ("repository", "other/repo"),
    ("issue_sha256", "6" * 64),
])
def test_same_tree_rebase_blocks_on_tree_base_or_source_change(field, value):
    with pytest.raises(ValueError, match="stale"):
        verify(lambda p, r, *_: r["identity"].update(
            {field: value, "head_sha": "9" * 40, "merge_preview_sha": "8" * 40}))


def test_review_without_tree_sha_is_rejected():
    packet, report, comment, files, tests = fixtures()
    del packet["identity"]["tree_sha"]
    del report["identity"]["tree_sha"]
    comment["body"] = gate.PREFIX + json.dumps(report)
    with pytest.raises(ValueError, match="identity fields differ"):
        gate.verify_review(comment, packet, {
            "schema_version": 1, "mode": "enabled", "assurance": gate.ASSURANCE,
            "acknowledgement": gate.ACKNOWLEDGEMENT,
            "operators": [{"id": 123, "login": "owner"}]}, files, tests)


def test_identity_compatibility_is_tree_keyed_not_head_keyed():
    packet, _, _, _, _ = fixtures()
    base = copy.deepcopy(packet["identity"])
    same_tree = copy.deepcopy(base)
    same_tree["head_sha"] = "9" * 40
    same_tree["merge_preview_sha"] = "8" * 40
    gate.review_identity_compatible({"identity": same_tree}, {"identity": base})
    changed_tree = copy.deepcopy(base)
    changed_tree["tree_sha"] = "6" * 40
    with pytest.raises(ValueError, match="material tree changed"):
        gate.review_identity_compatible({"identity": changed_tree}, {"identity": base})
    changed_base = copy.deepcopy(base)
    changed_base["base_sha"] = "6" * 40
    with pytest.raises(ValueError, match="stale"):
        gate.review_identity_compatible({"identity": changed_base}, {"identity": base})


def test_identity_compatibility_tolerates_base_advance_only_via_provenance():
    packet, _, _, _, _ = fixtures()
    base = copy.deepcopy(packet["identity"])
    advanced = copy.deepcopy(base)
    advanced["base_sha"] = "6" * 40
    report = {"identity": advanced,
              "sessions": {"implementation": {"type": gate.PROVENANCE_TYPE}, "audit": "x",
                           "separate_context_attested": True}}
    proven_packet = {"identity": base, "implementation_provenance": {"type": gate.PROVENANCE_TYPE}}
    gate.review_identity_compatible(report, proven_packet)
    preview_changed = copy.deepcopy(advanced)
    preview_changed["merge_preview_sha"] = "8" * 40
    with pytest.raises(ValueError, match="stale"):
        gate.review_identity_compatible(
            {"identity": preview_changed, "sessions": report["sessions"]}, proven_packet)


def test_target_records_authenticated_material_tree(monkeypatch):
    head, tree = "a" * 40, "7" * 40
    pr = {"number": 10, "state": "open", "draft": False, "body": "Refs #9",
          "head": {"sha": head, "repo": {"full_name": "owner/repo"}},
          "base": {"ref": "develop", "sha": "b" * 40, "repo": {"full_name": "owner/repo"}},
          "merge_commit_sha": "c" * 40}
    issue = {"number": 9, "body": "## Requisitos\n- Validar evidencia.\n"}
    calls = []

    def api(path, *, method="GET", data=None, binary=False):
        calls.append(path)
        if path == "/repos/owner/repo/issues/9":
            return copy.deepcopy(issue)
        if path == f"/repos/owner/repo/git/commits/{head}":
            return {"sha": head, "tree": {"sha": tree}, "parents": [{"sha": "b" * 40}]}
        raise AssertionError(path)

    monkeypatch.setattr(runner, "api", api)
    identity, _ = runner.target("owner/repo", 10, 9, b"{}", pr=pr)
    assert identity["tree_sha"] == tree
    assert identity["head_sha"] == head
    assert f"/repos/owner/repo/git/commits/{head}" in calls


@pytest.mark.parametrize("commit", [
    {"sha": "a" * 40, "tree": {}},
    {"sha": "a" * 40},
    {"sha": "f" * 40, "tree": {"sha": "7" * 40}},
    {"sha": "a" * 40, "tree": {"sha": "not-a-sha"}},
])
def test_target_rejects_untrusted_material_tree(monkeypatch, commit):
    pr = {"number": 10, "state": "open", "draft": False, "body": "Refs #9",
          "head": {"sha": "a" * 40, "repo": {"full_name": "owner/repo"}},
          "base": {"ref": "develop", "sha": "b" * 40, "repo": {"full_name": "owner/repo"}},
          "merge_commit_sha": "c" * 40}
    issue = {"number": 9, "body": "## Requisitos\n- Validar evidencia.\n"}

    def api(path, *, method="GET", data=None, binary=False):
        if path == "/repos/owner/repo/issues/9":
            return copy.deepcopy(issue)
        if path == "/repos/owner/repo/git/commits/" + "a" * 40:
            return commit
        raise AssertionError(path)

    monkeypatch.setattr(runner, "api", api)
    with pytest.raises(ValueError, match="authenticated material tree is missing"):
        runner.target("owner/repo", 10, 9, b"{}", pr=pr)


def test_commit_tree_sha_reads_only_the_head_commit(monkeypatch):
    def api(path, *, method="GET", data=None, binary=False):
        assert path == "/repos/owner/repo/git/commits/" + "a" * 40
        return {"sha": "a" * 40, "tree": {"sha": "7" * 40}}

    monkeypatch.setattr(runner, "api", api)
    assert runner.commit_tree_sha("owner/repo", "a" * 40) == "7" * 40
