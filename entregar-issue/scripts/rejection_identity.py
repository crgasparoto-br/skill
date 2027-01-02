"""One normalized rejection identity for the producer, the reader and the terminal check.

The audit context signs an external audit (schema 3); it verifies the Ed25519
signature with ``canonical_rejection`` and derives the explicit view built here.
The delivery reader and the terminal validator compare that view against the
original bytes without any private key, so the delivery skill keeps no
cryptography dependency. This module is pure and deterministic: no Git, network
or signature operation happens here, the input report is only read, and a
missing field is never filled by inference.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from audit_artifact_io import strict_json_loads

LEGACY_CANONICAL = "legacy-canonical"
LEGACY_VERDICT = "legacy-verdict"
EXTERNAL_AUDIT_V3 = "external-audit-v3"
CONTROLLER_AUDIT_V5 = "controller-audit-v5"
UNKNOWN_FORMAT = "unknown"
VIEW_FORMAT = "derived-rejection-v1"

IDENTITY_FIELDS = ("repository", "issue_number", "pull_request_number", "head_sha")
TOP_LEVEL_ALIASES = {"issue_number": "issue", "pull_request_number": "pull_request"}
REJECTED_VERDICTS = {"reprovada", "reprovado", "rejected"}
CONTROLLER_MODES = {"controller-adversarial", "isolated-within-run"}
NON_ACTIONABLE_STATUS = {"closed", "fixed", "resolved"}
NON_ACTIONABLE_DISPOSITION = {"informative", "non-actionable", "not-actionable"}
TRUSTED_SIGNED = "trusted-signed-auditor"
UNSIGNED_LEGACY = "unsigned-legacy"
SIGNED_EXTERNAL = "signed-external"
UNKNOWN_ORIGIN = "unknown"

NEXT_ACTION = {
    "ok": "prove-first-escape-in-git",
    "format-incompatible": "reissue-canonical-audit-in-separate-context",
    "origin-unproven": "reissue-canonical-audit-in-separate-context",
    "bytes-mismatch": "resupply-original-audit-bytes",
    "target-mismatch": "reissue-canonical-audit-in-separate-context",
    "partial-collection": "supply-missing-mandatory-evidence",
}
FRONTIER_CAUSE = {
    "ok": None,
    "format-incompatible": "schema-incompatibility",
    "origin-unproven": "invalid-origin-or-bytes",
    "bytes-mismatch": "invalid-origin-or-bytes",
    "target-mismatch": "target-divergence",
    "partial-collection": "mandatory-evidence-unavailable",
}
FRONTIER_TRACE = {
    "ok": (
        "the envelope carries every canonical field and the rejection identity",
        "submit the same bytes to the Git first-escape proof",
        "the certification may proceed to the Git absence proof",
    ),
    "format-incompatible": (
        "the emitter wrote a different schema version than the reader consumes",
        "re-read the same bytes with the canonical field list; a stable missing field confirms the format",
        "the rejection is preserved but the certification stays blocked",
    ),
    "origin-unproven": (
        "the envelope is signed but no trusted registry verified this key in the current context",
        "verify the signature against the trusted auditor registry; a valid key moves the frontier to target or bytes",
        "the rejection is preserved but the certification stays blocked",
    ),
    "bytes-mismatch": (
        "the signed payload digest differs from the bytes presented to the reader",
        "recompute the canonical payload digest; a stable difference proves the bytes were altered after signing",
        "the altered envelope is refused and the rejection is preserved",
    ),
    "target-mismatch": (
        "the envelope identity names another repository, issue, pull request or commit",
        "compare the normalized identity with the expected target; a stable difference proves the divergence",
        "the foreign envelope is refused and the certification stays blocked",
    ),
    "partial-collection": (
        "the envelope is canonical but a mandatory certification evidence is unavailable",
        "re-read only the named component; a transient read failure is UNKNOWN, not a new rejection",
        "the authenticated rejection and its findings are preserved and the gate stays blocked",
    ),
}

_SHA40 = re.compile(r"[0-9a-f]{40}\Z")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")


class RejectionUnavailableError(Exception):
    """The source cannot be read or parsed now: UNKNOWN, never a new rejection."""


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def read_source_bytes(path: Any) -> bytes:
    """Read the exact bytes, separating an unavailable source from an invalid one."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise RejectionUnavailableError("audit source is unavailable") from exc
    if not raw:
        raise RejectionUnavailableError("audit source is empty")
    return raw


def load_report(raw: bytes) -> dict:
    try:
        value = strict_json_loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise RejectionUnavailableError("audit source is not a JSON object") from exc
    if not isinstance(value, dict):
        raise RejectionUnavailableError("audit source is not a JSON object")
    return value


def classify_format(report: dict) -> str:
    if report.get("generated_by") == "auditar-issue" and report.get("schema_version") == 3:
        return EXTERNAL_AUDIT_V3
    verdict = report.get("verdict")
    if (
        isinstance(verdict, str)
        and verdict in {"Aprovado", "Aprovado com ressalvas", "Reprovado"}
        and (report.get("mode") in CONTROLLER_MODES or report.get("schema_version") == 5)
    ):
        return CONTROLLER_AUDIT_V5
    if "status" in report:
        return LEGACY_CANONICAL
    if isinstance(verdict, str):
        return LEGACY_VERDICT
    return UNKNOWN_FORMAT


def expresses_rejection(report: dict) -> bool:
    if report.get("status") == "rejected":
        return True
    verdict = report.get("verdict")
    return isinstance(verdict, str) and verdict.strip().lower() in REJECTED_VERDICTS


def normalize_identity(report: dict) -> dict:
    """Return only identity fields the envelope actually carries, under one name each."""
    identity = report.get("identity")
    source = identity if isinstance(identity, dict) else {}
    normalized: dict = {}
    for field in IDENTITY_FIELDS:
        if field in source:
            normalized[field] = source[field]
        elif field in report:
            normalized[field] = report[field]
    for field, alias in TOP_LEVEL_ALIASES.items():
        if field not in normalized and alias in report:
            normalized[field] = report[alias]
    return normalized


def canonical_missing_fields(report: dict) -> list[str]:
    missing = {field for field in ("head_sha", "status", "rejection_id", "identity") if field not in report}
    identity = report.get("identity")
    if isinstance(identity, dict):
        missing.update(f"identity.{field}" for field in IDENTITY_FIELDS if field not in identity)
    elif "identity" in report:
        missing.add("identity")
    return sorted(missing)


def identity_conflicts(report: dict) -> bool:
    """Detect one envelope naming two different targets at once."""
    identity = report.get("identity")
    if not isinstance(identity, dict):
        return False
    return any(
        field in identity and alias in report and identity[field] != report[alias]
        for field, alias in (("repository", "repository"), ("head_sha", "head_sha"),
                             ("issue_number", "issue"), ("pull_request_number", "pull_request"))
    )


def malformed_identity_fields(identity: dict) -> list[str]:
    malformed: list[str] = []
    if "repository" in identity and not (
        isinstance(identity["repository"], str) and _REPOSITORY.fullmatch(identity["repository"])
    ):
        malformed.append("repository")
    if "head_sha" in identity and not (
        isinstance(identity["head_sha"], str) and _SHA40.fullmatch(identity["head_sha"])
    ):
        malformed.append("head_sha")
    for field in ("issue_number", "pull_request_number"):
        if field not in identity:
            continue
        value = identity[field]
        if field == "pull_request_number" and value is None:
            continue
        if type(value) is not int or value <= 0:
            malformed.append(field)
    return sorted(malformed)


def divergent_identity_fields(identity: dict, expected: dict | None) -> list[str]:
    """Compare only fields present in the envelope; absence is a format question, not a divergence."""
    if not expected:
        return []
    return sorted(
        field for field, value in expected.items()
        if value is not None and field in identity
        and (type(identity[field]) is not type(value) or identity[field] != value)
    )


def _actionable(item: dict) -> bool:
    status = str(item.get("status") or "open").strip().lower()
    disposition = str(item.get("disposition") or "").strip().lower()
    return status not in NON_ACTIONABLE_STATUS and disposition not in NON_ACTIONABLE_DISPOSITION


def _text_field(item: dict, field: str) -> str | None:
    value = item.get(field)
    return value if isinstance(value, str) and value else None


def normalize_findings(report: dict) -> list[dict]:
    """Carry every finding and actionable recommendation, never only the blocking ones."""
    found: dict[str, dict] = {}
    for key in ("findings", "recommendations"):
        items = report.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            finding_id = item.get("id")
            if not isinstance(finding_id, str) or not finding_id or finding_id in found:
                continue
            found[finding_id] = {
                "id": finding_id,
                "requirement_id": _text_field(item, "requirement_id"),
                "disposition": _text_field(item, "disposition"),
                "status": _text_field(item, "status") or "open",
                "severity": _text_field(item, "severity"),
                "remediation_mode": _text_field(item, "remediation_mode"),
                "actionable": _actionable(item),
            }
    return [found[key] for key in sorted(found)]


def findings_digest(findings: list[dict]) -> str:
    canonical = json.dumps(findings, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_bytes(canonical.encode("utf-8"))


def payload_sha256(report: dict) -> str:
    """Canonical signed payload digest; must equal the signer's canonical serialization."""
    payload = {key: value for key, value in report.items() if key != "signature"}
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_bytes(canonical.encode("utf-8"))


def _origin_detail(report: dict, fmt: str, signature: dict | None) -> dict:
    signature_block = report.get("signature")
    key_id = None
    if isinstance(signature_block, dict):
        key_id = signature_block.get("key_id") if isinstance(signature_block.get("key_id"), str) else None
    detail = {
        "kind": UNKNOWN_ORIGIN,
        "key_id": key_id,
        "public_key_sha256": None,
        "signature_verified": False,
        "payload_matches": None,
    }
    if isinstance(signature, dict):
        detail.update({key: signature.get(key, detail[key]) for key in detail})
        detail["payload_matches"] = signature.get("payload_matches")
    elif isinstance(signature_block, dict):
        detail["kind"] = SIGNED_EXTERNAL
        declared = signature_block.get("signed_payload_sha256")
        detail["payload_matches"] = declared == payload_sha256(report)
    elif fmt in {LEGACY_CANONICAL, LEGACY_VERDICT}:
        detail["kind"] = UNSIGNED_LEGACY
    return detail


def _origin_name(detail: dict) -> str:
    if detail["kind"] == TRUSTED_SIGNED and detail["signature_verified"]:
        return TRUSTED_SIGNED
    if detail["kind"] == SIGNED_EXTERNAL or detail["key_id"]:
        return SIGNED_EXTERNAL
    return detail["kind"]


def _frontier(
    report: dict, fmt: str, missing: list[str], identity: dict, expected: dict | None,
    detail: dict, evidence_present: dict[str, bool | None] | None,
) -> str:
    if (
        identity_conflicts(report)
        or malformed_identity_fields(identity)
        or divergent_identity_fields(identity, expected)
    ):
        return "target-mismatch"
    if detail["payload_matches"] is False:
        return "bytes-mismatch"
    rejection_id = report.get("rejection_id")
    stable_id = (
        isinstance(rejection_id, str)
        and rejection_id.startswith("audit-rejection:")
        and len(rejection_id) > len("audit-rejection:")
    )
    if fmt == EXTERNAL_AUDIT_V3:
        if not (detail["kind"] == TRUSTED_SIGNED and detail["signature_verified"]):
            return "origin-unproven"
        if not stable_id or not expresses_rejection(report):
            return "format-incompatible"
        if not {"repository", "issue_number", "head_sha"} <= set(identity):
            return "format-incompatible"
        return (
            "partial-collection"
            if evidence_present is not None and any(value is not True for value in evidence_present.values())
            else "ok"
        )
    if fmt == LEGACY_CANONICAL and not missing and expresses_rejection(report) and stable_id:
        return (
            "partial-collection"
            if evidence_present is not None and any(value is not True for value in evidence_present.values())
            else "ok"
        )
    return "format-incompatible"


def classify_rejection(
    report: dict,
    *,
    raw: bytes | None = None,
    source_sha256: str | None = None,
    expected: dict | None = None,
    evidence_present: dict[str, bool | None] | None = None,
    signature: dict | None = None,
) -> dict:
    """Classify one rejection envelope and the first divergent frontier of the chain.

    ``signature`` carries facts proved elsewhere (Ed25519 verification); without
    it a signed envelope can never reach ``ok``. ``evidence_present`` names
    mandatory certification evidence with ``True`` supplied, ``False`` absent
    and ``None`` unavailable: only ``True`` keeps the frontier at ``ok``, so a
    transient read failure blocks the gate instead of becoming an approval.
    """
    digest = sha256_bytes(raw) if raw is not None else source_sha256
    fmt = classify_format(report)
    identity = normalize_identity(report)
    missing = canonical_missing_fields(report)
    detail = _origin_detail(report, fmt, signature)
    findings = normalize_findings(report)
    frontier = _frontier(report, fmt, missing, identity, expected, detail, evidence_present)
    unavailable = sorted(name for name, value in (evidence_present or {}).items() if value is not True)
    rejection_id = report.get("rejection_id")
    hypothesis, control, impact = FRONTIER_TRACE[frontier]
    return {
        "schema_version": 1,
        "format": fmt,
        "first_frontier": frontier,
        "cause": FRONTIER_CAUSE[frontier],
        "missing_fields": missing,
        "identity": identity,
        "target": dict(identity),
        "origin": _origin_name(detail),
        "origin_detail": detail,
        "rejection_id": rejection_id if isinstance(rejection_id, str) and rejection_id else None,
        "findings": findings,
        "preserved_finding_ids": [item["id"] for item in findings],
        "findings_digest": findings_digest(findings),
        "source_sha256": digest,
        "payload_sha256": payload_sha256(report),
        "unavailable_components": unavailable,
        "blocked": frontier != "ok",
        "next_action": NEXT_ACTION[frontier],
        "trace": {
            "stage": "audit-source",
            "expected_format": EXTERNAL_AUDIT_V3 if fmt == EXTERNAL_AUDIT_V3 else LEGACY_CANONICAL,
            "observed_format": fmt,
            "identity": identity,
            "origin": _origin_name(detail),
            "source_sha256": digest,
            "payload_sha256": payload_sha256(report),
            "hypothesis": hypothesis,
            "discriminating_control": control,
            "impact": impact,
            "cause": FRONTIER_CAUSE[frontier],
        },
    }
