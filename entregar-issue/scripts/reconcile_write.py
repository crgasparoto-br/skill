#!/usr/bin/env python3
"""Reconcilia escrita material possivelmente aplicada com o estado observado.

Recebe a operacao, o estado esperado (antes da tentativa) e o estado observado
por nova leitura remota. Produz `applied`, `not-applied` ou `ambiguous`; nunca
trata ausencia de observacao como sucesso e nunca libera retry sobre estado
ambiguo.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

OPERATIONS = ("commit", "comment", "pull-request", "blob", "terminal")


class ReconcileError(ValueError):
    pass


def load_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ReconcileError(f"{path} must contain a JSON object")
    return value


def compare(expected: dict[str, Any], observed: dict[str, Any], fields: tuple[str, ...]) -> str:
    known = [field for field in fields if expected.get(field) not in (None, "")]
    if not known:
        return "ambiguous"
    missing = [field for field in known if observed.get(field) in (None, "")]
    if missing:
        return "ambiguous"
    matches = [str(expected[field]) == str(observed[field]) for field in known]
    if all(matches):
        return "applied"
    if any(matches) and not all(matches):
        return "ambiguous"
    return "not-applied"


STRICT_FIELDS = {
    "commit": ("repository", "ref", "head_sha", "tree_sha"),
    "pull-request": ("repository", "pull_request_number", "base_ref", "base_sha",
                     "head_repository", "head_ref", "head_sha"),
    "comment": ("repository", "work_item_kind", "work_item_number", "author_id", "marker", "fingerprint"),
    "terminal": ("repository", "issue_number", "pull_request_number", "base_ref",
                 "published_handoff_head_sha", "current_head_sha"),
}


def strict_match(payload: dict[str, Any], fields: tuple[str, ...]) -> bool:
    for field in fields:
        value = payload.get(field)
        if field in ("pull_request_number", "issue_number", "work_item_number", "author_id"):
            if type(value) is not int or value < 1:
                return False
        elif field.endswith("_sha"):
            if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{40}", value):
                return False
        elif not isinstance(value, str) or not value or value != value.strip():
            return False
    return True


def compare_strict(expected, observed, fields):
    # A different object (including a concurrent update) is not proof of absence.
    # Leave retry blocked until trusted read-back can attest non-application.
    if not strict_match(expected, fields) or not strict_match(observed, fields):
        return "ambiguous"
    return "applied" if all(expected[field] == observed[field] for field in fields) else "ambiguous"


def validate_postcondition(operation, expected, observed):
    if operation == "comment":
        value = observed.get("comment_id")
        return (expected["work_item_kind"] in ("issue", "pull_request")
                and type(value) is int and value > 0
                and (expected.get("comment_id") is None or expected["comment_id"] == value))
    if operation == "terminal":
        return (observed.get("status") == "READY"
                and observed["published_handoff_head_sha"] == observed["current_head_sha"])
    return True


def reconcile(operation: str, expected: dict[str, Any], observed: dict[str, Any]) -> dict[str, Any]:
    fields = {
        "comment": ("marker", "fingerprint"),
        "blob": ("digest",),
        "terminal": ("published_handoff_head_sha", "current_head_sha"),
    }
    fields = STRICT_FIELDS[operation] if operation in STRICT_FIELDS else fields[operation]
    comparator = compare_strict if operation in STRICT_FIELDS else compare
    status = comparator(expected, observed, fields)
    if status == "applied" and not validate_postcondition(operation, expected, observed):
        status = "ambiguous"
    action = {
        "applied": "confirm-success",
        "not-applied": "retry-eligible",
        "ambiguous": "block",
    }[status]
    return {
        "schema_version": 1,
        "operation": operation,
        "status": status,
        "action": action,
        "retry_allowed": status == "not-applied",
        "compared": [field for field in fields if expected.get(field) not in (None, "")],
        "evidence": {"expected": {field: expected.get(field) for field in fields}, "observed": {field: observed.get(field) for field in fields}},
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--operation", required=True, choices=OPERATIONS)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--observed", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    try:
        expected = load_object(Path(args.expected))
        observed = load_object(Path(args.observed))
        payload = reconcile(args.operation, expected, observed)
    except Exception as exc:
        print(f"BLOCK: {exc}")
        return 2

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(payload["status"])
    return 0 if payload["status"] == "applied" else 1


if __name__ == "__main__":
    raise SystemExit(main())
