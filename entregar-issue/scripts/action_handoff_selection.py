"""Canonical handoff layout. Only trusted callers may supply a selection."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path, PurePosixPath

LEGACY_PREFIX = ".audit/entregar-issue"
LEGACY_CERT = f"{LEGACY_PREFIX}/handoff-ready.json"
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")


class Profile(Enum):
    HISTORICAL = "historical-singleton-v1"
    ISSUE_DELIVERY = "issue-delivery-v1"


@dataclass(frozen=True)
class TrustedSelection:
    repository: str
    issue: int
    pr: int
    profile: Profile
    certificate_sha256: str | None = None

    def __post_init__(self):
        if (not isinstance(self.repository, str) or not REPO.fullmatch(self.repository)
                or type(self.issue) is not int or not 0 < self.issue < 10**12
                or type(self.pr) is not int or not 0 < self.pr < 10**12
                or not isinstance(self.profile, Profile)):
            raise ValueError("invalid trusted handoff layout target")
        if self.profile is Profile.ISSUE_DELIVERY and (
            not isinstance(self.certificate_sha256, str) or not DIGEST.fullmatch(self.certificate_sha256)
        ):
            raise ValueError("new issue delivery requires authenticated certificate digest")

    @property
    def prefix(self) -> str:
        if self.profile is Profile.HISTORICAL:
            return LEGACY_PREFIX
        return f"{LEGACY_PREFIX}/handoffs/issue-{self.issue}/pr-{self.pr}"

    @property
    def certificate_path(self) -> str:
        return self.prefix + "/handoff-ready.json"

    def check_bound(self, identity: dict, pr: dict, repository: str) -> None:
        if (repository != self.repository or type(pr.get("number")) is not int or pr["number"] != self.pr
                or type(identity.get("issue_number")) is not int or identity["issue_number"] != self.issue):
            raise ValueError("trusted issue/PR differs from Actions identity")

    def check_live_target(self, repository: str, pr: int) -> None:
        if repository != self.repository or type(pr) is not int or pr != self.pr:
            raise ValueError("trusted selection differs from live PR")

    def require_supported_phase(self, cert: dict) -> None:
        if (cert.get("phase") != "final" or cert.get("previous_independent_rejection")
                or "postcondition_proof" in cert or "first_escape_bootstrap" in cert):
            raise ValueError("scoped handoff requires final phase without replay or bootstrap")

    def check_issue_subject(self, subject: dict) -> None:
        if (subject.get("repository") != self.repository or subject.get("work_item_kind") != "issue"
                or any(type(subject.get(k)) is not int for k in
                       ("issue_number", "work_item_number", "pull_request_number", "pull_request"))
                or subject["issue_number"] != self.issue or subject["work_item_number"] != self.issue
                or subject["pull_request_number"] != self.pr or subject["pull_request"] != self.pr):
            raise ValueError("namespaced handoff does not bind canonical issue subject")

    def check_inventory(self, paths: list) -> None:
        if (not isinstance(paths, list) or any(not isinstance(p, str) or not p.startswith(self.prefix + "/")
                or str(PurePosixPath(p)) != p or ".." in PurePosixPath(p).parts
                or not re.fullmatch(r"[A-Za-z0-9_./+-]+", p) for p in paths)
                or len(set(paths)) != len(paths)):
            raise ValueError("result-only inventory contains duplicate or non-current delivery paths")
        closure = self.prefix + "/requirement-closure.json"
        if self.certificate_path not in paths or closure not in paths:
            raise ValueError("result-only inventory does not include the selected certificate and closure")

    def path_in(self, evidence: Path, relative: str) -> Path:
        """Reject a symlink at any selected path component, including dangling ones."""
        root = evidence.resolve()
        path = root / relative
        if (not path.is_relative_to(root) or any(part.is_symlink() for part in (path, *path.parents))
                or path.resolve() != path):
            raise ValueError("unsafe selected handoff path")
        return path

    def load_scoped(self, evidence: Path, name: str, *, expected_sha256: str | None = None) -> dict:
        if name not in ("handoff-ready.json", "requirement-closure.json"):
            raise ValueError("unsupported scoped data member")
        path = self.path_in(evidence, self.prefix + "/" + name)
        if path.resolve() != path or not path.is_file() or path.is_symlink():
            raise ValueError(f"missing or unsafe selected certified artifact: {self.prefix}/{name}")
        with path.open("rb") as stream:
            raw = stream.read((2 << 20) + 1)
        if not raw or len(raw) > (2 << 20):
            raise ValueError("selected certificate or closure exceeds bounded local size")
        if expected_sha256 is not None and not hmac.compare_digest(
            hashlib.sha256(raw).hexdigest(), expected_sha256
        ):
            raise ValueError(f"selected {name} does not match authenticated original bytes")
        def unique(pairs):
            out = {}
            for key, value in pairs:
                if key in out:
                    raise ValueError("duplicate scoped JSON member")
                out[key] = value
            return out
        value = json.loads(raw, object_pairs_hook=unique)
        if not isinstance(value, dict):
            raise ValueError("selected certified artifact is not a JSON object")
        return value
