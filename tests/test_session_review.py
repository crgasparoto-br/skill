"""Discriminating controls for the explicit single-operator trust model."""
from __future__ import annotations

import copy
import importlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
gate = importlib.import_module("session_review")


def policy():
    return {"schema_version": 1, "mode": "enabled", "assurance": gate.ASSURANCE,
            "acknowledgement": gate.ACKNOWLEDGEMENT, "operators": [{"id": 123, "login": "owner"}]}


def fixtures():
    source = "def verify(value):\n    assert value == 'expected'\n"
    identity = {"repository": "owner/repo", "pull_request": 10, "issue": 9,
                "base_ref": "develop", "base_sha": "b" * 40, "head_sha": "a" * 40,
                "tree_sha": "7" * 40,
                "merge_preview_sha": "c" * 40, "issue_sha256": "d" * 64, "policy_sha256": "e" * 64}
    packet = {"identity": identity, "requirements": [{"candidate_key": "f" * 64}],
              "certified_at": "2026-10-26T10:00:00Z", "artifact_digest": "sha256:" + "a" * 64,
              "technical_check_ids": [11, 12, 13]}
    report = {"schema_version": 1, "identity": copy.deepcopy(identity), "assurance": gate.ASSURANCE,
              "acknowledgement": gate.ACKNOWLEDGEMENT,
              "sessions": {"implementation": "operator-supplied-implementation", "audit": "operator-supplied-review",
                           "separate_context_attested": True}, "conclusion": "approved", "blocking_findings": [],
              "limitations": [], "requirements": [{"candidate_key": "f" * 64,
              "analysis": "The required value is checked on the actual validation path, with discriminating negative evidence.",
              "sources": [{"path": "head/verify.py", "start_line": 1, "end_line": 2,
                           "sha256": gate.digest(source.rstrip('\n').encode())}],
              "controls": [{"kind": k, "test_case_id": "suite::" + k,
                            "rationale": "This real test exercises the required assertion and rejects the competing behavior."}
                           for k in ("positive", "negative", "regression")]}]}
    comment = {"id": 20, "user": {"id": 123, "login": "owner", "type": "User"},
               "created_at": "2026-10-26T11:00:00Z", "updated_at": "2026-10-26T11:00:00Z",
               "body": gate.PREFIX + json.dumps(report)}
    return packet, report, comment, {"head/verify.py": source}, {"suite::" + k for k in ("positive", "negative", "regression")}


def verify(change=None, *, selected_policy=None):
    packet, report, comment, files, tests = fixtures()
    if change:
        change(packet, report, comment, files, tests)
    comment["body"] = gate.PREFIX + json.dumps(report)
    return gate.verify_review(comment, packet, policy() if selected_policy is None else selected_policy, files, tests)


def test_single_account_can_submit_only_explicitly_limited_review():
    receipt = verify()
    assert receipt["assurance"] == gate.ASSURANCE
    assert receipt["third_party_identity_proven"] is False
    assert receipt["session_separation"] == "operator-declared"
    assert len(receipt["fingerprint"]) == 64
    assert receipt == verify()  # Stable input, stable fingerprint; no recursive audit.


@pytest.mark.parametrize("field,value", [
    ("mode", "disabled"), ("acknowledgement", "independent"), ("assurance", "third-party"),
    ("operators", []), ("schema_version", True), ("schema_version", 2),
])
def test_policy_cannot_silently_downgrade_existing_guarantee(field, value):
    selected = policy()
    selected[field] = value
    with pytest.raises(ValueError):
        verify(selected_policy=selected)


@pytest.mark.parametrize("field,value", [
    ("repository", "other/repo"), ("pull_request", 11), ("issue", 10), ("base_ref", "main"),
    ("base_sha", "f" * 40), ("tree_sha", "f" * 40),
    ("issue_sha256", "f" * 64), ("policy_sha256", "f" * 64),
])
def test_stale_or_foreign_report_fails(field, value):
    with pytest.raises(ValueError, match="stale"):
        verify(lambda p, r, *_: r["identity"].update({field: value}))


@pytest.mark.parametrize("field,value", [("id", 999), ("login", "another"), ("type", "Bot")])
def test_operator_is_authenticated_by_account_id_and_login(field, value):
    with pytest.raises(ValueError, match="unauthorized"):
        verify(lambda p, r, c, *_: c["user"].update({field: value}))


@pytest.mark.parametrize("change", [
    lambda p, r, c, f, t: r.update(assurance="cryptographically-independent"),
    lambda p, r, c, f, t: r["sessions"].update(audit=r["sessions"]["implementation"]),
    lambda p, r, c, f, t: r["sessions"].update(separate_context_attested=False),
    lambda p, r, c, f, t: r.update(conclusion="rejected"),
    lambda p, r, c, f, t: r.update(blocking_findings=["unfixed"]),
    lambda p, r, c, f, t: r.update(limitations=["not executed"]),
    lambda p, r, c, f, t: r.update(requirements=[]),
    lambda p, r, c, f, t: r["requirements"][0].update(analysis="passed"),
    lambda p, r, c, f, t: r["requirements"][0].update(candidate_key="0" * 64),
    lambda p, r, c, f, t: r["requirements"][0]["sources"][0].update(sha256="0" * 64),
    lambda p, r, c, f, t: r["requirements"][0]["sources"][0].update(path="../secret"),
    lambda p, r, c, f, t: r["requirements"][0]["sources"][0].update(end_line=300),
    lambda p, r, c, f, t: r["requirements"][0]["controls"][1].update(test_case_id="suite::positive"),
    lambda p, r, c, f, t: r["requirements"][0]["controls"][1].update(rationale="yes"),
    lambda p, r, c, f, t: t.remove("suite::negative"),
    lambda p, r, c, f, t: c.update(updated_at="2026-10-26T12:00:00Z"),
    lambda p, r, c, f, t: p.update(certified_at="2026-10-26T12:00:00Z"),
])
def test_counterexamples_cannot_be_approved(change):
    with pytest.raises(ValueError):
        verify(change)


def test_no_fallback_after_rejection_edit_or_deletion():
    _, report, first, _, _ = fixtures()
    rejected = copy.deepcopy(first)
    rejected["id"] = 21
    report["conclusion"] = "rejected"
    rejected["body"] = gate.PREFIX + json.dumps(report)
    assert gate.latest_review([first, rejected], policy())["id"] == 21
    with pytest.raises(ValueError, match="deleted"):
        gate.latest_review([first], policy(), watermark=21)
    rejected["updated_at"] = "2026-10-26T12:00:00Z"
    with pytest.raises(ValueError, match="edited"):
        gate.latest_review([first, rejected], policy())


@pytest.mark.parametrize("text", ['{"a":1,"a":2}', '[]', 'null', '{"x":' + '"x"' * 60001 + '}'],
                         ids=["duplicate", "array", "null", "too-large"])
def test_ambiguous_or_oversized_json_rejected(text):
    with pytest.raises(ValueError):
        gate.strict_json(text)


def test_generated_test_index_has_its_own_bounded_json_limit(monkeypatch):
    github_facts = importlib.import_module("session_review_github")
    payload = json.dumps({"tests": ["x" * 60001]})
    assert len(payload.encode()) > gate.MAX_BODY
    with pytest.raises(ValueError, match="review payload exceeds"):
        gate.strict_json(payload)
    assert github_facts.parse_test_candidate_index(payload)["tests"][0].startswith("x")

    assert github_facts.MAX_TEST_CANDIDATE_INDEX_BYTES == 32 * 1024 * 1024
    monkeypatch.setattr(github_facts, "MAX_TEST_CANDIDATE_INDEX_BYTES", 128)
    oversized = json.dumps({"tests": ["x" * 128]})
    with pytest.raises(ValueError, match="bounded size"):
        github_facts.parse_test_candidate_index(oversized)
    with pytest.raises(ValueError, match="positive integer"):
        gate.strict_json("{}", limit=True)


def test_main_is_bound_to_same_exact_evidence_requirements():
    receipt = verify(lambda p, r, *_: (p["identity"].update(base_ref="main"), r["identity"].update(base_ref="main")))
    assert receipt["identity"]["base_ref"] == "main"


def recovered_fixture():
    """A GitHub history is factual provenance, never a fabricated ChatGPT session."""
    packet, report, comment, files, tests = fixtures()
    packet["artifact_id"] = 42
    source = {"type": gate.PROVENANCE_TYPE, "repository": packet["identity"]["repository"],
              "pull_request": packet["identity"]["pull_request"], "issue": packet["identity"]["issue"],
              "provenance_base_sha": packet["identity"]["base_sha"], "head_sha": packet["identity"]["head_sha"],
              "tree_sha": packet["identity"]["tree_sha"],
              "commits": ["b" * 40, packet["identity"]["head_sha"]],
              "handoff": {"artifact_id": 42, "digest": packet["artifact_digest"]}}
    packet["implementation_provenance"] = source
    report["sessions"]["implementation"] = {
        "type": gate.PROVENANCE_TYPE, "original_session_unavailable": True,
        "github": copy.deepcopy(source)}
    report["sessions"]["audit"] = "https://example.com/c/separate-review-operator-declared"
    active = policy()
    active["implementation_provenance"] = {"mode": "enabled", "type": gate.PROVENANCE_TYPE}
    return packet, report, comment, files, tests, active


def recovered_verify(change=None):
    packet, report, comment, files, tests, active = recovered_fixture()
    if change:
        change(packet, report, comment, files, tests, active)
    comment["body"] = gate.PREFIX + json.dumps(report)
    return gate.verify_review(comment, packet, active, files, tests)


def test_recovered_github_provenance_requires_real_separate_audit_and_preserves_controls():
    receipt = recovered_verify()
    assert receipt["implementation_provenance_type"] == gate.PROVENANCE_TYPE
    assert len(receipt["implementation_provenance_sha256"]) == 64
    assert receipt["session_separation"] == "operator-declared"
    assert receipt["third_party_identity_proven"] is False


@pytest.mark.parametrize("mutation", [
    "absent-policy", "disabled-policy", "wrong-policy-type",
    "missing-source", "original-not-unavailable", "wrong-type",
    "wrong-issue", "wrong-pr", "wrong-head", "wrong-base",
    "removed-commit", "reordered-commits", "extra-field",
    "missing-audit", "github-audit", "same-context", "unauthorized-author",
])
def test_recovered_provenance_adversarial_mutations_block(mutation):
    def change(packet, report, comment, files, tests, active):
        declaration = report["sessions"]["implementation"]
        github = declaration["github"]
        if mutation == "absent-policy":
            del active["implementation_provenance"]
        elif mutation == "disabled-policy":
            active["implementation_provenance"]["mode"] = "disabled"
        elif mutation == "wrong-policy-type":
            active["implementation_provenance"]["type"] = "chatgpt-session"
        elif mutation == "missing-source":
            del packet["implementation_provenance"]
        elif mutation == "original-not-unavailable":
            declaration["original_session_unavailable"] = False
        elif mutation == "wrong-type":
            declaration["type"] = "chatgpt-session"
        elif mutation == "wrong-issue":
            github["issue"] += 1
        elif mutation == "wrong-pr":
            github["pull_request"] += 1
        elif mutation == "wrong-head":
            github["head_sha"] = "f" * 40
        elif mutation == "wrong-base":
            github["provenance_base_sha"] = "f" * 40
        elif mutation == "replaced-commit":
            github["commits"][0] = "f" * 40
        elif mutation == "removed-commit":
            github["commits"].pop()
        elif mutation == "reordered-commits":
            github["commits"].reverse()
        elif mutation == "extra-field":
            declaration["claimed_original_chat_url"] = "https://example.com/c/fabricated"
        elif mutation == "missing-audit":
            report["sessions"]["audit"] = ""
        elif mutation == "github-audit":
            report["sessions"]["audit"] = "https://github.com/owner/repo/pull/10"
        elif mutation == "same-context":
            report["sessions"]["separate_context_attested"] = False
        elif mutation == "unauthorized-author":
            comment["user"]["id"] = 999

    with pytest.raises(ValueError):
        recovered_verify(change)


@pytest.mark.parametrize("mutation", ["replaced-commit", "wrong-handoff-digest", "wrong-handoff-id"])
def test_recovered_provenance_history_fields_are_records_not_bindings(mutation):
    """A same-tree rebase rewrites intermediate commits and the handoff artifact.

    The declaration's intermediate commits and handoff digest are therefore
    historical records, not bindings: the opinion binds to the delivery
    (repository, PR, issue, base, tree) plus the live linear chain and the
    live artifact authenticated in the same run. These mutations are tolerated
    only because the tree and base still match; see the rebase tests below.
    """
    def change(packet, report, comment, files, tests, active):
        github = report["sessions"]["implementation"]["github"]
        if mutation == "replaced-commit":
            github["commits"][0] = "f" * 40
        elif mutation == "wrong-handoff-digest":
            github["handoff"]["digest"] = "sha256:" + "0" * 64
        elif mutation == "wrong-handoff-id":
            github["handoff"]["artifact_id"] = 4

    receipt = recovered_verify(change)
    assert receipt["implementation_provenance_type"] == gate.PROVENANCE_TYPE


def rebase_same_tree(packet, report, comment, files, tests, active):
    """Simulate a rebase that preserves the tree on the same base.

    The packet (live state) moves to a new HEAD with new intermediate commits
    and a new handoff artifact; the report keeps the reviewed HEAD, chain and
    artifact. Only the tree and base stay identical.
    """
    new_head = "9" * 40
    packet["identity"]["head_sha"] = new_head
    proof = packet["implementation_provenance"]
    proof["head_sha"] = new_head
    proof["commits"] = ["8" * 40, new_head]
    proof["handoff"] = {"artifact_id": 43, "digest": "sha256:" + "9" * 64}
    packet["artifact_id"] = 43
    packet["artifact_digest"] = "sha256:" + "9" * 64


def test_same_tree_rebase_keeps_provenance_opinion_valid():
    receipt = recovered_verify(rebase_same_tree)
    assert receipt["implementation_provenance_type"] == gate.PROVENANCE_TYPE
    assert receipt["identity"]["head_sha"] == "9" * 40


@pytest.mark.parametrize("mutation", ["tree", "base"])
def test_same_tree_rebase_blocks_on_new_tree_or_new_base(mutation):
    def change(packet, report, comment, files, tests, active):
        rebase_same_tree(packet, report, comment, files, tests, active)
        if mutation == "tree":
            packet["identity"]["tree_sha"] = "6" * 40
            packet["implementation_provenance"]["tree_sha"] = "6" * 40
        elif mutation == "base":
            packet["identity"]["base_sha"] = "6" * 40
            packet["implementation_provenance"]["base_sha"] = "6" * 40

    with pytest.raises(ValueError):
        recovered_verify(change)


@pytest.mark.parametrize("value", [None, [], 123, {"mode": "enabled"},
                                     {"mode": "enabled", "type": gate.PROVENANCE_TYPE, "bypass": True}])
def test_malformed_opt_in_policy_is_not_accepted(value):
    selected = policy()
    selected["implementation_provenance"] = value
    with pytest.raises(ValueError):
        gate.validate_policy(selected)


def test_legacy_real_sessions_still_work_with_provenance_feature_enabled():
    active = policy()
    active["implementation_provenance"] = {"mode": "enabled", "type": gate.PROVENANCE_TYPE}
    assert verify(selected_policy=active)["identity"]["pull_request"] == 10
