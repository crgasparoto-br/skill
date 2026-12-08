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


def reconcile(operation: str, expected: dict[str, Any], observed: dict[str, Any]) -> dict[str, Any]:
    fields = {
        "commit": ("head_sha", "tree_sha"),
        "comment": ("marker", "fingerprint"),
        "pull-request": ("head_ref", "head_sha"),
        "blob": ("digest",),
        "terminal": ("published_handoff_head_sha", "current_head_sha"),
    }[operation]
    status = compare(expected, observed, fields)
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
