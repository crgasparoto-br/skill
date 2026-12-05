#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

MAX_ATTEMPTS = 3
BASE_DELAY = 2
MAX_DELAY = 30

PERMANENT_KINDS = {"config", "dependency", "schema", "command-not-found"}
PERMISSION_KINDS = {"permission", "auth"}
TRANSIENT_KINDS = {"timeout", "connection-reset", "server-error", "lock"}
CI_KINDS = {"test-failure", "lint-failure", "build-failure", "delivery-failure"}


class FailureError(ValueError):
    pass


def load_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise FailureError(f"{path} must contain a JSON object")
    return value


def deterministic_jitter(seed: str, attempt: int, cap: int) -> int:
    if cap <= 0:
        return 0
    digest = hashlib.sha256(f"{seed}:{attempt}".encode()).hexdigest()
    return int(digest[:8], 16) % (cap + 1)


def classify(failure: dict[str, Any], attempt: int, deadline: int, elapsed: int) -> dict[str, Any]:
    kind = str(failure.get("kind") or "").strip().lower()
    status = failure.get("http_status")
    status = int(status) if isinstance(status, int) or (isinstance(status, str) and status.isdigit()) else None
    write_started = bool(failure.get("write_started", False))
    retry_after = failure.get("retry_after")
    retry_after = int(retry_after) if isinstance(retry_after, (int, float)) and retry_after >= 0 else None
    seed = str(failure.get("message") or kind or "unknown")

    if write_started:
        klass, retryable, action = "uncertain-write", False, "reconcile"
    elif kind in CI_KINDS:
        klass, retryable, action = "delivery-failure", False, "remediate"
    elif kind in PERMISSION_KINDS or status in (401, 403):
        klass, retryable, action = "permission", False, "block"
    elif kind in PERMANENT_KINDS or status in (400, 404, 409, 422):
        klass, retryable, action = "permanent-config", False, "block"
    elif status == 429 or retry_after is not None:
        klass, retryable, action = "rate-limited", True, "retry"
    elif kind in TRANSIENT_KINDS or (status is not None and 500 <= status < 600):
        klass, retryable, action = "transient", True, "retry"
    elif kind in ("outage", "external-outage"):
        klass, retryable, action = "external-outage", True, "retry"
    else:
        klass, retryable, action = "unknown", False, "block"

    attempts_left = max(MAX_ATTEMPTS - attempt, 0)
    deadline_left = max(deadline - elapsed, 0)
    if retryable and (attempts_left <= 0 or deadline_left <= 0):
        retryable = False
        action = "block"
        reason = "retry-budget-or-deadline-exhausted"
    elif retryable:
        reason = "retry-eligible"
    else:
        reason = f"{klass}-not-retryable"

    delay = 0
    if retryable:
        cap = min(BASE_DELAY * (2 ** max(attempt - 1, 0)), MAX_DELAY, deadline_left)
        delay = deterministic_jitter(seed, attempt, cap)
        if retry_after is not None:
            delay = max(delay, min(retry_after, deadline_left))

    return {
        "schema_version": 1,
        "class": klass,
        "retryable": retryable,
        "action": action,
        "reason": reason,
        "attempt": attempt,
        "attempts_left": attempts_left,
        "deadline_left": deadline_left,
        "next_delay_seconds": delay,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--failure", required=True)
    parser.add_argument("--attempt", type=int, default=1)
    parser.add_argument("--deadline", type=int, default=120)
    parser.add_argument("--elapsed", type=int, default=0)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    try:
        if args.attempt < 1:
            raise FailureError("attempt must be >= 1")
        if args.deadline < 0 or args.elapsed < 0:
            raise FailureError("deadline and elapsed must be >= 0")
        failure = load_object(Path(args.failure))
        payload = classify(failure, args.attempt, args.deadline, args.elapsed)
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
