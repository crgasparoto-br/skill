"""The trusted producer remains fail-closed and only reports static reason codes."""
import importlib
import sys
from copy import deepcopy
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
github_facts = importlib.import_module("session_review_github")

REPO = "example/project"
ENDPOINT = f"/repos/{REPO}/actions/runs/7"
HEAD = "a" * 40
UPLOAD = "Example trusted upload"
CHECK = {"id": 8, "name": "Example technical check"}
STEP = {"name": UPLOAD, "status": "completed", "conclusion": "success"}
JOB = {
    "id": 9,
    "run_id": 7,
    "run_attempt": 1,
    "head_sha": HEAD,
    "name": "producer",
    "status": "completed",
    "conclusion": "success",
    "steps": [STEP],
}
CHECK_JOB = {
    **JOB,
    "id": 8,
    "name": CHECK["name"],
    "check_run_url": f"{github_facts.technical_api_root()}/repos/{REPO}/check-runs/8",
}


def evaluate(producer):
    def read_only(path):
        assert path == f"{ENDPOINT}/attempts/1/jobs?per_page=100"
        return {"total_count": 2, "jobs": [CHECK_JOB, producer]}

    return github_facts._technical_producer(  # noqa: SLF001 - exercita o limite privado sem chamadas remotas
        read_only, ENDPOINT, 7, HEAD, 1, 1, 8, REPO, CHECK, "producer", UPLOAD, None
    )


def test_successful_exact_producer_keeps_original_binding():
    assert evaluate(deepcopy(JOB)) == 9


@pytest.mark.parametrize(
    ("update", "reason"),
    [
        ({"status": "in_progress"}, "producer-not-successful"),
        ({"conclusion": "failure"}, "producer-not-successful"),
        ({"steps": None}, "upload-step-not-unique"),
        ({"steps": [STEP, STEP]}, "upload-step-not-unique"),
        ({"steps": [{**STEP, "status": "in_progress"}]}, "upload-step-not-complete"),
        ({"steps": [{**STEP, "conclusion": "failure"}]}, "upload-step-not-successful"),
    ],
)
def test_upload_denial_keeps_static_reason(update, reason):
    producer = deepcopy(JOB) | update | {"arbitrary_body": "SYNTHETIC_PRIVATE_VALUE"}
    with pytest.raises(ValueError, match=rf"^trusted technical producer did not prove a successful upload \[{reason}\]$"):
        evaluate(producer)


@pytest.mark.parametrize("update", [{"head_sha": "b" * 40}, {"run_attempt": 2}])
def test_foreign_provenance_is_still_denied_before_upload(update):
    with pytest.raises(ValueError, match="foreign run, attempt or head"):
        evaluate(deepcopy(JOB) | update)
