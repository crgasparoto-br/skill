#!/usr/bin/env python3
"""Validate one-to-one remediation and exact replay of deterministic failed gates."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from audit_artifact_io import load_json_artifact
from git_tree_snapshot import git_run, material_parent_blob
from handoff_postcondition_records import pending_ledger_errors, phase_plan, planned_items, preparation_ledger_schema
from jsonschema import Draft202012Validator

VERSION = "2026-08-20.3"
MODES = {"targeted-remediation", "systemic-remediation"}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schemas" / "audit-remediation.schema.json"


def load(path: Path) -> dict:
    value = load_json_artifact(path)
    if not isinstance(value, dict):
        raise ValueError(f"expected object: {path}")
    return value


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize_command(value: object) -> str:
    return " ".join(str(value or "").strip().split())


def failed_gate(item: dict) -> dict | None:
    value = item.get("failed_gate")
    if not isinstance(value, dict) or value.get("deterministic") is not True:
        return None
    command = normalize_command(value.get("command"))
    result = {
        "name": str(value.get("name") or "deterministic-gate"),
        "command": command,
        "raw_command": value.get("command"),
        "subject_sha": str(value.get("subject_sha") or ""),
        "exit_code": value.get("observed_exit_code"),
        "evidence_sha256": str(value.get("evidence_sha256") or ""),
    }
    if "identity_binding" in value:
        result.update(identity_binding=value["identity_binding"], raw_log=value.get("raw_log"))
    return result


def normalize_source(report: dict) -> tuple[str, str, list[dict]]:
    rejection = str(report.get("rejection_id") or "").strip()
    identity_head = (report.get("identity") or {}).get("head_sha")
    top_head = report.get("head_sha")
    audited_head = str(top_head or identity_head or "").strip()
    if top_head is not None and identity_head is not None and top_head != identity_head:
        audited_head = ""  # A contradictory source cannot establish a historical checkout.
    items: list[dict] = []
    for finding in report.get("findings") or []:
        if not isinstance(finding, dict):
            continue
        fid = str(finding.get("id") or "").strip()
        if not fid:
            continue
        disposition = str(finding.get("disposition") or "blocking")
        status = str(finding.get("status") or "open")
        if status == "closed":
            continue
        actionable = finding.get("actionable") is not False
        kind = "recommendation" if disposition == "recommendation" else "finding"
        if kind == "finding" or actionable:
            items.append({
                "source_kind": kind,
                "source_id": fid,
                "remediation_mode": str(finding.get("remediation_mode") or "targeted-remediation"),
                "failed_gate": failed_gate(finding),
            })
    for recommendation in report.get("recommendations") or []:
        if not isinstance(recommendation, dict) or recommendation.get("actionable") is False:
            continue
        rid = str(recommendation.get("id") or "").strip()
        if rid:
            items.append({
                "source_kind": "recommendation",
                "source_id": rid,
                "remediation_mode": str(recommendation.get("remediation_mode") or "targeted-remediation"),
                "failed_gate": failed_gate(recommendation),
            })
    return rejection, audited_head, items



# This is a lexical boundary, not a shell parser or an execution authority.
# Only unambiguous plain legacy commands retain their existing contract.
PLAIN_LEGACY_COMMAND = re.compile(r"[A-Za-z0-9_./:=+,@-]+(?: +[A-Za-z0-9_./:=+,@-]+)*")
IDENTITY_ASSIGNMENT = re.compile(r"(?:^| )[-A-Za-z0-9_]*(?:HEAD|SHA|COMMIT|CHECKOUT|REVISION|GIT_DIR|GIT_WORK_TREE|\bREF\b|\bREV\b)[-A-Za-z0-9_]*=", re.IGNORECASE)
SHELL_WRAPPERS = {
    "env", "sh", "bash", "dash", "zsh", "ksh", "fish", "csh", "tcsh", "ash",
    "eval", "exec", "source", "cmd", "powershell", "pwsh", "busybox", "xargs",
}


def _ambiguous_legacy_command(command: object, historical: str) -> bool:
    if not isinstance(command, str) or not PLAIN_LEGACY_COMMAND.fullmatch(command):
        return True
    # Never interpret a historical SHA as an opaque safe argument. This includes
    # case variants, abbreviated Git IDs, embedded literals and checkout paths.
    if historical.lower() in command.lower():
        return True
    if any(historical.lower().startswith(part.lower())
           for part in re.findall(r"(?<![0-9a-fA-F])[0-9a-fA-F]{4,39}(?![0-9a-fA-F])", command)):
        return True
    tokens = command.split()
    return (bool(IDENTITY_ASSIGNMENT.search(command))
            or any(token.rsplit("/", 1)[-1].lower().removesuffix(".exe") in SHELL_WRAPPERS for token in tokens)
            or any(token.split("=", 1)[0].lower() in {"-c", "-e", "--eval", "--command", "--exec"}
                   or re.fullmatch(r"-(?:[A-Za-z]*[ce][A-Za-z]*)", token) for token in tokens)
            or any(token.split("=", 1)[0].lower() in {
                "checkout", "switch", "worktree", "--git-dir", "--work-tree",
                "--checkout", "--head", "--head-sha", "--commit", "--revision", "--ref",
            } for token in tokens)
            or (any(token.rsplit("/", 1)[-1] == "git" for token in tokens) and "-C" in tokens))


def _legacy_identity_boundary(gate: dict, head: str, audited: str) -> bool:
    old = gate.get("subject_sha")
    if not isinstance(old, str) or not re.fullmatch(r"[0-9a-f]{40}", old) or old != audited:
        return True
    return old != head and _ambiguous_legacy_command(gate.get("raw_command"), old)


def _legacy_replay_boundary(gate: dict, item: dict, head: str, audited: str) -> bool:
    if _legacy_identity_boundary(gate, head, audited):
        return True
    original, replay = item.get("original_failed_gate"), item.get("revalidation")
    if not isinstance(original, dict) or not isinstance(replay, dict):
        return True
    if "execution_receipt" in replay or "execution_attestation" in replay:
        return True
    if audited == head:
        return False
    source = gate.get("raw_command")
    return any(_ambiguous_legacy_command(command, audited) or command != source
               for command in (original.get("command"), replay.get("command")))


def requires_subject_bound_validation(report: dict, ledger: dict, head: str) -> bool:
    """Apply the identical fail-closed boundary in every reader."""
    _, audited, expected = normalize_source(report)
    errors: list[str] = []
    items = ledger_index(ledger, errors)
    if errors or any(
        isinstance(item, dict) and isinstance(item.get("revalidation"), dict)
        and (item["revalidation"].get("equivalence") == "subject-bound-command-replay"
             or "execution_receipt" in item["revalidation"] or "execution_attestation" in item["revalidation"])
        for item in ledger.get("items") or []
    ):
        return True
    for row in expected:
        gate = row.get("failed_gate")
        if gate is not None:
            item = items.get((row["source_kind"], row["source_id"]), {})
            replay = item.get("revalidation") or {}
            if ("identity_binding" in gate or not isinstance(replay, dict)
                    or replay.get("equivalence") == "subject-bound-command-replay"
                    or _legacy_replay_boundary(gate, item, head, audited)):
                return True
    return False


def _command_digest(command: str) -> str:
    return hashlib.sha256(command.encode("utf-8")).hexdigest()


def bound_command(expected_gate: dict, candidate: str) -> str:
    """A declared checkout identity may replace exactly one leading environment assignment.

    Shell syntax, arbitrary arguments, quoted/escaped whitespace and extra SHA
    occurrences are deliberately unsupported. The source audit, not the candidate,
    identifies the variable's role; nothing is inferred from its name alone.
    """
    binding = expected_gate.get("identity_binding")
    original = expected_gate.get("raw_command")
    old = expected_gate.get("subject_sha")
    if (not isinstance(binding, dict) or set(binding) != {"kind", "role", "variable", "immutable_inputs"}
            or binding["kind"] != "environment-assignment" or binding["role"] != "checkout-head"
            or not isinstance(binding["immutable_inputs"], dict) or not binding["immutable_inputs"]
            or not isinstance(binding["variable"], str)
            or not re.fullmatch(r"[A-Z][A-Z0-9_]*_HEAD_SHA", binding["variable"])
            or not isinstance(original, str) or not re.fullmatch(r"[A-Za-z0-9_./:=+,@-]+(?: [A-Za-z0-9_./:=+,@-]+)+", original)
            or not isinstance(old, str) or not re.fullmatch(r"[0-9a-f]{40}", old)
            or not re.fullmatch(r"[0-9a-f]{40}", candidate) or old == candidate):
        raise ValueError("unsupported or missing explicit checkout-head command binding")
    name = binding["variable"]
    tokens = original.split(" ")
    assignments = []
    for token in tokens:
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*=.+", token):
            break
        assignments.append(token)
    slot = name + "=" + old
    if (assignments.count(slot) != 1 or sum(token.startswith(name + "=") for token in tokens) != 1
            or original.count(old) != 1 or candidate in original or len(assignments) == len(tokens)):
        raise ValueError("checkout identity must occupy exactly one leading environment assignment")
    return " ".join(name + "=" + candidate if token == slot else token for token in tokens)


def _verify_immutable_inputs(expected: dict, repository: Path, old: str, head: str) -> dict:
    fixed_inputs = expected["identity_binding"]["immutable_inputs"]
    if len(fixed_inputs) > 128:
        raise ValueError("bound replay immutable input inventory exceeds proof budget")
    for path, digest in fixed_inputs.items():
        if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
            raise ValueError("bound replay immutable input requires exact SHA-256")
        for sha in (old, head):
            raw = material_parent_blob(repository, sha, path)
            if raw is None or hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("bound replay immutable oracle/fixture input differs")
    return fixed_inputs


def _verify_bound_identity(expected: dict, head: str, report: dict | None,
                           repository: Path | None, base_sha: str | None) -> tuple[dict, dict]:
    old = expected["subject_sha"]
    identity = (report or {}).get("identity") or {}
    if (repository is None or not isinstance(base_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", base_sha)
            or (report or {}).get("status") != "rejected" or (report or {}).get("head_sha") != old
            or identity.get("head_sha") != old or identity.get("base_sha") != base_sha
            or git_run(repository, "rev-parse", "--is-shallow-repository").strip() != b"false"):
        raise ValueError("subject-bound replay requires rejected audit identity and complete trusted Git/base")
    for sha in (old, head, base_sha):
        git_run(repository, "cat-file", "-e", sha + "^{commit}")
    git_run(repository, "merge-base", "--is-ancestor", old, head)
    git_run(repository, "merge-base", "--is-ancestor", base_sha, old)
    fixed_inputs = _verify_immutable_inputs(expected, repository, old, head)
    if (not isinstance(identity.get("repository"), str)
            or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", identity["repository"])
            or type(identity.get("issue_number")) is not int or identity["issue_number"] <= 0
            or type(identity.get("pull_request_number")) is not int or identity["pull_request_number"] <= 0):
        raise ValueError("subject-bound replay requires canonical repository/issue/PR identity")
    return identity, fixed_inputs


def validate_bound_replay(item: dict, expected: dict, head: str, report: dict | None,
                          report_sha256: str | None, repository: Path | None, base_sha: str | None) -> None:
    original, replay = item["original_failed_gate"], item["revalidation"]
    command = bound_command(expected, head)
    old = expected["subject_sha"]
    identity, fixed_inputs = _verify_bound_identity(expected, head, report, repository, base_sha)
    if (original.get("command") != expected["raw_command"] or original.get("subject_sha") != old
            or replay.get("command") != command or replay.get("equivalence") != "subject-bound-command-replay"
            or replay.get("subject_sha") != head):
        raise ValueError("bound replay differs from exact source command or material identity")
    old_log = expected.get("raw_log")
    receipt = replay.get("execution_receipt")
    if (not isinstance(old_log, str) or not old_log
            or _command_digest(old_log) != expected.get("evidence_sha256")
            or type(expected.get("exit_code")) is not int or expected["exit_code"] == 0
            or not isinstance(receipt, dict)):
        raise ValueError("bound replay requires original failed raw evidence and execution receipt")
    raw_log = receipt.get("raw_log")
    header = f"CHECKOUT_HEAD_SHA={head}\nCOMMAND_SHA256={_command_digest(command)}\n"
    if (not isinstance(raw_log, str) or not raw_log.startswith(header)
            or len(raw_log) <= len(header) or len(raw_log.encode("utf-8")) > 65536):
        raise ValueError("bound replay requires bounded raw execution log with exact checkout and command header")
    expected_receipt = {
        "schema_version": 1, "rejection_id": report.get("rejection_id"),
        "source_kind": item.get("source_kind"), "source_id": item.get("source_id"),
        "repository": identity["repository"], "issue_number": identity["issue_number"],
        "pull_request_number": identity["pull_request_number"],
        "audit_report_sha256": report_sha256, "base_sha": base_sha, "immutable_inputs": fixed_inputs,
        "audited_head_sha": old, "executed_head_sha": head,
        "original_command_sha256": _command_digest(expected["raw_command"]),
        "replay_command_sha256": _command_digest(command),
        "exit_code": 0, "raw_log": raw_log, "raw_log_sha256": _command_digest(raw_log),
    }
    if (receipt != expected_receipt or type(receipt.get("exit_code")) is not int
            or replay.get("evidence_sha256") != expected_receipt["raw_log_sha256"]
            or expected_receipt["raw_log_sha256"] == expected.get("evidence_sha256")):
        raise ValueError("bound replay execution receipt is stale, unrelated or differs from raw evidence")
    # These checks establish structural consistency, not execution. No generic
    # gate executor/attestation trust anchor is admitted by the current contract.
    # Neither candidate-supplied signatures/registries nor a green receipt can
    # grant authority. Keep the rejection open until a trusted mechanism exists.
    raise ValueError("subject-bound replay requires authenticated execution; no trusted executor or attestation route is defined")


def _validate_replay_command(item: dict, expected_gate: dict, head_sha: str, label: str, errors: list[str],
                             *, preparation: bool, report: dict | None, report_sha256: str | None,
                             repository: Path | None, base_sha: str | None) -> None:
    replay = item["revalidation"]
    expected_command = expected_gate["command"]
    if "identity_binding" in expected_gate or replay.get("equivalence") == "subject-bound-command-replay":
        if preparation:
            errors.append(f"{label} subject-bound commands are not certificate postcondition preparations")
        else:
            try:
                validate_bound_replay(item, expected_gate, head_sha, report, report_sha256, repository, base_sha)
            except Exception as exc:
                errors.append(f"{label} subject-bound replay blocked: {exc}")
    else:
        if normalize_command(replay.get("command")) != expected_command:
            errors.append(f"{label} must replay the exact failed gate command")
        if replay.get("equivalence") != "exact-command-replay":
            errors.append(f"{label} gate replay equivalence must be exact-command-replay")
        audited = normalize_source(report or {})[1]
        if _legacy_replay_boundary(expected_gate, item, head_sha, audited):
            errors.append(f"{label} historical checkout or ambiguous legacy command requires explicit source identity binding and authenticated execution")


def validate_gate_replay(item: dict, expected_gate: dict, head_sha: str, label: str, errors: list[str], *, preparation: bool = False,
                         report: dict | None = None, report_sha256: str | None = None,
                         repository: Path | None = None, base_sha: str | None = None) -> None:
    if item.get("closure_kind") != "deterministic-gate-replay":
        errors.append(f"{label} deterministic failed gate requires closure_kind=deterministic-gate-replay")
        return
    original = item.get("original_failed_gate")
    replay = item.get("revalidation")
    if not isinstance(original, dict):
        errors.append(f"{label} lacks original_failed_gate")
        return
    if not isinstance(replay, dict):
        errors.append(f"{label} lacks revalidation")
        return
    expected_command = expected_gate["command"]
    if original.get("name") != expected_gate["name"]:
        errors.append(f"{label} original failed gate name differs from audit result")
    if expected_gate.get("subject_sha") and original.get("subject_sha") != expected_gate["subject_sha"]:
        errors.append(f"{label} original failed gate subject differs from audit result")
    if normalize_command(original.get("command")) != expected_command:
        errors.append(f"{label} original failed gate command differs from audit result")
    _validate_replay_command(item, expected_gate, head_sha, label, errors, preparation=preparation,
                             report=report, report_sha256=report_sha256, repository=repository, base_sha=base_sha)
    if replay.get("subject_sha") != head_sha:
        errors.append(f"{label} gate replay subject_sha differs from candidate")
    if preparation:
        if replay.get("exit_code") is not None or replay.get("evidence_sha256") is not None or replay.get("status") != "not-passed":
            errors.append(f"{label} prepared replay must retain null exit/hash and not-passed status")
    else:
        if replay.get("exit_code") != 0:
            errors.append(f"{label} gate replay must exit 0")
        if not SHA256_RE.fullmatch(str(replay.get("evidence_sha256") or "")):
            errors.append(f"{label} gate replay lacks valid evidence_sha256")
    if original.get("exit_code") == 0:
        errors.append(f"{label} original failed gate exit_code must be non-zero")
    if expected_gate.get("exit_code") is not None and original.get("exit_code") != expected_gate.get("exit_code"):
        errors.append(f"{label} original failed gate exit_code differs from audit result")
    expected_evidence = expected_gate.get("evidence_sha256") or ""
    if expected_evidence and SHA256_RE.fullmatch(expected_evidence) and original.get("evidence_sha256") != expected_evidence:
        errors.append(f"{label} original failed gate evidence hash differs from audit result")


def validate_ledger_identity(ledger: dict, report: dict, report_sha256: str, head_sha: str, plan: dict | None, errors: list[str]) -> None:
    schema_data = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    if plan is not None:
        schema_data = preparation_ledger_schema(schema_data, plan)
        errors.extend(pending_ledger_errors(ledger, plan, report_sha256, head_sha))
    schema = Draft202012Validator(schema_data)
    for error in sorted(schema.iter_errors(ledger), key=lambda item: list(item.absolute_path)):
        location = ".".join(str(part) for part in error.absolute_path) or "<root>"
        errors.append(f"audit remediation schema violation at {location}: {error.message}")
    if ledger.get("schema_version") != 1:
        errors.append("audit remediation schema_version must be 1")
    if ledger.get("contract_version") != VERSION:
        errors.append(f"audit remediation contract_version must be {VERSION}")
    if ledger.get("resolution_policy") != "all-actionable-items":
        errors.append("audit remediation resolution_policy must be all-actionable-items")
    if plan is None and ledger.get("status") != "closed":
        errors.append("audit remediation ledger is not closed")
    if ledger.get("candidate_head_sha") != head_sha:
        errors.append("audit remediation candidate_head_sha differs from candidate")

    rejection, audited_head, _ = normalize_source(report)
    source = ledger.get("source") or {}
    if rejection and source.get("rejection_id") != rejection:
        errors.append("audit remediation rejection_id differs from audit result")
    if audited_head and source.get("audited_head_sha") != audited_head:
        errors.append("audit remediation audited_head_sha differs from audit result")
    if source.get("audit_report_sha256") != report_sha256:
        errors.append("audit remediation audit_report_sha256 differs from source bytes")


def ledger_index(ledger: dict, errors: list[str]) -> dict[tuple[str, str], dict]:
    seen: dict[tuple[str, str], dict] = {}
    duplicates: list[str] = []
    for item in ledger.get("items") or []:
        if not isinstance(item, dict):
            continue
        key = (str(item.get("source_kind") or ""), str(item.get("source_id") or ""))
        if key in seen:
            duplicates.append(":".join(key))
        seen[key] = item
    if duplicates:
        errors.append("duplicate remediation items: " + ", ".join(sorted(duplicates)))
    return seen


def validate_actionable_items(expected: list[dict], seen: dict, selected: dict, head_sha: str, errors: list[str],
                              *, report: dict, report_sha256: str, repository: Path | None, base_sha: str | None) -> None:
    expected_keys = {(item["source_kind"], item["source_id"]): item for item in expected}
    missing = sorted(f"{key[0]}:{key[1]}" for key in expected_keys if key not in seen)
    if missing:
        errors.append("actionable audit items missing from remediation ledger: " + ", ".join(missing))

    for key, exp in expected_keys.items():
        item = seen.get(key)
        if not item:
            continue
        label = f"{key[0]} {key[1]}"
        mode = str(item.get("remediation_mode") or "")
        if mode not in MODES:
            errors.append(f"{label} has invalid remediation_mode")
        if exp["remediation_mode"] in MODES and mode != exp["remediation_mode"]:
            errors.append(f"{label} remediation_mode differs from audit result")
        if key not in selected and item.get("status") != "fixed":
            errors.append(f"{label} is actionable and must be fixed")
        if not item.get("evidence"):
            errors.append(f"{label} lacks closure evidence")
        if not item.get("validations"):
            errors.append(f"{label} lacks closure validations")
        if exp.get("failed_gate"):
            validate_gate_replay(item, exp["failed_gate"], head_sha, label, errors, preparation=key in selected,
                                 report=report, report_sha256=report_sha256, repository=repository, base_sha=base_sha)
    if selected and not set(selected).issubset(expected_keys):
        errors.append("preparation postconditions are absent from the original actionable audit items")


def validate_ledger(ledger: dict, report: dict, report_sha256: str, head_sha: str, *, plan: dict | None = None,
                    repository: Path | None = None, base_sha: str | None = None) -> list[str]:
    errors: list[str] = []
    selected = planned_items(plan) if plan is not None else {}
    validate_ledger_identity(ledger, report, report_sha256, head_sha, plan, errors)
    expected = normalize_source(report)[2]
    validate_actionable_items(expected, ledger_index(ledger, errors), selected, head_sha, errors,
                              report=report, report_sha256=report_sha256, repository=repository, base_sha=base_sha)
    expected_systemic = any(item["remediation_mode"] == "systemic-remediation" for item in expected)
    expected_targeted = any(item["remediation_mode"] == "targeted-remediation" for item in expected)
    expected_mode = "mixed-remediation" if expected_systemic and expected_targeted else ("systemic-remediation" if expected_systemic else "targeted-remediation")
    if expected and ledger.get("remediation_mode") != expected_mode:
        errors.append(f"audit remediation mode must be {expected_mode}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--audit-result", required=True)
    parser.add_argument("--head-sha", required=True)
    parser.add_argument("--phase", choices=("final", "preparation"), default="final")
    parser.add_argument("--postcondition-plan", type=Path)
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--base-sha")
    args = parser.parse_args()
    report_path = Path(args.audit_result)
    try:
        ledger = load(Path(args.ledger))
        report = load(report_path)
        plan = phase_plan(args.phase, args.postcondition_plan, report_path, args.repository, args.head_sha, args.base_sha)
        errors = validate_ledger(ledger, report, sha256(report_path), args.head_sha, plan=plan, repository=args.repository, base_sha=args.base_sha)
    except Exception as exc:
        print(f"BLOCK: invalid audit remediation input: {exc}")
        return 2

    if errors:
        for error in errors:
            print("BLOCK: " + error)
        return 2
    if plan is not None:
        print(f"PREPARED: {len(planned_items(plan))} source-bound certificate postconditions remain blocked; no final readiness asserted")
        return 0
    expected = normalize_source(report)[2]
    gate_count = sum(1 for item in expected if item.get("failed_gate"))
    print(f"READY: {len(expected)} actionable audit items closed on {args.head_sha}; exact_failed_gate_replays={gate_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
