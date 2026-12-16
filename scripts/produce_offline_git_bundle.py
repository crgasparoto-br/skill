#!/usr/bin/env python3
"""Extend the protected neutral packet with a two-ref offline Git transport."""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ".github/workflows/prepare-neutral-audit-packet.yml"
JOB = "Generate neutral audit packet"
UPLOAD = "Upload offline exact-SHA Git bundle"
REFS = ("refs/ci-verification/base", "refs/ci-verification/head")
SHA = re.compile(r"[0-9a-f]{40}\Z")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
MAX_BUNDLE = 512 * 1024 * 1024
MAX_MANIFEST = 64 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def positive(value):
    return type(value) is int and value > 0


def git(root, *args, token=None):
    # Never inherit Git configuration or execute candidate hooks, filters or
    # checkout operations. Credentials exist only in the HTTPS fetch process.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("GIT_") and k not in {"GH_TOKEN", "GITHUB_TOKEN"}}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1",
               GIT_ALLOW_PROTOCOL="https" if token else "file")
    if token:
        header = base64.b64encode(("x-access-token:" + token).encode()).decode("ascii")
        env.update(GIT_CONFIG_COUNT="2",
                   GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",
                   GIT_CONFIG_VALUE_0="AUTHORIZATION: basic " + header,
                   GIT_CONFIG_KEY_1="http.followRedirects", GIT_CONFIG_VALUE_1="false")
    result = subprocess.run(
        ["git", "-C", str(root), "-c", "core.hooksPath=" + os.devnull, *args],
        env=env, capture_output=True, check=False, timeout=180)
    require(result.returncode == 0, "Git object transport failed: " + args[0])
    return result.stdout


def text_git(root, *args):
    return git(root, *args).decode("utf-8").strip()


def source_identity(packet, repo, runner):
    """Reread the current PR and the exact existing technical evidence origin."""
    from session_review import POLICY_PATH


    ident = packet["identity"]
    number, issue = ident["pull_request"], ident["issue"]
    head, base, ref = ident["head_sha"], ident["base_sha"], ident["base_ref"]
    require(REPO.fullmatch(repo) and ident["repository"] == repo
            and positive(number) and positive(issue) and ref in {"develop", "main"}
            and SHA.fullmatch(head) and SHA.fullmatch(base), "invalid packet target")
    require(packet["disposition"] == "RAW_INPUT_ONLY_NOT_REVIEW_APPROVAL", "not a neutral packet")
    policy, _ = runner.content(repo, POLICY_PATH, base)
    current, _ = runner.target(repo, number, issue, policy)
    # Unlike review reconciliation this transport is deliberately exact-base.
    require(current == ident, "PR/base/HEAD or certified preview drift")
    preview = runner.api(f"/repos/{repo}/git/commits/{ident['merge_preview_sha']}")
    require(preview["sha"] == ident["merge_preview_sha"]
            and [p["sha"] for p in preview["parents"]] == [base, head],
            "technical preview not bound to exact base and HEAD")
    observed = technical_origin(packet, ident, runner)
    paths = changed_paths(ident, runner)
    manifest = {"schemaVersion": 1, "repository": repo, "baseRef": ref,
                "baseSha": base, "headSha": head, "runId": str(observed["run_id"])}
    return manifest, paths, observed


def technical_origin(packet, ident, runner):
    """Bind the current technical checks and official artifact to the same run."""
    import session_review_github as facts
    from verify_independent_pr_audit import required_checks_green, trusted_workflow_check

    repo, number = ident["repository"], ident["pull_request"]
    head, base, ref = ident["head_sha"], ident["base_sha"], ident["base_ref"]
    transport = runner.trusted_audit_transport(ident)
    require(transport["mode"] == packet["audit_transport"]
            and transport["contract_sha256"] == packet.get("native_contract_sha256"),
            "technical transport changed")
    check_name = facts.session_evidence_check(ref, transport["mode"])
    origin = packet["technical_evidence_origin"]
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    require(bool(token), "authenticated API token missing")
    checks = runner.api(f"/repos/{repo}/commits/{head}/check-runs?per_page=100")
    require(checks["total_count"] == len(checks["check_runs"]), "incomplete check inventory")

    def trust(name, check):
        return trusted_workflow_check(repo, number, name, check, head, base, token,
                                      allow_atomic_workflow_change=True)

    required_checks_green(checks, head, ref, trust, audit_transport=transport["mode"])
    require(sorted(c["id"] for c in checks["check_runs"] if c.get("name") in {
        "Structure and tests", "Offline authorization tests", check_name}) == packet["technical_check_ids"],
        "technical check inventory changed")
    candidates = [
        c for c in checks["check_runs"]
        if c.get("name") == check_name and c.get("head_sha") == head
        and c.get("status") == "completed" and c.get("conclusion") == "success"
        and c.get("id") in packet["technical_check_ids"]
        and trust(check_name, c)
    ]
    require(len(candidates) == 1, "exact trusted technical check missing or ambiguous")
    artifact, observed = facts.bind_technical_artifact(ident, candidates[0], runner.api)
    require(observed == origin and artifact["id"] == packet["artifact_id"]
            and artifact["digest"] == packet["artifact_digest"]
            and DIGEST.fullmatch(artifact["digest"]), "technical source drift")
    run_id = observed["run_id"]
    run = runner.api(f"/repos/{repo}/actions/runs/{run_id}")
    require(run["id"] == run_id and run["head_sha"] == head
            and run["run_attempt"] == observed["run_attempt"]
            and run["event"] == "pull_request" and run["status"] == "completed"
            and run["conclusion"] == "success", "technical run not successful at exact HEAD")
    return observed


def changed_paths(ident, runner):
    """Reconcile the complete remote changed-path inventory, including renames."""
    repo, number = ident["repository"], ident["pull_request"]
    base, head, ref = ident["base_sha"], ident["head_sha"], ident["base_ref"]
    rows = runner.pages(repo, f"pulls/{number}/files")
    pr = runner.api(f"/repos/{repo}/pulls/{number}")
    require(pr["base"]["sha"] == base and pr["head"]["sha"] == head
            and pr["base"]["ref"] == ref and pr["state"] == "open"
            and pr["draft"] is False and pr["changed_files"] == len(rows),
            "PR inventory changed")
    paths = set()
    for row in rows:
        require(row["status"] in {"added", "removed", "modified", "renamed"},
                "unsupported GitHub file status")
        paths.add(row["filename"])
        if row["status"] == "renamed":
            paths.add(row["previous_filename"])
    require(bool(paths), "empty file inventory")
    return sorted(paths)


def protected_origin(repo, api, *, uploaded=False):
    """Authenticate the protected producer, not the PR's workflow checkout."""
    ref, sha = os.environ["GITHUB_REF"], os.environ["GITHUB_WORKFLOW_SHA"]
    run_id, attempt = int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"])
    require(REPO.fullmatch(repo) and SHA.fullmatch(sha) and positive(run_id) and positive(attempt)
            and ref in {"refs/heads/main", "refs/heads/develop"}
            and os.environ["GITHUB_WORKFLOW_REF"] == f"{repo}/{WORKFLOW}@{ref}"
            and text_git(ROOT, "rev-parse", "HEAD") == sha, "untrusted producer checkout")
    branch = ref.removeprefix("refs/heads/")
    info = api(f"/repos/{repo}")
    tip = api(f"/repos/{repo}/branches/{branch}")
    require(info["full_name"] == repo and info["default_branch"] == branch
            and tip["protected"] is True and tip["commit"]["sha"] == sha,
            "producer is not the current protected default")
    endpoint = f"/repos/{repo}/actions/runs/{run_id}"
    run = api(endpoint)
    require(run["id"] == run_id and run["run_attempt"] == attempt
            and run["head_sha"] == sha and run["head_branch"] == branch
            and run["repository"]["id"] == info["id"]
            and run["head_repository"]["id"] == info["id"]
            and run["path"].split("@", 1)[0] == WORKFLOW
            and run["event"] in {"workflow_run", "issue_comment"}
            and run["status"] == "in_progress", "untrusted producer run")
    inventory = api(f"{endpoint}/attempts/{attempt}/jobs?per_page=100")
    jobs = inventory["jobs"]
    require(inventory["total_count"] == len(jobs), "incomplete producer job inventory")
    found = [j for j in jobs if j["name"] == JOB and j["run_id"] == run_id
             and j["run_attempt"] == attempt and j["head_sha"] == sha
             and j["status"] == "in_progress" and positive(j["id"])]
    require(len(found) == 1, "producer job missing or ambiguous")
    if uploaded:
        require(sum(s["name"] == UPLOAD and s.get("conclusion") == "success"
                    for s in found[0]["steps"]) == 1, "upload step not attributed")
    return {"run_id": run_id, "attempt": attempt, "job_id": found[0]["id"],
            "workflow_sha": sha, "repository_id": info["id"]}


def build_bundle(source, destination, manifest, paths):
    """Build only the authenticated refs, then restore in a fresh offline repo."""
    base, head = manifest["baseSha"], manifest["headSha"]
    require(text_git(source, "rev-parse", "--is-shallow-repository") == "false",
            "incomplete Git history")
    for ref, sha in zip(REFS, (base, head), strict=True):
        require(text_git(source, "rev-parse", ref + "^{commit}") == sha,
                "ref or commit object differs from authenticated SHA")
    require(sorted(text_git(source, "for-each-ref", "--format=%(refname)").splitlines())
            == sorted(REFS), "unexpected Git refs")
    git(source, "fsck", "--full", "--no-reflogs")
    raw_paths = git(source, "diff", "--name-only", "--no-renames", "-z", f"{base}...{head}")
    require(sorted(p.decode("utf-8") for p in raw_paths.split(b"\0") if p) == paths,
            "Git three-dot diff disagrees with API")
    bundle = destination / "repository.bundle"
    git(source, "bundle", "create", str(bundle), *REFS)
    require(0 < bundle.stat().st_size <= MAX_BUNDLE, "bundle exceeds size limit")
    raw = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    require(len(raw) <= MAX_MANIFEST, "manifest exceeds size limit")
    (destination / "manifest.json").write_bytes(raw)
    with tempfile.TemporaryDirectory() as temporary:
        scratch = Path(temporary)
        archive = scratch / "artifact.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as zf:
            for name in ("manifest.json", "repository.bundle"):
                zf.write(destination / name, name)
        result = subprocess.run(
            [sys.executable, "-IB", str(ROOT / "auditar-issue/scripts/restore_ci_git_bundle.py"),
             "--archive", str(archive), "--output", str(scratch / "restored.git"),
             "--repository", manifest["repository"], "--base-ref", manifest["baseRef"],
             "--trusted-base-sha", base, "--trusted-head-sha", head,
             "--run-id", manifest["runId"]], capture_output=True, check=False, timeout=180,
            env={k: v for k, v in os.environ.items() if k not in {"GH_TOKEN", "GITHUB_TOKEN"}
                 and not k.startswith("GIT_")})
        require(result.returncode == 0, "existing offline restorer rejected bundle")
        require(sorted(json.loads(result.stdout)["changed_paths"]) == paths,
                "restored three-dot diff disagrees with API")


def artifact_name(number, head, attempt):
    return f"offline-git-bundle-pr-{number}-{head}-attempt-{attempt}"


def readback(api, repo, producer, name, artifact_id, digest):
    require(positive(artifact_id) and DIGEST.fullmatch(digest), "invalid upload locator")
    row = api(f"/repos/{repo}/actions/artifacts/{artifact_id}")
    run = row["workflow_run"]
    require(row["id"] == artifact_id and row["name"] == name
            and row["expired"] is False and row["digest"] == digest
            and run["id"] == producer["run_id"] and run["head_sha"] == producer["workflow_sha"]
            and run["repository_id"] == producer["repository_id"]
            and run["head_repository_id"] == producer["repository_id"], "official bundle identity mismatch")
    inventory = api(f"/repos/{repo}/actions/runs/{producer['run_id']}/artifacts?per_page=100")
    require(inventory["total_count"] == len(inventory["artifacts"])
            and [a["id"] for a in inventory["artifacts"] if a["name"] == name] == [artifact_id],
            "bundle artifact ambiguous")


def main():
    import verify_session_review as runner

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "readback"))
    args = parser.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]
    root = Path(os.environ["PACKET_ROOT"])
    destination = Path(os.environ["BUNDLE_ROOT"])
    created = False
    try:
        packets = sorted(root.glob("pr-*/review-packet.json"))
        require(len(packets) == 1, "offline bundle requires exactly one certified PR")
        packet = json.loads(packets[0].read_bytes())
        number = packet["identity"]["pull_request"]
        require(packets[0].parent.name == f"pr-{number}", "packet path mismatch")
        producer = protected_origin(repo, runner.api, uploaded=args.phase == "readback")
        source = source_identity(packet, repo, runner)
        manifest, paths, technical = source
        name = artifact_name(number, manifest["headSha"], producer["attempt"])
        if args.phase == "prepare":
            require(not destination.exists(), "bundle destination already exists")
            with tempfile.TemporaryDirectory() as temporary:
                local = Path(temporary)
                git(local, "init", "--bare", "-q")
                token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
                require(bool(token), "authenticated Git fetch token missing")
                git(local, "fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head",
                    f"https://github.com/{repo}.git",
                    f"{manifest['baseSha']}:{REFS[0]}", f"{manifest['headSha']}:{REFS[1]}", token=token)
                destination.mkdir()
                created = True
                build_bundle(local, destination, manifest, paths)
            require(source_identity(packet, repo, runner) == source
                    and protected_origin(repo, runner.api) == producer, "identity drift before upload")
            with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as handle:
                handle.write(f"name={name}\n")
        else:
            require(json.loads((destination / "manifest.json").read_bytes()) == manifest,
                    "manifest changed before readback")
            artifact_id = int(os.environ["BUNDLE_ID"])
            digest = "sha256:" + os.environ["BUNDLE_DIGEST"].removeprefix("sha256:")
            readback(runner.api, repo, producer, name, artifact_id, digest)
            require(source_identity(packet, repo, runner) == source
                    and protected_origin(repo, runner.api, uploaded=True) == producer,
                    "identity drift after upload")
            with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as handle:
                handle.write(
                    "\n## Offline Git transport (not approval)\n\n"
                    f"- PR #{number}, base {manifest['baseRef']} {manifest['baseSha']}, "
                    f"HEAD {manifest['headSha']}\n"
                    f"- Technical run {manifest['runId']}, attempt {technical['run_attempt']}, "
                    f"job {technical['producer_job_id']}, artifact {technical['artifact_id']}, "
                    f"digest {technical['artifact_digest']}\n"
                    f"- Protected producer {producer['workflow_sha']}, run {producer['run_id']}, "
                    f"attempt {producer['attempt']}, job {producer['job_id']}\n"
                    f"- [Official Git bundle](https://github.com/{repo}/actions/runs/"
                    f"{producer['run_id']}/artifacts/{artifact_id}), digest {digest}\n"
                    "- Restore only after independently authenticating both origins and the current PR. "
                    "No readiness or approval asserted.\n")
        return 0
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        if created:
            shutil.rmtree(destination)
        print("BLOCK: exact-SHA offline Git transport unavailable; no approval asserted", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
