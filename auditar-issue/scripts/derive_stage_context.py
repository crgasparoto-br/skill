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
FROZEN_IDENTITY_FIELDS = (*IDENTITY_FIELDS, "merge_preview_sha")
DELIVERY_PHASES = ("prepare", "finalize")
DELIVERY_SOURCES = {
    "controller": "controller-audit-report.json",
    "independent": "external-audit.json",
}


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


def resolve_delivery_sources(row, stage, delivery_mode, delivery_phase):
    groups = row["source_groups"]
    action = row["action"]
    if stage == "7":
        expected_conditional = [[name + " quando " + label] for name, label in (
            ("controller-audit-report.json", "controller"), ("external-audit.json", "independente")
        )]
        if [group for group in groups if " quando " in group[0]] != expected_conditional:
            raise ContextError("delivery conditional sources differ from the stage contract")
        groups = [group for group in groups if group not in expected_conditional]
        if delivery_phase not in DELIVERY_PHASES:
            raise ContextError("unknown delivery phase")
        if delivery_phase == "prepare":
            groups = [group for group in groups if group != ["parecer"]]
            action = "preparar-parecer-e-envelope-local-sem-entregar"
        elif delivery_mode in DELIVERY_SOURCES:
            groups.append([DELIVERY_SOURCES[delivery_mode]])
    return groups, action


def missing_sources(groups, sources, stage, delivery_mode):
    absent = [group[0] for group in groups if not any(sources.get(name) is not None for name in group)]
    if stage == "7" and delivery_mode not in DELIVERY_SOURCES:
        absent.append("delivery-mode")
    return absent


def derive(stage: str, identity: dict[str, Any], sources: dict[str, Any],
           frozen: dict[str, Any] | None, contract_version: str | None,
           delivery_mode: str | None = None,
           delivery_phase: str = "finalize") -> dict[str, Any]:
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
    if "merge_preview_sha" in identity and not valid_sha(identity["merge_preview_sha"]):
        reasons.append("identity-without-immutable-merge-preview-sha")
    if frozen is not None:
        changed = [name for name in FROZEN_IDENTITY_FIELDS if frozen.get(name) != identity.get(name)]
        if changed:
            reasons.append("identity-diverges:" + ",".join(changed))
    if contract_version and contract_version != declared_version:
        reasons.append("contract-version-diverges")
    groups, action = resolve_delivery_sources(row, stage, delivery_mode, delivery_phase)
    absent = missing_sources(groups, sources, stage, delivery_mode)
    if reasons:
        status, reason = "BLOCK", ";".join(reasons)
        next_action = "reclassify-identity-and-refingerprint"
    elif absent:
        status, reason = "UNKNOWN", "missing-required-source:" + ",".join(absent)
        next_action = "obtain-required-source:" + ",".join(absent)
    else:
        status, reason = "READY", "audit-identity-and-sources-consistent"
        next_action = action
    assert status in ("READY", "BLOCK", "UNKNOWN")
    return {
        "schema_version": 1,
        "stage": row["stage"],
        **({"delivery_phase": delivery_phase, "delivery_mode": delivery_mode} if stage == "7" else {}),
        "phase": row["stage"],
        "identity": {
            **{name: identity.get(name) for name in IDENTITY_FIELDS},
            **({"merge_preview_sha": identity["merge_preview_sha"]} if "merge_preview_sha" in identity else {}),
        },
        "fingerprints": {"identity": digest(identity), "sources": digest(sources), "contract": digest(declared_version)},
        "contract_version": declared_version,
        "policy": {"mode": "read-only", "write_owner": WRITE_OWNER, "audit_transport": "read-only"},
        "checkpoint": {"last_terminal_stage": None, "freeze_sha": identity.get("head_sha")},
        "required_sources": [group[0] for group in groups],
        "gates": row["gates"],
        "write_owner": WRITE_OWNER,
        "action": action,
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
    parser.add_argument("--delivery-mode", choices=tuple(DELIVERY_SOURCES))
    parser.add_argument("--delivery-phase", choices=DELIVERY_PHASES, default="finalize")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    identity = json.loads(Path(args.identity).read_text(encoding="utf-8"))
    sources = json.loads(Path(args.sources).read_text(encoding="utf-8"))
    frozen = json.loads(Path(args.frozen_identity).read_text(encoding="utf-8")) if args.frozen_identity else None
    if not isinstance(identity, dict) or not isinstance(sources, dict):
        raise ContextError("identity and sources must be JSON objects")
    context = derive(args.stage, identity, sources, frozen, args.contract_version, args.delivery_mode, args.delivery_phase)
    out = Path(args.out).resolve()
    out.write_text(json.dumps(context, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{out} status={context['status']} stage={context['stage']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
