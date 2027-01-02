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


def test_exact_failed_gate_replay_closes_remediation() -> None:
    proc = run_case("npm run format:check")
    assert proc.returncode == 0, proc.stdout + proc.stderr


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
