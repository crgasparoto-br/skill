"""Verify a signed external audit as the canonical rejection and derive its reader view.

This is the only place where a rejection origin is proved: the Ed25519 signature
is checked against the trusted auditor registry, then the shared
``rejection_identity`` module classifies the envelope and derives the explicit
view that the delivery reader and the terminal validator can compare without a
private key. A missing or untrusted key never reaches ``ok``; altered bytes are
reported as a digest frontier, not as a new rejection of the candidate.
"""
from __future__ import annotations

import audit_signature
import rejection_identity as identity
import rejection_view


def _trusted_key(registry: dict, key_id: object) -> dict | None:
    auditors = registry.get("auditors") if isinstance(registry, dict) else None
    if not isinstance(auditors, list):
        return None
    return next(
        (
            item for item in auditors
            if isinstance(item, dict) and item.get("key_id") == key_id and item.get("enabled") is True
        ),
        None,
    )


def signature_facts(report: dict, trusted_auditors: dict) -> dict:
    """Prove the origin facts once; the classifier never infers them."""
    block = report.get("signature")
    if not isinstance(block, dict):
        return {
            "kind": identity.UNKNOWN_ORIGIN, "signature_verified": False,
            "payload_matches": None, "key_id": None, "public_key_sha256": None,
        }
    key_id = block.get("key_id") if isinstance(block.get("key_id"), str) else None
    auditor = _trusted_key(trusted_auditors, key_id)
    payload = audit_signature.sha256_bytes(audit_signature.canonical_report_bytes(report))
    payload_matches = block.get("signed_payload_sha256") == payload
    errors = audit_signature.report_semantic_errors(report, require_signature=True)
    errors.extend(audit_signature.verify_report(report, trusted_auditors))
    verified = not errors
    return {
        "kind": identity.TRUSTED_SIGNED if verified else "untrusted-signature",
        "signature_verified": verified,
        "payload_matches": payload_matches,
        "key_id": key_id,
        "public_key_sha256": (auditor or {}).get("public_key_sha256"),
    }


def blocked_message(record: dict) -> str:
    parts = [
        f"canonical rejection blocked; frontier={record['first_frontier']}",
        f"cause={record['cause']}",
    ]
    if record["missing_fields"]:
        parts.append("missing fields: " + ", ".join(record["missing_fields"]))
    if record["unavailable_components"]:
        parts.append("unavailable evidence: " + ", ".join(record["unavailable_components"]))
    parts.append("preserved findings: " + (", ".join(record["preserved_finding_ids"]) or "none"))
    return "; ".join(parts)


def authenticate(
    raw: bytes,
    *,
    trusted_auditors: dict,
    expected: dict | None = None,
    evidence_present: dict[str, bool | None] | None = None,
) -> dict:
    """Return the authenticated rejection record or block with the first frontier."""
    report = identity.load_report(raw)
    record = identity.classify_rejection(
        report, raw=raw, expected=expected, evidence_present=evidence_present,
        signature=signature_facts(report, trusted_auditors),
    )
    if record["blocked"]:
        raise ValueError(blocked_message(record))
    return record


def derive(raw: bytes, record: dict, *, pull_request_number: int | None = None) -> dict:
    return rejection_view.derive_view(
        record, identity.load_report(raw), raw, pull_request_number=pull_request_number,
    )


def verify_authenticated(
    raw: bytes,
    view: dict,
    *,
    trusted_auditors: dict,
    expected: dict | None = None,
) -> dict:
    """Terminal check: re-prove the signature and re-derive the view from the same bytes."""
    report = identity.load_report(raw)
    record = identity.classify_rejection(
        report, raw=raw, expected=expected, signature=signature_facts(report, trusted_auditors),
    )
    if record["blocked"]:
        raise ValueError(blocked_message(record))
    return rejection_view.verify_view(view, report, raw, expected=expected, trusted_auditors=trusted_auditors)
