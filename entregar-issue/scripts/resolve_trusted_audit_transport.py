#!/usr/bin/env python3
"""Resolve audit transport from immutable Git bytes in the trusted PR base.

The caller MUST be trusted workflow code checking out the authenticated
repository and material head. Candidate files are never an authority.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

CONTRACT_PATH = "docs/audit/github-native-contract.json"
MAIN_CONTRACT_PATH = "docs/audit/github-native-main-contract.json"
SHA = re.compile(r"[0-9a-f]{40}\Z")
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
EXPECTED_FIELDS = frozenset({
    "schema_version", "repository", "base_ref", "canonical", "audit_mode",
    "legacy_handoff_policy", "github_native_identity", "exact_sha_evidence",
    "independent_review", "remote_ci_evidence",
})
# Exactly the opt-in pair already defined by the native audit contract.
# Never accept arbitrary additional policy keys or infer the profile from mode.
READONLY_FIELDS = {
    "trusted_anchor": "pull_request.base.sha",
    "technical_audit_evidence": "github-evidence-readonly-v1",
}


def git(root: Path, *arguments: str) -> bytes:
    proc = subprocess.run(
        ["git", *arguments], cwd=root, capture_output=True, check=False,
    )
    if proc.returncode:
        raise ValueError("trusted Git object or ancestry validation failed")
    return proc.stdout


def _unique_json_pairs(pairs: list[tuple[str, object]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate trusted native contract JSON field")
        result[key] = value
    return result


def native_contract_path(base_ref: str) -> str:
    if base_ref == "develop":
        return CONTRACT_PATH
    if base_ref == "main":
        return MAIN_CONTRACT_PATH
    raise ValueError("unsupported trusted audit base")


def validate_native_contract_blob(raw: bytes, object_sha: str,
                                  repository: str, base_ref: str) -> dict:
    native_contract_path(base_ref)
    if len(raw) > 16384:
        raise ValueError("trusted native contract exceeds size budget")
    recomputed = hashlib.sha1(
        b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw,
        usedforsecurity=False,
    ).hexdigest()
    if object_sha != recomputed:
        raise ValueError("trusted contract Git blob digest mismatch")
    try:
        source = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_json_pairs)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("trusted contract JSON is invalid") from exc
    if (not isinstance(source, dict)
            or set(source) not in (EXPECTED_FIELDS, EXPECTED_FIELDS | READONLY_FIELDS.keys())):
        raise ValueError("trusted contract has missing or unexpected fields")
    if READONLY_FIELDS.keys() <= source.keys() and any(
            source[key] != value for key, value in READONLY_FIELDS.items()):
        raise ValueError("trusted contract has invalid read-only evidence opt-in")
    if (type(source["schema_version"]) is not int or source["schema_version"] != 1
            or source["repository"] != repository or source["base_ref"] != base_ref
            or source["canonical"] is not True
            or source["audit_mode"] != "native-github"
            or source["legacy_handoff_policy"] not in ("not-required", "forbidden")
            or (base_ref == "main" and source["legacy_handoff_policy"] != "forbidden")
            or any(source[key] is not True for key in (
                "github_native_identity", "exact_sha_evidence",
                "independent_review", "remote_ci_evidence"
            ))):
        raise ValueError("trusted native audit contract is incomplete or foreign")
    return source


def read_native_contract_api(api_get, repository: str, base_sha: str, base_ref: str) -> bool:
    """Read a canonical contract from authenticated Git objects, never Contents aliases.

    Access failures propagate. Only absence in a complete immutable tree is absence.
    """
    path = native_contract_path(base_ref)
    if REPOSITORY.fullmatch(repository) is None or SHA.fullmatch(base_sha) is None:
        raise ValueError("invalid immutable base for native transport routing")
    commit = api_get(repository, f"git/commits/{base_sha}")
    tree = commit.get("tree")
    if (commit.get("sha") != base_sha or not isinstance(tree, dict)
            or SHA.fullmatch(str(tree.get("sha"))) is None):
        raise ValueError("trusted base commit identity is invalid")
    oid = tree["sha"]
    parts = path.split("/")
    for index, name in enumerate(parts):
        payload = api_get(repository, f"git/trees/{oid}")
        entries = payload.get("tree")
        if (payload.get("sha") != oid or payload.get("truncated") is not False
                or not isinstance(entries, list)
                or not all(isinstance(item, dict) and isinstance(item.get("path"), str) for item in entries)):
            raise ValueError("trusted native contract tree is invalid or incomplete")
        matches = [item for item in entries if item["path"] == name]
        if not matches:
            if base_ref == "main":
                raise ValueError("trusted main native audit contract unavailable")
            return False
        if len(matches) != 1:
            raise ValueError("trusted native contract path is ambiguous")
        entry = matches[0]
        expected = ("100644", "blob") if index == len(parts) - 1 else ("040000", "tree")
        if ((entry.get("mode"), entry.get("type")) != expected
                or SHA.fullmatch(str(entry.get("sha"))) is None):
            raise ValueError("trusted native contract path is not a regular Git blob")
        oid = entry["sha"]
    payload = api_get(repository, f"git/blobs/{oid}")
    size = payload.get("size")
    if (payload.get("sha") != oid or payload.get("encoding") != "base64"
            or not isinstance(payload.get("content"), str)
            or type(size) is not int or not 0 <= size <= 16384
            or len(payload["content"]) > 24000):
        raise ValueError("trusted native contract blob is invalid or oversized")
    raw = base64.b64decode("".join(payload["content"].split()), validate=True)
    if len(raw) != size:
        raise ValueError("trusted native contract blob size differs")
    validate_native_contract_blob(raw, oid, repository, base_ref)
    return True


def _contract(root: Path, base_sha: str, repository: str, base_ref: str) -> dict | None:
    path = native_contract_path(base_ref)
    entries = git(root, "ls-tree", "--full-tree", base_sha, "--", path)
    if not entries:
        if base_ref == "main":
            raise ValueError("trusted main native audit contract unavailable")
        return None
    lines = entries.splitlines()
    if len(lines) != 1:
        raise ValueError("trusted contract path is ambiguous")
    metadata, separator, actual_path = lines[0].partition(b"\t")
    fields = metadata.split()
    if (separator != b"\t" or actual_path != path.encode("utf-8")
            or len(fields) != 3 or fields[0] != b"100644"
            or fields[1] != b"blob" or SHA.fullmatch(fields[2].decode("ascii")) is None):
        raise ValueError("trusted contract must be a regular Git blob at the canonical path")
    object_sha = fields[2].decode("ascii")
    raw = git(root, "cat-file", "blob", object_sha)
    source = validate_native_contract_blob(raw, object_sha, repository, base_ref)
    # Preserve the exact anchored opt-in in the recorded contract, when
    # present. This resolver does not receive an authenticated PR number;
    # the classifier must not emit the read-only profile without that identity.
    readonly = ({"repository": source["repository"], **{key: source[key] for key in READONLY_FIELDS}}
                if READONLY_FIELDS.keys() <= source.keys() else {})
    return {
        "path": path,
        "observed_at_sha": base_sha,
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "source_git_blob_sha": object_sha,
        "canonical": True,
        **readonly,
        **{key: source[key] for key in (
            "audit_mode", "legacy_handoff_policy", "github_native_identity",
            "exact_sha_evidence", "independent_review", "remote_ci_evidence"
        )},
    }


def resolve(root: Path, repository: str, base_ref: str,
            base_sha: str, head_sha: str) -> dict:
    native_contract_path(base_ref)
    if (REPOSITORY.fullmatch(repository) is None
            or SHA.fullmatch(base_sha) is None or SHA.fullmatch(head_sha) is None):
        raise ValueError("repository or Git SHA is invalid")
    git(root, "cat-file", "-e", base_sha + "^{commit}")
    git(root, "cat-file", "-e", head_sha + "^{commit}")
    if git(root, "rev-parse", "HEAD").decode("ascii").strip() != head_sha:
        raise ValueError("material checkout HEAD differs from authenticated PR head")
    # A normal PR may be behind develop: its current base SHA need not be an
    # ancestor of the feature head. Require a genuine shared Git history,
    # without inventing a fast-forward relation.
    common_base = git(root, "merge-base", base_sha, head_sha).decode("ascii").strip()
    if SHA.fullmatch(common_base) is None:
        raise ValueError("trusted base and material HEAD lack a valid common ancestor")
    manifest = {
        "schema_version": 1,
        "repository": repository,
        "trusted_anchor_sha": base_sha,
        "contract": _contract(root, base_sha, repository, base_ref),
    }
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "audit-transport.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("classify_audit_transport.py")),
             "--manifest", str(path)],
            text=True, capture_output=True, check=False,
        )
    if proc.returncode:
        raise ValueError("canonical audit transport classifier rejected the manifest")
    result = json.loads(proc.stdout)
    if (result["mode"] == "native-github-audit") != (manifest["contract"] is not None):
        raise ValueError("native contract and transport classification disagree")
    return {**result, "repository": repository, "base_ref": base_ref,
            "material_head_sha": head_sha, "contract": manifest["contract"]}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--base-ref", default="develop")
    parser.add_argument("--base-sha", required=True)
    parser.add_argument("--head-sha", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        result = resolve(args.root.resolve(), args.repository, args.base_ref,
                         args.base_sha, args.head_sha)
        output = json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n"
        if args.output is not None:
            args.output.write_text(output, encoding="utf-8")
        print(output, end="")
        return 0
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"BLOCK: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
