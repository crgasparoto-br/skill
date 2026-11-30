"""Read an optional advisory matrix from the PR; never use it as an attestation."""
from __future__ import annotations

from urllib.parse import urlsplit

from review_packet_preflight import MAX_INPUT
from session_review import strict_json

MARKER = "SOLVERIT_PROPOSED_REVIEW_MATRIX_V1\n"
PER_PAGE = 100
MAX_PAGES = 5
ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}


def matrix_from_pr(get, repo: str, pr: int, identity: dict) -> tuple[dict | None, str]:
    root = f"/repos/{repo}/issues"
    issue_path = f"{root}/{pr}"
    matches = []
    unusable = "matrix-not-provided"
    for page in range(1, MAX_PAGES + 1):
        rows = get(f"{root}/{pr}/comments?per_page={PER_PAGE}&page={page}")
        if not isinstance(rows, list) or len(rows) > PER_PAGE:
            return None, "matrix-inventory-unavailable"
        for row in rows:
            if not isinstance(row, dict) or row.get("author_association") not in ASSOCIATIONS:
                continue
            body = row.get("body")
            if not isinstance(body, str) or not body.startswith(MARKER):
                continue
            try:
                data = strict_json(body[len(MARKER):], limit=MAX_INPUT)
            except (ValueError, TypeError, RecursionError):
                unusable = "matrix-invalid"
                continue
            if isinstance(data, dict) and data.get("identity") == identity:
                matches.append((row, data))
            elif unusable != "matrix-invalid":
                unusable = "matrix-identity-mismatch"
        if len(rows) < PER_PAGE:
            break
    else:
        return None, "matrix-inventory-incomplete"
    if not matches:
        return None, unusable
    if len(matches) != 1:
        return None, "matrix-ambiguous"
    row, data = matches[0]
    locator = row.get("id")
    if type(locator) is not int or locator <= 0 or urlsplit(str(row.get("issue_url", ""))).path != issue_path:
        return None, "matrix-readback-invalid"
    fresh = get(f"{root}/comments/{locator}")
    fields = ("id", "issue_url", "body", "created_at", "updated_at", "author_association")
    if not isinstance(fresh, dict) or any(fresh.get(key) != row.get(key) for key in fields):
        return None, "matrix-readback-changed"
    return data, "matrix-located"
