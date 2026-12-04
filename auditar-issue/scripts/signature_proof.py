"""Prove that an external audit was signed by a trusted auditor, over these exact bytes.

The delivery skill receives a signed rejection from another context and cannot
take the origin on faith: the registry of trusted auditors names the Ed25519
keys, and this module verifies the signature with :mod:`ed25519_verify`, checks
that the signed payload digest matches the bytes it received, that the key is
enabled, that it is authorized for the repository and that the fingerprint in
the registry matches the key itself. It never signs, never infers a missing
field and never turns an unavailable registry into a verified origin.
"""
from __future__ import annotations

import base64
import binascii
import fnmatch
import hashlib
import json

import ed25519_verify

TRUSTED_SIGNED = "trusted-signed-auditor"
SIGNED_EXTERNAL = "signed-external"
UNKNOWN_ORIGIN = "unknown-origin"
_ED25519_SPKI_PREFIX = bytes.fromhex("302a300506032b6570032100")


class SignatureUnavailableError(ValueError):
    """The registry needed to prove the origin is absent, unreadable or not a registry."""


def canonical_payload(report: dict) -> bytes:
    """Signed payload: every field except the signature block, in canonical JSON."""
    payload = {key: value for key, value in report.items() if key != "signature"}
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def payload_sha256(report: dict) -> str:
    return hashlib.sha256(canonical_payload(report)).hexdigest()


def public_key_bytes(pem: str) -> bytes:
    """Extract the raw Ed25519 public key from a SubjectPublicKeyInfo PEM block."""
    lines = [line.strip() for line in pem.strip().splitlines()]
    if len(lines) < 3 or not lines[0].startswith("-----BEGIN PUBLIC KEY-----"):
        raise ValueError("trusted public key is not a public key PEM block")
    try:
        der = base64.b64decode("".join(lines[1:-1]), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("trusted public key PEM body is not valid base64") from exc
    if len(der) != len(_ED25519_SPKI_PREFIX) + 32 or not der.startswith(_ED25519_SPKI_PREFIX):
        raise ValueError("trusted public key is not an Ed25519 key")
    return der[len(_ED25519_SPKI_PREFIX):]


def load_registry(value: object) -> dict:
    """Accept only a registry object with an auditor list; anything else is unavailable."""
    if not isinstance(value, dict) or not isinstance(value.get("auditors"), list):
        raise SignatureUnavailableError("trusted auditor registry is unavailable")
    key_ids = [
        item["key_id"] for item in value["auditors"]
        if isinstance(item, dict) and isinstance(item.get("key_id"), str)
    ]
    if len(key_ids) != len(set(key_ids)):
        raise SignatureUnavailableError("trusted auditor registry has duplicate key IDs")
    return value


def _auditor(registry: dict, key_id: object) -> dict | None:
    return next(
        (
            item for item in registry["auditors"]
            if isinstance(item, dict) and item.get("key_id") == key_id and item.get("enabled") is True
        ),
        None,
    )


def _authorized(repository: object, patterns: object) -> bool:
    name = repository if isinstance(repository, str) else ""
    return isinstance(patterns, list) and any(
        isinstance(pattern, str) and (pattern == "*" or fnmatch.fnmatchcase(name, pattern))
        for pattern in patterns
    )


def _facts(report: dict, block: object, errors: list[str]) -> dict:
    declared = block.get("signed_payload_sha256") if isinstance(block, dict) else None
    key_id = block.get("key_id") if isinstance(block, dict) and isinstance(block.get("key_id"), str) else None
    return {
        "kind": SIGNED_EXTERNAL if key_id or declared else UNKNOWN_ORIGIN,
        "signature_verified": False,
        "payload_matches": None if declared is None else declared == payload_sha256(report),
        "key_id": key_id,
        "public_key_sha256": None,
        "errors": errors,
    }


def prove_signature(report: dict, registry: dict) -> dict:
    """Return the proven origin facts; an unproven signature keeps ``signature_verified`` false."""
    registry = load_registry(registry)
    block = report.get("signature")
    if not isinstance(block, dict):
        return _facts(report, None, ["signature is required"])
    errors: list[str] = []
    facts = _facts(report, block, errors)
    if block.get("algorithm") != "ed25519":
        errors.append("signature algorithm must be ed25519")
        return facts
    auditor = _auditor(registry, block.get("key_id"))
    if auditor is None:
        errors.append("auditor key is not enabled in the trusted registry")
        return facts
    pem = auditor.get("public_key_pem")
    if not isinstance(pem, str):
        errors.append("trusted auditor entry has no public key")
        return facts
    if auditor.get("public_key_sha256") != hashlib.sha256(pem.encode("utf-8")).hexdigest():
        errors.append("trusted public key fingerprint mismatch")
        return facts
    facts["public_key_sha256"] = auditor.get("public_key_sha256")
    if not _authorized(report.get("repository"), auditor.get("repositories")):
        errors.append("auditor key is not authorized for this repository")
        return facts
    if facts["payload_matches"] is not True:
        errors.append("signed payload digest differs from these bytes")
        return facts
    try:
        signature = base64.b64decode(str(block.get("value_base64") or ""), validate=True)
        key = public_key_bytes(pem)
    except (binascii.Error, ValueError) as exc:
        errors.append(f"signature or public key is malformed: {exc}")
        return facts
    if not ed25519_verify.verify_signature(key, canonical_payload(report), signature):
        errors.append("signature verification failed")
        return facts
    facts.update({"kind": TRUSTED_SIGNED, "signature_verified": True, "payload_matches": True})
    return facts
