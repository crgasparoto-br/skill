"""Diagnostic transport observation; never publishes, attests or approves."""


from __future__ import annotations

import re
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from session_review import MAX_BODY, strict_json

from session_review_github import bind_technical_artifact


@dataclass(frozen=True)
class Suite:
    repository_id: int
    pull_request_number: int
    workflow_id: int
    head_sha: str
    base_sha: str
    preview_sha: str
    run_id: int
    attempt: int
    suite_id: int


@dataclass(frozen=True)
class Target:
    number: int
    head: str
    base: str
    preview: str


def _matches_target(pr, number, head, branch, repo_id):
    current_head = pr.get("head") or {}
    current_base = pr.get("base") or {}
    return (
        pr.get("state") == "open"
        and pr.get("number") == number
        and current_head.get("sha") == head
        and current_base.get("ref") == branch
        and (current_head.get("repo") or {}).get("id") == repo_id
        and (current_base.get("repo") or {}).get("id") == repo_id
        and _sha(current_base.get("sha"))
        and _sha(pr.get("merge_commit_sha"))
    )


def observed_target(repo, repo_id, head, branch, event_prs, *, pages, get):
    if not _sha(head) or branch not in {"main","develop"}:
        raise ValueError("invalid target scope")
    rows=pages(f"/repos/{repo}/commits/{head}/pulls")
    if not isinstance(rows,list):
        raise ValueError("unavailable associations")
    pairs=[]
    for row in rows:
        if not isinstance(row,dict) or row.get("state") not in {"open","closed"}:
            raise ValueError("unknown association state")
        if row["state"]=="open" and (row.get("head") or {}).get("sha")==head and (row.get("base") or {}).get("ref")==branch:
            pairs.append(row.get("number"))
    if len(pairs)!=1 or type(pairs[0]) is not int or pairs[0]<=0:
        raise ValueError("no unique open pull request")
    number=pairs[0]
    if not isinstance(event_prs,list) or (event_prs and event_prs!=[number]):
        raise ValueError("event disagrees with live association")
    pr=get(f"/repos/{repo}/pulls/{number}")
    if not _matches_target(pr, number, head, branch, repo_id):
        raise ValueError("target identity diverged")
    base, preview = pr["base"]["sha"], pr["merge_commit_sha"]
    git=get(f"/repos/{repo}/git/commits/{preview}")
    if git.get("sha")!=preview or [p.get("sha") for p in git.get("parents",[])]!=[base,head]:
        raise ValueError("preview parents diverged")
    return Target(number,head,base,preview)


SLUG = "crgasparoto-br/skill"
REPOSITORY_ID = 1382436741
APP_ID = 15368
ROUTES = {
    "develop": (
        393517739, ".github/workflows/handoff-evidence.yml",
        "collect / Collect exact-SHA technical evidence",
        "collect / Require native GitHub audit evidence (exact SHA)",
    ),
    "main": (
        430921455, ".github/workflows/main-native-evidence.yml",
        "Collect main technical tests",
        "Require main native audit evidence (exact SHA)",
    ),
}


def exact_validator(candidate, branch, get):
    workflow, _, _, name = ROUTES[branch]
    if (candidate.repository_id, candidate.attempt, candidate.workflow_id) != (
        REPOSITORY_ID, 1, workflow
    ):
        raise ValueError("unsupported origin")
    endpoint = f"/repos/{SLUG}/commits/{candidate.head_sha}/check-runs?filter=all&per_page=100"
    listing = get(endpoint)
    rows = listing["check_runs"]
    if len(rows) != listing["total_count"]:
        raise ValueError("incomplete check inventory")
    selected = [c for c in rows if c["name"] == name and c["check_suite"]["id"] == candidate.suite_id]
    if len(selected) != 1:
        raise ValueError("missing or ambiguous validator")
    check, = selected
    if check["app"]["id"] != APP_ID or check["head_sha"] != candidate.head_sha:
        raise ValueError("validator belongs to a different origin")
    return check


PREFIX = "/repos/crgasparoto-br/skill/git"


def _sha(x):
    return isinstance(x, str) and re.fullmatch(r"[0-9a-f]{40}", x) is not None


def _directory(tree_sha, get):
    if not _sha(tree_sha):
        raise ValueError("invalid tree identity")
    result = get(f"{PREFIX}/trees/{tree_sha}")
    if result.get("sha") != tree_sha or result.get("truncated") is not False:
        raise ValueError("incomplete tree")
    entries = result["tree"]
    seen = {}
    for row in entries:
        name = row["path"]
        if name in seen or "/" in name or not _sha(row["sha"]):
            raise ValueError("ambiguous non-recursive tree")
        seen[name] = row
    return seen


def _subtree(entries, name, required):
    node = entries.get(name)
    if node is None and not required:
        return None
    if node is None or node["type"] != "tree" or node["mode"] != "040000":
        raise ValueError("protected directory missing or mistyped")
    return node["sha"]


def _protected_snapshot(tree_sha, get):
    top = _directory(tree_sha, get)
    github = _directory(_subtree(top, ".github", True), get)
    return (_subtree(github, "workflows", True), _subtree(github, "actions", False))


def unchanged_workflow_sources(base, head, preview, *, get):
    if not all(_sha(x) for x in (base, head, preview)):
        raise ValueError("missing candidate identity")
    base_git = get(f"{PREFIX}/commits/{base}")
    preview_git = get(f"{PREFIX}/commits/{preview}")
    if (base_git["sha"] != base or preview_git["sha"] != preview
        or [p["sha"] for p in preview_git["parents"]] != [base, head]):
        raise ValueError("candidate preview is not tied to ordered parents")
    frozen = _protected_snapshot(base_git["tree"]["sha"], get)
    return frozen == _protected_snapshot(preview_git["tree"]["sha"], get)


def resolve_run(branch, target, get):
    workflow, path, *_ = ROUTES[branch]
    payload = get(f"/repos/{SLUG}/actions/runs?event=pull_request&head_sha={target.head}&per_page=100")
    rows = payload["workflow_runs"]
    count = payload["total_count"]
    if not isinstance(rows, list) or type(count) is not int or count != len(rows):
        raise ValueError("incomplete run inventory")
    current = []
    for run in rows:
        if run["workflow_id"] != workflow:
            continue
        if (run["head_sha"], run["event"], run["path"]) != (target.head, "pull_request", path):
            raise ValueError("workflow identity disagreement")
        reported = [p["number"] for p in run["pull_requests"]]
        if reported and reported != [target.number]:
            raise ValueError("producer reported a different pull request")
        if any(type(run[key]) is not int or run[key] <= 0
               for key in ("id", "run_number", "check_suite_id")):
            raise ValueError("malformed run identity")
        current.append(run)
    if not current or len({r["run_number"] for r in current}) != len(current):
        raise ValueError("no unique latest producer")
    return max(current, key=lambda r: r["run_number"])


def observe(branch, head_sha, *, get, pages):
    target = observed_target(SLUG, REPOSITORY_ID, head_sha, branch, [], get=get, pages=pages)
    run = resolve_run(branch, target, get)
    if (run["run_attempt"], run["status"], run["conclusion"]) != (1, "completed", "success"):
        return None
    suite = Suite(REPOSITORY_ID, target.number, run["workflow_id"], target.head,
                  target.base, target.preview, run["id"], 1, run["check_suite_id"])
    return suite, exact_validator(suite, branch, get)["id"]


@dataclass(frozen=True)
class BoundZip:
    artifact_id: int
    digest: str
    raw: bytes


def read_bound_zip(candidate, validator_id, branch, *, get, download) -> BoundZip:
    identity = {"repository": SLUG, "pull_request": candidate.pull_request_number,
                "head_sha": candidate.head_sha, "base_ref": branch}

    def current():
        check = exact_validator(candidate, branch, get)
        if check["id"] != validator_id:
            raise ValueError("observed validator changed")
        artifact, origin = bind_technical_artifact(identity, check, get)
        if (origin["run_id"], origin["run_attempt"], origin["producer_attempt"],
            origin["verifier_job_id"]) != (candidate.run_id, 1, 1, validator_id):
            raise ValueError("artifact locator disagrees with the observed run")
        # Reuse the canonical binder for producer job identity, upload and both
        # inventory and direct artifact metadata, rather than repeat that logic.
        return artifact["id"], artifact["digest"], origin["producer_job_id"]

    before = current()
    artifact_id, digest, _ = before
    raw = download(artifact_id)
    if type(raw) is not bytes or "sha256:" + sha256(raw).hexdigest() != digest:
        raise ValueError("artifact transport digest mismatch")
    if current() != before:
        raise ValueError("artifact origin changed during read")
    return BoundZip(artifact_id, digest, raw)


def require_frozen_event(raw, candidate, branch):
    """Confirm the archived run is about this exact live PR snapshot, read-only."""
    with ZipFile(BytesIO(raw)) as archive:
        members = [entry for entry in archive.infolist() if entry.filename == "certification-event.json"]
        if len(members) != 1 or not 0 < members[0].file_size <= MAX_BODY:
            raise ValueError("missing, duplicate or oversized frozen event")
        with archive.open(members[0]) as event_file:
            payload = event_file.read(MAX_BODY + 1)
        if len(payload) != members[0].file_size:
            raise ValueError("frozen event length mismatch")
    event = strict_json(payload.decode("utf-8"))
    repository, pr = event["repository"], event["pull_request"]
    if not isinstance(repository, dict) or not isinstance(pr, dict):
        raise ValueError("invalid frozen event")
    base, head, number = pr.get("base"), pr.get("head"), pr.get("number")
    if not isinstance(base, dict) or not isinstance(head, dict) or type(number) is not int:
        raise ValueError("invalid frozen pull request identity")
    actual = (repository.get("full_name"), number, base.get("ref"), base.get("sha"),
              head.get("sha"), pr.get("merge_commit_sha"))
    expected = (SLUG, candidate.pull_request_number, branch, candidate.base_sha,
                candidate.head_sha, candidate.preview_sha)
    if actual != expected:
        raise ValueError("frozen event describes a different pull request snapshot")


def advisory(candidate, branch, *, get, pages, download):
    def snapshot():
        observed = observe(branch, candidate.head_sha, get=get, pages=pages)
        if observed is None or observed[0] != candidate:
            return None
        if not unchanged_workflow_sources(candidate.base_sha, candidate.head_sha,
                                          candidate.preview_sha, get=get):
            return None
        return observed

    try:
        before = snapshot()
        if before is None:
            return {"status": "ORIGIN_UNPROVEN"}
        bound = read_bound_zip(candidate, before[1], branch, get=get, download=download)
        require_frozen_event(bound.raw, candidate, branch)
        if snapshot() != before:
            return {"status": "ORIGIN_CHANGED"}
    except (OSError, ValueError, TypeError, KeyError, BadZipFile, RuntimeError):
        return {"status": "EVIDENCE_UNPROVEN"}

    return {
        "status": "TRANSPORT_OBSERVED_ONLY",
        "artifact_id": bound.artifact_id,
        "artifact_digest": bound.digest,
        "semantic_certification": "NOT_ASSERTED",
        "independent_review": "NOT_ASSERTED",
        "merge_authority": "NOT_ASSERTED",
    }


def inspect_pull_request(number, *, api, paginate):
    """Adapt the existing authenticated GitHub client without write operations."""
    if type(number) is not int or number <= 0:
        raise ValueError("positive PR number required")
    prefix = f"/repos/{SLUG}/"
    pr = api(prefix + f"pulls/{number}")
    if pr["state"] != "open" or pr["number"] != number:
        return {"status": "ORIGIN_UNPROVEN"}
    branch, head = pr["base"]["ref"], pr["head"]["sha"]
    if branch not in ROUTES or not _sha(head):
        return {"status": "ORIGIN_UNPROVEN"}

    def get(path):
        return api(path, method="GET")

    def pages(path):
        if not path.startswith(prefix):
            raise ValueError("unexpected repository")
        return paginate(SLUG, path[len(prefix):])

    def download(artifact_id):
        return api(prefix + f"actions/artifacts/{artifact_id}/zip",
                   method="GET", binary=True)

    observed = observe(branch, head, get=get, pages=pages)
    if observed is None or observed[0].pull_request_number != number:
        return {"status": "ORIGIN_UNPROVEN"}
    # The current target branch tip must match the GitHub PR base before and
    # after the diagnostic. An old protected commit is not current evidence.
    expected = observed[0]
    if get(prefix + f"branches/{branch}")["commit"]["sha"] != expected.base_sha:
        return {"status": "ORIGIN_UNPROVEN"}
    report = advisory(expected, branch, get=get, pages=pages, download=download)
    if get(prefix + f"branches/{branch}")["commit"]["sha"] != expected.base_sha:
        return {"status": "ORIGIN_CHANGED"}
    return report


def main():
    import argparse
    import json
    from subprocess import TimeoutExpired

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pull_request", type=int)
    args = parser.parse_args()
    from verify_session_review import api, pages

    try:
        report = inspect_pull_request(args.pull_request, api=api, paginate=pages)
    except (OSError, ValueError, TypeError, KeyError, TimeoutExpired):
        report = {"status": "EVIDENCE_UNPROVEN"}
    print(json.dumps(report, sort_keys=True))
    return 0 if report["status"] == "TRANSPORT_OBSERVED_ONLY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
