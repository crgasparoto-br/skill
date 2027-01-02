"""Resolve the current reviewed dossier without selecting a different PR's archive."""
from __future__ import annotations

import stat
import subprocess
from typing import TYPE_CHECKING

from audit_artifact_io import strict_json_loads

if TYPE_CHECKING:
    from pathlib import Path


def _stat(path: Path):
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _directory(path: Path) -> bool:
    info = _stat(path)
    if info is None:
        return False
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"unsafe reviewed dossier directory: {path.name}")
    return True


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True,
                          capture_output=True, text=True).stdout


def _committed_manifest(root: Path, folder: Path) -> dict:
    path = folder / "manifest.json"
    info = _stat(path)
    if info is None or not stat.S_ISREG(info.st_mode) or info.st_size == 0:
        raise ValueError("missing or unsafe reviewed dossier manifest")
    reference = path.relative_to(root).as_posix()
    tracked = _git(root, "ls-tree", "HEAD", "--", reference)
    if not tracked.startswith(("100644 blob ", "100755 blob ")) or (
        _git(root, "status", "--porcelain", "--", folder.relative_to(root).as_posix()).strip()
    ):
        raise ValueError("reviewed evidence must match the clean material HEAD checkout")
    manifest = strict_json_loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
        raise ValueError("unsupported reviewed evidence manifest")
    return manifest


def select_reviewed_dossier(root: Path, event: Path, *, repository: str,
                            issue: int, pr: int, base_ref: str) -> Path:
    """Use a scoped dossier, or a legacy dossier bound to this exact PR."""
    pr_event = strict_json_loads(event.read_text(encoding="utf-8"))["pull_request"]
    head_ref = (pr_event.get("head") or {}).get("ref")
    if not isinstance(head_ref, str) or not head_ref or head_ref != head_ref.strip():
        raise ValueError("missing or invalid pull_request head ref")
    return select_reviewed_dossier_by_identity(root, repository=repository, issue=issue, pr=pr,
                                               base_ref=base_ref, head_ref=head_ref)


def select_reviewed_dossier_by_identity(root: Path, *, repository: str, issue: int,
                                        pr: int, base_ref: str, head_ref: str) -> Path:
    """Shared identity check for collection and publication."""
    if type(issue) is not int or issue <= 0 or type(pr) is not int or pr <= 0:
        raise ValueError("reviewed dossier needs positive integer issue and PR identities")
    root = root.resolve()
    legacy = root / ".github" / "handoff-evidence" / f"issue-{issue}"
    scoped = legacy / f"pr-{pr}"
    # Visit each ancestor without following symlinks.
    for folder in (root / ".github", legacy.parent, legacy):
        if not _directory(folder):
            return scoped

    expected = {"repository": repository, "issue_number": issue,
                "pull_request_number": pr, "base_ref": base_ref,
                "head_ref": head_ref}
    if _directory(scoped):
        manifest = _committed_manifest(root, scoped)
        if any(manifest.get(k) != v for k, v in expected.items()):
            raise ValueError("reviewed evidence manifest targets a different PR")
        return scoped

    if _stat(legacy / "manifest.json") is None:
        return scoped
    manifest = _committed_manifest(root, legacy)
    historical_pr = manifest.get("pull_request_number")
    if (type(historical_pr) is int and historical_pr > 0 and historical_pr != pr
            and manifest.get("repository") == repository
            and manifest.get("issue_number") == issue):
        # Keep the historical dossier untouched and report what is missing.
        return scoped
    if any(manifest.get(k) != v for k, v in expected.items()):
        raise ValueError("reviewed evidence manifest targets a different PR")
    return legacy
