from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "validate_audit_remediation.py"


def write(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")


def audit(head: str) -> dict:
    return {
        "rejection_id": "audit-rejection:synthetic-gate-001",
        "head_sha": head,
        "findings": [{
            "id": "F-GATE-001",
            "remediation_mode": "targeted-remediation",
            "failed_gate": {
                "name": "format-check",
                "command": "npm run format:check",
                "deterministic": True,
                "subject_sha": head,
                "observed_exit_code": 1,
                "evidence_sha256": "a" * 64,
            },
        }],
        "recommendations": [],
    }


def ledger(report_path: Path, old_head: str, new_head: str, replay_command: str) -> dict:
    return {
        "schema_version": 1,
        "contract_version": "2026-08-20.3",
        "resolution_policy": "all-actionable-items",
        "source": {
            "rejection_id": "audit-rejection:synthetic-gate-001",
            "audit_report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
            "audited_head_sha": old_head,
        },
        "candidate_head_sha": new_head,
        "remediation_mode": "targeted-remediation",
        "items": [{
            "source_kind": "finding",
            "source_id": "F-GATE-001",
            "remediation_mode": "targeted-remediation",
            "status": "fixed",
            "closure_kind": "deterministic-gate-replay",
            "changed_files": ["src/example.ts"],
            "evidence": ["evidence/remediation.log"],
            "validations": [replay_command],
            "original_failed_gate": {
                "name": "format-check",
                "command": "npm run format:check",
                "subject_sha": old_head,
                "exit_code": 1,
                "evidence_sha256": "a" * 64,
            },
            "revalidation": {
                "command": replay_command,
                "subject_sha": new_head,
                "exit_code": 0,
                "evidence_sha256": "b" * 64,
                "equivalence": "exact-command-replay",
            },
        }],
        "status": "closed",
    }


def run_case(replay_command: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        old_head = "1" * 40
        new_head = "2" * 40
        report = base / "audit.json"
        write(report, audit(old_head))
        remediation = base / "remediation.json"
        write(remediation, ledger(report, old_head, new_head, replay_command))
        return subprocess.run([sys.executable, str(SCRIPT), "--ledger", str(remediation), "--audit-result", str(report), "--head-sha", new_head], check=False, capture_output=True, text=True)


def test_exact_failed_gate_replay_without_authenticated_execution_cannot_close_remediation() -> None:
    proc = run_case("npm run format:check")
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "no trusted execution proof" in proc.stdout
    assert "READY:" not in proc.stdout


def test_substitute_check_cannot_close_failed_gate() -> None:
    proc = run_case("node --check src/example.ts")
    assert proc.returncode == 2
    assert "must replay the exact failed gate command" in proc.stdout


def subject_case(tmp_path: Path):
    """Run the same real gate RED/GREEN on distinct authenticated synthetic Git objects."""
    import os

    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

    git("init", "-q")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    oracle = repo / "oracle.txt"
    oracle.write_text("the fixture remains invariant")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    gate = repo / "gate.py"
    prefix = (
        "import os, subprocess, sys\n"
        "from pathlib import Path\n"
        "head = subprocess.check_output(['git','rev-parse','HEAD'], text=True).strip()\n"
        "if head != os.environ['FIXTURE_HEAD_SHA']:\n"
        "    print('unbound checkout'); sys.exit(1)\n"
        "assert Path('oracle.txt').read_text() == 'the fixture remains invariant'\n"
        "assert sys.argv[1:] == ['--strict']\n"
    )
    gate.write_text(prefix + "print('rejected by gate'); sys.exit(1)\n")
    git("add", ".")
    git("commit", "-qm", "historical broken material")
    old = git("rev-parse", "HEAD")

    def run(actual_sha):
        return subprocess.run([sys.executable, "gate.py", "--strict"], cwd=repo,
                              env={**os.environ, "FIXTURE_HEAD_SHA": actual_sha},
                              text=True, capture_output=True, check=False)

    red = run(old)
    assert (red.returncode, red.stdout) == (1, "rejected by gate\n")
    gate.write_text(prefix + "print('passed by gate'); sys.exit(0)\n")
    git("add", ".")
    git("commit", "-qm", "corrected material")
    new = git("rev-parse", "HEAD")
    stale = run(old)
    good = run(new)
    assert (stale.returncode, stale.stdout) == (1, "unbound checkout\n")
    assert (good.returncode, good.stdout) == (0, "passed by gate\n")
    def digest(value):
        return hashlib.sha256(value.encode()).hexdigest()
    original_command = f"FIXTURE_HEAD_SHA={old} {sys.executable} gate.py --strict"
    replay_command = f"FIXTURE_HEAD_SHA={new} {sys.executable} gate.py --strict"
    captured = f"CHECKOUT_HEAD_SHA={git('rev-parse', 'HEAD')}\nCOMMAND_SHA256={digest(replay_command)}\n{good.stdout}"
    source = audit(old)
    fixed = {"oracle.txt": hashlib.sha256(oracle.read_bytes()).hexdigest()}
    source.update(status="rejected", identity={"repository": "owner/repo", "issue_number": 5,
                  "pull_request_number": 7, "head_sha": old, "base_sha": base})
    source_gate = source["findings"][0]["failed_gate"]
    source_gate.update(command=original_command, evidence_sha256=digest(red.stdout),
                       raw_log=red.stdout, identity_binding={"kind": "environment-assignment",
                       "role": "checkout-head", "variable": "FIXTURE_HEAD_SHA", "immutable_inputs": fixed})
    report = tmp_path / "audit.json"
    write(report, source)
    packet = ledger(report, old, new, replay_command)
    entry = packet["items"][0]
    entry["original_failed_gate"].update(command=original_command, evidence_sha256=digest(red.stdout))
    entry["revalidation"].update(equivalence="subject-bound-command-replay",
        evidence_sha256=digest(captured), execution_receipt={
            "schema_version": 1, "rejection_id": source["rejection_id"], "source_kind": "finding",
            "source_id": source["findings"][0]["id"], "repository": "owner/repo", "issue_number": 5,
            "pull_request_number": 7, "audit_report_sha256": packet["source"]["audit_report_sha256"],
            "base_sha": base, "audited_head_sha": old, "executed_head_sha": new, "immutable_inputs": fixed,
            "original_command_sha256": digest(original_command), "replay_command_sha256": digest(replay_command),
            "exit_code": 0, "raw_log": captured, "raw_log_sha256": digest(captured)})
    return repo, base, old, new, source, report, packet


def validate_subject_case(case):
    repo, base, _old, new, source, report, packet = case
    write(report, source)
    packet["source"]["audit_report_sha256"] = hashlib.sha256(report.read_bytes()).hexdigest()
    packet["items"][0]["revalidation"]["execution_receipt"]["audit_report_sha256"] = packet["source"]["audit_report_sha256"]
    remediation = report.parent / "remediation.json"
    write(remediation, packet)
    return subprocess.run([sys.executable, str(SCRIPT), "--ledger", str(remediation), "--audit-result", str(report),
                           "--head-sha", new, "--repository", str(repo), "--base-sha", base],
                          check=False, capture_output=True, text=True)


def test_subject_bound_command_red_green_and_stale_checkout_never_self_certifies(tmp_path):
    # The fixture really executes RED, stale-checkout RED and corrected GREEN.
    # However, a candidate-authored receipt of that execution is not proof.
    case = subject_case(tmp_path)
    proc = validate_subject_case(case)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "no trusted executor or attestation route" in proc.stdout
    assert "READY:" not in proc.stdout


@pytest.mark.parametrize("mutation", [
    "unknown-slot", "binding-missing", "not-checkout", "extra-sha", "flag", "path", "second-variable",
    "old-literal", "stale-subject", "wrong-command-digest", "wrong-log-digest", "wrong-rejection",
    "wrong-target", "nonzero", "oracle-digest", "raw-old-log", "stale-log", "shallowness", "wrong-base", "log-header",
])
def test_subject_bound_replay_does_not_accept_semantic_or_identity_changes(tmp_path, mutation):
    repo, _base, old, new, source, _report, packet = case = subject_case(tmp_path)
    gate = source["findings"][0]["failed_gate"]
    replay = packet["items"][0]["revalidation"]
    receipt = replay["execution_receipt"]
    if mutation == "unknown-slot":
        gate["identity_binding"]["variable"] = "OTHER_HEAD_SHA"
    elif mutation == "binding-missing":
        gate.pop("identity_binding")
    elif mutation == "not-checkout":
        gate["identity_binding"]["role"] = "fixture-selector"
    elif mutation == "extra-sha":
        gate["command"] += " " + old
    elif mutation == "flag":
        replay["command"] = replay["command"].replace("--strict", "--skip")
    elif mutation == "path":
        replay["command"] = replay["command"].replace("gate.py", "other.py")
    elif mutation == "second-variable":
        replay["command"] = "OTHER_FLAG=1 " + replay["command"]
    elif mutation == "old-literal":
        replay["command"] = gate["command"]
        replay["equivalence"] = "exact-command-replay"
    elif mutation == "stale-subject":
        receipt["executed_head_sha"] = old
    elif mutation == "wrong-command-digest":
        receipt["replay_command_sha256"] = "f" * 64
    elif mutation == "wrong-log-digest":
        replay["evidence_sha256"] = "f" * 64
    elif mutation == "wrong-rejection":
        receipt["rejection_id"] = "audit-rejection:other-0001"
    elif mutation == "wrong-target":
        receipt["pull_request_number"] = 99
    elif mutation == "nonzero":
        replay["exit_code"] = 1
    elif mutation == "oracle-digest":
        gate["identity_binding"]["immutable_inputs"] = {"oracle.txt": "f" * 64}
    elif mutation == "raw-old-log":
        gate["raw_log"] = "rewritten"
    elif mutation == "stale-log":
        replay["evidence_sha256"] = receipt["raw_log_sha256"] = gate["evidence_sha256"]
        receipt["raw_log"] = gate["raw_log"]
    elif mutation == "log-header":
        receipt["raw_log"] = receipt["raw_log"].replace(new, old)
        replay["evidence_sha256"] = receipt["raw_log_sha256"] = hashlib.sha256(receipt["raw_log"].encode()).hexdigest()
    elif mutation == "shallowness":
        (repo / ".git/shallow").write_text(old + "\n")
    elif mutation == "wrong-base":
        source["identity"]["base_sha"] = new
    proc = validate_subject_case(case)
    assert proc.returncode == 2, proc.stdout + proc.stderr


def test_legacy_literal_checkout_sha_without_source_binding_is_not_exact_replay(tmp_path):
    case = subject_case(tmp_path)
    source, packet = case[4], case[6]
    gate = source["findings"][0]["failed_gate"]
    gate.pop("identity_binding")
    replay = packet["items"][0]["revalidation"]
    replay.update(command=gate["command"], equivalence="exact-command-replay")
    proc = validate_subject_case(case)
    assert proc.returncode == 2
    assert "requires explicit source identity binding" in proc.stdout


def test_new_git_material_with_changed_oracle_is_rejected_even_with_fresh_receipt(tmp_path):
    repo, base, old, previous, source, report, packet = subject_case(tmp_path)
    (repo / "oracle.txt").write_text("changed oracle")
    subprocess.run(["git", "-C", str(repo), "add", "oracle.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "change oracle"], check=True)
    current = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    packet["candidate_head_sha"] = current
    replay = packet["items"][0]["revalidation"]
    replay["subject_sha"] = current
    replay["command"] = replay["command"].replace(previous, current)
    receipt = replay["execution_receipt"]
    receipt["executed_head_sha"] = current
    receipt["replay_command_sha256"] = hashlib.sha256(replay["command"].encode()).hexdigest()
    receipt["raw_log"] = f"CHECKOUT_HEAD_SHA={current}\nCOMMAND_SHA256={receipt['replay_command_sha256']}\npassed by gate\n"
    replay["evidence_sha256"] = receipt["raw_log_sha256"] = hashlib.sha256(receipt["raw_log"].encode()).hexdigest()
    proc = validate_subject_case((repo, base, old, current, source, report, packet))
    assert proc.returncode == 2
    assert "immutable oracle/fixture input differs" in proc.stdout

def test_forged_green_receipt_does_not_close_real_red_gate(tmp_path):
    import os

    repo, base, old, previous, source, report, packet = subject_case(tmp_path)
    subprocess.run(["git", "-C", str(repo), "checkout", old, "--", "gate.py"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "restore rejected gate"], check=True)
    current = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    packet["candidate_head_sha"] = current
    replay = packet["items"][0]["revalidation"]
    replay["subject_sha"] = current
    replay["command"] = replay["command"].replace(previous, current)
    receipt = replay["execution_receipt"]
    receipt["executed_head_sha"] = current
    receipt["replay_command_sha256"] = hashlib.sha256(replay["command"].encode()).hexdigest()
    receipt["raw_log"] = f"CHECKOUT_HEAD_SHA={current}\nCOMMAND_SHA256={receipt['replay_command_sha256']}\npassed by gate\n"
    replay["evidence_sha256"] = receipt["raw_log_sha256"] = hashlib.sha256(receipt["raw_log"].encode()).hexdigest()
    real = subprocess.run([sys.executable, "gate.py", "--strict"], cwd=repo,
                          env={**os.environ, "FIXTURE_HEAD_SHA": current}, capture_output=True, text=True, check=False)
    assert (real.returncode, real.stdout) == (1, "rejected by gate\n")
    proc = validate_subject_case((repo, base, old, current, source, report, packet))
    assert proc.returncode == 2
    assert "no trusted executor or attestation route" in proc.stdout
    assert "READY:" not in proc.stdout


def test_candidate_signed_receipt_and_forged_registry_cannot_create_executor_authority(tmp_path):
    import base64

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    case = subject_case(tmp_path)
    replay = case[6]["items"][0]["revalidation"]
    key = Ed25519PrivateKey.generate()  # Synthetic attacker key only, never a real trust anchor.
    public = key.public_key().public_bytes(serialization.Encoding.PEM,
                                           serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    payload = json.dumps(replay["execution_receipt"], sort_keys=True, separators=(",", ":")).encode()
    signature = key.sign(payload)
    key.public_key().verify(signature, payload)  # The forgery is mathematically valid under its own key.
    replay["execution_attestation"] = {"signature": {"algorithm": "ed25519", "key_id": "candidate-test-key",
                                       "signed_payload_sha256": hashlib.sha256(payload).hexdigest(),
                                       "value_base64": base64.b64encode(signature).decode()}}
    forged = {"key_id": "candidate-test-key", "name": "Candidate synthetic", "enabled": True,
              "repositories": ["owner/repo"], "public_key_pem": public,
              "public_key_sha256": hashlib.sha256(public.encode()).hexdigest()}
    case[6]["trusted_replay_registry"] = {"schema_version": 1, "auditors": [forged, forged]}
    proc = validate_subject_case(case)
    assert proc.returncode == 2
    assert "no trusted executor or attestation route" in proc.stdout
    assert "READY:" not in proc.stdout


@pytest.mark.parametrize("variant", [
    "HEAD_SHA={old} python gate.py", "HEAD_SHA='{old}' python gate.py",
    'HEAD_SHA="{old}" python gate.py', "HEAD_SHA={left}''{right} python gate.py",
    'HEAD_SHA={left}"{right}" python gate.py', "HEAD_SHA={left}\\{right} python gate.py",
    "HEAD_SHA={left}\\\n{right} python gate.py", "HEAD_SHA={old}\tpython gate.py",
    "HEAD_SHA={old}\npython gate.py", "HEAD_SHA={old}\u00a0python gate.py",
    "HEAD_SHA={upper} python gate.py", "HEAD_SHA={short} python gate.py",
    "GIT_COMMIT={old} python gate.py", "FOO={short} python gate.py",
    "FOO={old} HEAD_SHA=$FOO python gate.py", "HEAD_SHA=$(git rev-parse HEAD) python gate.py",
    "HEAD_SHA=`git rev-parse HEAD` python gate.py", "env HEAD_SHA={old} python gate.py",
    "sh -c 'HEAD_SHA={old} python gate.py'", "python gate.py --head-sha={old}",
    "python gate.py --checkout /tmp/{old}/worktree", "python gate.py --checkout /tmp/other",
    "git -C /tmp/other status", "GIT_DIR=/tmp/other python gate.py",
    "python gate.py --work-tree=/tmp/other", "python gate.py --head-sha=main",
    "head_sha=main python gate.py", "python -c print", "npm run test;true",
    "npm run 'format:check'", "npm run format:check\n", "npm\trun format:check",
    "npm\u00a0run format:check", "npm run format:check #comment",
    "npm run format:check > log", "npm run format:check && true",
])
@pytest.mark.parametrize("receipt", [False, True])
def test_legacy_cross_head_ambiguous_commands_block_all_reader_boundaries(tmp_path, variant, receipt):
    from validate_audit_remediation import requires_subject_bound_validation, validate_ledger

    old, new = "abcdef0123456789" * 2 + "abcdef01", "2" * 40
    source_path = tmp_path / "audit.json"
    source = audit(old)
    command = variant.format(old=old, left=old[:20], right=old[20:], upper=old.upper(), short=old[:7])
    source["findings"][0]["failed_gate"]["command"] = command
    write(source_path, source)
    packet = ledger(source_path, old, new, command)
    item = packet["items"][0]
    item["original_failed_gate"]["command"] = command
    if receipt:
        item["revalidation"]["execution_receipt"] = {"exit_code": 0, "executed_head_sha": new}
    # Diagnostic selector remains conservative; all authorizing readers now
    # validate the whole ledger in the canonical finalization path.
    assert requires_subject_bound_validation(source, packet, new)
    errors = validate_ledger(packet, source, packet["source"]["audit_report_sha256"], new)
    assert any("requires explicit source identity binding and authenticated execution" in e for e in errors)


@pytest.mark.parametrize("mutation", [
    "original-newline", "replay-tab", "replay-unicode", "replay-extra-space",
    "replay-changed-command", "legacy-receipt", "legacy-attestation", "missing-subject",
    "wrong-subject", "contradictory-audit-head", "source-blank", "source-non-string",
])
def test_legacy_boundary_checks_source_and_both_commands_not_normalized_equivalence(tmp_path, mutation):
    from validate_audit_remediation import requires_subject_bound_validation, validate_ledger

    old, new = "a" * 40, "b" * 40
    source_path = tmp_path / "audit.json"
    source = audit(old)
    write(source_path, source)
    command = "npm run format:check"
    packet = ledger(source_path, old, new, command)
    gate = source["findings"][0]["failed_gate"]
    item = packet["items"][0]
    replay = item["revalidation"]
    if mutation == "original-newline":
        item["original_failed_gate"]["command"] = command.replace(" ", "\n", 1)
    elif mutation == "replay-tab":
        replay["command"] = command.replace(" ", "\t", 1)
    elif mutation == "replay-unicode":
        replay["command"] = command.replace(" ", "\u00a0", 1)
    elif mutation == "replay-extra-space":
        replay["command"] = command.replace(" ", "  ", 1)
    elif mutation == "replay-changed-command":
        replay["command"] = "npm run format:fix"
    elif mutation == "legacy-receipt":
        replay["execution_receipt"] = {}
    elif mutation == "legacy-attestation":
        replay["execution_attestation"] = {}
    elif mutation == "missing-subject":
        gate.pop("subject_sha")
    elif mutation == "wrong-subject":
        gate["subject_sha"] = new
        item["original_failed_gate"]["subject_sha"] = new
    elif mutation == "contradictory-audit-head":
        source["identity"] = {"head_sha": new}
    elif mutation == "source-blank":
        gate["command"] = ""
    elif mutation == "source-non-string":
        gate["command"] = ["npm", "run", "format:check"]
    write(source_path, source)
    packet["source"]["audit_report_sha256"] = hashlib.sha256(source_path.read_bytes()).hexdigest()
    assert requires_subject_bound_validation(source, packet, new)
    assert validate_ledger(packet, source, packet["source"]["audit_report_sha256"], new)


def test_plain_legacy_and_canonical_postcondition_text_alone_never_grant_authority(tmp_path):
    from validate_audit_remediation import requires_subject_bound_validation, validate_ledger

    old, new = "a" * 40, "b" * 40
    source_path = tmp_path / "audit.json"
    for command in ("npm run format:check", "/usr/bin/python /review/entregar-issue/scripts/require_actions_handoff_certificate.py --evidence-dir /review/evidence --event /review/event.json --base-ref develop"):
        source = audit(old)
        source["findings"][0]["failed_gate"]["command"] = command
        write(source_path, source)
        packet = ledger(source_path, old, new, command)
        packet["items"][0]["original_failed_gate"]["command"] = command
        assert requires_subject_bound_validation(source, packet, new)
        assert any("no trusted execution proof" in error
                   for error in validate_ledger(packet, source, packet["source"]["audit_report_sha256"], new))


@pytest.mark.parametrize("literal", [
    "{old}", "'{old}'", '"{old}"', "{left}''{right}", '{left}"{right}"',
    "{left}\\{right}", "{left}\\\n{right}",
])
def test_real_shell_equivalent_historical_assignments_never_claim_green(tmp_path, literal):
    from validate_audit_remediation import requires_subject_bound_validation, validate_ledger

    repo, _base, old, new, source, source_path, packet = subject_case(tmp_path)
    gate = source["findings"][0]["failed_gate"]
    gate.pop("identity_binding")
    command = gate["command"].replace(old, literal.format(old=old, left=old[:20], right=old[20:]))
    # Only fixed synthetic shell templates are executed here, never source JSON.
    for sha, expected in ((old, "rejected by gate"), (new, "unbound checkout")):
        subprocess.run(["git", "checkout", "-q", sha], cwd=repo, check=True)
        real = subprocess.run(["/bin/sh", "-c", command], cwd=repo, text=True, capture_output=True, check=False)
        assert (real.returncode, real.stdout.strip()) == (1, expected)
    gate["command"] = command
    item = packet["items"][0]
    item["original_failed_gate"]["command"] = command
    item["revalidation"].pop("execution_receipt")
    item["revalidation"].update(command=command, equivalence="exact-command-replay")
    write(source_path, source)
    packet["source"]["audit_report_sha256"] = hashlib.sha256(source_path.read_bytes()).hexdigest()
    assert requires_subject_bound_validation(source, packet, new)
    assert validate_ledger(packet, source, packet["source"]["audit_report_sha256"], new)


@pytest.mark.parametrize("command", [
    "FIXTURE_REF=refs/tags/rejected python3 check.py",
    "git diff --quiet refs/tags/baseline refs/tags/rejected -- data",
    "git diff --quiet refs/heads/baseline refs/heads/rejected -- data",
    "git diff --quiet baseline HEAD~1 -- data", "python3 helper.py",
    "SHARD=1 python3 helper.py", "python3 helper.py --fixture archived",
    "python3 helper.py --strict", "npm run format:check",
])
@pytest.mark.parametrize("receipt", [False, True])
def test_gate_provenance_never_inferred_from_command_spelling(tmp_path, command, receipt):
    from validate_audit_remediation import requires_subject_bound_validation, validate_ledger

    old, new = "a" * 40, "b" * 40
    source = audit(old)
    source["findings"][0]["failed_gate"]["command"] = command
    path = tmp_path / "audit.json"
    write(path, source)
    packet = ledger(path, old, new, command)
    item = packet["items"][0]
    item["original_failed_gate"]["command"] = command
    # A candidate's perfectly matching identity or explicit "verified" keys
    # cannot transform its synthetic self-report into an execution authority.
    item["revalidation"]["verified"] = True
    packet["authenticated_postconditions"] = [["finding", "F-GATE-001"]]
    if receipt:
        item["revalidation"]["execution_receipt"] = {
            "command": command, "subject_sha": new, "exit_code": 0, "evidence_sha256": "b" * 64}
    assert requires_subject_bound_validation(source, packet, new)
    errors = validate_ledger(packet, source, packet["source"]["audit_report_sha256"], new)
    assert any("no trusted execution proof" in error for error in errors)


def test_public_ledger_api_and_cli_cannot_accept_verified_keys(tmp_path):
    from validate_audit_remediation import validate_ledger

    old, new = "a" * 40, "b" * 40
    source = audit(old)
    path = tmp_path / "audit.json"
    write(path, source)
    packet = ledger(path, old, new, "npm run format:check")
    with pytest.raises(TypeError):
        validate_ledger(packet, source, packet["source"]["audit_report_sha256"], new,
                        authenticated_postconditions=frozenset({("finding", "F-GATE-001")}))
    path_ledger = tmp_path / "ledger.json"
    write(path_ledger, packet)
    proc = subprocess.run([sys.executable, str(SCRIPT), "--ledger", str(path_ledger),
                           "--audit-result", str(path), "--head-sha", new,
                           "--authenticated-postconditions", "finding:F-GATE-001"],
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 2 and "unrecognized arguments" in proc.stderr


def test_real_opaque_helper_and_actual_green_do_not_self_authenticate(tmp_path):
    import os

    from validate_audit_remediation import validate_ledger

    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*argv):
        return subprocess.check_output(["git", "-C", str(repo), *argv], text=True).strip()

    git("init", "-q")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    # Fixed synthetic script deliberately selects a stale Git object without
    # putting a ref, SHA, or env assignment in the public command text.
    (repo / "helper.py").write_text(
        "import os, subprocess, sys\n"
        "ref = os.environ.get('FIXTURE_REF', 'refs/tags/rejected')\n"
        "sys.exit(subprocess.run(['git','diff','--quiet','refs/tags/baseline',ref,'--','data']).returncode)\n")
    for label, value in (("baseline", "ok"), ("rejected", "bad"), ("fixed", "ok")):
        (repo / "data").write_text(value)
        git("add", ".")
        git("commit", "-qm", label)
        git("tag", label)
    old, new = git("rev-parse", "rejected"), git("rev-parse", "fixed")
    cmd = f"{sys.executable} helper.py"
    git("checkout", "-q", old)
    for sha in (old, new):
        git("checkout", "-q", sha)
        red = subprocess.run([sys.executable, "helper.py"], cwd=repo, env={"PATH": os.environ["PATH"]}, check=False)
        # The isolated fixture's Git binary needs PATH, but its fixture selector
        # must not inherit from the caller environment.
        if red.returncode != 1:
            pytest.fail(f"expected literal stale fixture RED, got {red.returncode}")
    source = audit(old)
    source["findings"][0]["failed_gate"]["command"] = cmd
    path = tmp_path / "audit.json"
    write(path, source)
    packet = ledger(path, old, new, cmd)
    packet["items"][0]["original_failed_gate"]["command"] = cmd
    green = subprocess.run([sys.executable, "helper.py"], cwd=repo,
                           env={"PATH": os.environ["PATH"], "FIXTURE_REF": "HEAD"}, check=False)
    assert green.returncode == 0
    # Even a real green run with environmental selection is not authenticated
    # within this receipt and cannot replace the historical literal semantics.
    assert any("no trusted execution proof" in error for error in
               validate_ledger(packet, source, packet["source"]["audit_report_sha256"], new))


def test_behavioral_remediation_without_deterministic_source_retains_contract(tmp_path):
    from validate_audit_remediation import validate_ledger

    old, new = "a" * 40, "b" * 40
    source = audit(old)
    source["findings"][0].pop("failed_gate")
    path = tmp_path / "audit.json"
    write(path, source)
    packet = ledger(path, old, new, "npm run format:check")
    item = packet["items"][0]
    item["closure_kind"] = "behavioral-fix"
    item.pop("original_failed_gate")
    item.pop("revalidation")
    assert not validate_ledger(packet, source, packet["source"]["audit_report_sha256"], new)


@pytest.mark.parametrize("malformed", [{}, {"deterministic": False}, {"deterministic": 1}, "command"])
def test_invalid_failed_gate_cannot_be_downgraded_to_behavioral_fix(tmp_path, malformed):
    from validate_audit_remediation import validate_ledger

    old, new = "a" * 40, "b" * 40
    source = audit(old)
    source["findings"][0]["failed_gate"] = malformed
    path = tmp_path / "audit.json"
    write(path, source)
    packet = ledger(path, old, new, "npm run format:check")
    item = packet["items"][0]
    item["closure_kind"] = "behavioral-fix"
    item.pop("original_failed_gate")
    item.pop("revalidation")
    with pytest.raises(ValueError, match="cannot be downgraded"):
        validate_ledger(packet, source, packet["source"]["audit_report_sha256"], new)


@pytest.mark.parametrize("members", [
    '"failed_gate":{"deterministic":true},"failed_gate":null',
    '"failed_gate":null,"failed_gate":{"deterministic":true}',
    '"failed_gate":{"deterministic":true},"failed_\\u0067ate":null',
    '"failed_gate":{"nested":{"a":1,"a":2}}',
    '"failed_gate":{"deterministic":true,"deterministic":false}',
])
@pytest.mark.parametrize("transport", ["plain", "sharded"])
def test_duplicate_source_members_fail_before_normalization_in_all_transports(tmp_path, members, transport):
    import base64
    import gzip

    from audit_artifact_io import artifact_metadata, load_json_artifact

    old, new = "a" * 40, "b" * 40
    source = tmp_path / "audit.json"
    raw = (f'{{"rejection_id":"audit-rejection:synthetic-gate-001","head_sha":"{old}",'
           f'"findings":[{{"id":"F-GATE-001","remediation_mode":"targeted-remediation",{members}}}]}}').encode()
    if transport == "plain":
        source.write_bytes(raw)
    else:
        encoded = base64.b64encode(gzip.compress(raw, mtime=0))
        part = tmp_path / "part.b64"
        part.write_bytes(encoded)
        source.write_text(json.dumps({"schema_version": 2, "artifact_format": "base64-shards-v1",
            "compression": "gzip", "encoded_size": len(encoded), "decoded_size": len(raw),
            "encoded_sha256": hashlib.sha256(encoded).hexdigest(), "decoded_sha256": hashlib.sha256(raw).hexdigest(),
            "parts": [{"path": part.name, "size": len(encoded), "sha256": hashlib.sha256(encoded).hexdigest()}]}))
    before = source.read_bytes()
    for read in (load_json_artifact, artifact_metadata):
        with pytest.raises(ValueError, match="duplicate JSON object key"):
            read(source)
    packet = ledger(source, old, new, "echo synthetic")
    item = packet["items"][0]
    item["closure_kind"] = "behavioral-fix"
    item.pop("original_failed_gate")
    item.pop("revalidation")
    path = tmp_path / "ledger.json"
    write(path, packet)
    proc = subprocess.run([sys.executable, str(SCRIPT), "--ledger", str(path),
                           "--audit-result", str(source), "--head-sha", new],
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 2 and "duplicate JSON object key" in proc.stdout and "READY:" not in proc.stdout
    assert source.read_bytes() == before


def test_duplicate_transport_manifest_and_ledger_are_not_normalized(tmp_path):
    from audit_artifact_io import artifact_metadata, load_json_artifact, pack_json_artifact

    path = tmp_path / "audit.json"
    path.write_text('{"nested":{"id":1,"id":2}}')
    raw = path.read_bytes()
    with pytest.raises(ValueError, match="duplicate JSON object key"):
        pack_json_artifact(path, force=True)
    assert path.read_bytes() == raw
    path.write_text('{"artifact_format":"base64-shards-v1","artifact_format":"plain-json"}')
    for reader in (artifact_metadata, load_json_artifact):
        with pytest.raises(ValueError, match="duplicate JSON object key"):
            reader(path)
    path.write_text('{"artifact_format":"plain-json","artifact_format":"base64-shards-v1"}')
    with pytest.raises(ValueError, match="duplicate JSON object key"):
        load_json_artifact(path)
