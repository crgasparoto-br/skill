"""Validate evidence of a protected develop push. Never dispatches a workflow."""
from dataclasses import dataclass

from scripts.history_reconciliation_proof import ReconciliationError, _oid, _require

SESSION_PATH = ".github/workflows/session-review.yml"


@dataclass(frozen=True)
class ProtectedExecution:
    """Read by the installed runner from GitHub runtime, not candidate files."""

    event_name: str
    ref: str
    workflow_ref: str
    workflow_sha: str
    checkout_sha: str
    run_id: int
    attempt: int


def require_protected_develop_push(
    runtime: ProtectedExecution,
    event: dict,
    run: dict,
    *,
    repository: str,
    live_develop: str,
) -> None:
    """Reconcile runtime, authenticated Actions record, payload and live base."""
    _require(
        _oid(live_develop)
        and runtime.event_name == "push"
        and runtime.ref == "refs/heads/develop"
        and runtime.workflow_ref == f"{repository}/{SESSION_PATH}@refs/heads/develop"
        and runtime.workflow_sha == live_develop
        and runtime.checkout_sha == live_develop
        and type(runtime.run_id) is int
        and runtime.run_id > 0
        and type(runtime.attempt) is int
        and runtime.attempt > 0,
        "not the installed protected develop execution",
    )
    try:
        _require(
            event["repository"]["full_name"] == repository
            and event["ref"] == "refs/heads/develop"
            and event["after"] == live_develop
            and event["deleted"] is False
            and event["forced"] is False,
            "push event cannot establish live develop provenance",
        )
        _require(
            run["id"] == runtime.run_id
            and type(run["run_attempt"]) is int
            and run["run_attempt"] == runtime.attempt
            and run["event"] == "push"
            and run["path"] == SESSION_PATH
            and run["head_branch"] == "develop"
            and run["head_sha"] == live_develop
            and run["repository"]["full_name"] == repository
            and run["head_repository"]["full_name"] == repository,
            "Actions run does not bind the protected event",
        )
    except (KeyError, TypeError, AttributeError) as exc:
        raise ReconciliationError("required protected event evidence is missing or malformed") from exc
