"""Offline consistency checks for already authenticated GitHub observations.

This checks fixture/manifest consistency only, not authenticity or a verdict.
"""
from __future__ import annotations

import re

SHA = re.compile(r"[0-9a-f]{40}")
IDENTITY = ("repository", "pr", "base", "head", "preview", "tree", "merge_base")
JOB_KEY = ("name", "workflow", "event", "run_head", "tested_sha", "app_id")


def paths(value: object) -> set[str] | None:
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        return None
    return set(value) if len(value) == len(set(value)) else None


def valid_sha(value: object) -> bool:
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def positive_int(value: object) -> bool:
    return type(value) is int and value > 0


def same_identity(start: dict, end: dict) -> bool:
    return not (
        not all(key in start and start[key] == end.get(key) for key in IDENTITY)
        or not all(valid_sha(start.get(key)) for key in IDENTITY[2:])
        or not isinstance(start.get("repository"), str)
        or re.fullmatch(r"[^/\s]+/[^/\s]+", start["repository"]) is None
        or not positive_int(start.get("pr"))
        or start.get("preview_parents") != [start["base"], start["head"]]
        or end.get("preview_parents") != start["preview_parents"]
    )


def complete_diff(start: dict) -> bool:
    pr_paths = paths(start.get("pr_paths"))
    diff_paths = paths(start.get("diff_paths"))
    return not (
        start.get("pr_files_complete") is not True
        or start.get("diff_complete") is not True
        or pr_paths is None or not pr_paths or diff_paths != pr_paths
        or not positive_int(start.get("changed_file_count"))
        or len(pr_paths) != start["changed_file_count"]
    )


def verify_snapshot(start: dict, end: dict, required: list, observed: list) -> list[str]:
    """Compare separately sourced identity, diff, and expected/observed CI."""
    if not same_identity(start, end):
        return ["identity-unproved-or-changed"]
    if not complete_diff(start):
        return ["diff-incomplete-or-divergent"]

    if not required:
        return ["missing-required-ci-definition"]
    errors: list[str] = []
    for spec in required:
        if (
            not isinstance(spec, dict)
            or not all(isinstance(spec.get(key), str) and spec[key] for key in JOB_KEY[:5])
            or not positive_int(spec.get("app_id"))
            or spec["run_head"] not in {start["head"], start["preview"]}
            or spec["tested_sha"] not in {start["head"], start["preview"]}
            or not positive_int(spec.get("run")) or not positive_int(spec.get("attempt"))
            or not spec.get("steps") or paths(spec["steps"]) is None
        ):
            errors.append("invalid-required-ci-definition")
            continue
        hits = [
            job for job in observed
            if isinstance(job, dict)
            and all(job.get(k) == spec[k] for k in (*JOB_KEY, "run", "attempt"))
        ]
        if len(hits) != 1:
            errors.append(f"{spec['name']}: missing-or-ambiguous-exact-job")
            continue
        job = hits[0]
        steps = job.get("steps")
        if (
            not positive_int(job.get("job"))
            or job.get("status") != "completed" or job.get("conclusion") != "success"
            or job.get("workflow_verified") is not True
            or not isinstance(steps, dict)
            or any(steps.get(step) != "success" for step in spec["steps"])
        ):
            errors.append(f"{spec['name']}: required-proof-not-successful")
    return errors
