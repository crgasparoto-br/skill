"""Read-only observation of a live PR and an Actions attempt. Never emits a gate."""
import argparse
import json
import os
import re
import urllib.request

REPO = "crgasparoto-br/skill"
REPO_ID = 1382436741
ROUTES = {
    "develop": (".github/workflows/handoff-evidence.yml",
                "collect / Collect exact-SHA technical evidence",
                "collect / Require native GitHub audit evidence (exact SHA)"),
    "main": (".github/workflows/main-native-evidence.yml",
             "Collect main technical tests", "Require main native audit evidence (exact SHA)"),
}


class ObservationError(ValueError):
    pass


def need(condition, reason):
    if not condition:
        raise ObservationError(reason)


def sha(value):
    need(isinstance(value, str) and re.fullmatch("[a-f0-9]{40}", value), "INVALID_SHA")
    return value


def integer(value):
    need(type(value) is int and 0 < value < 2**63, "INVALID_ID")
    return value


def target(get, number):
    pr = get(f"pulls/{number}")
    need(pr["number"] == number and pr["state"] == "open" and not pr["merged"], "NOT_LIVE")
    branch = pr["base"]["ref"]
    need(branch in ROUTES, "UNSUPPORTED_BRANCH")
    need(pr["base"]["repo"]["id"] == pr["head"]["repo"]["id"] == REPO_ID, "REPOSITORY_MISMATCH")
    base, head, preview = map(sha, (pr["base"]["sha"], pr["head"]["sha"], pr["merge_commit_sha"]))
    tip = get(f"branches/{branch}")
    need(tip["protected"] is True and tip["commit"]["sha"] == base, "BASE_MOVED_OR_UNPROTECTED")
    git = get(f"git/commits/{preview}")
    need(git["sha"] == preview and [p["sha"] for p in git["parents"]] == [base, head],
         "PREVIEW_NOT_BOUND")
    return branch, base, head, preview, sha(git["tree"]["sha"])


def observe(get, number, run_id, attempt):
    number, run_id, attempt = map(integer, (number, run_id, attempt))
    binding = target(get, number)
    branch, base, head, preview, tree = binding
    workflow_path, collector_name, native_name = ROUTES[branch]
    prefix = f"actions/runs/{run_id}"

    def read_run(suffix):
        run = get(prefix + suffix)
        need(run["id"] == run_id and run["run_attempt"] == attempt, "ATTEMPT_MISMATCH")
        need(run["repository"]["id"] == run["head_repository"]["id"] == REPO_ID
             and run["event"] == "pull_request" and run["head_sha"] == head
             and run["path"] == workflow_path, "WORKFLOW_OR_HEAD_MISMATCH")
        pulls = run["pull_requests"]
        need(len(pulls) == 1, "PR_ASSOCIATION_AMBIGUOUS")
        hit = pulls[0]
        need(hit["number"] == number and hit["base"]["ref"] == branch
             and hit["base"]["sha"] == base and hit["head"]["sha"] == head
             and hit["base"]["repo"]["id"] == hit["head"]["repo"]["id"] == REPO_ID,
             "RUN_PR_TUPLE_MISMATCH")
        need(run["status"] == "completed", "RUN_NOT_TERMINAL")
        return integer(run["check_suite_id"]), integer(run["workflow_id"]), run["conclusion"]

    suite, workflow, conclusion = read_run(f"/attempts/{attempt}")
    need(read_run("") == (suite, workflow, conclusion), "RUN_SUPERSEDED")
    registered = get(f"actions/workflows/{workflow}")
    need(registered["id"] == workflow and registered["path"] == workflow_path, "WORKFLOW_NOT_REGISTERED")
    payload = get(f"{prefix}/attempts/{attempt}/jobs?per_page=100")
    jobs = payload["jobs"]
    need(payload["total_count"] == len(jobs) <= 100, "JOBS_INCOMPLETE")

    checks_payload = get(f"commits/{head}/check-runs?filter=all&per_page=100")
    checks = checks_payload["check_runs"]
    need(checks_payload["total_count"] == len(checks) <= 100, "CHECKS_INCOMPLETE")

    def find(name):
        matches = [j for j in jobs if j["name"] == name]
        need(len(matches) == 1, "JOB_MISSING_OR_AMBIGUOUS")
        j = matches[0]
        jid = integer(j["id"])
        need(j["run_id"] == run_id and j["run_attempt"] == attempt
             and j["head_sha"] == head and j["status"] == "completed", "JOB_NOT_BOUND")
        need(j["check_run_url"] == f"https://api.github.com/repos/{REPO}/check-runs/{jid}",
             "CHECK_URL_MISMATCH")
        observed = [check for check in checks if check["id"] == jid]
        need(len(observed) == 1, "CHECK_MISSING_OR_AMBIGUOUS")
        check = observed[0]
        need(check["id"] == jid and check["head_sha"] == head and check["status"] == "completed"
             and check["check_suite"]["id"] == suite and check["app"]["id"] == 15368
             and check["conclusion"] == j["conclusion"], "CHECK_NOT_BOUND")
        return jid, j["conclusion"]

    collector_id, collector_result = find(collector_name)
    native_id, native_result = find(native_name)
    need(target(get, number) == binding and read_run("") == (suite, workflow, conclusion),
         "BINDING_CHANGED")
    return {"schema_version": 1, "advisory_only": True, "merge_authorized": False,
            "artifact_verified": False, "producer_trust_proven": False,
            "observation": "jobs_success" if conclusion == collector_result == native_result == "success"
            else "native_success_not_observed",
            "repository": REPO, "pr": number, "branch": branch, "base": base, "head": head,
            "preview": preview, "tree": tree, "run": run_id, "attempt": attempt, "suite": suite,
            "workflow": workflow, "collector_job": collector_id, "collector_result": collector_result,
            "native_job": native_id, "native_result": native_result}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def api_get(relative):
    token = os.environ.get("GH_TOKEN")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "skill-native-evidence-observer"}
    if token:
        headers["Authorization"] = "Bearer " + token
    url = f"https://api.github.com/repos/{REPO}/{relative}"
    with urllib.request.build_opener(NoRedirect()).open(
            urllib.request.Request(url, headers=headers), timeout=15) as response:
        return json.loads(response.read(4_000_000))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", required=True)
    args = parser.parse_args()
    try:
        with open(args.event, encoding="utf-8") as handle:
            event = json.load(handle)
        need(event["repository"]["id"] == REPO_ID and event["ref"] == "refs/heads/main",
             "UNTRUSTED_DISPATCH")
        inputs = event["inputs"]
        numbers = []
        for key in ("pr_number", "run_id", "attempt"):
            value = inputs[key]
            need(isinstance(value, str) and re.fullmatch("[1-9][0-9]{0,18}", value), "INVALID_INPUT")
            numbers.append(int(value))
        report = observe(api_get, *numbers)
    except (OSError, ValueError, KeyError, TypeError) as error:
        # Do not echo raw API payloads, candidate strings, or credentials.
        report = {"advisory_only": True, "merge_authorized": False,
                  "observation": "unverified", "reason": str(error) if isinstance(error, ObservationError)
                  else "API_OR_DATA_UNAVAILABLE"}
        print(json.dumps(report, sort_keys=True))
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
