"""Keep an authenticated rejection, its actionable findings and its lineage in the ledger.

The lineage validator already checks the escape ledger against the trusted Git
history; this gate adds the one-time bootstrap case: when the rejection comes
from a signed external audit, the ledger has to carry the same rejection id and
every actionable finding that the verified view preserved. The check is pure:
it reads the view, the original bytes and the ledger, and returns the errors
instead of raising, so the caller keeps its own reporting format.
"""
from __future__ import annotations

import json
from pathlib import Path

import rejection_view
from audit_artifact_io import load_json_artifact, read_logical_bytes


def authenticated_rejection_errors(
    *, view_path: Path | None, audit_result_path: Path | None, closure: dict,
    expected: dict, trusted_auditors: dict | None,
) -> list[str]:
    """Return the lineage errors of a declared derived view; an absent view is not an error."""
    if view_path is None:
        return []
    if audit_result_path is None:
        return ["derived rejection requires the original audit source bytes"]
    try:
        view = json.loads(Path(view_path).read_text(encoding="utf-8"))
        raw, _ = read_logical_bytes(audit_result_path)
        report = load_json_artifact(audit_result_path)
        if not isinstance(report, dict):
            raise ValueError("audit source is not an object")
        record = rejection_view.verify_view(
            view, report, raw, expected=expected, trusted_auditors=trusted_auditors,
        )
        rejection_view.verify_ledger_coverage(closure, record)
    except Exception as exc:
        return [f"authenticated rejection coverage failed: {exc}"]
    return []
