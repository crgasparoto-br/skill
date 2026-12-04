#!/usr/bin/env python3
"""Derive the verifiable rejection view from one signed external audit.

Exit codes: 0 derived, 2 blocked by the first divergent frontier, 3 UNKNOWN when
the source cannot be read now. An UNKNOWN is never a new rejection.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import canonical_rejection
import rejection_identity as identity

EVIDENCE_VALUES = {"true": True, "false": False, "unknown": None}


def evidence_present(values: list[str]) -> dict[str, bool | None]:
    parsed: dict[str, bool | None] = {}
    for item in values:
        name, separator, raw = item.partition("=")
        if not separator or not name.strip() or raw.strip().lower() not in EVIDENCE_VALUES:
            raise ValueError("evidence must be declared as NAME=true|false|unknown")
        parsed[name.strip()] = EVIDENCE_VALUES[raw.strip().lower()]
    return parsed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("report")
    parser.add_argument("--trusted-auditors", required=True)
    parser.add_argument("--repository")
    parser.add_argument("--issue", type=int)
    parser.add_argument("--pull-request", type=int)
    parser.add_argument("--head-sha")
    parser.add_argument("--evidence-present", action="append", default=[], metavar="NAME=true|false|unknown")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    report_path = Path(args.report).resolve()
    registry_path = Path(args.trusted_auditors).resolve()
    try:
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
        if not isinstance(registry, dict) or not isinstance(registry.get("auditors"), list):
            raise ValueError("registry is not an object with an auditor list")
    except OSError:
        print("UNKNOWN: trusted auditor registry is unavailable", file=sys.stderr)
        return 3
    except ValueError:
        print("UNKNOWN: trusted auditor registry is not a valid registry", file=sys.stderr)
        return 3
    try:
        raw = identity.read_source_bytes(report_path)
        declared = evidence_present(args.evidence_present)
    except identity.RejectionUnavailableError as exc:
        print(f"UNKNOWN: {exc}", file=sys.stderr)
        return 3
    except (OSError, ValueError) as exc:
        print(f"BLOCK: invalid rejection input: {exc}", file=sys.stderr)
        return 2
    expected = {
        "repository": args.repository, "issue_number": args.issue,
        "pull_request_number": args.pull_request, "head_sha": args.head_sha,
    }
    try:
        record = canonical_rejection.authenticate(
            raw, trusted_auditors=registry, expected=expected,
            evidence_present=declared or None,
        )
        view = canonical_rejection.derive(raw, record, pull_request_number=args.pull_request)
    except identity.RejectionUnavailableError as exc:
        print(f"UNKNOWN: {exc}", file=sys.stderr)
        return 3
    except ValueError as exc:
        print(f"BLOCK: {exc}", file=sys.stderr)
        return 2
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(view, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(str(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
