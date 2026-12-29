"""Independent data-only cross-check, not a GitHub authentication or gate approval.

Use only after the caller has authenticated the external run/job/log source and
the expected immutable identities. No candidate JSON flag proves provenance.
"""
from __future__ import annotations

import hashlib
import json
import re

SHA = re.compile(r"[0-9a-f]{40}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
CANONICAL_INNER = "5d02b678b13ac300dff9b50e6e8bdd524e0641fd5c253fc8124b76b238d85691"
FACTS = {
    "uid_map", "pid_namespace", "network", "outer_namespaces_distinct", "host_canary",
    "credential_environment", "docker_socket", "readonly_runtime", "work_write", "af_unix",
    "nested_unshare", "nested_source_readonly", "control_canaries_hidden", "host_fd_closed",
    "host_loopback_unreachable", "host_unix_unreachable", "nested_namespaces_distinct",
    "nested_loopback_unreachable", "nested_fd_closed", "nested_af_unix_roundtrip", "nested_cleanup",
}
RECEIPT_KEYS = {
    "stdout_sha256","stderr_sha256","stdout_bytes","stderr_bytes","stdout_utf8","stderr_utf8",
    "process_group_absent","host_mounts_absent","aggregate_cgroup_proven","canonical_inner_sha256",
    "host_positive_controls","temporary_directory_removed",
}
RESULT_KEYS = {"status","authority_sha","script_sha256","trusted_inventory","facts","receipt",
               "operational_authority","candidate_executed"}


def need(value: bool, reason: str) -> None:
    if not value:
        raise ValueError(reason)


def exclusive_json(raw: str) -> dict:
    def pairs(items):
        result={}
        for key,value in items:
            need(key not in result,"duplicate JSON key")
            result[key]=value
        return result
    value=json.loads(raw,object_pairs_hook=pairs)
    need(isinstance(value,dict),"receipt subdocument is not an object")
    return value


def verify(raw_observation: bytes, *, authority_sha: str, script_sha256: str,
           trusted_inventory: dict[str,str]) -> str:
    """Check bytes and synthetic facts; leave run origin and all operational authority open."""
    need(SHA.fullmatch(authority_sha) is not None and DIGEST.fullmatch(script_sha256) is not None,
         "external expected immutable identity invalid")
    need(len(raw_observation)<=64*1024,"observation exceeds bound")
    try:
        result=exclusive_json(raw_observation.decode("utf-8"))
    except (ValueError,UnicodeError) as exc:
        raise ValueError("observation is not exact JSON") from exc
    need(set(result)==RESULT_KEYS,"result fields differ")
    need(result["status"]=="SYNTHETIC_BOUNDARY_OBSERVED_NOT_AUTHORITY","wrong result status")
    need(result["authority_sha"]==authority_sha and result["script_sha256"]==script_sha256,
         "source identity differs")
    need(result["trusted_inventory"]==trusted_inventory and len(trusted_inventory)==10,
         "trusted manifest inventory differs")
    need(result["operational_authority"] is False and result["candidate_executed"] is False,
         "synthetic result claimed operational effect")
    facts=result["facts"]
    need(isinstance(facts,dict) and set(facts)==FACTS and all(value is True for value in facts.values()),
         "synthetic discriminant absent or nonpassing")
    receipt=result["receipt"]
    need(isinstance(receipt,dict) and set(receipt)==RECEIPT_KEYS,"receipt fields differ")
    for field in ("process_group_absent","host_mounts_absent","host_positive_controls","temporary_directory_removed"):
        need(receipt[field] is True,f"required synthetic cleanup/positive control missing: {field}")
    need(receipt["aggregate_cgroup_proven"] is False,"synthetic result cannot claim aggregate containment")
    need(receipt["canonical_inner_sha256"]==CANONICAL_INNER,"canonical launcher digest mismatch")
    streams={}
    for name in ("stdout","stderr"):
        value=receipt[name+"_utf8"]
        need(isinstance(value,str),"stream bytes absent")
        raw=value.encode("utf-8")
        need(type(receipt[name+"_bytes"]) is int and receipt[name+"_bytes"]==len(raw),
             "stream length differs")
        need(receipt[name+"_sha256"]==hashlib.sha256(raw).hexdigest(),"stream digest differs")
        streams[name]=raw
    need(len(streams["stdout"])+len(streams["stderr"])<=16*1024 and not streams["stderr"],
         "synthetic output exceeds bounds or contains stderr")
    child=exclusive_json(streams["stdout"].decode("utf-8"))
    need(child==facts and all(value is True for value in child.values()),
         "raw child transcript differs from facts")
    return "SYNTHETIC_RECEIPT_CONSISTENT_NOT_AUTHORITY"

BOOTSTRAP_BRANCH="fix/378-synthetic-bootstrap-v5"
BOOTSTRAP_STEPS=(
    "Checkout protected base for synthetic-only preflight",
    "Checkout independently reviewed synthetic bootstrap bytes",
    "Select system Python for synthetic-only preflight",
    "Verify launcher bytes before synthetic supervisor preflight",
)
BLOCK_STEP="BLOCK synthetic-only bootstrap is not integral validation"


def match_fields(observed: dict, expected: dict, label: str) -> None:
    need(isinstance(observed,dict),f"{label} is absent")
    for key,value in expected.items():
        need(type(observed.get(key)) is type(value) and observed[key]==value,f"{label}.{key} differs")


def verify_authenticated_run_binding(expected: dict, observed_git: dict, run: dict, job: dict, *,
                                     trusted_normal_steps: tuple[str,...],
                                     trusted_auxiliary_steps: tuple[str,...], probe_succeeded: bool = True) -> str:
    """Cross-check authenticated external API data; still not an authentication function.

    expected is an externally approved exact identity, including run/attempt/job
    observed by the trusted caller. The synthetic-only job must fail at BLOCK;
    a green job, missing steps or execution of a normal step cannot be accepted.
    """
    keys={"head_sha","base_sha","tree_sha","workflow_blob_sha","launcher_sha256","script_sha256",
          "run_id","run_attempt","job_id"}
    need(isinstance(expected,dict) and set(expected)==keys,"external expected identity incomplete")
    need(all(isinstance(expected[key],str) and SHA.fullmatch(expected[key]) is not None
             for key in ("head_sha","base_sha","tree_sha","workflow_blob_sha")),"invalid expected SHA")
    need(all(isinstance(expected[key],str) and DIGEST.fullmatch(expected[key]) is not None
             for key in ("launcher_sha256","script_sha256")),"invalid executable digest")
    need(all(type(expected[key]) is int and expected[key]>0 for key in ("run_id","run_attempt","job_id")),
         "invalid expected run/job/attempt")
    need(expected["run_attempt"] == 1,"only first run attempt is authorized")
    need(expected["head_sha"]!=expected["base_sha"],"bootstrap cannot be its own protected base")
    git_fields={key:expected[key] for key in
                ("head_sha","base_sha","tree_sha","workflow_blob_sha","launcher_sha256","script_sha256")}
    match_fields(observed_git,git_fields,"Git")
    match_fields(run,{"id":expected["run_id"],"run_attempt":expected["run_attempt"],"workflow_id":364667575,
                      "path":".github/workflows/validate.yml","event":"push","head_branch":BOOTSTRAP_BRANCH,
                      "head_sha":expected["head_sha"],"status":"completed","conclusion":"failure"},"run")
    match_fields(run.get("repository"),{"full_name":"crgasparoto-br/skill"},"repository")
    match_fields(run.get("head_repository"),{"full_name":"crgasparoto-br/skill"},"head repository")
    match_fields(job,{"id":expected["job_id"],"run_id":expected["run_id"],"run_attempt":expected["run_attempt"],
                      "head_sha":expected["head_sha"],"name":"Structure and tests",
                      "status":"completed","conclusion":"failure"},"job")
    steps=job.get("steps")
    need(isinstance(steps,list) and all(isinstance(row,dict) for row in steps),"step inventory malformed")
    names=[row.get("name") for row in steps]
    need(all(isinstance(name,str) for name in names) and len(set(names))==len(names),"ambiguous steps")
    need(bool(trusted_normal_steps) and len(set(trusted_normal_steps))==len(trusted_normal_steps),
         "trusted normal inventory absent or ambiguous")
    required=BOOTSTRAP_STEPS+(BLOCK_STEP,)+trusted_normal_steps
    need(tuple(name for name in names if name in required)==required,"required step identity/order differs")
    need(set(names)<=set(required)|set(trusted_auxiliary_steps),"unexpected step outside trusted inventory")
    mapped={row["name"]:row for row in steps}
    need(type(probe_succeeded) is bool,"probe disposition must be explicit boolean")
    if probe_succeeded:
        for name in BOOTSTRAP_STEPS:
            match_fields(mapped[name],{"status":"completed","conclusion":"success"},name)
    else:
        failed=False
        for name in BOOTSTRAP_STEPS:
            row=mapped[name]
            conclusion=row.get("conclusion")
            expected_conclusions={"skipped"} if failed else {"success","failure"}
            need(row.get("status")=="completed" and conclusion in expected_conclusions,
                 "invalid failed-bootstrap step sequence")
            failed=failed or conclusion=="failure"
        need(failed,"failure disposition without failed bootstrap step")
    match_fields(mapped[BLOCK_STEP],{"status":"completed","conclusion":"failure"},BLOCK_STEP)
    for name in trusted_normal_steps:
        match_fields(mapped[name],{"status":"completed","conclusion":"skipped"},name)
    return ("SYNTHETIC_RUN_BOUND_AND_REQUIRED_CHECK_BLOCKED_NOT_AUTHORITY" if probe_succeeded else
            "SYNTHETIC_RUN_FAILED_AND_REQUIRED_CHECK_BLOCKED_NOT_AUTHORITY")


FAILURE_CATEGORIES = {"namespace-permission", "apparmor-reported", "mount", "chroot", "executable",
                      "synthetic-test", "timeout", "output-limit", "cleanup", "prepare", "unknown"}


def _check_failure_record(record: dict, *, nested: bool = False) -> None:
    fields={"stage","category","exit_code","stdout","stderr","truncated","cleanup_proven"}
    if not nested and isinstance(record,dict) and "nested" in record:
        fields.add("nested")
    need(isinstance(record,dict) and set(record)==fields,"failure diagnostic fields differ")
    need(record["stage"]=="nested" if nested else record["stage"] in {"prepare","outer"},
         "failure diagnostic stage invalid")
    need(isinstance(record["category"],str) and record["category"] in FAILURE_CATEGORIES,
         "failure category invalid")
    need(record["exit_code"] is None or type(record["exit_code"]) is int,
         "failure exit code invalid")
    need(type(record["truncated"]) is bool,"failure truncation invalid")
    need(record["cleanup_proven"] is None or type(record["cleanup_proven"]) is bool,
         "failure cleanup status invalid")
    if nested:
        need(record["cleanup_proven"] is False,"nested failed cleanup cannot be claimed")
    bound=4096 if nested else 16*1024
    total=0
    for key in ("stdout","stderr"):
        item=record[key]
        need(isinstance(item,dict) and set(item)=={"bytes","sha256"},"failure transcript shape invalid")
        need(type(item["bytes"]) is int and 0<=item["bytes"]<=bound,"failure transcript length invalid")
        need(isinstance(item["sha256"],str) and DIGEST.fullmatch(item["sha256"]) is not None,
             "failure transcript digest invalid")
        total+=item["bytes"]
    need(total<=bound,"failure aggregate transcript exceeds bound")
    if "nested" in record:
        need(record["stage"]=="outer","nested diagnostic belongs to outer failure")
        _check_failure_record(record["nested"],nested=True)
        need(record["category"]==record["nested"]["category"],"failure category mismatch")


def verify_redacted_failure(raw: bytes) -> str:
    """Validate safe summary shape only; withheld raw bytes are not independently verified."""
    need(len(raw)<=8192,"failure diagnostic exceeds bound")
    try:
        record=exclusive_json(raw.decode("utf-8"))
    except (ValueError,UnicodeError) as exc:
        raise ValueError("invalid redacted failure JSON") from exc
    _check_failure_record(record)
    return "REDACTED_SYNTHETIC_FAILURE_NOT_AUTHORITY"
