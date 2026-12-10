"""Read-only eligibility preflight for an exact, consumer-scoped prospective history route.

The result is NOT an evidence receipt, a history assertion, or an authorization
to certify. This module does not alter either handoff reader's existing gates.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

POLICY_PATH = ".github/audit-policy/prospective-history-v1.json"
SHA = re.compile(r"[0-9a-f]{40}\Z")
OBLIGATION_ID = re.compile(r"OBL-[0-9]{3}\Z")
RULE = "prospective-history-v1"
INVARIANTS = {
    "schema_version": 1,
    "rule": RULE,
    "historical_audit": "indeterminate",
    "recovered_original": "suspend-pending-reconciliation",
    "foreign_audit": "reject",
    "activation": "forbidden",
}
def load_json(raw: bytes) -> dict:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    if type(data) is not dict:
        raise ValueError("policy is not a JSON object")
    return data

def canonical(obj: dict) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")

def git_read(root: Path, *args: str) -> bytes:
    return subprocess.run(
        ["git", "--no-replace-objects", *args], cwd=root, check=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ).stdout

def read_base_policy(root: Path, base: str) -> bytes:
    if not isinstance(base, str) or not SHA.fullmatch(base):
        raise ValueError("invalid exact base SHA")
    entry = git_read(root, "ls-tree", "-z", base, "--", POLICY_PATH)
    expected = rb"100644 blob ([0-9a-f]{40})\t" + re.escape(POLICY_PATH.encode()) + b"\x00"
    match = re.fullmatch(expected, entry)
    if not match:
        raise ValueError("eligible rule absent or not a regular tracked blob on the exact trusted base")
    oid = match.group(1).decode("ascii")
    raw = git_read(root, "cat-file", "blob", oid)
    h = hashlib.sha1(b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw, usedforsecurity=False)
    if h.hexdigest() != oid:
        raise ValueError("policy bytes do not match trusted Git blob")
    return raw

def eligibility(root: Path, event: Path, base_ref: str = "develop") -> dict:
    from handoff_merge_preview import _event_identity, _live_preview
    from prepare_actions_handoff import check_checkout, read_event

    repo, pr, issue, head, base = read_event(event, base_ref)
    check_checkout(root, head)
    _, exact_branch = _event_identity(event, repo, pr, head, base)
    if exact_branch != base_ref:
        raise ValueError("unexpected base branch")
    # Deliberately never take the historical/event-only fallback for this new route.
    preview = _live_preview(repo, pr, head, base, exact_branch)
    for value in (head, base, preview):
        if not isinstance(value, str) or not SHA.fullmatch(value):
            raise ValueError("incomplete exact authenticated identity")
    raw = read_base_policy(root, base)
    record = load_json(raw)
    scope = {"repository": repo, "issue_number": issue, "pull_request_number": pr, "base_ref": exact_branch}
    if any(canonical({"value": record.get(key)}) != canonical({"value": value}) for key, value in scope.items()):
        raise ValueError("trusted policy is not applicable to this repository, issue, and PR")
    protected = record.get("protected_obligations")
    if (not isinstance(protected, list) or not protected
            or not all(isinstance(item, str) and OBLIGATION_ID.fullmatch(item) for item in protected)
            or len(set(protected)) != len(protected)):
        raise ValueError("missing or ambiguous protected obligations")
    expected = {**INVARIANTS, **scope, "protected_obligations": protected}
    if canonical(record) != canonical(expected):
        raise ValueError("unknown, widened, or unsupported prospective base policy")
    return {
        "state": "policy-eligible-for-independent-review-only",
        "policy_sha256": hashlib.sha256(raw).hexdigest(),
        "rule": RULE,
        "repository": repo,
        "issue_number": issue,
        "pull_request_number": pr,
        "base_ref": exact_branch,
        "base_sha": base,
        "head_sha": head,
        "merge_preview_sha": preview,
        "historical_audit": "indeterminate",
        "protected_obligations": {item: "open-until-independently-proven" for item in protected},
        "certification_authorized": False,
        "publication_authorized": False,
        "terminal_ready": False,
    }

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--event", type=Path, required=True)
    parser.add_argument("--base-ref", default="develop")
    args = parser.parse_args()
    try:
        result = eligibility(args.root, args.event, args.base_ref)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"PROSPECTIVE PREFLIGHT BLOCKED: {exc}", file=sys.stderr)
        return 1
    print(canonical(result).decode("ascii"))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
