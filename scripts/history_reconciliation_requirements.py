"""Unwired reconciliation review validation. Does not accept operator attestations."""
import json
from dataclasses import dataclass

from scripts.history_reconciliation_anchor import HISTORY_SOURCE_PATH
from scripts.history_reconciliation_lane import HistoryLaneEvidence
from scripts.history_reconciliation_proof import _require
from scripts.session_review import digest, verify_requirements


@dataclass(frozen=True)
class HistoryControls:
    """Only the protected, authenticated technical evidence collector may supply this."""

    repository: str
    pull_request: int
    base_sha: str
    head_sha: str
    preview_sha: str
    app_id: int
    artifact_digest: str
    passed_ids: frozenset[str]


def verify_history_requirements(
    rows: list,
    *,
    requirements: list,
    git_evidence: HistoryLaneEvidence,
    technical: HistoryControls,
    required_app_id: int,
) -> None:
    """Reuse source/test checking without accepting an empty delivery packet.

    The existing session caller still checks operator authorization, separation
    declaration, revocation and exact target. Verification here is not approval.
    """
    source = git_evidence.source
    _require(source.path == HISTORY_SOURCE_PATH and digest(source.raw) == source.sha256,
             "history evidence source is missing or changed")
    body = json.loads(source.raw)
    _require(
        body["kind"] == "protected-history-reconciliation-v1"
        and body["repository"] == technical.repository
        and body["pull_request"] == technical.pull_request
        and body["develop"]["sha"] == technical.base_sha == git_evidence.base_sha == git_evidence.workflow_sha
        and body["head"]["sha"] == technical.head_sha
        and body["preview"]["sha"] == technical.preview_sha
        and type(required_app_id) is int and required_app_id > 0
        and technical.app_id == required_app_id
        and isinstance(technical.artifact_digest, str) and len(technical.artifact_digest) == 64
        and all(c in "0123456789abcdef" for c in technical.artifact_digest)
        and isinstance(technical.passed_ids, frozenset)
        and all(isinstance(test, str) and bool(test) for test in technical.passed_ids),
        "technical evidence does not bind exact history target and authority",
    )
    verify_requirements(rows, requirements, {source.path: source.raw.decode("utf-8")}, set(technical.passed_ids))
