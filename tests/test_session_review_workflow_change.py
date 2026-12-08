"""Explicitly reviewed mandatory-workflow evolution (P3, L4).

The operator may attest a workflow diff by adding a `workflow_change` block
to the session review. The block binds the exact new workflow bytes and the
exact unified diff frozen in the packet, and the PR must be atomic. Any
mismatch voids the review.
"""
from __future__ import annotations

import copy
import difflib
import importlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
gate = importlib.import_module("session_review")

WORKFLOW = ".github/workflows/validate.yml"
BASE_WORKFLOW = "name: Validate skills\njobs:\n  validate:\n    steps:\n      - run: make validate\n"
HEAD_WORKFLOW = "name: Validate skills\njobs:\n  validate:\n    steps:\n      - run: make validate\n      - run: make validate-docs\n"


def workflow_diff() -> str:
    return "".join(difflib.unified_diff(
        BASE_WORKFLOW.splitlines(keepends=True),
        HEAD_WORKFLOW.splitlines(keepends=True),
        fromfile="base/" + WORKFLOW, tofile="head/" + WORKFLOW))


def policy():
    return {"schema_version": 1, "mode": "enabled", "assurance": gate.ASSURANCE,
            "acknowledgement": gate.ACKNOWLEDGEMENT, "operators": [{"id": 123, "login": "owner"}]}


def block(**overrides):
    value = {"path": WORKFLOW,
             "head_sha256": gate.digest(HEAD_WORKFLOW.encode()),
             "diff_sha256": gate.digest(workflow_diff().encode())}
    value.update(overrides)
    return value


def fixtures():
    identity = {"repository": "owner/repo", "pull_request": 10, "issue": 9,
                "base_ref": "develop", "base_sha": "b" * 40, "head_sha": "a" * 40,
                "tree_sha": "7" * 40,
                "merge_preview_sha": "c" * 40, "issue_sha256": "d" * 64, "policy_sha256": "e" * 64}
    packet = {"identity": identity, "requirements": [{"candidate_key": "f" * 64}],
              "certified_at": "2026-10-26T10:00:00Z", "artifact_digest": "sha256:" + "a" * 64,
              "technical_check_ids": [11, 12, 13], "diffs": {WORKFLOW: workflow_diff()}}
    source_lines = HEAD_WORKFLOW.splitlines()
    report = {"schema_version": 1, "identity": copy.deepcopy(identity), "assurance": gate.ASSURANCE,
              "acknowledgement": gate.ACKNOWLEDGEMENT,
              "sessions": {"implementation": "operator-supplied-implementation", "audit": "operator-supplied-review",
                           "separate_context_attested": True}, "conclusion": "approved", "blocking_findings": [],
              "limitations": [], "requirements": [{"candidate_key": "f" * 64,
              "analysis": "The required workflow step is checked on the actual validation path, with discriminating negative evidence.",
              "sources": [{"path": "head/" + WORKFLOW, "start_line": 1, "end_line": 2,
                           "sha256": gate.digest("\n".join(source_lines[0:2]).encode())}],
              "controls": [{"kind": k, "test_case_id": "suite::" + k,
                            "rationale": "This real test exercises the required assertion and rejects the competing behavior."}
                           for k in ("positive", "negative", "regression")]}],
              "workflow_change": block()}
    comment = {"id": 20, "user": {"id": 123, "login": "owner", "type": "User"},
               "created_at": "2026-10-26T11:00:00Z", "updated_at": "2026-10-26T11:00:00Z",
               "body": gate.PREFIX + json.dumps(report)}
    files = {"base/" + WORKFLOW: BASE_WORKFLOW, "head/" + WORKFLOW: HEAD_WORKFLOW}
    tests = {"suite::" + k for k in ("positive", "negative", "regression")}
    return packet, report, comment, files, tests


def verify(change=None):
    packet, report, comment, files, tests = fixtures()
    if change:
        change(packet, report, comment, files, tests)
    comment["body"] = gate.PREFIX + json.dumps(report)
    return gate.verify_review(comment, packet, policy(), files, tests)


def test_explicit_workflow_change_review_is_accepted():
    receipt = verify()
    assert receipt["workflow_change_sha256"] == gate.digest(gate.canonical(block()))


def test_review_without_workflow_change_block_still_passes_at_review_level():
    # The block is enforced by the trusted-workflow check, not by the review
    # itself: a review without it is valid, it just cannot authorize a
    # workflow change.
    receipt = verify(lambda p, r, *_: r.pop("workflow_change"))
    assert "workflow_change_sha256" not in receipt


@pytest.mark.parametrize("change", [
    lambda p, r, *_: r.update(workflow_change=block(head_sha256="0" * 64)),
    lambda p, r, *_: r.update(workflow_change=block(diff_sha256="0" * 64)),
    lambda p, r, *_: r.update(workflow_change=block(path=".github/workflows/other.yml")),
    lambda p, r, *_: r.update(workflow_change=block(path="scripts/validate.py")),
    lambda p, r, *_: r.update(workflow_change=block(path="../escape.yml")),
    lambda p, r, *_: r.update(workflow_change={"path": WORKFLOW}),
    lambda p, r, *_: r.update(workflow_change=block(extra="nope")),
    lambda p, r, *_: r.update(workflow_change=block(head_sha256="not-a-digest")),
    lambda p, r, *_: r["workflow_change"].update(
        head_sha256=gate.digest(b"name: Validate skills\njobs:\n  validate:\n    steps:\n      - run: make validate\n      - run: make other-step\n")),
])
def test_stale_or_foreign_workflow_change_block_voids_review(change):
    with pytest.raises(ValueError):
        verify(change)


def test_non_atomic_pr_voids_explicit_workflow_change_review():
    def change(packet, report, comment, files, tests):
        files["head/other.py"] = "print('extra')\n"
        report["requirements"][0]["sources"].append(
            {"path": "head/other.py", "start_line": 1, "end_line": 1,
             "sha256": gate.digest(b"print('extra')")})
    with pytest.raises(ValueError, match="atomic"):
        verify(change)


def test_missing_frozen_diff_voids_explicit_workflow_change_review():
    with pytest.raises(ValueError, match="diff"):
        verify(lambda p, *_: p.pop("diffs"))


def test_unknown_review_field_still_rejected():
    with pytest.raises(ValueError, match="unexpected or missing review fields"):
        verify(lambda p, r, *_: r.update(unrelated_field=True))
