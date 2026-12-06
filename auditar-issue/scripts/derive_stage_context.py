#!/usr/bin/env python3
"""Deriva o contexto operacional read-only de uma etapa de auditoria.

A matriz normativa vive em references/stage-context.md. Este ponto de entrada le a
linha da etapa, exige identidade e fontes obrigatorias e emite READY, BLOCK ou
UNKNOWN sem escrever em nenhum artefato alem de --out.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "references/stage-context.md"
VERSION = ROOT / "contracts/version.json"
ROW = re.compile(r"^\|\s*([0-9])\s+([a-z0-9-]+)\s*\|(.+)\|\s*$")
WRITE_OWNER = "auditar-issue-read-only"
IDENTITY_FIELDS = ("repository", "head_sha", "base_sha")


class ContextError(ValueError):
    pass


def digest(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def source_groups(cell: str) -> list[list[str]]:
    groups = []
    for part in cell.split(","):
        options = []
        for option in part.split(" ou "):
            token = re.sub(r"^(contrato no|saida de|saída de|de|no)\s+", "", option.replace("`", "").strip())
            if token:
                options.append(token)
        if options:
            groups.append(options)
    return groups


def list_tokens(cell: str) -> list[str]:
    return re.findall(r"`([^`]+)`", cell) or [cell.strip()]


def load_rows() -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for line in MATRIX.read_text(encoding="utf-8").splitlines():
        match = ROW.match(line)
        if not match:
            continue
        cells = [cell.strip() for cell in match.group(3).split("|")]
        if len(cells) != 6:
            continue
        rows[match.group(1)] = {
            "stage": match.group(2),
            "trigger": cells[0],
            "source_groups": source_groups(cells[1]),
            "gates": list_tokens(cells[2]),
            "action": cells[4],
        }
    return rows


def valid_sha(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{40}", value))


def derive(stage: str, identity: dict[str, Any], sources: dict[str, Any],
           frozen: dict[str, Any] | None, contract_version: str | None) -> dict[str, Any]:
    rows = load_rows()
    row = rows.get(stage)
    if row is None:
        raise ContextError(f"unknown audit stage: {stage}")
    declared_version = json.loads(VERSION.read_text(encoding="utf-8")).get("contract_version")
    reasons: list[str] = []
    missing = [name for name in IDENTITY_FIELDS if not identity.get(name)]
    if missing:
        reasons.append("missing-identity:" + ",".join(missing))
    elif not valid_sha(identity.get("head_sha")) or not valid_sha(identity.get("base_sha")):
        reasons.append("identity-without-immutable-sha")
    if frozen:
        changed = [name for name in IDENTITY_FIELDS if frozen.get(name) != identity.get(name)]
        if changed:
            reasons.append("identity-diverges:" + ",".join(changed))
    if contract_version and contract_version != declared_version:
        reasons.append("contract-version-diverges")
    absent = [group[0] for group in row["source_groups"] if not any(name in sources for name in group)]
    if absent:
        status, reason = "UNKNOWN", "missing-required-source:" + ",".join(absent)
        next_action = "obtain-required-source:" + ",".join(absent)
    elif reasons:
        status, reason = "BLOCK", ";".join(reasons)
        next_action = "reclassify-identity-and-refingerprint"
    else:
        status, reason = "READY", "audit-identity-and-sources-consistent"
        next_action = row["action"]
    assert status in ("READY", "BLOCK", "UNKNOWN")
    return {
        "schema_version": 1,
        "stage": row["stage"],
        "phase": row["stage"],
        "identity": {name: identity.get(name) for name in IDENTITY_FIELDS},
        "fingerprints": {"identity": digest(identity), "sources": digest(sources), "contract": digest(declared_version)},
        "contract_version": declared_version,
        "policy": {"mode": "read-only", "write_owner": WRITE_OWNER, "audit_transport": "read-only"},
        "checkpoint": {"last_terminal_stage": None, "freeze_sha": identity.get("head_sha")},
        "required_sources": [group[0] for group in row["source_groups"]],
        "gates": row["gates"],
        "write_owner": WRITE_OWNER,
        "action": row["action"],
        "status": status,
        "reason": reason,
        "next_action": next_action,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True)
    parser.add_argument("--identity", required=True)
    parser.add_argument("--sources", required=True)
    parser.add_argument("--frozen-identity")
    parser.add_argument("--contract-version")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    identity = json.loads(Path(args.identity).read_text(encoding="utf-8"))
    sources = json.loads(Path(args.sources).read_text(encoding="utf-8"))
    frozen = json.loads(Path(args.frozen_identity).read_text(encoding="utf-8")) if args.frozen_identity else None
    if not isinstance(identity, dict) or not isinstance(sources, dict):
        raise ContextError("identity and sources must be JSON objects")
    context = derive(args.stage, identity, sources, frozen, args.contract_version)
    out = Path(args.out).resolve()
    out.write_text(json.dumps(context, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{out} status={context['status']} stage={context['stage']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
