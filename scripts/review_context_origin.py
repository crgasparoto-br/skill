"""Informational origin check. No trusted audit-origin reader is installed."""
from __future__ import annotations

from dataclasses import dataclass

FALLBACK = "Keep the existing operator declaration where required."


@dataclass(frozen=True)
class VerifiedOrigin:
    """Projection returned by a trusted reader, never decoded from user JSON."""

    role: str
    issuer: str
    context_id: str
    subject: dict


def not_proven(reason: str) -> dict:
    return {"state": "not-automatically-proven", "reason": reason, "next_step": FALLBACK}


def inspect_pair(implementation, audit, *, subject, verify=None) -> dict:
    """Evaluate only origins authenticated and role-bound by an installed reader.

    The reader must authenticate a record over its original bytes, enforce
    role-specific issuance outside implementation control, and return a
    VerifiedOrigin. Default callers deliberately install no reader.
    """
    if implementation is None or audit is None:
        return not_proven("separate authenticated implementation and audit origins are required")
    if verify is None:
        return not_proven("no separately trusted audit-origin reader is installed")
    try:
        left = verify(implementation, role="implementation")
        right = verify(audit, role="audit")
    except (OSError, ValueError, TypeError):
        return not_proven("one or both execution origins could not be authenticated")
    if not all(isinstance(row, VerifiedOrigin) and row.issuer and row.context_id for row in (left, right)):
        return not_proven("one or both execution origins could not be authenticated")
    if (left.role, right.role) != ("implementation", "audit") or left.issuer == right.issuer:
        return not_proven("separate role-bound issuers are not established")
    if left.context_id == right.context_id:
        return not_proven("the two origins refer to the same context")
    if any(row.subject.get("identity", {}).get("head_sha") != subject["identity"]["head_sha"]
           for row in (left, right)):
        return not_proven("an execution origin is for a different HEAD")
    if left.subject != subject or right.subject != subject:
        return not_proven("an execution origin does not bind the exact review subject and certified artifact")
    return {
        "state": "origin-pair-matched-informational",
        "reason": "The separately authenticated origins match the exact subject.",
        "next_step": "Continue the independent merits review and existing operator declaration.",
    }
