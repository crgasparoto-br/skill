"""Read regular source blobs for runner evidence from authenticated exact Git trees.

The caller must supply the existing authenticated GitHub API reader. This module
never fetches, checks out, imports or executes code from the candidate tree.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

_HEX = re.compile(r"[0-9a-f]{40}\Z")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
_MAX_TREE_ENTRIES = 100_000
_MAX_BLOB_BYTES = 1_000_000

def canonical_git_path(path: object) -> bool:
    return (
        isinstance(path, str)
        and bool(path)
        and "\\" not in path
        and all(part not in {"", ".", "..", ".git"} for part in path.split("/"))
        and not any(ord(char) < 32 or ord(char) == 127 for char in path)
    )

class AuthenticatedRunnerGitSnapshot:
    def __init__(self, api: Callable, repository: str, base: str, head: str):
        if not isinstance(repository, str) or not _REPOSITORY.fullmatch(repository) or any(
            part in {".", ".."} for part in repository.split("/")
        ):
            raise ValueError("authenticated runner snapshot repository is invalid")
        if not all(isinstance(sha, str) and _HEX.fullmatch(sha) for sha in (base, head)):
            raise ValueError("authenticated runner snapshot requires exact commit SHAs")
        self._api = api
        self._repo = repository
        self._allowed = frozenset((base, head))
        self._paths: dict[str, dict[str, dict]] = {}

    def _index(self, commit: str) -> dict:
        if commit not in self._allowed:
            raise ValueError("authenticated runner snapshot attempted a different commit")
        if commit not in self._paths:
            prefix = f"/repos/{self._repo}/git"
            metadata = self._api(f"{prefix}/commits/{commit}")
            tree_id = metadata.get("tree", {}).get("sha") if isinstance(metadata, dict) else None
            if not isinstance(tree_id, str) or not _HEX.fullmatch(tree_id) or metadata.get("sha") != commit:
                raise ValueError("authenticated runner commit identity mismatch")
            tree = self._api(f"{prefix}/trees/{tree_id}?recursive=1")
            rows = tree.get("tree") if isinstance(tree, dict) else None
            if (not isinstance(rows, list) or len(rows) > _MAX_TREE_ENTRIES
                or tree.get("sha") != tree_id or tree.get("truncated") is not False):
                raise ValueError("authenticated runner Git tree missing or incomplete")
            indexed = {}
            for row in rows:
                path = row.get("path") if isinstance(row, dict) else None
                if not canonical_git_path(path) or path in indexed:
                    raise ValueError("malformed or duplicate runner Git tree path")
                indexed[path] = row
            self._paths[commit] = indexed
        return self._paths[commit]

    def _regular_entry(self, commit: str, path: str) -> dict | None:
        if not canonical_git_path(path):
            raise ValueError("unsafe runner Git path")
        rows = self._index(commit)
        if path not in rows:
            return None
        row = rows[path]
        blob_id = row.get("sha")
        if (row.get("type") != "blob" or row.get("mode") not in {"100644", "100755"}
            or not isinstance(blob_id, str) or not _HEX.fullmatch(blob_id)):
            raise ValueError("runner source is not a regular authenticated Git blob")
        for i, char in enumerate(path):
            if char == "/":
                ancestor = rows.get(path[:i])
                if not ancestor or ancestor.get("type") != "tree" or ancestor.get("mode") != "040000":
                    raise ValueError("runner source has an unsafe Git ancestor")
        return row

    def require_regular(self, commit: str, path: str) -> None:
        if self._regular_entry(commit, path) is None:
            raise ValueError("runner source is absent from the exact Git tree")

    def read_regular(self, commit: str, path: str) -> bytes | None:
        entry = self._regular_entry(commit, path)
        if entry is None:
            return None
        size = entry.get("size")
        if type(size) is not int or not 0 <= size <= _MAX_BLOB_BYTES:
            raise ValueError("runner policy Git blob exceeds byte limit")
        blob_id = entry["sha"]
        value = self._api(f"/repos/{self._repo}/git/blobs/{blob_id}")
        if (not isinstance(value, dict) or value.get("sha") != blob_id or value.get("size") != size
            or value.get("encoding") != "base64" or not isinstance(value.get("content"), str)):
            raise ValueError("authenticated runner Git blob metadata mismatch")
        payload = value["content"].replace("\n", "")
        if len(payload) != 4 * ((size + 2) // 3):
            raise ValueError("runner Git blob encoded size mismatch")
        try:
            raw = base64.b64decode(payload, validate=True)
        except (UnicodeError, binascii.Error, ValueError) as exc:
            raise ValueError("runner Git blob encoding invalid") from exc
        computed = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        if len(raw) != size or computed != blob_id:
            raise ValueError("runner Git blob bytes differ from its exact object")
        return raw
