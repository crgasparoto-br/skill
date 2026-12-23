import json
import subprocess
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]


def test_validate_subskill_result(tmp_path):
    result = tmp_path / "result.json"
    result.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "contract_version": "2026-08-20.3",
                "skill": "documentacao-repositorio",
                "mode": "implementation",
                "status": "passed",
                "findings": [],
                "validations": [],
                "artifacts": [],
                "changed_files": [],
                "limitations": [],
                "requires_refreeze": False,
                "input_fingerprint": "a" * 64,
                "reused": False,
            }
        )
    )
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "validate_subskill_result.py"), str(result)],
        check=True,
        capture_output=True,
        text=True,
    )
    assert completed.stdout.strip() == "valid"

def test_controller_audit_schema_matches_subskill():
    schema = json.loads((ROOT / "schemas" / "subskill-result.schema.json").read_text())
    disposition = schema["allOf"][0]["then"]["properties"]["data"]["properties"]["controller_disposition"]["enum"]
    assert disposition == ["internally-approved", "remediation-required"]
    assert schema["properties"]["contract_version"]["const"] == "2026-08-20.3"


def test_reused_subskill_result_checks_source_hash(tmp_path):
    import hashlib

    prior = tmp_path / "prior.json"
    prior.write_text(json.dumps({"status": "passed", "evidence": "stable"}))
    fingerprint = "a" * 64
    result = tmp_path / "result.json"
    payload = {
        "schema_version": 1,
        "contract_version": "2026-08-20.3",
        "skill": "design-interface",
        "mode": "internal-verification",
        "status": "passed",
        "findings": [],
        "validations": [],
        "artifacts": [],
        "changed_files": [],
        "limitations": [],
        "requires_refreeze": False,
        "input_fingerprint": fingerprint,
        "reused": True,
        "reuse_source": {
            "result_path": "prior.json",
            "sha256": hashlib.sha256(prior.read_bytes()).hexdigest(),
            "input_fingerprint": fingerprint,
        },
    }
    result.write_text(json.dumps(payload))
    valid = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "validate_subskill_result.py"), str(result)],
        check=False, capture_output=True,
        text=True,
    )
    assert valid.returncode == 0, valid.stdout + valid.stderr

    payload["reuse_source"]["sha256"] = "b" * 64
    result.write_text(json.dumps(payload))
    invalid = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "validate_subskill_result.py"), str(result)],
        check=False, capture_output=True,
        text=True,
    )
    assert invalid.returncode != 0
    assert "does not match" in invalid.stdout


def test_noop_status_requires_skip_reason_and_contract_mismatch_is_supported(tmp_path):
    result = tmp_path / "result.json"
    payload = {
        "schema_version": 1,
        "contract_version": "2026-08-20.3",
        "skill": "documentacao-repositorio",
        "mode": "implementation",
        "status": "contract-mismatch",
        "findings": [],
        "validations": [],
        "artifacts": [],
        "changed_files": [],
        "limitations": [],
        "requires_refreeze": False,
        "input_fingerprint": "a" * 64,
        "reused": False,
    }
    result.write_text(json.dumps(payload))
    invalid = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "validate_subskill_result.py"), str(result)],
        check=False, capture_output=True,
        text=True,
    )
    assert invalid.returncode != 0
    assert "skip_reason" in invalid.stdout

    payload["skip_reason"] = "received contract version is not supported"
    result.write_text(json.dumps(payload))
    valid = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "validate_subskill_result.py"), str(result)],
        check=False, capture_output=True,
        text=True,
    )
    assert valid.returncode == 0, valid.stdout + valid.stderr


def test_new_results_must_declare_fingerprint_and_reuse_state(tmp_path):
    result = tmp_path / "result.json"
    payload = {
        "schema_version": 1,
        "contract_version": "2026-08-20.3",
        "skill": "documentacao-repositorio",
        "mode": "orchestrated",
        "status": "passed",
        "findings": [],
        "validations": [],
        "artifacts": [],
        "changed_files": [],
        "limitations": [],
        "requires_refreeze": False,
    }
    result.write_text(json.dumps(payload))
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "validate_subskill_result.py"), str(result)],
        check=False, capture_output=True,
        text=True,
    )
    assert completed.returncode != 0
    assert "input_fingerprint" in completed.stdout
    assert "reused" in completed.stdout

_VALID_HINTS = {
    "material_write": True,
    "invalidate_stages": ["hygiene"],
    "code_growth_recheck": True,
}


def _writer_hints(**changes):
    return {**_VALID_HINTS, **changes}


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        pytest.param({"skill": "fluxos-conversacionais", "changed_files": ["src/flow.py"],
                      "controller_hints": _writer_hints(resume_from="hygiene")}, True, id="code-write"),
        pytest.param({"changed_files": ["README.md"], "controller_hints": _writer_hints(
            code_growth_recheck=False, resume_from=None, reason="documentação")}, True, id="document-write"),
        pytest.param({"changed_files": ["src/flow.py"], "controller_hints": _writer_hints(
            invalidate_stages=[])}, True, id="without-optionals"),
        pytest.param({"changed_files": ["src/flow.py"], "controller_hints": _writer_hints(
            resume_from="", reason=" ")}, True, id="optional-string-schema"),
        pytest.param({"skill": "revisar-issue", "mode": "read-only", "changed_files": []}, True,
                     id="review-readonly"),
        pytest.param({"skill": "revisar-issue", "mode": "read-only", "changed_files": [],
                      "controller_hints": _writer_hints(material_write=False, invalidate_stages=[],
                                                        code_growth_recheck=False)}, True, id="readonly-with-hints"),
        pytest.param({}, False, id="write-without-hints"),
        pytest.param({"controller_hints": None}, False, id="null-hints"),
        pytest.param({"controller_hints": []}, False, id="array-hints"),
        pytest.param({"controller_hints": _writer_hints(material_write=False)}, False, id="nonmaterial-write"),
        pytest.param({"controller_hints": _writer_hints(material_write=1)}, False, id="integer-material"),
        pytest.param({"controller_hints": _writer_hints(code_growth_recheck=0)}, False, id="integer-growth"),
        pytest.param({"controller_hints": _writer_hints(invalidate_stages="hygiene")}, False, id="nonarray-stages"),
        pytest.param({"controller_hints": _writer_hints(invalidate_stages=[""])}, False, id="empty-stage"),
        pytest.param({"controller_hints": _writer_hints(invalidate_stages=["hygiene", "hygiene"])}, False,
                     id="duplicate-stages"),
        pytest.param({"controller_hints": _writer_hints(invalidate_stages=[1])}, False, id="nonstring-stage"),
        pytest.param({"controller_hints": _writer_hints(undeclared=True)}, False, id="extra-field"),
        pytest.param({"controller_hints": _writer_hints(resume_from=1)}, False, id="numeric-resume"),
        pytest.param({"controller_hints": _writer_hints(reason="")}, False, id="empty-reason"),
        pytest.param({"controller_hints": _writer_hints(reason=None)}, False, id="null-reason"),
        pytest.param({"controller_hints": {k: v for k, v in _VALID_HINTS.items() if k != "material_write"}}, False,
                     id="missing-material"),
        pytest.param({"controller_hints": {k: v for k, v in _VALID_HINTS.items() if k != "invalidate_stages"}}, False,
                     id="missing-stages"),
        pytest.param({"controller_hints": {k: v for k, v in _VALID_HINTS.items() if k != "code_growth_recheck"}}, False,
                     id="missing-growth"),
    ],
)
def test_subskill_controller_hints_matches_canonical_schema(tmp_path, changes, expected):
    payload = {
        "schema_version": 1,
        "contract_version": "2026-08-20.3",
        "skill": "documentacao-repositorio",
        "mode": "implementation",
        "status": "passed",
        "findings": [],
        "validations": [],
        "artifacts": [],
        "changed_files": ["README.md"],
        "limitations": [],
        "requires_refreeze": False,
        "input_fingerprint": "a" * 64,
        "reused": False,
        **changes,
    }
    schema = json.loads((ROOT / "contracts" / "subskill-result.schema.json").read_text(encoding="utf-8"))
    assert Draft202012Validator(schema).is_valid(payload) is expected
    result = tmp_path / "result.json"
    result.write_text(json.dumps(payload), encoding="utf-8")
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "validate_subskill_result.py"), str(result)],
        check=False, capture_output=True, text=True,
    )
    if expected:
        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert completed.stdout.strip() == "valid"
    else:
        assert completed.returncode == 1, completed.stdout + completed.stderr
        assert "controller_hints" in completed.stdout
