"""Frozen, offline-reviewable source format for trusted Git reconciliation facts."""
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256

from scripts.history_reconciliation_proof import ReconciliationError, _require
from scripts.history_reconciliation_reader import read_history_proof

HISTORY_SOURCE_PATH = "git-proof/reconciliation-v1.json"


@dataclass(frozen=True)
class HistoryAnchor:
    path: str
    start_line: int
    end_line: int
    sha256: str


@dataclass(frozen=True)
class FrozenHistorySource:
    path: str
    raw: bytes
    sha256: str


def derive_history_source(
    api_get: Callable[[str], dict], *, repository: str, number: int
) -> FrozenHistorySource:
    """Canonical source generated from authenticated reads, never by a PR payload."""
    proof = read_history_proof(api_get, repository=repository, number=number)
    text = json.dumps(json.loads(proof.canonical()), sort_keys=True, indent=2, ensure_ascii=True)
    raw = (text + "\n").encode()
    return FrozenHistorySource(HISTORY_SOURCE_PATH, raw, sha256(raw).hexdigest())


def verify_history_anchor(
    api_get: Callable[[str], dict],
    *,
    repository: str,
    number: int,
    original_source: bytes,
    original_sha256: str,
    anchor: HistoryAnchor,
) -> None:
    """Bind an anchor to the original frozen source AND a fresh canonical read.

    The protected caller must authenticate the source artifact and keep the
    report separate. This function has no merge, check, or publish authority.
    """
    _require(
        anchor.path == HISTORY_SOURCE_PATH
        and type(anchor.start_line) is int
        and type(anchor.end_line) is int
        and 1 <= anchor.start_line <= anchor.end_line
        and isinstance(anchor.sha256, str)
        and re.fullmatch(r"[0-9a-f]{64}", anchor.sha256) is not None,
        "invalid history-only source anchor",
    )
    if not isinstance(original_source, bytes) or not 0 < len(original_source) <= 16_384:
        raise ReconciliationError("missing or oversized original Git source")
    _require(sha256(original_source).hexdigest() == original_sha256, "original source digest differs")
    fresh = derive_history_source(api_get, repository=repository, number=number)
    _require(fresh.sha256 == original_sha256 and fresh.raw == original_source,
             "original Git source differs from fresh authenticated Git facts")
    rows = fresh.raw.decode("utf-8").splitlines()
    _require(anchor.end_line <= len(rows), "history anchor outside frozen line range")
    wanted = "\n".join(rows[anchor.start_line - 1:anchor.end_line]).encode()
    _require(sha256(wanted).hexdigest() == anchor.sha256, "history anchor digest differs")
