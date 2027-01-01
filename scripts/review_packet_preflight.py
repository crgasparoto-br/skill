"""Advisory validation of a neutral packet and a proposed evidence matrix.

This module neither authenticates a session by its URL nor certifies a review.
The caller must obtain the official inventory through the protected reader.
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from review_context_origin import inspect_pair
from session_review import strict_json, validate_identity, verify_requirements

MAX_INPUT = 32 * 1024 * 1024
ARTIFACT_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
IDENTITY_KEYS = ("identity", "artifact_id", "artifact_digest")
EVIDENCE_KEYS = ("passed_tests", "sources", "requirements")
TECHNICAL_ORIGIN = "technical_evidence_origin"
TECHNICAL_ORIGIN_ID_FIELDS = ("run_id", "run_attempt", "producer_attempt", "producer_job_id",
                              "verifier_job_id", "artifact_id")


def read_object(path: Path) -> dict:
    with path.open("rb") as handle:
        data = handle.read(MAX_INPUT + 1)
    if len(data) > MAX_INPUT:
        raise ValueError("artifact metadata exceeds read limit")
    return strict_json(data.decode("utf-8"), limit=MAX_INPUT)


def info(code: str, action: str, **details) -> dict:
    return {"code": code, "next_step": action, **details}


def outcome(state: str, issues=(), *, audit_notes=()) -> dict:
    return {
        "state": state, "approval": "not-issued", "semantic_relevance": "not-assessed",
        "issues": list(issues),
        "audit_notes": list(audit_notes),
        "context_separation": inspect_pair(None, None, subject=None),
    }


def valid_technical_origin(packet: dict) -> bool:
    locator = packet.get(TECHNICAL_ORIGIN)
    if (not isinstance(locator, dict)
            or set(locator) != {*TECHNICAL_ORIGIN_ID_FIELDS, "artifact_digest"}
            or not all(type(locator[key]) is int and locator[key] > 0
                       for key in TECHNICAL_ORIGIN_ID_FIELDS)):
        return False
    return (locator["producer_attempt"] <= locator["run_attempt"]
            and locator["producer_job_id"] != locator["verifier_job_id"]
            and type(packet.get("artifact_id")) is int
            and locator["artifact_id"] == packet["artifact_id"]
            and isinstance(locator["artifact_digest"], str)
            and ARTIFACT_DIGEST.fullmatch(locator["artifact_digest"]) is not None
            and locator["artifact_digest"] == packet.get("artifact_digest"))


def technical_origin_blocker(packet: dict, official: dict) -> dict | None:
    # The protected reader binds the seven-field locator. Historical packets
    # without it remain usable only when the official inventory also lacks it.
    if TECHNICAL_ORIGIN not in packet and TECHNICAL_ORIGIN not in official:
        return None
    artifact = official["artifact_id"]
    if TECHNICAL_ORIGIN in official and not valid_technical_origin(official):
        return outcome("blocked", [info(
            "invalid-official-technical-origin",
            "Recheck the authenticated technical producer and verifier.",
            artifact_id=artifact)])
    # Current collection authenticates an exact run and verifier, and rejects
    # legacy retries without a protected producer-attempt receipt. Do not grant
    # authority to a different verifier locator supplied by the packet.
    if (not valid_technical_origin(packet) or TECHNICAL_ORIGIN not in official
            or packet[TECHNICAL_ORIGIN] != official[TECHNICAL_ORIGIN]):
        return outcome("blocked", [info(
            "technical-evidence-origin-mismatch",
            "Recover the neutral packet bound to the authenticated technical producer and verifier.",
            artifact_id=artifact)])
    return None


def inventory_blocker(packet: dict, official: dict) -> dict | None:
    """Compare inventories before considering any evidence matrix."""
    if any(row.get("disposition") != "RAW_INPUT_ONLY_NOT_REVIEW_APPROVAL" for row in (packet, official)):
        return outcome("blocked", [info("invalid-packet-type", "Use the neutral packet from protected Actions.")])
    identity = official["identity"]
    validate_identity(identity)
    validate_identity(packet["identity"])
    artifact = official.get("artifact_id")
    if (type(artifact) is not int or artifact <= 0
            or not ARTIFACT_DIGEST.fullmatch(str(official.get("artifact_digest", "")))):
        return outcome("blocked", [info("artifact-unavailable", "Recover the exact protected artifact.")])
    differences = [field for field in IDENTITY_KEYS if packet.get(field) != official[field]]
    if differences:
        same_subject = all(packet["identity"].get(key) == value
                           for key, value in identity.items() if key != "issue_sha256")
        code = ("stale-issue-digest" if same_subject and packet["identity"]["issue_sha256"] !=
                identity["issue_sha256"] else "identity-mismatch")
        return outcome("blocked", [info(code, "Refresh the packet for this exact PR and issue.",
                                       fields=differences, artifact_id=artifact)])
    origin_blocker = technical_origin_blocker(packet, official)
    if origin_blocker is not None:
        return origin_blocker
    tests = official.get("passed_tests")
    if not isinstance(tests, list) or not tests or not all(isinstance(x, str) and x for x in tests):
        return outcome("blocked", [info("official-junit-unavailable", "Recover the certified JUnit.",
                                       artifact_id=artifact)])
    differences = [field for field in EVIDENCE_KEYS if packet.get(field) != official[field]]
    if differences or len(tests) != len(set(tests)):
        return outcome("blocked", [info("certified-inventory-mismatch", "Refresh the pair from protected Actions.",
                                       fields=differences, artifact_id=artifact)])
    if not official["requirements"]:
        return outcome("blocked", [info("no-canonical-requirements", "Verify issue selection and normative sources.")])
    return None


def review_matrix(packet: dict, official: dict, matrix: dict | None = None) -> dict:
    """Check a proposed matrix against the authenticated inventory, not against a test name."""
    blocker = inventory_blocker(packet, official)
    if blocker is not None:
        return blocker
    artifact = official["artifact_id"]
    if matrix is None:
        return outcome("awaiting-proposed-matrix", [info(
            "matrix-not-provided", "Propose a positive, refusal and regression control per obligation.",
            artifact_id=artifact)])
    try:
        validate_identity(matrix.get("identity"))
        same_identity = matrix["identity"] == official["identity"]
    except (KeyError, TypeError, ValueError):
        same_identity = False
    if not same_identity:
        return outcome("blocked", [info("matrix-identity-mismatch", "Reanchor the matrix to this exact PR and issue.",
                                       artifact_id=artifact)])
    rows = matrix.get("requirements")
    if not isinstance(rows, list) or not all(isinstance(row, dict) and isinstance(row.get("candidate_key"), str)
                                               for row in rows):
        return outcome("blocked", [info("matrix-invalid", "Supply requirement rows with canonical candidate keys.")])
    keys = Counter(row["candidate_key"] for row in rows)
    indexed = {row["candidate_key"]: row for row in rows}
    requirements = official["requirements"]
    expected = {row["candidate_key"] for row in requirements}
    if len(expected) != len(requirements):
        return outcome("blocked", [info("canonical-inventory-ambiguous", "Recover the canonical issue inventory.")])
    history = matrix.get("historical_pending", {})
    if (not isinstance(history, dict) or not history.keys() <= expected
            or not all(isinstance(reason, str) and reason.strip() for reason in history.values())):
        return outcome("blocked", [info("invalid-historical-reference", "Cite the exact normative obligation.")])
    issues = [
        info("unexpected-obligation", "Remove rows outside the authenticated inventory.",
             candidate_key=key, artifact_id=artifact)
        for key in sorted(keys.keys() - expected)
    ]
    audit_notes = []
    passed = set(official["passed_tests"])
    for position, requirement in enumerate(requirements, 1):
        key = requirement["candidate_key"]
        scope = {"candidate_key": key, "obligation": f"OBL-{position:03}",
                 "source_line": requirement.get("source_line"), "artifact_id": artifact}
        if keys[key] != 1:
            code = "obligation-missing" if keys[key] == 0 else "obligation-duplicated"
            issues.append(info(code, "Provide exactly one evidence row for the obligation.", **scope))
        else:
            try:
                verify_requirements([indexed[key]], [requirement], official["sources"], passed)
            except (ValueError, KeyError, TypeError) as exc:
                issues.append(info("invalid-evidence-link", "Fix the reported anchor or named control.",
                                   reason=str(exc), **scope))
        if key in history:
            # Caller notes can guide the auditor but cannot establish a new
            # normative prerequisite. Objectively missing current evidence
            # still blocks above, irrespective of the caller's note.
            audit_notes.append(info(
                "historical-evidence-unavailable",
                "Check the cited requirement; recover the history only if it is normative.",
                **scope,
            ))
    return outcome("blocked" if issues else "ready-for-independent-review", issues, audit_notes=audit_notes)


def recover_official(repo: str, pr: int, issue: int) -> dict:
    from verify_session_review import prepare

    packet, _policy, files, passed = prepare(repo, pr, issue, require_enabled=False)
    if packet["sources"] != files or packet["passed_tests"] != sorted(passed):
        raise ValueError("protected reader returned inconsistent evidence")
    return packet


def collection_failure(exc: Exception) -> dict:
    reason = str(exc)
    if type(exc).__name__ == "RequiredChecksNotReadyError" and "pending" in reason:
        return outcome("awaiting-official-evidence", [info(
            "required-check-pending", "Retry only the packet after the required check is green on the exact HEAD.")])
    if "artifact missing or ambiguous" in reason:
        return outcome("blocked", [info(
            "official-artifact-missing-or-ambiguous",
            "Recover a unique artifact from the authoritative attempt. Never select by timestamp.")])
    if "canonical issue changed" in reason:
        return outcome("blocked", [info(
            "stale-issue-digest", "Regenerate exact evidence for the current issue snapshot.")])
    if isinstance(exc, FileNotFoundError) and Path(exc.filename or "").name == "pytest-exact-head.xml":
        return outcome("blocked", [info(
            "official-junit-unavailable", "Recover the certified JUnit from the exact-SHA technical collector.")])
    return outcome("blocked", [info(
        "official-evidence-unavailable", "Inspect the exact-SHA collector and its JUnit.")])


def main(argv=None, *, recover=recover_official) -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--issue", type=int, required=True)
    parser.add_argument("--packet", type=Path, required=True)
    parser.add_argument("--matrix", type=Path)
    args = parser.parse_args(argv)
    try:
        packet = read_object(args.packet)
        matrix = read_object(args.matrix) if args.matrix else None
        identity = packet["identity"]
        validate_identity(identity)
        if (identity["repository"], identity["pull_request"], identity["issue"]) != (
                args.repository, args.pr, args.issue):
            raise ValueError("requested identity differs from packet")
    except (KeyError, TypeError, ValueError, OSError, RecursionError):
        report = outcome("blocked", [info("invalid-input", "Check the requested PR, issue, packet and matrix.")])
    else:
        try:
            verified = recover(args.repository, args.pr, args.issue)
        except (ValueError, OSError, RuntimeError, ImportError) as exc:
            report = collection_failure(exc)
        else:
            try:
                report = review_matrix(packet, verified, matrix)
            except (KeyError, TypeError, ValueError, RecursionError):
                report = outcome("blocked", [info("invalid-official-inventory", "Recheck the protected sources.")])
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report["state"] == "ready-for-independent-review" else 2


if __name__ == "__main__":
    raise SystemExit(main())
