"""Derived, verifiable view of an authenticated canonical rejection.

The view is what the delivery reader and the terminal validator compare against
the original bytes: it carries the signed identity, the transport facts, the
digest of the source bytes and of the signed payload, and the preserved
findings. Deriving it requires an authenticated record; verifying it re-reads
the same bytes and refuses a view that changed the origin, the target, the
bytes or the findings. No signature operation happens here: the proof lives in
``canonical_rejection``, so this module stays pure and deterministic.
"""
from __future__ import annotations

import json

import signature_proof
from rejection_identity import (
    IDENTITY_FIELDS,
    TRUSTED_SIGNED,
    VIEW_FORMAT,
    classify_rejection,
    divergent_identity_fields,
    findings_digest,
    identity_conflicts,
    malformed_identity_fields,
    normalize_findings,
    normalize_identity,
    payload_sha256,
    sha256_bytes,
)


def derive_view(record: dict, report: dict, raw: bytes, *, pull_request_number: int | None = None) -> dict:
    """Build the explicit derived representation of an authenticated rejection.

    The signed external audit names the repository, the issue and the commit; the
    pull request is a property of the authenticated transport that carried the
    audit, so it is recorded next to the signed identity instead of being
    invented inside it.
    """
    if record.get("first_frontier") != "ok" or record.get("origin") != TRUSTED_SIGNED:
        raise ValueError(f"only an authenticated canonical rejection can be derived; frontier={record.get('first_frontier')}")
    signature = report.get("signature")
    if not isinstance(signature, dict):
        raise ValueError("authenticated rejection must carry its signature block")
    return {
        "schema_version": 1,
        "view_format": VIEW_FORMAT,
        "route": "signed-external-audit-derived-view",
        "format": record["format"],
        "source_sha256": sha256_bytes(raw),
        "payload_sha256": record["payload_sha256"],
        "signature": {
            "key_id": signature.get("key_id"),
            "signed_payload_sha256": signature.get("signed_payload_sha256"),
            "signature_value_sha256": sha256_bytes(str(signature.get("value_base64") or "").encode("ascii")),
        },
        "origin": record["origin"],
        "identity": record["identity"],
        "transport": {"pull_request_number": pull_request_number} if pull_request_number is not None else {},
        "rejection_id": record["rejection_id"],
        "first_frontier": record["first_frontier"],
        "findings": record["findings"],
        "preserved_finding_ids": record["preserved_finding_ids"],
        "findings_digest": record["findings_digest"],
        "next_action": record["next_action"],
    }


def _view_signature_errors(view: dict, report: dict) -> list[str]:
    signature = report.get("signature")
    bound = view.get("signature")
    if not isinstance(signature, dict) or not isinstance(bound, dict):
        return ["derived view is not bound to an original signature"]
    expected_value_sha = sha256_bytes(str(signature.get("value_base64") or "").encode("ascii"))
    errors = []
    if bound.get("key_id") != signature.get("key_id"):
        errors.append("derived view key id differs from the original signature")
    if bound.get("signed_payload_sha256") != signature.get("signed_payload_sha256"):
        errors.append("derived view payload digest differs from the original signature")
    if bound.get("signature_value_sha256") != expected_value_sha:
        errors.append("derived view signature digest differs from the original bytes")
    return errors


def _prove_origin(report: dict, trusted_auditors: dict | None) -> dict:
    """Prova Ed25519 contra o registro confiavel; sem registro a origem nao e comprovada."""
    if trusted_auditors is None:
        raise ValueError("derived rejection view cannot be verified without the trusted auditor registry; frontier=origin-unproven")
    facts = signature_proof.prove_signature(report, trusted_auditors)
    if not (facts["signature_verified"] and facts["payload_matches"]):
        detail = facts["errors"][0] if facts["errors"] else "signature is not trusted"
        raise ValueError(f"derived rejection view origin is not proven: {detail}; frontier=origin-unproven")
    return facts


def _verify_view_bytes(view: dict, report: dict, raw: bytes) -> None:
    """Recusa visao de outra origem, de outro parecer ou de bytes que nao sao os assinados."""
    if view.get("first_frontier") != "ok" or view.get("origin") != TRUSTED_SIGNED:
        raise ValueError(f"derived rejection view is not an authenticated rejection; frontier={view.get('first_frontier')}")
    if view.get("source_sha256") != sha256_bytes(raw):
        raise ValueError("derived rejection view source digest differs from the original bytes; frontier=bytes-mismatch")
    signed = report["signature"].get("signed_payload_sha256")
    if signed != payload_sha256(report):
        raise ValueError("audit source bytes differ from the signed payload; frontier=bytes-mismatch")
    if view.get("payload_sha256") != signed:
        raise ValueError("derived rejection view payload digest differs from the signed payload; frontier=bytes-mismatch")
    errors = _view_signature_errors(view, report)
    if errors:
        raise ValueError(f"{errors[0]}; frontier=bytes-mismatch")


def _verify_view_target(view: dict, report: dict, expected: dict | None) -> tuple[dict, dict, dict]:
    """Recusa visao que aponta para outro alvo do que o envelope assinado e o esperado."""
    identity = normalize_identity(report)
    if identity_conflicts(report) or malformed_identity_fields(identity):
        raise ValueError("audit-source envelope identity is contradictory or malformed; frontier=target-mismatch")
    if view.get("identity") != identity:
        raise ValueError("derived rejection view identity differs from the original envelope; frontier=target-mismatch")
    if divergent_identity_fields(identity, expected):
        raise ValueError("derived rejection view does not match the expected target; frontier=target-mismatch")
    transport = view.get("transport") if isinstance(view.get("transport"), dict) else {}
    target = {**identity, **{key: value for key, value in transport.items() if key in IDENTITY_FIELDS}}
    if divergent_identity_fields(target, expected):
        raise ValueError("derived rejection view transport does not match the expected target; frontier=target-mismatch")
    missing_target = sorted(
        field for field, value in (expected or {}).items()
        if value is not None and field not in target
    )
    if missing_target:
        raise ValueError(
            "derived rejection view does not bind: " + ", ".join(missing_target) + "; frontier=format-incompatible"
        )
    return identity, target, transport


def _verify_view_findings(view: dict, findings: list[dict]) -> None:
    """Recusa visao que omitiu, inventou ou alterou achado acionavel do parecer assinado."""
    if view.get("findings_digest") != findings_digest(findings):
        raise ValueError("derived rejection view omitted or altered an actionable finding; frontier=partial-collection")
    original_ids = {item["id"] for item in findings}
    view_ids = {item.get("id") for item in view.get("findings") or [] if isinstance(item, dict)}
    missing = sorted(
        item["id"] for item in findings if item["actionable"] and item["id"] not in view_ids
    )
    if missing or not view_ids <= original_ids:
        detail = ", ".join(missing) if missing else "invented finding"
        raise ValueError(f"derived rejection view omitted or invented findings: {detail}; frontier=partial-collection")
    declared = [item for item in view.get("findings") or [] if isinstance(item, dict)]
    if view.get("findings_digest") != findings_digest(declared):
        raise ValueError("derived rejection view findings digest does not cover its findings; frontier=partial-collection")


def verify_view(view: dict, report: dict, raw: bytes, *, expected: dict | None = None,
                trusted_auditors: dict | None = None) -> dict:
    """Refuse a derived view that does not preserve the original rejection exactly."""
    if not isinstance(view, dict) or view.get("view_format") != VIEW_FORMAT:
        raise ValueError("derived rejection view has an unknown format")
    facts = _prove_origin(report, trusted_auditors)
    _verify_view_bytes(view, report, raw)
    identity, target, transport = _verify_view_target(view, report, expected)
    _verify_view_findings(view, normalize_findings(report))
    record = classify_rejection(report, raw=raw, expected=expected, signature=facts)
    if record.get("first_frontier") != "ok":
        raise ValueError(
            f"derived rejection view does not preserve a proven rejection; frontier={record.get('first_frontier')}")
    if view.get("rejection_id") != record.get("rejection_id") or view.get("format") != record.get("format"):
        raise ValueError("derived rejection view rejection id or format differs from the signed report")
    record["signed_identity"] = dict(identity)
    record["identity"] = target
    record["transport"] = transport
    record["route"] = "derived-view"
    record["view_sha256"] = sha256_bytes(json.dumps(view, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    return record


def verify_ledger_coverage(ledger: dict, record: dict) -> dict:
    """Keep the rejection, its actionable findings and its lineage when a ledger exists."""
    entries = ledger.get("escapes") if isinstance(ledger.get("escapes"), list) else [ledger]
    rejection_ids: set[str] = set()
    finding_ids: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        source = entry.get("source_audit")
        if not isinstance(source, dict):
            continue
        if isinstance(source.get("rejection_id"), str):
            rejection_ids.add(source["rejection_id"])
        if isinstance(source.get("finding_id"), str):
            finding_ids.add(source["finding_id"])
        if isinstance(source.get("finding_ids"), list):
            finding_ids.update(item for item in source["finding_ids"] if isinstance(item, str))
    rejection_id = record.get("rejection_id")
    if not rejection_id or rejection_id not in rejection_ids:
        raise ValueError("rejection is not bound to the escape ledger; frontier=target-mismatch")
    missing = sorted(
        item["id"] for item in record.get("findings") or []
        if item.get("actionable") and item["id"] not in finding_ids
    )
    if missing:
        raise ValueError(
            "actionable finding omitted from the escape ledger: " + ", ".join(missing) + "; frontier=partial-collection"
        )
    return {"rejection_id": rejection_id, "covered_finding_ids": sorted(finding_ids & set(record["preserved_finding_ids"]))}
