"""Read-only boundary for an advisory protected history bundle. Not installed."""
import json
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

from scripts.history_reconciliation_anchor import HISTORY_SOURCE_PATH
from scripts.history_reconciliation_lane import HistoryLaneEvidence
from scripts.history_reconciliation_proof import ReconciliationError, _oid, _require
from scripts.history_reconciliation_requirements import (
    HistoryControls,
    verify_history_requirements,
)
from scripts.history_reconciliation_trigger import SESSION_PATH

BUDGET = 8 * 1024 * 1024
JOB = "Collect protected history advisory evidence"
TECHNICAL_FILES = {"test-candidate-index.json", "test-execution-facts.json",
                   "pytest-exact-head.log", "pytest-exact-head.xml"}
FILES = TECHNICAL_FILES | {"history-execution.json", HISTORY_SOURCE_PATH}


@dataclass(frozen=True)
class ProtectedBundlePin:
    """Configured by the protected caller; never derived from the bundle."""

    repository: str
    repository_id: int
    pull_request: int
    base: str
    head: str
    preview: str
    run: int
    attempt: int
    job: int
    app: int
    artifact: int
    launch_sha256: str
    api_origin: str
    web_origin: str


def _sha(value: bytes) -> str:
    return sha256(value).hexdigest()


def _strict_pairs(pairs):
    data = {}
    for name, value in pairs:
        _require(name not in data, "duplicate JSON member")
        data[name] = value
    return data


def _time(value: str) -> datetime:
    _require(isinstance(value, str) and re.fullmatch(r"[0-9-]{10}T[0-9:]{8}Z", value) is not None,
             "invalid Actions timestamp")
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")


def _https_origin(value):
    parsed = urlsplit(value)
    return (parsed.scheme == "https" and parsed.hostname is not None
            and parsed.netloc == parsed.hostname and not (parsed.path or parsed.query or parsed.fragment)
            and value == parsed.geturl())


def _exact_integers(record, names):
    return all(type(record[name]) is int and record[name] > 0 for name in names)


def _origin(pin, run, job, check, artifact, raw):
    repo = {"id": pin.repository_id, "full_name": pin.repository}
    _require(_exact_integers(run, ("id", "run_attempt"))
             and all(_exact_integers(run[role], ("id",)) for role in ("repository", "head_repository"))
             and _exact_integers(job, ("id", "run_id", "run_attempt"))
             and _exact_integers(check, ("id",)) and _exact_integers(check["app"], ("id",))
             and _exact_integers(artifact, ("id", "size_in_bytes"))
             and _exact_integers(artifact["workflow_run"], ("id", "repository_id", "head_repository_id")),
             "non-integer identity in authenticated Actions records")
    for role in ("repository", "head_repository"):
        _require({k: run[role][k] for k in repo} == repo, "foreign run repository")
    _require(all(_oid(v) for v in (pin.base, pin.head, pin.preview)) and
             type(pin.attempt) is int and pin.attempt > 0
             and all(type(x) is int and x > 0 for x in (pin.repository_id, pin.pull_request, pin.run,
                                                       pin.job, pin.app, pin.artifact))
             and re.fullmatch("[a-f0-9]{64}", pin.launch_sha256) is not None
             and all(_https_origin(v) for v in (pin.api_origin, pin.web_origin)),
             "invalid trusted identity")
    _require((run["id"], run["run_attempt"], run["event"], run["path"], run["head_branch"],
              run["head_sha"], run["status"], run["conclusion"]) ==
             (pin.run, pin.attempt, "push", SESSION_PATH, "develop", pin.base, "completed", "success"),
             "not an exact successful protected push")
    _require((job["id"], job["run_id"], job["run_attempt"], job["name"], job["head_sha"],
              job["status"], job["conclusion"], job["check_run_url"]) ==
             (pin.job, pin.run, pin.attempt, JOB, pin.base, "completed", "success",
              f"{pin.api_origin}/repos/{pin.repository}/check-runs/{pin.job}"),
             "wrong protected producer job")
    _require((check["id"], check["app"]["id"], check["head_sha"], check["name"], check["status"],
              check["conclusion"], check["details_url"]) ==
             (pin.job, pin.app, pin.base, JOB, "completed", "success",
              f"{pin.web_origin}/{pin.repository}/actions/runs/{pin.run}/job/{pin.job}"),
             "wrong check provenance")
    name = f"history-advisory-pr-{pin.pull_request}-{pin.head}-attempt-{pin.attempt}"
    _require(artifact["id"] == pin.artifact and artifact["name"] == name and artifact["expired"] is False
             and artifact["workflow_run"] == {"id": pin.run, "repository_id": pin.repository_id,
                                                "head_repository_id": pin.repository_id,
                                                "head_branch": "develop", "head_sha": pin.base}
             and _time(job["started_at"]) <= _time(artifact["created_at"]) <= _time(job["completed_at"]),
             "wrong protected artifact origin or interval")
    _require(type(raw) is bytes and 0 < len(raw) == artifact["size_in_bytes"] <= BUDGET
             and artifact["digest"] == "sha256:" + _sha(raw), "wrong original bounded archive bytes")


def _members(raw):
    with ZipFile(BytesIO(raw)) as archive:
        members = archive.infolist()
        _require(len(members) == len(FILES) and {i.filename for i in members} == FILES
                 and sum(i.file_size for i in members) <= BUDGET and all(
                     0 < i.file_size <= BUDGET and not stat.S_ISLNK(i.external_attr >> 16)
                     and not i.is_dir() for i in members
                 ), "invalid archive inventory")
        return {name: archive.read(name) for name in FILES}


def verify_history_delivery(
    *, pin: ProtectedBundlePin, run: dict, job: dict, check: dict, artifact: dict, raw: bytes,
    recollect: Callable[[], HistoryLaneEvidence], rebuild_index: Callable[[Path, str], int],
    requirements: list, matrix: list,
) -> None:
    """Bind authenticated input to the existing matrix; never produce approval.

    Caller supplies independently authenticated REST records and vetted runtime
    policy. The pinned base index validator must reconstruct JUnit and execution
    facts (not trust declared statuses). Recollect must re-read live Git with
    the protected source reader, never interpret candidate-selected endpoints.
    """
    try:
        _origin(pin, run, job, check, artifact, raw)
        data = _members(raw)
        launch = json.loads(data["history-execution.json"], object_pairs_hook=_strict_pairs)
        expected = {"base": pin.base, "head": pin.head, "preview": pin.preview,
                    "repository": pin.repository, "pull_request": pin.pull_request,
                    "run": pin.run, "attempt": pin.attempt, "job": pin.job,
                    "launch_sha256": pin.launch_sha256}
        _require(type(launch) is dict and _exact_integers(launch, ("pull_request", "run", "attempt", "job"))
                 and launch == expected, "wrong trusted launch binding")
        with TemporaryDirectory() as name:
            root = Path(name)
            for member in TECHNICAL_FILES:
                (root / member).write_bytes(data[member])
            count = rebuild_index(root, pin.head)
            index = json.loads(data["test-candidate-index.json"], object_pairs_hook=_strict_pairs)
        ids = [row["id"] for row in index["tests"] if row["status"] == "passed"]
        _require(type(count) is int and count > 0 and len(ids) == len(set(ids)) == len(index["tests"]) == count
                 and index["subject_sha"] == pin.head, "index differs from authentic test results")
        live = recollect()
        _require(live.run_id == pin.run and live.run_attempt == pin.attempt
                 and live.source.raw == data[HISTORY_SOURCE_PATH]
                 and live.source.sha256 == _sha(data[HISTORY_SOURCE_PATH]),
                 "frozen source differs from fresh, exact evidence")
        controls = HistoryControls(pin.repository, pin.pull_request, pin.base, pin.head,
                                   pin.preview, pin.app, _sha(raw), frozenset(ids))
        verify_history_requirements(matrix, requirements=requirements, git_evidence=live,
                                    technical=controls, required_app_id=pin.app)
    except (KeyError, AttributeError, TypeError, BadZipFile, OSError) as exc:
        raise ReconciliationError("malformed or unavailable protected advisory evidence") from exc
