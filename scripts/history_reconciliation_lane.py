"""Unwired read-only assembly of evidence from a pinned develop push and live Git."""
import json
from collections.abc import Callable
from dataclasses import dataclass

from scripts.history_reconciliation_anchor import (
    FrozenHistorySource,
    derive_history_source,
)
from scripts.history_reconciliation_proof import _require
from scripts.history_reconciliation_trigger import (
    ProtectedExecution,
    require_protected_develop_push,
)


@dataclass(frozen=True)
class HistoryLaneEvidence:
    source: FrozenHistorySource
    base_sha: str
    workflow_sha: str
    run_id: int
    run_attempt: int


def collect_pushed_history_evidence(
    api_get: Callable[[str], dict],
    *,
    repository: str,
    number: int,
    execution: ProtectedExecution,
    event: dict,
    run: dict,
) -> HistoryLaneEvidence:
    """Collect advisory bytes; do not evaluate approval or publish checks.

    The protected caller supplies environment, authenticated run and read-only
    transport. The continuation binds the actual source base to the same
    execution after collection, rejecting races between those stages.
    """
    require_protected_develop_push(execution, event, run, repository=repository,
                                  live_develop=execution.checkout_sha)
    source = derive_history_source(api_get, repository=repository, number=number)
    body = json.loads(source.raw)
    base_sha = body["develop"]["sha"]
    _require(base_sha == execution.checkout_sha == execution.workflow_sha,
             "frozen source drifted from installed workflow base")
    return HistoryLaneEvidence(source, base_sha, execution.workflow_sha, execution.run_id, execution.attempt)
