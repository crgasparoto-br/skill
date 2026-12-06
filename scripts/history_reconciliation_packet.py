"""Executable read-only packet collector. Never publishes a check or attestation."""
import argparse
import json
import os
import re
import subprocess
from dataclasses import asdict
from pathlib import Path

from scripts.history_reconciliation_lane import collect_pushed_history_evidence
from scripts.history_reconciliation_proof import ReconciliationError, _require
from scripts.history_reconciliation_trigger import ProtectedExecution

REPOSITORY = "crgasparoto-br/skill"
EVENT_LIMIT = 1_048_576
READ_PATH = re.compile(
    r"(?:/pulls/[1-9][0-9]*|/git/ref/heads/(?:main|develop)|/git/commits/[a-f0-9]{40}"
    r"|/actions/runs/[1-9][0-9]*/attempts/[1-9][0-9]*)\Z"
)


def authenticated_get(path: str) -> dict:
    """Explicit GET only, allowlisted paths, fixed GitHub hostname, no shell."""
    prefix = f"/repos/{REPOSITORY}"
    _require(path.startswith(prefix) and READ_PATH.fullmatch(path.removeprefix(prefix)) is not None,
             "GitHub path outside read-only evidence inventory")
    process = subprocess.run(
        ["gh", "api", "--hostname", "github.com", "--method", "GET", path],
        check=True, capture_output=True, timeout=25,
    )
    _require(len(process.stdout) <= EVENT_LIMIT, "oversized GitHub evidence")
    return json.loads(process.stdout)


def packet_for(number: int, get=authenticated_get) -> dict:
    """Only candidate data via GitHub GET; checkout is the installed trusted source."""
    _require(os.environ.get("GITHUB_REPOSITORY") == REPOSITORY, "foreign runtime repository")
    _require(os.environ.get("GITHUB_EVENT_NAME") == "push", "not a protected push")
    checkout = subprocess.run(
        ["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True, timeout=10
    ).stdout.strip()
    runtime = ProtectedExecution(
        os.environ["GITHUB_EVENT_NAME"], os.environ["GITHUB_REF"],
        os.environ["GITHUB_WORKFLOW_REF"], os.environ["GITHUB_WORKFLOW_SHA"],
        checkout, int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"]),
    )
    _require(runtime.run_id > 0 and runtime.attempt > 0, "invalid protected run identity")
    with Path(os.environ["GITHUB_EVENT_PATH"]).open("rb") as event_file:
        raw = event_file.read(EVENT_LIMIT + 1)
    _require(len(raw) <= EVENT_LIMIT, "oversized protected event")
    event = json.loads(raw)
    run = get(f"/repos/{REPOSITORY}/actions/runs/{runtime.run_id}/attempts/{runtime.attempt}")
    evidence = collect_pushed_history_evidence(
        get, repository=REPOSITORY, number=number, execution=runtime, event=event, run=run,
    )
    return {
        "format": "history-only-advisory-source-v1",
        "execution": asdict(runtime),
        "source": {"path": evidence.source.path, "sha256": evidence.source.sha256,
                   "utf8": evidence.source.raw.decode("utf-8")},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("number", type=int)
    args = parser.parse_args()
    try:
        _require(args.number > 0, "invalid pull request identifier")
        result = packet_for(args.number)
    except (ReconciliationError, subprocess.SubprocessError, OSError, ValueError, KeyError):
        print("BLOCK: no authenticated read-only history packet was collected")
        return 1
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
