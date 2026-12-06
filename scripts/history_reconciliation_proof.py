"""Pure proof for reconciling main ancestry into develop without changing files.

Only a trusted reader may populate commit objects and live snapshots. This
module never reads credentials, publishes a check, or authorizes a merge.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from hashlib import sha256


class ReconciliationError(ValueError):
    """The supplied Git graph does not prove the constrained operation."""


@dataclass(frozen=True)
class Commit:
    sha: str
    tree: str
    parents: tuple[str, ...]


@dataclass(frozen=True)
class Snapshot:
    repository: str
    pull_request: int
    target_ref: str
    head_repository: str
    head_ref: str
    develop: str
    main: str
    head: str
    preview: str
    changed_files: int


@dataclass(frozen=True)
class HistoryProof:
    repository: str
    pull_request: int
    head_ref: str
    develop: Commit
    main: Commit
    head: Commit
    preview: Commit

    def canonical(self) -> bytes:
        body = {"kind": "protected-history-reconciliation-v1", **asdict(self)}
        return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()

    def digest(self) -> str:
        return sha256(self.canonical()).hexdigest()


_OID = re.compile(r"[0-9a-f]{40}", flags=re.ASCII)


def _oid(value: object) -> bool:
    return isinstance(value, str) and _OID.fullmatch(value) is not None


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ReconciliationError(message)


def prove_reconciliation(
    initial: Snapshot,
    refreshed: Snapshot,
    *,
    expected_repository: str,
    expected_pull_request: int,
    develop: Commit,
    main: Commit,
    head: Commit,
    preview: Commit,
) -> HistoryProof:
    """Check the exact canonical topology, not merely absence of a diff."""
    _require(
        bool(expected_repository)
        and initial.repository == expected_repository
        and initial.head_repository == expected_repository
        and initial.pull_request == expected_pull_request
        and type(initial.pull_request) is int
        and initial.pull_request > 0
        and initial.target_ref == "develop",
        "reconciliation target or source repository differs",
    )
    _require(initial == refreshed, "live reconciliation target drifted")
    _require(
        type(initial.changed_files) is int
        and initial.changed_files == 0
        and initial.head_ref == f"reconcile/119-history/{initial.main}",
        "not the authorized history-only source shape",
    )
    objects = (develop, main, head, preview)
    expected = (initial.develop, initial.main, initial.head, initial.preview)
    _require(
        all(_oid(x) for x in expected)
        and len(set(expected)) == 4
        and tuple(item.sha for item in objects) == expected
        and all(
            _oid(item.tree)
            and type(item.parents) is tuple
            and all(_oid(parent) for parent in item.parents)
            for item in objects
        ),
        "commit identity or object shape differs",
    )
    _require(head.parents == (develop.sha, main.sha), "candidate lacks canonical ordered parents")
    _require(preview.parents == (develop.sha, head.sha), "preview lacks ordered base and head parents")
    _require(develop.tree == head.tree == preview.tree, "develop content would change")
    return HistoryProof(expected_repository, expected_pull_request, initial.head_ref, develop, main, head, preview)
