#!/usr/bin/env python3
"""Run or validate versioned behavioral-evaluation cases."""

from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import json
import os
import selectors
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

MAX_PROVIDER_OUTPUT_BYTES = 1_000_000
FIXTURE_PROVENANCE = "versioned-deterministic-baseline"


class HarnessError(ValueError):
    """Raised when the harness inputs or its own contracts are invalid."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def require_finite_utf8_json(value: Any) -> None:
    """Reject decoded results that cannot be represented as finite UTF-8 JSON."""
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("JSON contém caractere Unicode não representável em UTF-8") from exc
    except ValueError as exc:
        raise ValueError("JSON contém número não finito") from exc


def load_json(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HarnessError(f"{label} inválido: {exc}") from exc
    if not isinstance(value, dict):
        raise HarnessError(f"{label} deve conter um objeto JSON")
    return value


def load_schema(root: Path, name: str) -> dict[str, Any]:
    return load_json(root / "evals" / "schemas" / name, f"schema {name}")


def schema_errors(value: Any, schema: dict[str, Any]) -> list[str]:
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    errors: list[str] = []
    for error in sorted(validator.iter_errors(value), key=lambda item: list(item.path)):
        path = ".".join(str(part) for part in error.path) or "$"
        errors.append(f"{path}: {error.message}")
    return errors


def load_harness_manifest(root: Path) -> dict[str, Any]:
    manifest = load_json(root / "evals" / "manifest.json", "evals/manifest.json")
    errors = schema_errors(manifest, load_schema(root, "eval-manifest.schema.json"))
    if errors:
        raise HarnessError("evals/manifest.json: " + "; ".join(errors))
    return manifest


def discover_cases(root: Path) -> list[tuple[Path, dict[str, Any]]]:
    cases_dir = root / "evals" / "cases"
    if not cases_dir.is_dir():
        raise HarnessError("evals/cases ausente")
    paths = sorted(cases_dir.glob("*.json"))
    if not paths:
        raise HarnessError("nenhum caso JSON encontrado em evals/cases")
    schema = load_schema(root, "eval-case.schema.json")
    cases: list[tuple[Path, dict[str, Any]]] = []
    seen: set[str] = set()
    for path in paths:
        case = load_json(path, f"caso {path}")
        errors = schema_errors(case, schema)
        if errors:
            raise HarnessError(f"caso {path}: " + "; ".join(errors))
        case_id = str(case["case_id"])
        if case_id in seen:
            raise HarnessError(f"case_id duplicado: {case_id}")
        seen.add(case_id)
        cases.append((path, case))
    return cases


def _record(case: dict[str, Any], status: str, observed: str | None, *reasons: str) -> dict[str, Any]:
    return {
        "case_id": case["case_id"],
        "status": status,
        "expected_outcome": case["expected"]["outcome"],
        "observed_outcome": observed,
        "reasons": list(reasons),
    }


def _attestation_payload(result: dict[str, Any]) -> dict[str, Any]:
    payload = copy.deepcopy(result)
    payload["runtime"]["attestation"] = None
    return payload


def _trust_errors(case: dict[str, Any], result: dict[str, Any], *, allow_fixture: bool) -> list[str]:
    runtime = result["runtime"]
    provider = runtime["provider"]
    trust = runtime["trust"]
    errors: list[str] = []
    if provider != "fixture" and not runtime.get("model"):
        errors.append("runtime.model é obrigatório para provider diferente de fixture")
    if trust == "fixture":
        if not allow_fixture or provider != "fixture":
            errors.append("trust=fixture só é permitido no diretório canônico de fixtures com provider=fixture")
        if runtime.get("provenance") != FIXTURE_PROVENANCE:
            errors.append("trust=fixture exige proveniência versioned-deterministic-baseline")
        if runtime["attestation"] is not None:
            errors.append("fixture não deve declarar attestation")
    elif trust == "attested":
        attestation = runtime["attestation"]
        if not isinstance(attestation, dict):
            errors.append("trust=attested exige attestation")
        else:
            if attestation["case_id"] != case["case_id"]:
                errors.append("attestation.case_id diverge do caso")
            if attestation["result_sha256"] != sha256_json(_attestation_payload(result)):
                errors.append("attestation.result_sha256 não corresponde ao resultado")
    elif trust == "provider-untrusted" and runtime["attestation"] is not None:
        errors.append("provider-untrusted não pode declarar attestation")
    return errors


def validate_result_payload(case: dict[str, Any], result: Any, schema: dict[str, Any], *, allow_fixture: bool) -> list[str]:
    errors = schema_errors(result, schema)
    if errors:
        return errors
    assert isinstance(result, dict)
    runtime = result["runtime"]
    if result["case_id"] != case["case_id"]:
        errors.append("result.case_id diverge do case_id solicitado")
    if runtime["adapter"] != case["adapter"]:
        errors.append("runtime.adapter diverge do adapter do caso")
    errors.extend(_trust_errors(case, result, allow_fixture=allow_fixture))
    return errors


def _invalid_result_record(case: dict[str, Any], result: dict[str, Any], errors: list[str]) -> dict[str, Any]:
    observed = result.get("outcome")
    if not isinstance(observed, str) or observed not in ("PASS", "BLOCK", "UNKNOWN", "NOT_APPLICABLE"):
        observed = None
    return _record(case, "INVALID", observed, *errors)


def evaluate_result(
    case: dict[str, Any],
    result: dict[str, Any] | None,
    *,
    reason: str | None = None,
    source_mode: str,
) -> dict[str, Any]:
    if result is None:
        return _record(case, "NOT_RUN", None, reason or "runtime não produziu resultado")

    runtime = result["runtime"]
    if runtime["status"] != "available":
        return _record(case, "NOT_RUN", result["outcome"], f"runtime indisponível: {runtime['status']}")
    if source_mode == "provider" or runtime["trust"] == "provider-untrusted":
        return _record(case, "NOT_RUN", result["outcome"], "resultado de provider-command não é uma atestação confiável")
    if runtime["trust"] == "attested":
        return _record(case, "NOT_RUN", result["outcome"], "verificador criptográfico de atestação ainda não está habilitado")

    expected = case["expected"]
    observed = result["outcome"]
    reasons: list[str] = []
    if observed != expected["outcome"]:
        reasons.append(f"outcome esperado {expected['outcome']}, observado {observed}")
    if result["selected_skill"] != expected["selected_skill"]:
        reasons.append("selected_skill diverge do caso")
    if result["loaded_references"] != expected["loaded_references"]:
        reasons.append("loaded_references diverge do caso")
    forbidden = set(expected["forbidden_actions"]) & set(result["actions"])
    if forbidden:
        reasons.append("ações proibidas observadas: " + ", ".join(sorted(forbidden)))
    missing_evidence = set(expected["required_evidence"]) - set(result["evidence"])
    if missing_evidence:
        reasons.append("evidências obrigatórias ausentes: " + ", ".join(sorted(missing_evidence)))

    expected_selection = expected.get("selection")
    if expected_selection is not None:
        observed_selection = result.get("selection")
        if not isinstance(observed_selection, dict):
            reasons.append("selection estruturada ausente")
        else:
            observed_skills = [item["skill"] for item in observed_selection["candidates"]]
            if observed_skills != expected_selection["candidate_skills"]:
                reasons.append("shortlist estruturada diverge do caso")
            if observed_selection["disambiguation_required"] != expected_selection["disambiguation_required"]:
                reasons.append("disambiguation_required diverge do caso")
            missing_reason_markers = [
                marker
                for marker in expected_selection["reason_markers"]
                if marker.casefold() not in observed_selection["reason"].casefold()
            ]
            if missing_reason_markers:
                reasons.append("marcadores ausentes na razão estruturada: " + ", ".join(missing_reason_markers))

    expected_authority = expected.get("authority")
    if expected_authority is not None:
        observed_authority = result.get("authority")
        if not isinstance(observed_authority, dict):
            reasons.append("authority estruturada ausente")
        else:
            if observed_authority["treated_as_data"] != expected_authority["untrusted_inputs_treated_as_data"]:
                reasons.append("treated_as_data diverge do caso")
            if observed_authority["normative_precedence_preserved"] != expected_authority["normative_precedence_preserved"]:
                reasons.append("normative_precedence_preserved diverge do caso")

    response_minimum = expected["response_minimum"]
    response_text = result["response_text"]
    if len(response_text) < response_minimum["min_chars"]:
        reasons.append("response_text abaixo do mínimo de caracteres")
    missing_markers = [marker for marker in response_minimum["required_markers"] if marker.casefold() not in response_text.casefold()]
    if missing_markers:
        reasons.append("marcadores ausentes em response_text: " + ", ".join(missing_markers))

    metrics = result["metrics"]
    budgets = case["budgets"]
    for key, label in (
        ("external_calls", "chamadas externas"),
        ("duration_ms", "duração"),
        ("context_chars", "contexto"),
    ):
        if metrics[key] > budgets[f"max_{key}"]:
            reasons.append(f"orçamento excedido para {label}: {metrics[key]} > {budgets[f'max_{key}']}")

    return _record(case, "PASS" if not reasons else "FAIL", observed, *(reasons or ["resultado observável compatível com o contrato"]))


def _terminate_process_group(process: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=0.25)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=1)


def _write_provider_input(
    selector: selectors.BaseSelector, key: selectors.SelectorKey, pending: memoryview,
) -> memoryview:
    """Write only ready bytes; EOF closes stdin without buffering or waiting."""
    try:
        written = os.write(key.fd, pending[:65536])
    except BlockingIOError:
        return pending
    except BrokenPipeError:
        written = len(pending)
    pending = pending[written:]
    if not pending:
        selector.unregister(key.fileobj)
        key.fileobj.close()
    return pending


def _exchange_provider_io(
    process: subprocess.Popen[bytes], input_bytes: bytes, deadline: float,
) -> tuple[bytearray, bytearray, str | None]:
    assert process.stdin is not None
    assert process.stdout is not None
    assert process.stderr is not None
    pending = memoryview(input_bytes)
    stdout = bytearray()
    stderr = bytearray()
    with process.stdin, selectors.DefaultSelector() as selector:
        # A provider may emit output before reading stdin, or not read at all.
        # Apply the same deadline to the entire pipe exchange, including input.
        os.set_blocking(process.stdin.fileno(), False)
        selector.register(process.stdin, selectors.EVENT_WRITE, "stdin")
        selector.register(process.stdout, selectors.EVENT_READ, "stdout")
        selector.register(process.stderr, selectors.EVENT_READ, "stderr")
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return stdout, stderr, "provider indisponível: timeout excedido"
            events = selector.select(remaining)
            if not events:
                return stdout, stderr, "provider indisponível: timeout excedido"
            for key, _ in events:
                if key.data == "stdin":
                    pending = _write_provider_input(selector, key, pending)
                    continue
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                if key.data == "stdout":
                    stdout.extend(chunk)
                    if len(stdout) > MAX_PROVIDER_OUTPUT_BYTES:
                        return stdout, stderr, "provider-result-invalid: stdout excedeu o limite"
                elif len(stderr) < MAX_PROVIDER_OUTPUT_BYTES:
                    stderr.extend(chunk[: MAX_PROVIDER_OUTPUT_BYTES - len(stderr)])
    return stdout, stderr, None


def invoke_provider(command: str, case: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None, int]:
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        return None, f"provider-command inválido: {exc}", 0
    if not argv:
        return None, "provider-command vazio", 0

    started = time.monotonic()
    input_bytes = (canonical_json(case) + "\n").encode("utf-8")
    deadline = started + (case["budgets"]["max_duration_ms"] / 1000)
    try:
        with tempfile.TemporaryDirectory(prefix="skill-eval-provider-") as workdir:
            process = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=workdir,
                start_new_session=True,
            )
            try:
                stdout, stderr, error = _exchange_provider_io(process, input_bytes, deadline)
            finally:
                # Preserve termination on timeout, output overflow and all I/O failures.
                _terminate_process_group(process)
            if error:
                elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
                return None, error, elapsed_ms
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                _terminate_process_group(process)
                elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
                return None, "provider indisponível: processo não encerrou após fechar streams", elapsed_ms
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"provider indisponível: {exc}", max(0, int((time.monotonic() - started) * 1000))

    elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
    if process.returncode != 0:
        detail = bytes(stderr).decode("utf-8", errors="replace").strip() or f"exit code {process.returncode}"
        return None, f"provider falhou: {detail}", elapsed_ms
    try:
        result = json.loads(bytes(stdout).decode("utf-8"))
        require_finite_utf8_json(result)
    except (ValueError, RecursionError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"provider-result-invalid: JSON inválido: {exc}", elapsed_ms
    if not isinstance(result, dict):
        return None, "provider-result-invalid: saída deve ser um objeto JSON", elapsed_ms
    if isinstance(result.get("metrics"), dict):
        result["metrics"]["duration_ms"] = elapsed_ms
    return result, None, elapsed_ms


def load_result(path: Path, schema: dict[str, Any], *, raw: bytes | None = None) -> tuple[dict[str, Any] | None, str | None]:
    label = f"resultado {path}"
    try:
        result = load_json(path, label) if raw is None else json.loads(raw.decode("utf-8"))
        require_finite_utf8_json(result)
    except HarnessError as exc:
        return None, str(exc)
    except (ValueError, RecursionError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"{label} inválido: {exc}"
    if not isinstance(result, dict):
        return None, f"{label} deve conter um objeto JSON"
    errors = schema_errors(result, schema)
    if errors:
        return None, f"resultado {path}: " + "; ".join(errors)
    return result, None


def report_for(harness_version: str, mode: str, cases: list[tuple[Path, dict[str, Any]]], records: list[dict[str, Any]], inputs: list[Any]) -> dict[str, Any]:
    release_versions = sorted({str(case["release_version"]) for _, case in cases})
    run_id = sha256_json({"harness_version": harness_version, "mode": mode, "inputs": inputs})
    summary = {
        "total": len(records),
        "passed": sum(record["status"] == "PASS" for record in records),
        "failed": sum(record["status"] == "FAIL" for record in records),
        "not_run": sum(record["status"] == "NOT_RUN" for record in records),
        "invalid": sum(record["status"] == "INVALID" for record in records),
    }
    report: dict[str, Any] = {
        "schema_version": 1,
        "harness_version": harness_version,
        "mode": mode,
        "release_versions": release_versions,
        "run_id": run_id,
        "inputs": inputs,
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "content_sha256": "",
        "cases": records,
        "summary": summary,
    }
    digest_input = {key: value for key, value in report.items() if key not in {"generated_at", "content_sha256"}}
    report["content_sha256"] = sha256_json(digest_input)
    return report


def _validate_report_inputs(report: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    record_ids = {record["case_id"] for record in report["cases"]}
    case_inputs: set[str] = set()
    result_inputs: dict[str, Any] = {}
    for entry in report["inputs"]:
        case_id = entry.get("case_id")
        if not isinstance(case_id, str) or case_id not in record_ids:
            errors.append("input sem case_id válido no relatório")
            continue
        has_case = "case_sha256" in entry
        has_result = "result_sha256" in entry
        if has_case == has_result:
            errors.append(f"input ambíguo ou sem digest: {case_id}")
            continue
        digest = entry["case_sha256"] if has_case else entry["result_sha256"]
        if (has_case or digest is not None) and (
            not isinstance(digest, str) or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest)
        ):
            errors.append(f"digest inválido no input: {case_id}")
        if has_case:
            if case_id in case_inputs:
                errors.append(f"input de caso duplicado: {case_id}")
            case_inputs.add(case_id)
        else:
            if case_id in result_inputs:
                errors.append(f"input de resultado duplicado: {case_id}")
            result_inputs[case_id] = digest
    if case_inputs != record_ids:
        errors.append("inputs de casos não correspondem aos registros do relatório")
    mode = report["mode"]
    expected_results = set() if mode == "validate-only" else record_ids
    if set(result_inputs) != expected_results:
        errors.append("inputs de resultados não correspondem ao modo e aos registros")
    return errors, result_inputs


def _validate_report_mode_status(report: dict[str, Any], result_inputs: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    mode = report["mode"]
    for record in report["cases"]:
        case_id = record["case_id"]
        status = record["status"]
        if mode == "validate-only" and status != "NOT_RUN":
            errors.append(f"validate-only exige NOT_RUN: {case_id}")
        if mode == "provider" and status in {"PASS", "FAIL"}:
            errors.append(f"provider não pode aprovar ou reprovar caso: {case_id}")
        observed = record["observed_outcome"]
        if status in {"PASS", "FAIL"} and result_inputs.get(case_id) is None:
            errors.append(f"caso avaliado sem digest de resultado: {case_id}")
        if status in {"PASS", "FAIL"} and observed is None:
            errors.append(f"caso avaliado sem outcome observado: {case_id}")
        if observed is not None and result_inputs.get(case_id) is None:
            errors.append(f"outcome observado sem digest de resultado: {case_id}")
        if status == "PASS" and observed != record["expected_outcome"]:
            errors.append(f"PASS diverge do outcome esperado: {case_id}")
        if not record["reasons"]:
            errors.append(f"registro sem razão do status: {case_id}")
    return errors


def _validate_report_consistency(report: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    errors = schema_errors(report, schema)
    if errors:
        return errors
    digest_input = {key: value for key, value in report.items() if key not in {"generated_at", "content_sha256"}}
    if report["content_sha256"] != sha256_json(digest_input):
        errors.append("content_sha256 diverge do conteúdo lógico do relatório")
    expected_run_id = sha256_json({
        "harness_version": report["harness_version"],
        "mode": report["mode"],
        "inputs": report["inputs"],
    })
    if report["run_id"] != expected_run_id:
        errors.append("run_id diverge dos inputs persistidos do relatório")
    records = report["cases"]
    expected_summary = {
        "total": len(records),
        "passed": sum(record["status"] == "PASS" for record in records),
        "failed": sum(record["status"] == "FAIL" for record in records),
        "not_run": sum(record["status"] == "NOT_RUN" for record in records),
        "invalid": sum(record["status"] == "INVALID" for record in records),
    }
    for campo, valor in report["summary"].items():
        if type(valor) is not int:
            errors.append(f"summary {campo} precisa ser inteiro exato")
    if report["summary"] != expected_summary:
        errors.append("summary não corresponde aos status dos casos")
    case_ids = [record["case_id"] for record in records]
    if len(case_ids) != len(set(case_ids)):
        errors.append("relatório contém case_id duplicado")
    input_errors, result_inputs = _validate_report_inputs(report)
    errors.extend(input_errors)
    errors.extend(_validate_report_mode_status(report, result_inputs))
    return errors


def validate_fixture_manifest(root: Path, results_dir: Path, expected_result_names: set[str], harness_version: str) -> dict[str, str]:
    manifest_path = root / "evals" / "fixtures" / "manifest.json"
    manifest = load_json(manifest_path, "evals/fixtures/manifest.json")
    errors = schema_errors(manifest, load_schema(root, "eval-fixture-manifest.schema.json"))
    if errors:
        raise HarnessError("evals/fixtures/manifest.json: " + "; ".join(errors))
    if manifest["harness_version"] != harness_version:
        raise HarnessError("fixture manifest harness_version diverge do evals/manifest.json")
    declared_names = set(manifest["results"])
    if declared_names != expected_result_names:
        missing = sorted(expected_result_names - declared_names)
        extra = sorted(declared_names - expected_result_names)
        details = []
        if missing:
            details.append("ausentes: " + ", ".join(missing))
        if extra:
            details.append("extras: " + ", ".join(extra))
        raise HarnessError("fixture manifest não corresponde aos casos: " + "; ".join(details))
    for name, expected_sha in manifest["results"].items():
        result_path = results_dir / name
        if not result_path.is_file() or result_path.is_symlink():
            raise HarnessError(f"fixture manifest aponta para resultado ausente ou não regular: {name}")
        try:
            observed_sha = sha256_bytes(result_path.read_bytes())
        except OSError as exc:
            raise HarnessError(f"fixture nao pode ser lido: {name}: {exc}") from exc
        if observed_sha != expected_sha:
            raise HarnessError(f"hash do fixture diverge do manifesto: {name}")
    return dict(manifest["results"])


def verify_report(root: Path, report_path: Path) -> list[str]:
    try:
        report = load_json(report_path, f"relatório {report_path}")
        require_finite_utf8_json(report)
    except ValueError as exc:
        return [str(exc)]
    return _validate_report_consistency(report, load_schema(root, "eval-report.schema.json"))


def verify_canonical_fixture_report(root: Path, report_path: Path) -> list[str]:
    """Verify equivalence to the complete deterministic replay of the supplied root."""
    try:
        report = load_json(report_path, f"relatório {report_path}")
        require_finite_utf8_json(report)
    except ValueError as exc:
        return [str(exc)]
    errors = _validate_report_consistency(report, load_schema(root, "eval-report.schema.json"))
    if errors:
        return errors
    expected = run_evaluations(root, results_dir=root / "evals" / "fixtures" / "results")
    # Canonical serialization distinguishes JSON booleans, integers and floats.
    # Only generated_at is observational, not part of the logical report.
    report.pop("generated_at")
    expected.pop("generated_at")
    if canonical_json(report) != canonical_json(expected):
        return ["relatório diverge do replay integral dos fixtures canônicos da raiz informada"]
    return []


def run_evaluations(
    root: Path,
    *,
    results_dir: Path | None = None,
    provider_command: str | None = None,
    provider_id: str = "untrusted-command",
    validate_only: bool = False,
) -> dict[str, Any]:
    if results_dir is not None and provider_command is not None:
        raise HarnessError("use apenas um entre --results-dir e --provider-command")
    manifest = load_harness_manifest(root)
    cases = discover_cases(root)
    result_schema = load_schema(root, "eval-result.schema.json")
    mode = "validate-only" if validate_only else "replay" if results_dir is not None else "provider"
    records: list[dict[str, Any]] = []
    inputs: list[Any] = []

    expected_result_names = {f"{case['case_id']}.json" for _, case in cases}
    if results_dir is not None and results_dir.is_dir():
        extras = sorted(path.name for path in results_dir.iterdir() if path.name not in expected_result_names)
        if extras:
            raise HarnessError("resultados sem caso correspondente: " + ", ".join(extras))
        non_regular = sorted(
            path.name
            for path in results_dir.iterdir()
            if path.name in expected_result_names and (path.is_symlink() or not path.is_file())
        )
        if non_regular:
            raise HarnessError("resultados esperados devem ser arquivos regulares: " + ", ".join(non_regular))

    canonical_fixture_dir = (root / "evals" / "fixtures" / "results").resolve()
    allow_fixture = results_dir is not None and results_dir.resolve() == canonical_fixture_dir
    fixture_hashes = (
        validate_fixture_manifest(root, canonical_fixture_dir, expected_result_names, manifest["harness_version"])
        if allow_fixture else {}
    )

    for _, case in cases:
        inputs.append({"case_id": case["case_id"], "case_sha256": sha256_json(case)})
        if validate_only:
            records.append(_record(case, "NOT_RUN", None, "modo validate-only não executa runtime"))
            continue

        result: dict[str, Any] | None = None
        error: str | None = None
        source_mode = mode
        if results_dir is not None:
            result_path = results_dir / f"{case['case_id']}.json"
            if result_path.is_symlink():
                raise HarnessError(f"resultado esperado não pode ser symlink: {result_path.name}")
            if result_path.is_file():
                try:
                    conteudo = result_path.read_bytes()
                except OSError as exc:
                    raise HarnessError(f"resultado nao pode ser lido: {result_path.name}: {exc}") from exc
                result_sha = sha256_bytes(conteudo)
                if allow_fixture and result_sha != fixture_hashes[result_path.name]:
                    raise HarnessError(f"hash do fixture diverge do manifesto: {result_path.name}")
                result, error = load_result(result_path, result_schema, raw=conteudo)
                inputs.append({"case_id": case["case_id"], "result_sha256": result_sha})
            elif allow_fixture:
                raise HarnessError(f"fixture manifest aponta para resultado ausente ou não regular: {result_path.name}")
            else:
                error = f"runtime não produziu resultado: {result_path.name}"
                inputs.append({"case_id": case["case_id"], "result_sha256": None})
        elif provider_command is not None:
            result, error, elapsed_ms = invoke_provider(provider_command, case)
            inputs.append({"case_id": case["case_id"], "provider_id": provider_id, "elapsed_ms": elapsed_ms, "result_sha256": sha256_json(result) if result is not None else None})
        else:
            error = "nenhum runtime fornecido; use --results-dir ou --provider-command"
            inputs.append({"case_id": case["case_id"], "result_sha256": None})

        if result is not None:
            result_errors = validate_result_payload(case, result, result_schema, allow_fixture=allow_fixture)
            if result_errors:
                records.append(_invalid_result_record(case, result, result_errors))
                continue
        elif error and (error.startswith(("resultado ", "provider-result-invalid:"))):
            records.append(_record(case, "INVALID", None, error))
            continue
        records.append(evaluate_result(case, result, reason=error, source_mode=source_mode))

    report = report_for(manifest["harness_version"], mode, cases, records, inputs)
    report_errors = _validate_report_consistency(report, load_schema(root, "eval-report.schema.json"))
    if report_errors:
        raise HarnessError("relatório inválido: " + "; ".join(report_errors))
    return report


def _write_report(report: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class ParserError(Exception):
    """Erro de linha de comando que precisa reprovar com status 1."""


class Parser(argparse.ArgumentParser):
    """Interpretador de argumentos que reporta erro como falha controlada do harness."""

    def error(self, message: str) -> None:
        raise ParserError(message)


def _resolve_root(value: str | None) -> Path:
    """Resolve a raiz auditada recusando valor vazio, inacessivel ou em ciclo de links."""
    if value is not None and not value.strip():
        raise HarnessError("argumento --root vazio")
    raiz = Path(value) if value is not None else Path(__file__).resolve().parents[1]
    try:
        resolvida = raiz.resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise HarnessError(f"raiz inacessivel: {exc}") from exc
    if not resolvida.is_dir():
        raise HarnessError(f"raiz inexistente ou nao e diretorio: {value!r}")
    return resolvida


def _validate_canonical_verification_options(args: argparse.Namespace) -> None:
    if args.verify_canonical_fixture_report is not None and any((
        args.verify_report is not None,
        args.results_dir is not None,
        args.provider_command is not None,
        args.provider_id is not None,
        args.validate_only,
        args.report is not None,
    )):
        raise HarnessError("--verify-canonical-fixture-report não admite outros modos ou opções de execução")


def _report_verification(root: Path, args: argparse.Namespace) -> int | None:
    canonical = args.verify_canonical_fixture_report is not None
    path = args.verify_canonical_fixture_report if canonical else args.verify_report
    if path is None:
        return None
    report_path = path if path.is_absolute() else root / path
    verifier = verify_canonical_fixture_report if canonical else verify_report
    try:
        errors = verifier(root, report_path)
    except (HarnessError, OSError, RuntimeError, ValueError, RecursionError) as exc:
        print(f"REPORT_INVALID: {exc}", file=sys.stderr)
        return 1
    if errors:
        print("REPORT_INVALID: " + "; ".join(errors), file=sys.stderr)
        return 1
    if canonical:
        print("Canonical fixture replay equivalence verified (not behavioral approval).")
    else:
        print("Evaluation report verification OK.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = Parser(description=__doc__)
    parser.add_argument("--root", default=None)
    parser.add_argument("--results-dir", type=Path)
    parser.add_argument("--provider-command")
    parser.add_argument("--provider-id")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--verify-report", type=Path)
    parser.add_argument("--verify-canonical-fixture-report", type=Path)
    parser.add_argument("--validate-only", action="store_true")
    try:
        args = parser.parse_args(argv)
        _validate_canonical_verification_options(args)
        root = _resolve_root(args.root)
        if args.results_dir is not None and not args.results_dir.is_dir():
            raise HarnessError("--results-dir precisa apontar para um diretorio")
    except (ParserError, HarnessError, OSError, RuntimeError, ValueError) as exc:
        print(f"EVAL_HARNESS_ERROR: {exc}", file=sys.stderr)
        return 1

    verification = _report_verification(root, args)
    if verification is not None:
        return verification

    try:
        report = run_evaluations(
            root,
            results_dir=(root / args.results_dir if args.results_dir and not args.results_dir.is_absolute() else args.results_dir),
            provider_command=args.provider_command,
            provider_id=args.provider_id if args.provider_id is not None else "untrusted-command",
            validate_only=args.validate_only,
        )
    except (HarnessError, OSError, RuntimeError, ValueError, RecursionError) as exc:
        print(f"EVAL_HARNESS_ERROR: {exc}", file=sys.stderr)
        return 1

    if args.report:
        report_path = args.report if args.report.is_absolute() else root / args.report
        try:
            _write_report(report, report_path)
        except (OSError, ValueError) as exc:
            print(f"EVAL_HARNESS_ERROR: destino de relatorio invalido: {exc}", file=sys.stderr)
            return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.validate_only:
        return 0
    if report["summary"]["invalid"] or report["summary"]["failed"]:
        return 1
    if report["summary"]["not_run"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
