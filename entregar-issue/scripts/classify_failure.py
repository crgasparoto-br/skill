#!/usr/bin/env python3
"""Classifica deterministicamente falhas relevantes e decide retry, reconciliacao ou bloqueio.

Classes cobertas: transitoria, rate limit, permanente/autorizacao, concorrencia ou
drift, dependencia externa indisponivel, evidencia ausente/invalida, falha do
candidato (CI), interrupcao do runtime e escrita incerta. Retry so existe para
operacao elegivel do owner corrente, dentro do limite por owner e do deadline,
com espera progressiva nunca inferior a um segundo.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from typing import Any

MAX_ATTEMPTS = 3
BASE_DELAY = 2
MAX_DELAY = 30
MIN_DELAY = 1
BUDGETS = Path(__file__).resolve().parents[1] / "references/controller-baseline-budgets.json"

PERMANENT_KINDS = {"config", "dependency", "schema", "command-not-found"}
PERMISSION_KINDS = {"permission", "auth"}
TRANSIENT_KINDS = {"timeout", "connection-reset", "server-error", "lock"}
CI_KINDS = {"test-failure", "lint-failure", "build-failure", "delivery-failure"}
DRIFT_KINDS = {"drift", "concurrency", "conflict", "stale-identity", "stale-context"}
EVIDENCE_KINDS = {"evidence-missing", "evidence-invalid", "evidence-stale"}
INTERRUPTED_KINDS = {"interrupted", "interrupted-by-runtime", "cancelled", "host-interrupted"}


class FailureError(ValueError):
    pass


def load_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise FailureError(f"{path} must contain a JSON object")
    return value


def budget_limit(phase: str, default: int) -> int:
    try:
        budgets = load_object(BUDGETS).get("budgets") or []
    except OSError:
        return default
    for item in budgets if isinstance(budgets, list) else []:
        if isinstance(item, dict) and item.get("phase") == phase and isinstance(item.get("limit"), int):
            return int(item["limit"])
    return default


def deterministic_jitter(seed: str, attempt: int, cap: int) -> int:
    if cap <= 0:
        return 0
    digest = hashlib.sha256(f"{seed}:{attempt}".encode()).hexdigest()
    return int(digest[:8], 16) % (cap + 1)


def select_class(kind: str, status: int | None, write_started: bool, retry_after: int | None) -> tuple[str, bool, str]:
    if write_started:
        return "uncertain-write", False, "reconcile"
    if kind in INTERRUPTED_KINDS:
        return "runtime-interrupted", False, "resume-from-checkpoint"
    if kind in CI_KINDS:
        return "delivery-failure", False, "remediate"
    if kind in DRIFT_KINDS or status == 409:
        return "concurrency-drift", False, "reconcile"
    if kind in EVIDENCE_KINDS:
        return "evidence-invalid", False, "recollect-evidence"
    if kind in PERMISSION_KINDS or status in (401, 403):
        return "permission", False, "block"
    if kind in PERMANENT_KINDS or status in (400, 404, 422):
        return "permanent-config", False, "block"
    if status == 429 or retry_after is not None:
        return "rate-limited", True, "retry"
    if kind in TRANSIENT_KINDS or (status is not None and 500 <= status < 600):
        return "transient", True, "retry"
    if kind in ("outage", "external-outage"):
        return "external-outage", True, "retry"
    return "unknown", False, "block"


def parse_retry_after(raw: Any) -> int | None:
    if type(raw) is int and raw >= 0:
        return raw
    if type(raw) is float and math.isfinite(raw) and raw >= 0:
        return math.ceil(raw)
    if isinstance(raw, str) and raw.isascii() and raw.isdecimal():
        return int(raw)
    return None


def retry_block_reason(raw: Any, retry_after: int | None, attempts_left: int,
                       owner_attempts_left: int, deadline_left: int) -> str | None:
    if min(attempts_left, owner_attempts_left, deadline_left) <= 0:
        return "retry-budget-or-deadline-exhausted"
    if raw is not None and retry_after is None:
        return "retry-after-invalid"
    if retry_after is not None and retry_after >= deadline_left:
        return "retry-after-exceeds-deadline"
    if deadline_left <= MIN_DELAY:
        return "retry-budget-or-deadline-exhausted"
    return None


def classify(failure: dict[str, Any], attempt: int, deadline: int, elapsed: int,
             owner: str = "entregar-issue", owner_attempt: int | None = None,
             max_attempts: int = MAX_ATTEMPTS) -> dict[str, Any]:
    kind = str(failure.get("kind") or "").strip().lower()
    status = failure.get("http_status")
    status = int(status) if isinstance(status, int) or (isinstance(status, str) and status.isdigit()) else None
    write_started = bool(failure.get("write_started", False))
    raw_retry_after = failure.get("retry_after")
    retry_after = parse_retry_after(raw_retry_after)
    seed = str(failure.get("message") or kind or "unknown")
    owner = str(owner or "entregar-issue")
    owner_attempt = attempt if owner_attempt is None else owner_attempt
    klass, retryable, action = select_class(kind, status, write_started, retry_after)

    attempts_left = max(max_attempts - attempt, 0)
    owner_attempts_left = max(max_attempts - owner_attempt, 0)
    deadline_left = max(deadline - elapsed, 0)
    if retryable:
        block_reason = retry_block_reason(raw_retry_after, retry_after, attempts_left,
                                          owner_attempts_left, deadline_left)
        if block_reason:
            retryable = False
            action = "block"
        reason = block_reason or "retry-eligible"
    else:
        reason = f"{klass}-not-retryable"

    delay = 0
    if retryable:
        cap = min(BASE_DELAY * (2 ** max(attempt - 1, 0)), MAX_DELAY, deadline_left - 1)
        delay = max(MIN_DELAY, deterministic_jitter(seed, attempt, cap))
        if retry_after is not None:
            delay = max(delay, retry_after)

    return {
        "schema_version": 1,
        "class": klass,
        "retryable": retryable,
        "action": action,
        "reason": reason,
        "owner": owner,
        "attempt": attempt,
        "max_attempts": max_attempts,
        "budget_limit": budget_limit("retry-attempts", max_attempts),
        "reconcile_with": "scripts/reconcile_write.py" if action == "reconcile" else None,
        "attempts_left": attempts_left,
        "owner_attempts_left": owner_attempts_left,
        "deadline_left": deadline_left,
        "next_delay_seconds": delay,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--failure", required=True)
    parser.add_argument("--attempt", type=int, default=1)
    parser.add_argument("--owner", default="entregar-issue")
    parser.add_argument("--owner-attempt", type=int)
    parser.add_argument("--deadline", type=int, default=120)
    parser.add_argument("--elapsed", type=int, default=0)
    parser.add_argument("--max-attempts", type=int, default=MAX_ATTEMPTS)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    try:
        if args.attempt < 1:
            raise FailureError("attempt must be >= 1")
        if args.owner_attempt is not None and args.owner_attempt < 1:
            raise FailureError("owner attempt must be >= 1")
        if args.deadline < 0 or args.elapsed < 0:
            raise FailureError("deadline and elapsed must be >= 0")
        ceiling = budget_limit("retry-attempts", MAX_ATTEMPTS)
        if args.max_attempts < 1 or args.max_attempts > ceiling:
            raise FailureError(f"max-attempts must be between 1 and the retry-attempts budget ({ceiling})")
        failure = load_object(Path(args.failure))
        payload = classify(failure, args.attempt, args.deadline, args.elapsed, args.owner, args.owner_attempt, args.max_attempts)
    except Exception as exc:
        print(f"BLOCK: {exc}")
        return 2

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{payload['class']} {payload['action']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
