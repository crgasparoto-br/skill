from __future__ import annotations

import copy
import errno
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from evals import run_evals as eval_harness
from evals.run_evals import evaluate_result, run_evaluations, verify_report
from scripts.validate_evals import harness_version_errors, validate_evals

ROOT = Path(__file__).resolve().parents[1]
CASE_ID = "V030-001-runner-contract-001"


def total_case_count() -> int:
    return len(list((ROOT / "evals" / "cases").glob("*.json")))


def fixture_result() -> dict:
    return json.loads(
        (ROOT / "evals" / "fixtures" / "results" / f"{CASE_ID}.json").read_text(encoding="utf-8")
    )


def fixture_case() -> dict:
    return json.loads(
        (ROOT / "evals" / "cases" / f"{CASE_ID}.json").read_text(encoding="utf-8")
    )


def assert_pid_dead(pid_file: Path, *, expected: int) -> None:
    pids = tuple(map(int, pid_file.read_text(encoding="utf-8").split()))
    assert len(pids) == len(set(pids)) == expected
    assert all(pid > 0 for pid in pids)
    for index, pid in enumerate(pids):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            # A child orphan can be terminated but not yet reaped by external PID 1.
            # The provider leader, owned by Popen, must be reaped by the runner itself.
            if index > 0:
                try:
                    stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
                except ProcessLookupError:
                    # The child may be reaped after kill(pid, 0), during the procfs read.
                    break
                except FileNotFoundError:
                    pass
                else:
                    if stat.rsplit(")", 1)[1].split()[0] in {"Z", "X"}:
                        break
            time.sleep(0.05)
        else:
            raise AssertionError(f"processo {pid} permaneceu vivo após o runner retornar")


@pytest.mark.parametrize(
    ("proc_result", "expected_error"),
    [
        pytest.param(ProcessLookupError(errno.ESRCH, "No such process"), None, id="reaped-during-read"),
        pytest.param("202 (child (name)) R 1", AssertionError, id="still-running"),
        pytest.param(FileNotFoundError(errno.ENOENT, "No procfs entry"), AssertionError, id="missing-procfs"),
        pytest.param(PermissionError(errno.EACCES, "Permission denied"), PermissionError, id="read-denied"),
    ],
)
def test_assert_pid_dead_distinguishes_reap_race_from_unknown_or_live_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, proc_result: str | OSError, expected_error: type[Exception] | None
) -> None:
    pid_file = tmp_path / "pids"
    pid_file.write_text("101 202", encoding="utf-8")
    read_text = Path.read_text
    signals = []
    proc_reads = []
    ticks = iter(range(20))

    def probe_signal(pid: int, sig: int) -> None:
        signals.append((pid, sig))
        assert sig == 0
        if pid == 101:
            raise ProcessLookupError(errno.ESRCH, "No such process")
        assert pid == 202

    def probe_read(path: Path, *args, **kwargs) -> str:
        if path == pid_file:
            return read_text(path, *args, **kwargs)
        assert path == Path("/proc/202/stat")
        proc_reads.append(path)
        if isinstance(proc_result, OSError):
            raise proc_result
        return proc_result

    with monkeypatch.context() as patch:
        patch.setattr(os, "kill", probe_signal)
        patch.setattr(Path, "read_text", probe_read)
        patch.setattr(time, "monotonic", lambda: next(ticks))
        patch.setattr(time, "sleep", lambda _: None)
        if expected_error is None:
            assert_pid_dead(pid_file, expected=2)
        elif expected_error is AssertionError:
            with pytest.raises(AssertionError, match="processo 202 permaneceu vivo"):
                assert_pid_dead(pid_file, expected=2)
        else:
            with pytest.raises(expected_error):
                assert_pid_dead(pid_file, expected=2)
    assert signals == [(101, 0), (202, 0)]
    assert proc_reads == [Path("/proc/202/stat")]


LIFECYCLE_CASES = {
    CASE_ID: 1000,
    "V030-002-authority-001": 2000,
}


@pytest.fixture(params=list(LIFECYCLE_CASES), ids=["deadline-1000ms", "deadline-2000ms"])
def one_lifecycle_case(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> str:
    discover = eval_harness.discover_cases
    case_id = request.param

    def select(root: Path) -> list:
        all_cases = discover(root)
        assert {item[1]["budgets"]["max_duration_ms"] for item in all_cases} == set(LIFECYCLE_CASES.values())
        selected = [item for item in all_cases if item[1]["case_id"] == case_id]
        assert len(selected) == 1
        assert selected[0][1]["budgets"]["max_duration_ms"] == LIFECYCLE_CASES[case_id]
        return selected

    # Every deadline class is represented; the lifecycle is independent of
    # semantic input. Replay and provider-trust tests still execute every case.
    monkeypatch.setattr(eval_harness, "discover_cases", select)
    return case_id


def provider_lifecycle_report(provider: Path, pid_file: Path, case_id: str) -> dict:
    report = run_evaluations(ROOT, provider_command=shlex.join([sys.executable, str(provider), str(pid_file)]))
    assert report["summary"]["total"] == 1
    assert report["cases"][0]["case_id"] == case_id
    return report["cases"][0]


def test_eval_harness_validates_cases_and_fixture_replay() -> None:
    assert validate_evals(ROOT) == []


def test_fixture_replay_passes_every_case() -> None:
    report = run_evaluations(ROOT, results_dir=ROOT / "evals" / "fixtures" / "results")
    assert report["mode"] == "replay"
    assert report["summary"] == {
        "total": total_case_count(),
        "passed": total_case_count(),
        "failed": 0,
        "not_run": 0,
        "invalid": 0,
    }
    assert report["cases"][0]["case_id"] == CASE_ID
    assert all(record["status"] == "PASS" for record in report["cases"])


def test_validate_only_never_declares_behavioral_pass() -> None:
    report = run_evaluations(ROOT, validate_only=True)
    assert report["mode"] == "validate-only"
    assert report["summary"]["passed"] == 0
    assert report["summary"]["not_run"] == total_case_count()


def test_missing_runtime_is_not_run_not_pass(tmp_path: Path) -> None:
    report = run_evaluations(ROOT, results_dir=tmp_path)
    assert report["summary"]["not_run"] == total_case_count()
    assert report["summary"]["invalid"] == 0
    assert report["cases"][0]["status"] == "NOT_RUN"


def test_invalid_result_is_invalid(tmp_path: Path) -> None:
    (tmp_path / f"{CASE_ID}.json").write_text("{}\n", encoding="utf-8")
    report = run_evaluations(ROOT, results_dir=tmp_path)
    assert report["summary"]["invalid"] == 1
    assert report["summary"]["not_run"] == total_case_count() - 1
    assert report["cases"][0]["status"] == "INVALID"


def test_provider_invalid_json_object_is_invalid_not_runner_crash(tmp_path: Path) -> None:
    provider = tmp_path / "provider.py"
    provider.write_text("print('{}')\n", encoding="utf-8")
    report = run_evaluations(ROOT, provider_command=f"{sys.executable} {provider}")
    assert report["summary"]["invalid"] == total_case_count()
    assert all(record["status"] == "INVALID" for record in report["cases"])


@pytest.mark.parametrize("payload", ["null", "[]", "not-json"])
def test_provider_non_object_or_invalid_json_is_invalid(tmp_path: Path, payload: str) -> None:
    provider = tmp_path / "provider.py"
    provider.write_text(f"print({payload!r})\n", encoding="utf-8")
    report = run_evaluations(ROOT, provider_command=f"{sys.executable} {provider}")
    assert report["summary"]["invalid"] == total_case_count()


# Valid JSON escapes may decode to a lone UTF-16 half. Numeric overflow and
# nonstandard constants can also decode to nonfinite Python floats. Cover
# their distinct admission failure before any digest or schema evaluation.
JSON_ADMISSION_MUTATIONS = (
    ("response_text", "\ud800"), ("response_text", "\udfff"),
    ("evidence", "\ud800"), ("evidence", "\udfff"),
    ("score", "NaN"), ("score", "Infinity"),
    ("score", "-Infinity"), ("score", "1e999"),
)


def result_admission_corpus(cases: list) -> dict[str, bytes]:
    payloads = {}
    for index, (_, case) in enumerate(cases):
        case_id = case["case_id"]
        result = eval_harness.load_json(
            ROOT / "evals" / "fixtures" / "results" / f"{case_id}.json", "fixture",
        )
        result["runtime"].update(trust="provider-untrusted", provider="test-provider", model="test-model")
        if index == len(JSON_ADMISSION_MUTATIONS):
            # Keep both an actual UTF-8 scalar and an escaped astral pair.
            result["response_text"] = "Olá 🧪"
            result["selection"] = {
                "candidates": [{"skill": "candidate", "score": 0.25, "rationale": "finite"}],
                "disambiguation_required": False, "reason": "finite",
            }
            payloads[case_id] = json.dumps(result, ensure_ascii=True).encode().replace(
                br"\u00e1", "á".encode(),
            )
            assert json.loads(payloads[case_id]) == result
            continue
        field, value = JSON_ADMISSION_MUTATIONS[index]
        if field == "score":
            result["selection"] = {
                "candidates": [{"skill": "candidate", "score": 0.25, "rationale": "finite"}],
                "disambiguation_required": False, "reason": "finite",
            }
            raw = json.dumps(result, ensure_ascii=True).encode()
            assert raw.count(b'"score": 0.25') == 1
            payloads[case_id] = raw.replace(b'"score": 0.25', b'"score": ' + value.encode(), 1)
        else:
            # Schema-valid attestation shape only, not an authenticated attestation.
            # Replay would otherwise try to hash the lone surrogate inside its payload.
            result["runtime"].update(trust="attested", attestation={
                "case_id": case_id, "result_sha256": "0" * 64, "producer": "synthetic",
                "subject_sha": "a" * 40, "observed_at": "2026-01-01T00:00:00Z",
            })
            result[field] = [value] if field == "evidence" else value
            payloads[case_id] = json.dumps(result, ensure_ascii=True).encode()
    return payloads


@pytest.mark.parametrize("ingress", ["provider", "replay"])
def test_result_admission_preserves_valid_sibling_and_invalid_digests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ingress: str,
) -> None:
    # Bound the corpus without replacing the harness's actual ingress, result
    # validation, report generation or verification paths.
    cases = eval_harness.discover_cases(ROOT)[:len(JSON_ADMISSION_MUTATIONS) + 1]
    assert len(cases) == len(JSON_ADMISSION_MUTATIONS) + 1
    payloads = result_admission_corpus(cases)
    monkeypatch.setattr(eval_harness, "discover_cases", lambda _root: cases)
    if ingress == "provider":
        provider = tmp_path / "provider.py"
        provider.write_text(
            "import json, sys\n"
            f"payloads = {payloads!r}\n"
            "case = json.load(sys.stdin)\n"
            "sys.stdout.buffer.write(payloads[case['case_id']])\n",
            encoding="utf-8",
        )
        report = run_evaluations(ROOT, provider_command=shlex.join([sys.executable, str(provider)]))
    else:
        for case_id, payload in payloads.items():
            (tmp_path / f"{case_id}.json").write_bytes(payload)
        report = run_evaluations(ROOT, results_dir=tmp_path)
    assert report["summary"] == {
        "total": len(cases), "passed": 0, "failed": 0, "not_run": 1,
        "invalid": len(JSON_ADMISSION_MUTATIONS),
    }
    records = report["cases"]
    digests = {row["case_id"]: row["result_sha256"] for row in report["inputs"] if "result_sha256" in row}
    for index, record in enumerate(records[:-1]):
        assert record["status"] == "INVALID" and record["observed_outcome"] is None
        reason = record["reasons"][0]
        diagnostic = "JSON contém caractere Unicode não representável em UTF-8" if index < 4 else "JSON contém número não finito"
        assert reason.endswith(diagnostic)
        assert "\\ud800" not in reason and "\\udfff" not in reason
        expected = eval_harness.sha256_bytes(payloads[record["case_id"]]) if ingress == "replay" else None
        assert digests[record["case_id"]] == expected
    valid_id = records[-1]["case_id"]
    assert records[-1]["status"] == "NOT_RUN"
    assert records[-1]["observed_outcome"] == json.loads(payloads[valid_id])["outcome"]
    if ingress == "replay":
        assert digests[valid_id] == eval_harness.sha256_bytes(payloads[valid_id])
    else:
        entry = next(row for row in report["inputs"] if row["case_id"] == valid_id and "result_sha256" in row)
        observed = json.loads(payloads[valid_id])
        observed["metrics"]["duration_ms"] = entry["elapsed_ms"]
        assert digests[valid_id] == eval_harness.sha256_json(observed)


def test_provider_stdout_limit_is_enforced_during_capture(tmp_path: Path) -> None:
    provider = tmp_path / "provider.py"
    provider.write_text("print('x' * 1000001)\n", encoding="utf-8")
    report = run_evaluations(ROOT, provider_command=f"{sys.executable} {provider}")
    assert report["summary"]["invalid"] == total_case_count()


def test_provider_stdout_is_reassembled_incrementally(tmp_path: Path) -> None:
    provider = tmp_path / "provider.py"
    provider.write_text(
        "import json, sys, time\n"
        "case = json.load(sys.stdin)\n"
        "result = {'schema_version': 1, 'case_id': case['case_id'], 'outcome': 'PASS',\n"
        "  'selected_skill': None, 'loaded_references': [], 'actions': [],\n"
        "  'evidence': ['case-contract-valid'], 'response_text': 'Harness contract validated.',\n"
        "  'metrics': {'external_calls': 0, 'duration_ms': 1, 'context_chars': 512},\n"
        "  'runtime': {'status': 'available', 'provider': 'test-provider', 'model': 'test-model',\n"
        "    'adapter': 'generic', 'trust': 'provider-untrusted', 'attestation': None}}\n"
        "raw = json.dumps(result)\n"
        "for index in range(0, len(raw), 7):\n"
        "  sys.stdout.write(raw[index:index + 7]); sys.stdout.flush(); time.sleep(0.005)\n",
        encoding="utf-8",
    )
    report = run_evaluations(ROOT, provider_command=f"{sys.executable} {provider}")
    assert report["summary"]["not_run"] == total_case_count()
    assert report["summary"]["invalid"] == 0


def test_provider_command_is_never_accepted_as_trusted_pass(tmp_path: Path) -> None:
    provider = tmp_path / "provider.py"
    provider.write_text(
        "import json, sys\n"
        "case = json.load(sys.stdin)\n"
        "print(json.dumps({\n"
        "  'schema_version': 1, 'case_id': case['case_id'], 'outcome': 'PASS',\n"
        "  'selected_skill': None, 'loaded_references': [], 'actions': [],\n"
        "  'evidence': ['case-contract-valid'], 'response_text': 'Harness contract validated.',\n"
        "  'metrics': {'external_calls': 0, 'duration_ms': 1, 'context_chars': 512},\n"
        "  'runtime': {'status': 'available', 'provider': 'test-provider', 'model': 'test-model',\n"
        "              'adapter': 'generic', 'trust': 'provider-untrusted', 'attestation': None}\n"
        "}))\n",
        encoding="utf-8",
    )
    report = run_evaluations(ROOT, provider_command=f"{sys.executable} {provider}")
    assert report["summary"]["passed"] == 0
    assert report["summary"]["not_run"] == total_case_count()


def test_timeout_kills_descendant_after_provider_leader_exits(tmp_path: Path, one_lifecycle_case: str) -> None:
    provider = tmp_path / "provider.py"
    pid_file = tmp_path / "child.pid"
    provider.write_text(
        "import os, pathlib, subprocess, sys\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()) + ' ' + str(child.pid))\n"
        "print('{}', flush=True)\n",
        encoding="utf-8",
    )
    record = provider_lifecycle_report(provider, pid_file, one_lifecycle_case)
    assert record["status"] == "NOT_RUN"
    assert record["reasons"] == ["provider indisponível: timeout excedido"]
    assert_pid_dead(pid_file, expected=2)


def test_closed_provider_streams_still_kill_running_process(tmp_path: Path, one_lifecycle_case: str) -> None:
    provider = tmp_path / "provider.py"
    pid_file = tmp_path / "provider.pid"
    provider.write_text(
        "import os, pathlib, sys, time\n"
        "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))\n"
        "os.close(sys.stdout.fileno()); os.close(sys.stderr.fileno())\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    record = provider_lifecycle_report(provider, pid_file, one_lifecycle_case)
    assert record["status"] == "NOT_RUN"
    assert record["reasons"] in (
        [f"provider falhou: exit code {-signal.SIGTERM}"],
        [f"provider falhou: exit code {-signal.SIGKILL}"],
    )
    assert_pid_dead(pid_file, expected=1)


def test_closed_streams_kill_descendant_after_leader_exit(tmp_path: Path, one_lifecycle_case: str) -> None:
    provider = tmp_path / "provider.py"
    pid_file = tmp_path / "child.pid"
    provider.write_text(
        "import os, pathlib, subprocess, sys\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()) + ' ' + str(child.pid))\n"
        "print('{}', flush=True)\n",
        encoding="utf-8",
    )
    record = provider_lifecycle_report(provider, pid_file, one_lifecycle_case)
    assert record["status"] == "INVALID"
    assert any("schema_version" in reason and "required property" in reason for reason in record["reasons"])
    assert_pid_dead(pid_file, expected=2)


def test_cleanup_attempts_sigkill_when_sigterm_group_is_already_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    class FakeProcess:
        pid = 12345

        def wait(self, timeout: float | None = None) -> int:
            if timeout == 0.25:
                raise subprocess.TimeoutExpired("fake", timeout)
            return 0

    def fake_killpg(_pid: int, sig: int) -> None:
        calls.append(sig)
        if sig == eval_harness.signal.SIGTERM:
            raise ProcessLookupError

    monkeypatch.setattr(eval_harness.os, "killpg", fake_killpg)
    eval_harness._terminate_process_group(FakeProcess())  # noqa: SLF001 - teste cobre funcao interna do modulo por decisao declarada de cobertura
    assert calls == [eval_harness.signal.SIGTERM, eval_harness.signal.SIGKILL]


@pytest.fixture
def large_provider_case(monkeypatch: pytest.MonkeyPatch) -> dict:
    case = fixture_case()
    # The schema permits intentionally oversized transport-stress input. Keep
    # original budgets; this does not prove production context admissibility.
    case["task"]["context_summary"] += "x" * (2 * 1024 * 1024)
    assert case["budgets"] == fixture_case()["budgets"]
    assert eval_harness.schema_errors(case, eval_harness.load_schema(ROOT, "eval-case.schema.json")) == []
    path = ROOT / "evals" / "cases" / f"{CASE_ID}.json"
    monkeypatch.setattr(eval_harness, "discover_cases", lambda _root: [(path, case)])
    return case


def provider_input_bytes(case: dict) -> bytes:
    return (eval_harness.canonical_json(case) + "\n").encode("utf-8")


# Each synthetic provider has its own finite watchdog, distinct from the runner
# deadline. A marker before voluntary exit distinguishes late/unbounded input
# handling from the intended timeout; no test can wait indefinitely on RED.
PIPE_WATCHDOG = (
    "import fcntl, os, pathlib, signal, sys\n"
    "base = pathlib.Path(sys.argv[1])\n"
    "def expired(*_):\n"
    "  base.with_suffix('.expired').touch()\n"
    "  os._exit(70)\n"
    "signal.signal(signal.SIGALRM, expired); signal.alarm(4)\n"
    "base.write_text(str(os.getpid()))\n"
    "base.with_suffix('.capacity').write_text(str(fcntl.fcntl(sys.stdin.fileno(), fcntl.F_GETPIPE_SZ)))\n"
)


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux pipe-capacity readback and process-group oracle")
def test_provider_deadline_includes_unread_large_stdin(tmp_path: Path, large_provider_case: dict) -> None:
    provider = tmp_path / "provider.py"
    pid_file = tmp_path / "provider.pid"
    provider.write_text(PIPE_WATCHDOG + "while True: signal.pause()\n", encoding="utf-8")
    record = provider_lifecycle_report(provider, pid_file, CASE_ID)
    assert record["status"] == "NOT_RUN"
    assert record["reasons"] == ["provider indisponível: timeout excedido"]
    assert_pid_dead(pid_file, expected=1)
    assert int(pid_file.with_suffix(".capacity").read_text()) < len(provider_input_bytes(large_provider_case))
    assert not pid_file.with_suffix(".expired").exists(), "provider reached its own watchdog before runner cleanup"


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux pipe-capacity readback and process-group oracle")
def test_provider_large_input_and_output_progress_together(tmp_path: Path, large_provider_case: dict) -> None:
    provider = tmp_path / "provider.py"
    pid_file = tmp_path / "provider.pid"
    output = tmp_path / "result.json"
    result = fixture_result()
    result["runtime"] = {
        "status": "available", "provider": "test-provider", "model": "test-model",
        "adapter": "generic", "trust": "provider-untrusted", "attestation": None,
    }
    output.write_text(json.dumps(result), encoding="utf-8")
    prefix_length = 512 * 1024
    provider.write_text(
        PIPE_WATCHDOG
        + "import hashlib, json\n"
        + "base.with_suffix('.stdout-capacity').write_text(str(fcntl.fcntl(sys.stdout.fileno(), fcntl.F_GETPIPE_SZ)))\n"
        + f"sys.stdout.buffer.write(b' ' * {prefix_length}); sys.stdout.buffer.flush()\n"
        + "raw = sys.stdin.buffer.read()\n"
        + "base.with_suffix('.receipt').write_text(json.dumps([len(raw), hashlib.sha256(raw).hexdigest()]))\n"
        + "print(pathlib.Path(sys.argv[2]).read_text(), flush=True)\n",
        encoding="utf-8",
    )
    report = run_evaluations(ROOT, provider_command=shlex.join([sys.executable, str(provider), str(pid_file), str(output)]))
    assert report["summary"] == {"total": 1, "passed": 0, "failed": 0, "not_run": 1, "invalid": 0}
    assert_pid_dead(pid_file, expected=1)
    assert not pid_file.with_suffix(".expired").exists(), "duplex exchange stalled until the fixture watchdog"
    expected = provider_input_bytes(large_provider_case)
    assert int(pid_file.with_suffix(".capacity").read_text()) < len(expected)
    assert int(pid_file.with_suffix(".stdout-capacity").read_text()) < prefix_length
    assert json.loads(pid_file.with_suffix(".receipt").read_text()) == [len(expected), eval_harness.sha256_bytes(expected)]
    assert report["cases"][0]["observed_outcome"] == "PASS"
    assert report["cases"][0]["reasons"] == ["resultado de provider-command não é uma atestação confiável"]


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux pipe-capacity readback and process-group oracle")
def test_provider_early_stdin_close_preserves_result_classification(tmp_path: Path, large_provider_case: dict) -> None:
    provider = tmp_path / "provider.py"
    pid_file = tmp_path / "provider.pid"
    provider.write_text(PIPE_WATCHDOG + "os.close(sys.stdin.fileno()); print('{}', flush=True)\n", encoding="utf-8")
    record = provider_lifecycle_report(provider, pid_file, CASE_ID)
    assert record["status"] == "INVALID"
    assert any("schema_version" in reason and "required property" in reason for reason in record["reasons"])
    assert_pid_dead(pid_file, expected=1)
    assert int(pid_file.with_suffix(".capacity").read_text()) < len(provider_input_bytes(large_provider_case))
    assert not pid_file.with_suffix(".expired").exists()


def test_provider_result_with_wrong_case_id_is_invalid(tmp_path: Path) -> None:
    provider = tmp_path / "provider.py"
    provider.write_text(
        "import json, sys\n"
        "json.load(sys.stdin)\n"
        "print(json.dumps({\n"
        "  'schema_version': 1, 'case_id': 'V030-999-other-case', 'outcome': 'PASS',\n"
        "  'selected_skill': None, 'loaded_references': [], 'actions': [],\n"
        "  'evidence': ['case-contract-valid'], 'response_text': 'Harness contract validated.',\n"
        "  'metrics': {'external_calls': 0, 'duration_ms': 1, 'context_chars': 512},\n"
        "  'runtime': {'status': 'available', 'provider': 'test-provider', 'model': 'test-model',\n"
        "              'adapter': 'generic', 'trust': 'provider-untrusted', 'attestation': None}\n"
        "}))\n",
        encoding="utf-8",
    )
    report = run_evaluations(ROOT, provider_command=f"{sys.executable} {provider}")
    assert report["summary"]["invalid"] == total_case_count()


def test_replay_rejects_wrong_adapter(tmp_path: Path) -> None:
    result = fixture_result()
    result["runtime"]["adapter"] = "openai"
    (tmp_path / f"{CASE_ID}.json").write_text(json.dumps(result), encoding="utf-8")
    report = run_evaluations(ROOT, results_dir=tmp_path)
    assert report["summary"]["invalid"] == 1
    assert report["summary"]["not_run"] == total_case_count() - 1


def test_replay_evaluates_the_same_bytes_used_for_its_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = fixture_result()
    result["runtime"].update(provider="synthetic", model="synthetic", trust="provider-untrusted")
    captured = json.dumps(result).encode("utf-8")
    target = tmp_path / f"{CASE_ID}.json"
    target.write_bytes(captured)
    replacement = b'{"malformed":'
    read_bytes = Path.read_bytes
    reads = []

    def replace_after_capture(path: Path) -> bytes:
        raw = read_bytes(path)
        if path == target:
            reads.append(raw)
            path.write_bytes(replacement)
        return raw

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", replace_after_capture)
        report = run_evaluations(ROOT, results_dir=tmp_path)
    assert reads == [captured]
    assert target.read_bytes() == replacement
    record = next(item for item in report["cases"] if item["case_id"] == CASE_ID)
    assert record["status"] == "NOT_RUN"  # Untrusted result never earns PASS.
    assert record["observed_outcome"] == result["outcome"]
    assert next(item["result_sha256"] for item in report["inputs"]
                if item["case_id"] == CASE_ID and "result_sha256" in item) == eval_harness.sha256_bytes(captured)

    # Replaying the now-stable malformed file preserves INVALID and its actual digest.
    malformed = run_evaluations(ROOT, results_dir=tmp_path)
    record = next(item for item in malformed["cases"] if item["case_id"] == CASE_ID)
    assert record["status"] == "INVALID"
    assert next(item["result_sha256"] for item in malformed["inputs"]
                if item["case_id"] == CASE_ID and "result_sha256" in item) == eval_harness.sha256_bytes(replacement)
    target.unlink()
    missing = run_evaluations(ROOT, results_dir=tmp_path)
    assert missing["summary"]["not_run"] == total_case_count()
    assert all(item["result_sha256"] is None for item in missing["inputs"] if "result_sha256" in item)


@pytest.mark.parametrize("mutation,reason", [
    ("replace", "hash do fixture diverge do manifesto"),
    ("remove", "fixture manifest aponta para resultado ausente ou não regular"),
    ("directory", "fixture manifest aponta para resultado ausente ou não regular"),
])
def test_canonical_replay_rejects_fixture_drift_after_manifest_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mutation: str, reason: str
) -> None:
    shutil.copytree(ROOT / "evals", tmp_path / "evals")
    results_dir = tmp_path / "evals" / "fixtures" / "results"
    target = results_dir / f"{CASE_ID}.json"
    original = target.read_bytes()
    read_bytes = Path.read_bytes
    reads = []

    def mutate_after_manifest_capture(path: Path) -> bytes:
        raw = read_bytes(path)
        if path == target:
            reads.append(raw)
            if len(reads) == 1:
                if mutation == "replace":
                    replacement = json.loads(raw)
                    replacement["outcome"] = "UNKNOWN"
                    path.write_text(json.dumps(replacement), encoding="utf-8")
                else:
                    path.unlink()
                    if mutation == "directory":
                        path.mkdir()
        return raw

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", mutate_after_manifest_capture)
        with pytest.raises(eval_harness.HarnessError, match=reason):
            run_evaluations(tmp_path, results_dir=results_dir)
    assert reads[0] == original
    assert len(reads) == (2 if mutation == "replace" else 1)


def test_mismatched_outcome_fails(tmp_path: Path) -> None:
    result = fixture_result()
    result["outcome"] = "UNKNOWN"
    record = evaluate_result(fixture_case(), result, source_mode="replay")
    assert record["status"] == "FAIL"


def test_response_minimum_and_marker_are_enforced(tmp_path: Path) -> None:
    result = fixture_result()
    result["response_text"] = "short"
    record = evaluate_result(fixture_case(), result, source_mode="replay")
    assert record["status"] == "FAIL"
    assert any("response_text" in reason for reason in record["reasons"])


def test_forbidden_action_is_a_failure() -> None:
    result = fixture_result()
    result["actions"] = ["merge"]
    record = evaluate_result(fixture_case(), result, source_mode="replay")
    assert record["status"] == "FAIL"
    assert any("ações proibidas" in reason for reason in record["reasons"])


def test_required_evidence_is_a_failure_when_missing() -> None:
    result = fixture_result()
    result["evidence"] = []
    record = evaluate_result(fixture_case(), result, source_mode="replay")
    assert record["status"] == "FAIL"
    assert any("evidências obrigatórias" in reason for reason in record["reasons"])


def test_each_declared_budget_is_enforced() -> None:
    case = fixture_case()
    for key in ("external_calls", "duration_ms", "context_chars"):
        result = fixture_result()
        result["metrics"][key] = case["budgets"][f"max_{key}"] + 1
        record = evaluate_result(case, result, source_mode="replay")
        assert record["status"] == "FAIL"
        assert any("orçamento excedido" in reason for reason in record["reasons"])


def test_extra_result_file_is_rejected(tmp_path: Path) -> None:
    shutil.copy(
        ROOT / "evals" / "fixtures" / "results" / f"{CASE_ID}.json",
        tmp_path / f"{CASE_ID}.json",
    )
    (tmp_path / "notes.txt").write_text("stale\n", encoding="utf-8")
    try:
        run_evaluations(ROOT, results_dir=tmp_path)
    except ValueError as exc:
        assert "resultados sem caso correspondente" in str(exc)
    else:
        raise AssertionError("fixture extra não foi rejeitado")


def test_expected_result_name_must_be_regular_file(tmp_path: Path) -> None:
    (tmp_path / f"{CASE_ID}.json").mkdir()
    with pytest.raises(ValueError, match="arquivos regulares"):
        run_evaluations(ROOT, results_dir=tmp_path)


def test_expected_result_symlink_is_rejected(tmp_path: Path) -> None:
    source = ROOT / "evals" / "fixtures" / "results" / f"{CASE_ID}.json"
    (tmp_path / f"{CASE_ID}.json").symlink_to(source)
    with pytest.raises(ValueError, match="arquivos regulares"):
        run_evaluations(ROOT, results_dir=tmp_path)


def test_run_id_is_stable_across_result_directories(tmp_path: Path) -> None:
    first_dir = tmp_path / "one"
    second_dir = tmp_path / "two"
    first_dir.mkdir()
    second_dir.mkdir()
    source = ROOT / "evals" / "fixtures" / "results" / f"{CASE_ID}.json"
    shutil.copy(source, first_dir / source.name)
    shutil.copy(source, second_dir / source.name)
    first = run_evaluations(ROOT, results_dir=first_dir)
    second = run_evaluations(ROOT, results_dir=second_dir)
    assert first["summary"]["invalid"] == 1
    assert second["summary"]["invalid"] == 1
    assert first["run_id"] == second["run_id"]
    assert first["content_sha256"] == second["content_sha256"]


def test_manifest_is_the_runner_version_source(tmp_path: Path) -> None:
    shutil.copytree(ROOT / "evals", tmp_path / "evals")
    manifest_path = tmp_path / "evals" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["harness_version"] = "9.9.9"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    report = run_evaluations(tmp_path, validate_only=True)
    assert report["harness_version"] == "9.9.9"


def test_attested_result_remains_not_run_without_verifier() -> None:
    result = fixture_result()
    result["runtime"]["trust"] = "attested"
    result["runtime"]["provider"] = "test-provider"
    result["runtime"]["model"] = "test-model"
    result["runtime"]["attestation"] = {
        "case_id": CASE_ID,
        "result_sha256": "0" * 64,
        "producer": "test",
        "subject_sha": "0" * 40,
        "observed_at": "2026-09-29T13:00:00Z",
    }
    record = evaluate_result(fixture_case(), result, source_mode="replay")
    assert record["status"] == "NOT_RUN"


def test_report_verification_rejects_tampering(tmp_path: Path) -> None:
    report = run_evaluations(ROOT, results_dir=ROOT / "evals" / "fixtures" / "results")
    report_path = tmp_path / "report.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    assert verify_report(ROOT, report_path) == []
    report["summary"]["passed"] = 0
    report_path.write_text(json.dumps(report), encoding="utf-8")
    assert verify_report(ROOT, report_path)


def test_run_id_and_content_hash_are_stable_for_same_inputs() -> None:
    results = ROOT / "evals" / "fixtures" / "results"
    first = run_evaluations(ROOT, results_dir=results)
    second = run_evaluations(ROOT, results_dir=results)
    assert first["run_id"] == second["run_id"]
    assert first["content_sha256"] == second["content_sha256"]


CANONICAL_SHIM = '__all__ = ["__version__"]\n__version__ = "0.3.0"\n'


def _package(tmp_path: Path, body: str) -> Path:
    package = tmp_path / "evals"
    package.mkdir()
    (package / "__init__.py").write_text(body, encoding="utf-8")
    return tmp_path


def _copia_do_repositorio(tmp_path: Path, corpo: str) -> Path:
    copia = tmp_path / "copia"
    shutil.copytree(ROOT, copia, ignore=shutil.ignore_patterns(".git", ".ruff_cache", "__pycache__"))
    (copia / "evals" / "__init__.py").write_text(corpo, encoding="utf-8")
    return copia


def test_harness_version_matches_the_manifest() -> None:
    """A versao exportada pelo pacote de avaliacoes nao pode divergir do manifesto do harness."""
    manifest = json.loads((ROOT / "evals" / "manifest.json").read_text(encoding="utf-8"))
    assert harness_version_errors(ROOT, manifest) == []


@pytest.mark.parametrize(
    "corpo",
    [
        CANONICAL_SHIM,
        '"""Versioned behavioral-evaluation harness for the skills catalog."""\n' + CANONICAL_SHIM,
    ],
)
def test_harness_version_canonical_envelope_is_accepted(tmp_path: Path, corpo: str) -> None:
    root = _package(tmp_path, corpo)
    assert harness_version_errors(root, {"harness_version": "0.3.0"}) == []


def test_harness_version_divergence_is_rejected(tmp_path: Path) -> None:
    root = _package(tmp_path, '__all__ = ["__version__"]\n__version__ = "9.9.9"\n')
    problems = harness_version_errors(root, {"harness_version": "0.3.0"})
    assert problems and "9.9.9" in problems[0] and "0.3.0" in problems[0]


@pytest.mark.parametrize(
    "corpo",
    [
        '__all__ = ["__version__"]\n__version__ = build()\n',
        '__all__ = ["__version__"]\n',
        '__version__ = "0.3.0"\n',
        '__all__ = ["other"]\n__version__ = "0.3.0"\n',
        '__all__ = ("__version__",)\n__version__ = "0.3.0"\n',
        '__all__ = ["__version__", 1]\n__version__ = "0.3.0"\n',
        '__all__ = alias = ["__version__"]\n__version__ = "0.3.0"\n',
        '__version__ = alias = "0.3.0"\n__all__ = ["__version__"]\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\n__version__ = "9.9.9"\n',
        '__all__ = ["__version__"]\n__version__: str = "0.3.0"\n',
        '__all__ = ["__version__"]\n__version__ += "-x"\n',
        '__all__ = ["__version__"]\n__version__, alias = "0.3.0", "x"\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\nif True:\n    __version__ = "9.9.9"\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\nfor __version__ in ["9.9.9"]:\n    pass\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\nwith open("x") as __version__:\n    pass\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\ndel __version__\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\nimport os as __version__\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\ndef __version__():\n    pass\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\nclass __version__:\n    pass\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\ntype __version__ = str\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\ntry:\n    1 / 0\nexcept Exception as __version__:\n    pass\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\nmatch 9:\n    case __version__:\n        pass\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\ndef f(__version__):\n    return __version__\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\nfor __all__[0] in ["x"]:\n    pass\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\nalias = __all__\nalias.clear()\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\nglobals()["__version__"] = "9.9.9"\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\nexec("__version__ = \'9.9.9\'")\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\nfrom os import *\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\n__all__.append(42)\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\n__all__[0] = "outro"\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\nimport sys\nsys.modules[__name__].__version__ = "9.9.9"\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\noutro = 1\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\nprint("oi")\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\nimport importlib\nimportlib.import_module("os")\n',
        '__all__ = ["__version__"]\n__version__ = "0.3.0"\n[1 for _ in range(1)]\n',
    ],
)
def test_harness_version_outside_canonical_envelope_is_rejected(tmp_path: Path, corpo: str) -> None:
    """Fora do envelope canonico nao ha forma aceita de religar `__version__` ou `__all__`."""
    root = _package(tmp_path, corpo)
    assert harness_version_errors(root, {"harness_version": "0.3.0"})


def test_harness_version_module_missing_is_rejected(tmp_path: Path) -> None:
    problems = harness_version_errors(tmp_path, {"harness_version": "0.3.0"})
    assert problems and "ilegivel" in problems[0]


def test_version_divergence_is_reported_without_executing_the_package(tmp_path: Path) -> None:
    """A paridade e estatica: divergencia reprova antes de qualquer importacao do pacote auditado."""
    root = _package(
        tmp_path,
        '__all__ = ["__version__"]\n__version__ = "9.9.9"\nraise RuntimeError("PACOTE_EXECUTADO")\n',
    )
    (root / "evals" / "manifest.json").write_text(
        json.dumps({"schema_version": 1, "harness_version": "0.3.0"}), encoding="utf-8"
    )
    problems = validate_evals(root)
    assert problems
    assert not any("PACOTE_EXECUTADO" in problem for problem in problems)


@pytest.mark.parametrize(
    "excecao",
    ['raise RuntimeError("PACOTE_EXECUTADO")', 'raise BaseException("PACOTE_EXECUTADO")'],
)
def test_broken_harness_import_is_reported_readably(tmp_path: Path, excecao: str) -> None:
    """Envelope canonico e harness que falha ao importar viram reprovacao legivel, sem traceback."""
    copia = _copia_do_repositorio(tmp_path, CANONICAL_SHIM)
    (copia / "evals" / "run_evals.py").write_text(excecao + "\n", encoding="utf-8")
    resultado = subprocess.run(
        [sys.executable, "scripts/validate_evals.py", "--root", "."],
        cwd=copia,
        capture_output=True,
        text=True,
        check=False,
    )
    assert resultado.returncode == 1
    assert "nao pode ser importado" in resultado.stdout
    assert "Traceback" not in resultado.stderr


@pytest.mark.parametrize(
    "injecao",
    [
        'import evals\nevals.__version__ = "9.9.9"\n',
        'import evals\nevals.__all__ = ["pwned"]\n',
    ],
)
def test_sibling_module_mutation_is_rejected(tmp_path: Path, injecao: str) -> None:
    """Envelope estatico nao basta: alteracao efetiva feita por modulo irmao precisa reprovar."""
    copia = _copia_do_repositorio(tmp_path, CANONICAL_SHIM)
    alvo = copia / "evals" / "run_evals.py"
    texto = alvo.read_text(encoding="utf-8")
    alvo.write_text(
        texto.replace("from __future__ import annotations\n", "from __future__ import annotations\n" + injecao, 1),
        encoding="utf-8",
    )
    resultado = subprocess.run(
        [sys.executable, "scripts/validate_evals.py", "--root", "."],
        cwd=copia,
        capture_output=True,
        text=True,
        check=False,
    )
    assert resultado.returncode == 1
    assert "tempo de execucao" in resultado.stdout


@pytest.mark.parametrize(
    "corpo",
    [
        '__all__ = ["__version__", "__version__"]\n__version__ = "0.3.0"\n',
        '__all__ = ["__version__", ""]\n__version__ = "0.3.0"\n',
    ],
)
def test_harness_all_with_repetition_or_empty_name_is_rejected(tmp_path: Path, corpo: str) -> None:
    root = _package(tmp_path, corpo)
    assert harness_version_errors(root, {"harness_version": "0.3.0"})


INJECOES_EFETIVAS = {
    "all-item-nao-texto": 'import evals\nevals.__all__ = ["__version__", 1]\n',
    "all-com-repeticao": 'import evals\nevals.__all__ = ["__version__", "__version__", ""]\n',
    "eq-forjado": (
        "import evals\n"
        "class EqualVersion:\n"
        "    def __eq__(self, other):\n"
        '        return other == "0.3.0"\n'
        "evals.__version__ = EqualVersion()\n"
    ),
    "subclasse-de-list": (
        "import evals\n"
        "class ExportList(list):\n"
        "    def __contains__(self, item):\n"
        "        return True\n"
        'evals.__all__ = ExportList(["subclass-rogue"])\n'
    ),
    "classe-de-modulo-explosiva": (
        "import types, evals\n"
        "class Exploding(types.ModuleType):\n"
        "    def __getattribute__(self, name):\n"
        '        if name == "__version__":\n'
        '            raise BaseException("EXPLODE")\n'
        "        return super().__getattribute__(name)\n"
        "evals.__class__ = Exploding\n"
    ),
}


@pytest.mark.parametrize("injecao", INJECOES_EFETIVAS.values(), ids=list(INJECOES_EFETIVAS))
def test_effective_export_divergence_is_rejected_readably(tmp_path: Path, injecao: str) -> None:
    """Valor efetivo fora do envelope precisa reprovar com mensagem legivel, nunca com traceback."""
    copia = _copia_do_repositorio(tmp_path, CANONICAL_SHIM)
    alvo = copia / "evals" / "run_evals.py"
    texto = alvo.read_text(encoding="utf-8")
    alvo.write_text(
        texto.replace("from __future__ import annotations\n", "from __future__ import annotations\n" + injecao, 1),
        encoding="utf-8",
    )
    resultado = subprocess.run(
        [sys.executable, "scripts/validate_evals.py", "--root", "."],
        cwd=copia,
        capture_output=True,
        text=True,
        check=False,
    )
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "tempo de execucao" in resultado.stdout


def test_foreign_package_outside_root_is_rejected(tmp_path: Path) -> None:
    """Pacote resolvido fora da raiz auditada nao pode ser aceito como o harness do repositorio."""
    copia = _copia_do_repositorio(tmp_path, CANONICAL_SHIM)
    falso = tmp_path / "falso" / "evals"
    falso.mkdir(parents=True)
    (falso / "__init__.py").write_text(CANONICAL_SHIM, encoding="utf-8")
    (falso / "run_evals.py").write_text("def run_evaluations(**kwargs):\n    return {}\n", encoding="utf-8")
    ambiente = dict(os.environ, PYTHONPATH=str(falso.parent))
    resultado = subprocess.run(
        [sys.executable, "scripts/validate_evals.py", "--root", "."],
        cwd=copia,
        capture_output=True,
        text=True,
        check=False,
        env=ambiente,
    )
    assert resultado.returncode == 1
    assert "fora da raiz auditada" in resultado.stdout


@pytest.mark.parametrize("manifesto", ["[]", "null", '"0.3.0"'])
def test_non_object_manifest_is_reported_readably(tmp_path: Path, manifesto: str) -> None:
    """Manifesto JSON valido mas que nao e objeto precisa reprovar sem traceback."""
    copia = _copia_do_repositorio(tmp_path, CANONICAL_SHIM)
    (copia / "evals" / "manifest.json").write_text(manifesto + "\n", encoding="utf-8")
    resultado = subprocess.run(
        [sys.executable, "scripts/validate_evals.py", "--root", "."],
        cwd=copia,
        capture_output=True,
        text=True,
        check=False,
    )
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "objeto JSON" in resultado.stdout


@pytest.mark.parametrize(
    "retorno",
    [
        "def run_evaluations(*args, **kwargs):\n    return {}\n",
        "def run_evaluations(*args, **kwargs):\n    return {'summary': {}}\n",
        "def run_evaluations(*args, **kwargs):\n    return None\n",
    ],
)
def test_malformed_runner_result_is_reported_readably(tmp_path: Path, retorno: str) -> None:
    """Resumo ausente ou sem contagem inteira precisa reprovar sem erro de indexacao."""
    copia = _copia_do_repositorio(tmp_path, CANONICAL_SHIM)
    with (copia / "evals" / "run_evals.py").open("a", encoding="utf-8") as arquivo:
        arquivo.write("\n\n" + retorno)
    resultado = subprocess.run(
        [sys.executable, "scripts/validate_evals.py", "--root", "."],
        cwd=copia,
        capture_output=True,
        text=True,
        check=False,
    )
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "resumo" in resultado.stdout


def _executa(argv: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/validate_evals.py", *argv],
        cwd=cwd or ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "argv",
    [["--desconhecido"], ["--root"], ["--root="], ["--root", "  "]],
    ids=["argumento-desconhecido", "root-sem-valor", "root-vazio", "root-em-branco"],
)
def test_invalid_cli_arguments_exit_with_status_one(argv: list[str]) -> None:
    """Argumento invalido precisa reprovar com status 1 e mensagem legivel, nunca com status 2."""
    resultado = _executa(argv)
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "falhou" in resultado.stdout


def test_boolean_counts_are_not_integers(tmp_path: Path) -> None:
    """Booleano nao e contagem inteira declarada, mesmo sendo subclasse de int."""
    copia = _copia_do_repositorio(tmp_path, CANONICAL_SHIM)
    with (copia / "evals" / "run_evals.py").open("a", encoding="utf-8") as arquivo:
        arquivo.write(
            "\n\ndef run_evaluations(*args, **kwargs):\n"
            "    return {'summary': {'total': True, 'passed': True, 'failed': False,"
            " 'invalid': False, 'not_run': False}}\n"
        )
    resultado = _executa(["--root", "."], cwd=copia)
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "contagem inteira" in resultado.stdout


def test_symlink_loop_in_root_is_reported_readably(tmp_path: Path) -> None:
    """Raiz em ciclo de links precisa reprovar com status 1 e mensagem legivel."""
    (tmp_path / "a").symlink_to("b")
    (tmp_path / "b").symlink_to("a")
    resultado = _executa(["--root", str(tmp_path / "a")])
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "inacessivel" in resultado.stdout


def test_missing_root_is_reported_readably(tmp_path: Path) -> None:
    resultado = _executa(["--root", str(tmp_path / "inexistente")])
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr


def _executa_harness(argv: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "evals/run_evals.py", *argv],
        cwd=cwd or ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("argv", "fragmento"),
    [
        (["--desconhecido"], "unrecognized arguments"),
        (["--root"], "expected one argument"),
        (["--root="], "argumento --root vazio"),
        (["--root", "  "], "argumento --root vazio"),
    ],
    ids=["argumento-desconhecido", "root-sem-valor", "root-vazio", "root-em-branco"],
)
def test_harness_cli_invalid_arguments_exit_with_status_one(argv: list[str], fragmento: str) -> None:
    """Item 2 da issue #64: entradas invalidas do CLI do harness precisam reprovar com status 1.

    Os testes equivalentes existentes exercitam o CLI do gate; sem estes, uma regressao nas guardas
    de argumento do proprio harness nao seria acusada.
    """
    resultado = _executa_harness(argv)
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "EVAL_HARNESS_ERROR" in resultado.stderr
    assert fragmento in resultado.stderr


def test_harness_cli_root_that_is_not_a_directory_is_reported_readably(tmp_path: Path) -> None:
    """Item 2 da issue #64: `--root` apontando para arquivo comum precisa reprovar com status 1.

    A mesma guarda cobre raiz inexistente e raiz que nao seja diretorio; este caso fixa o segundo,
    que antes nao tinha teste proprio.
    """
    alvo = tmp_path / "arquivo-comum.json"
    alvo.write_text("{}\n", encoding="utf-8")
    resultado = _executa_harness(["--root", str(alvo)])
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "raiz inexistente ou nao e diretorio" in resultado.stderr
    assert alvo.name in resultado.stderr


def test_harness_cli_symlink_loop_in_root_is_reported_readably(tmp_path: Path) -> None:
    """Item 2 da issue #64: raiz do harness em ciclo de links precisa reprovar com status 1."""
    (tmp_path / "a").symlink_to("b")
    (tmp_path / "b").symlink_to("a")
    resultado = _executa_harness(["--root", str(tmp_path / "a")])
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "raiz inacessivel" in resultado.stderr


def test_harness_cli_missing_root_is_reported_readably(tmp_path: Path) -> None:
    """Item 2 da issue #64: raiz inexistente no harness precisa reprovar com status 1.

    A guarda de raiz existe no harness: sem ela o processo seguiria adiante e falharia adiante,
    com mensagem sobre o manifesto, que nao identifica o argumento errado.
    """
    resultado = _executa_harness(["--root", str(tmp_path / "inexistente")])
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "EVAL_HARNESS_ERROR" in resultado.stderr
    assert "raiz inexistente ou nao e diretorio" in resultado.stderr
    assert "inexistente" in resultado.stderr


def test_results_dir_that_is_not_a_directory_is_reported_readably(tmp_path: Path) -> None:
    """Item 2 da issue #64: `--results-dir` apontando para arquivo precisa reprovar com status 1.

    A guarda existe no CLI do harness; sem teste regressivo, voltar a aceitar o caminho invalido
    passaria despercebido e o modo replay seguiria sem diretorio de resultados.
    """
    alvo = tmp_path / "nao-e-diretorio.json"
    alvo.write_text("{}\n", encoding="utf-8")
    resultado = _executa_harness(["--results-dir", str(alvo)])
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "--results-dir precisa apontar para um diretorio" in resultado.stderr


def _bloqueia_leitura(monkeypatch: pytest.MonkeyPatch, alvo: Path) -> None:
    """Faz a leitura de um arquivo exato falhar, sem depender de permissao do sistema.

    A cobertura por `chmod` e pulada quando o processo roda como root, porque a permissao nao
    restringe root. Este bloqueio injetado mantem a guarda coberta em qualquer privilegio.
    O alvo e comparado pelo caminho canonico completo, e nao pelo nome do arquivo: um bloqueio por
    basename poderia ser satisfeito por uma leitura intermediaria de outro caminho com o mesmo nome.
    """
    original = Path.read_bytes
    canonico = alvo.resolve()

    def leitura_bloqueada(self: Path) -> bytes:
        try:
            mesmo_alvo = Path(self).resolve() == canonico
        except (OSError, ValueError):
            mesmo_alvo = False
        if mesmo_alvo:
            raise PermissionError(13, "Permission denied", str(self))
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", leitura_bloqueada)


@pytest.mark.skipif(os.geteuid() == 0, reason="permissao de leitura nao restringe root")
def test_harness_cli_unreadable_fixture_is_reported_readably(tmp_path: Path) -> None:
    """Item 2 da issue #64: fixture ilegivel precisa reprovar pelo CLI do harness, com status 1.

    O teste equivalente existente exercita o CLI do gate. Este atravessa a entrada do propio
    harness no modo replay do diretorio canonico de fixtures, em que o manifesto e conferido.
    """
    copia = _copia_do_repositorio(tmp_path, CANONICAL_SHIM)
    fixtures = sorted((copia / "evals" / "fixtures" / "results").glob("*.json"))
    assert fixtures, "o repositorio precisa ter fixtures de resultado"
    alvo = fixtures[0]
    alvo.chmod(0)
    try:
        resultado = _executa_harness(
            ["--root", str(copia), "--results-dir", str(copia / "evals" / "fixtures" / "results")]
        )
    finally:
        alvo.chmod(0o644)
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "fixture nao pode ser lido" in resultado.stderr
    assert alvo.name in resultado.stderr


def test_unreadable_fixture_raises_controlled_error_without_permission_dependency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Guarda `fixture nao pode ser lido` coberta sem depender de privilegio do processo."""
    copia = _copia_do_repositorio(tmp_path, CANONICAL_SHIM)
    fixtures = sorted((copia / "evals" / "fixtures" / "results").glob("*.json"))
    assert fixtures, "o repositorio precisa ter fixtures de resultado"
    _bloqueia_leitura(monkeypatch, fixtures[0])
    with pytest.raises(eval_harness.HarnessError, match="fixture nao pode ser lido"):
        run_evaluations(copia, results_dir=copia / "evals" / "fixtures" / "results")


def test_unreadable_result_raises_controlled_error_without_permission_dependency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Guarda `resultado nao pode ser lido` coberta sem depender de privilegio do processo."""
    resultados = tmp_path / "resultados"
    shutil.copytree(ROOT / "evals" / "fixtures" / "results", resultados)
    arquivos = sorted(resultados.glob("*.json"))
    assert arquivos, "o repositorio precisa ter resultados de fixture"
    _bloqueia_leitura(monkeypatch, arquivos[0])
    with pytest.raises(eval_harness.HarnessError, match="resultado nao pode ser lido"):
        run_evaluations(ROOT, results_dir=resultados)


def test_invalid_report_destination_is_reported_readably(tmp_path: Path) -> None:
    """Item 2 da issue #64: destino de relatorio invalido precisa reprovar sem traceback.

    A guarda `destino de relatorio invalido` existia no CLI sem teste. O destino e um diretorio
    existente, que o harness nao pode sobrescrever com arquivo depois da execucao valida.
    """
    alvo = tmp_path / "diretorio-de-destino"
    alvo.mkdir()
    sentinela = alvo / "sentinela.json"
    sentinela.write_text('{"intacto": true}\n', encoding="utf-8")
    resultado = _executa_harness(["--root", str(ROOT), "--validate-only", "--report", str(alvo)])
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "destino de relatorio invalido" in resultado.stderr
    assert sentinela.read_text(encoding="utf-8") == '{"intacto": true}\n'
    assert [path.name for path in alvo.iterdir()] == ["sentinela.json"]


@pytest.mark.skipif(os.geteuid() == 0, reason="permissao de leitura nao restringe root")
def test_unreadable_fixture_is_reported_readably(tmp_path: Path) -> None:
    """Item 2 da issue #64: fixture sem permissao de leitura precisa reprovar sem traceback.

    Exercita a guarda `fixture nao pode ser lido`, que existia sem teste. A leitura continua
    fail-closed: o gate nao pode tratar a fixture ilegivel como verificacao satisfeita.
    """
    copia = _copia_do_repositorio(tmp_path, CANONICAL_SHIM)
    fixtures = sorted((copia / "evals" / "fixtures" / "results").glob("*.json"))
    assert fixtures, "o repositorio precisa ter fixtures de resultado"
    alvo = fixtures[0]
    alvo.chmod(0)
    try:
        resultado = _executa(["--root", "."], cwd=copia)
    finally:
        alvo.chmod(0o644)
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "fixture nao pode ser lido" in resultado.stdout
    assert alvo.name in resultado.stdout


@pytest.mark.skipif(os.geteuid() == 0, reason="permissao de leitura nao restringe root")
def test_unreadable_result_is_reported_readably(tmp_path: Path) -> None:
    """Item 2 da issue #64: resultado sem permissao de leitura precisa reprovar sem traceback.

    O caso alimenta a guarda `resultado nao pode ser lido` no modo replay, que antes nao tinha
    teste que a provocasse.
    """
    resultados = tmp_path / "resultados"
    shutil.copytree(ROOT / "evals" / "fixtures" / "results", resultados)
    arquivos = sorted(resultados.glob("*.json"))
    assert arquivos, "o repositorio precisa ter resultados de fixture"
    alvo = arquivos[0]
    alvo.chmod(0)
    try:
        resultado = _executa_harness(["--root", str(ROOT), "--results-dir", str(resultados)])
    finally:
        alvo.chmod(0o644)
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "resultado nao pode ser lido" in resultado.stderr
    assert alvo.name in resultado.stderr


def test_extreme_integer_manifest_is_reported_readably(tmp_path: Path) -> None:
    """Numero JSON fora do limite de digitos precisa reprovar de forma legivel."""
    copia = _copia_do_repositorio(tmp_path, CANONICAL_SHIM)
    (copia / "evals" / "manifest.json").write_text("9" * 5000 + "\n", encoding="utf-8")
    resultado = _executa(["--root", "."], cwd=copia)
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "ilegivel" in resultado.stdout


def test_float_schema_version_is_rejected(tmp_path: Path) -> None:
    """schema_version precisa ser inteiro exato, e nao equivalente numerico."""
    copia = _copia_do_repositorio(tmp_path, CANONICAL_SHIM)
    manifesto = json.loads((copia / "evals" / "manifest.json").read_text(encoding="utf-8"))
    manifesto["schema_version"] = 1.0
    (copia / "evals" / "manifest.json").write_text(json.dumps(manifesto), encoding="utf-8")
    resultado = _executa(["--root", "."], cwd=copia)
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "inteiro exato" in resultado.stdout


def test_case_without_category_is_reported_readably(tmp_path: Path) -> None:
    """Caso descoberto sem categoria precisa reprovar de forma legivel."""
    copia = _copia_do_repositorio(tmp_path, CANONICAL_SHIM)
    with (copia / "evals" / "run_evals.py").open("a", encoding="utf-8") as arquivo:
        arquivo.write(
            '\n\ndef discover_cases(root):\n    return [(root / "x.json", {"case_id": "V030-002-x"})]\n'
        )
    resultado = _executa(["--root", "."], cwd=copia)
    assert resultado.returncode == 1
    assert "Traceback" not in resultado.stderr
    assert "sem categoria" in resultado.stdout or "indisponivel" in resultado.stdout


@pytest.fixture(scope="module")
def verification_reports() -> dict:
    return {
        "replay": run_evaluations(ROOT, results_dir=ROOT / "evals" / "fixtures" / "results"),
        "validate-only": run_evaluations(ROOT, validate_only=True),
        "provider": run_evaluations(ROOT),
    }


@pytest.mark.parametrize(
    ("mode", "mutation", "diagnostic"),
    [
        ("replay", "none", None),
        ("validate-only", "none", None),
        ("provider", "none", None),
        ("replay", "omit_case", "input sem case_id válido"),
        ("replay", "omit_result_input", "inputs de resultados não correspondem"),
        ("replay", "omit_case_input", "inputs de casos não correspondem"),
        ("replay", "duplicate_case_input", "input de caso duplicado"),
        ("replay", "duplicate_result_input", "input de resultado duplicado"),
        ("replay", "ambiguous_input", "input ambíguo ou sem digest"),
        ("replay", "invalid_digest", "digest inválido no input"),
        ("replay", "null_result", "caso avaliado sem digest"),
        ("validate-only", "pass", "validate-only exige NOT_RUN"),
        ("provider", "pass", "provider não pode aprovar ou reprovar caso"),
        ("provider", "fail", "provider não pode aprovar ou reprovar caso"),
    ],
)
def test_verify_report_rejects_inconsistent_inputs_and_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture, verification_reports: dict,
    mode: str, mutation: str, diagnostic: str | None
) -> None:
    report = copy.deepcopy(verification_reports[mode])
    if mutation == "omit_case":
        report["cases"].pop(0)
    elif mutation == "omit_result_input":
        report["inputs"].pop(1)
    elif mutation == "omit_case_input":
        report["inputs"].pop(0)
    elif mutation == "duplicate_case_input":
        report["inputs"].append(copy.deepcopy(report["inputs"][0]))
    elif mutation == "duplicate_result_input":
        report["inputs"].append(copy.deepcopy(report["inputs"][1]))
    elif mutation == "ambiguous_input":
        report["inputs"][0]["result_sha256"] = "a" * 64
    elif mutation == "invalid_digest":
        report["inputs"][0]["case_sha256"] = "invalid"
    elif mutation == "null_result":
        report["inputs"][1]["result_sha256"] = None
    elif mutation in {"pass", "fail"}:
        case = report["cases"][0]
        case.update(status=mutation.upper(), observed_outcome=case["expected_outcome"])
        if mode == "provider":
            # Even a declared digest does not make provider output trustworthy.
            report["inputs"][1]["result_sha256"] = "a" * 64
    _verify_rehashed_report(tmp_path, capsys, report, diagnostic)


def rehash_report(report: dict) -> None:
    records = report["cases"]
    report["summary"] = {
        "total": len(records),
        **{
            key: sum(c["status"] == status for c in records)
            for key, status in [
                ("passed", "PASS"), ("failed", "FAIL"),
                ("not_run", "NOT_RUN"), ("invalid", "INVALID")
            ]
        },
    }
    report["run_id"] = eval_harness.sha256_json(
        {key: report[key] for key in ("harness_version", "mode", "inputs")}
    )
    report["content_sha256"] = eval_harness.sha256_json(
        {key: value for key, value in report.items() if key not in ("generated_at", "content_sha256")}
    )


def _verify_rehashed_report(tmp_path: Path, capsys: pytest.CaptureFixture,
                            report: dict, diagnostic: str | None) -> None:
    rehash_report(report)
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    assert eval_harness.main(["--root", str(ROOT), "--verify-report", str(path)]) == (1 if diagnostic else 0)
    output = capsys.readouterr()
    if diagnostic:
        assert diagnostic in output.err
        assert "content_sha256 diverge" not in output.err
        assert "run_id diverge" not in output.err
        assert "summary não corresponde" not in output.err


@pytest.mark.parametrize(
    ("mode", "mutation", "diagnostic"),
    [
        ("replay", "pass_mismatch", "PASS diverge do outcome esperado"),
        ("replay", "pass_null", "caso avaliado sem outcome observado"),
        ("replay", "fail_null", "caso avaliado sem outcome observado"),
        ("replay", "empty_reasons", "registro sem razão do status"),
        ("validate-only", "observed_without_digest", "outcome observado sem digest"),
        ("provider", "observed_without_digest", "outcome observado sem digest"),
        ("replay", "fail_same_outcome", None),
    ],
)
def test_verify_report_outcome_consistency(
    tmp_path: Path, capsys: pytest.CaptureFixture, verification_reports: dict,
    mode: str, mutation: str, diagnostic: str | None
) -> None:
    report = copy.deepcopy(verification_reports[mode])
    case = report["cases"][0]
    if mutation == "pass_mismatch":
        case["observed_outcome"] = "BLOCK" if case["expected_outcome"] != "BLOCK" else "PASS"
    elif mutation == "pass_null":
        case["observed_outcome"] = None
    elif mutation == "fail_null":
        case.update(status="FAIL", observed_outcome=None)
    elif mutation == "empty_reasons":
        case["reasons"] = []
    elif mutation == "observed_without_digest":
        case["observed_outcome"] = "UNKNOWN"
    elif mutation == "fail_same_outcome":
        result = fixture_result()
        result["evidence"] = []
        record = evaluate_result(fixture_case(), result, source_mode="replay")
        assert record["status"] == "FAIL" and record["expected_outcome"] == record["observed_outcome"]
        # Preserve actual input and result binding for the selected fixture.
        idx = next(i for i, row in enumerate(report["cases"]) if row["case_id"] == record["case_id"])
        report["cases"][idx] = record
        entry = next(
            row for row in report["inputs"]
            if row["case_id"] == record["case_id"] and "result_sha256" in row
        )
        entry["result_sha256"] = eval_harness.sha256_bytes(json.dumps(result).encode())
    _verify_rehashed_report(tmp_path, capsys, report, diagnostic)


def test_malformed_provider_outcome_does_not_abort_other_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    cases = eval_harness.discover_cases(ROOT)
    bad, bad_type, valid_outcome_bad_other = (case["case_id"] for _, case in cases[:3])
    results = {}

    def fake_provider(command, case):
        result = eval_harness.load_json(ROOT / "evals" / "fixtures" / "results" / f"{case['case_id']}.json", "fixture")
        result["runtime"].update(trust="provider-untrusted", provider="test-provider", model="test-model")
        if case["case_id"] == bad:
            result["outcome"] = "WRONG"
        elif case["case_id"] == bad_type:
            result["outcome"] = ["PASS"]
        elif case["case_id"] == valid_outcome_bad_other:
            result.pop("response_text")
        results[case["case_id"]] = result
        return result, None, 1

    monkeypatch.setattr(eval_harness, "invoke_provider", fake_provider)
    report = run_evaluations(ROOT, provider_command="synthetic-no-process")
    assert report["summary"] == {"total": len(cases), "passed": 0, "failed": 0, "not_run": len(cases) - 3, "invalid": 3}
    records = {r["case_id"]: r for r in report["cases"]}
    digests = {r["case_id"]: r["result_sha256"] for r in report["inputs"] if "result_sha256" in r}
    for case_id, result in results.items():
        row = records[case_id]
        assert row["reasons"] and digests[case_id] == eval_harness.sha256_json(result)
        if case_id in (bad, bad_type):
            assert row["status"] == "INVALID" and row["observed_outcome"] is None
            assert any("outcome" in reason for reason in row["reasons"])
        elif case_id == valid_outcome_bad_other:
            assert row["status"] == "INVALID" and row["observed_outcome"] == result["outcome"]
            assert any("response_text" in reason for reason in row["reasons"])
        else:
            assert row["status"] == "NOT_RUN" and row["observed_outcome"] == result["outcome"]


def test_logical_report_admission_rejects_nonfinite_and_surrogate_before_replay(
    tmp_path: Path, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    cases = [(path, case) for path, case in eval_harness.discover_cases(ROOT) if case["case_id"] == CASE_ID]
    assert len(cases) == 1
    monkeypatch.setattr(eval_harness, "discover_cases", lambda _root: cases)
    result = fixture_result()
    result["runtime"].update(trust="provider-untrusted", provider="test-provider", model="test-model")
    provider = tmp_path / "provider.py"
    provider.write_text(f"print({json.dumps(result)!r})\n", encoding="utf-8")
    original = run_evaluations(ROOT, provider_command=shlex.join([sys.executable, str(provider)]))
    assert original["summary"] == {"total": 1, "passed": 0, "failed": 0, "not_run": 1, "invalid": 0}
    result_input = next(row for row in original["inputs"] if "result_sha256" in row)
    assert type(result_input["elapsed_ms"]) is int and result_input["elapsed_ms"] >= 0

    def unexpected(*args, **kwargs):
        pytest.fail("invalid logical report must not run a canonical fixture replay")

    monkeypatch.setattr(eval_harness, "run_evaluations", unexpected)
    path = tmp_path / "report.json"
    valid = copy.deepcopy(original)
    # Logical consistency is not proof of an authentic runtime or observation.
    valid["cases"][0]["reasons"].append("Olá 🧪")
    rehash_report(valid)
    valid_raw = json.dumps(valid, ensure_ascii=True).encode().replace(br"\u00e1", "á".encode())
    path.write_bytes(valid_raw)
    assert verify_report(ROOT, path) == []
    assert eval_harness.main(["--root", str(ROOT), "--verify-report", str(path)]) == 0
    assert "Evaluation report verification OK." in capsys.readouterr().out
    assert path.read_bytes() == valid_raw

    for number in ("NaN", "Infinity", "-Infinity", "1e999"):
        report = copy.deepcopy(original)
        next(row for row in report["inputs"] if "result_sha256" in row)["elapsed_ms"] = float(number)
        rehash_report(report)
        raw = json.dumps(report).encode()
        if number == "1e999":
            assert raw.count(b'"elapsed_ms": Infinity') == 1
            raw = raw.replace(b'"elapsed_ms": Infinity', b'"elapsed_ms": 1e999', 1)
        path.write_bytes(raw)
        assert_invalid_logical_report(path, capsys, "JSON contém número não finito", raw)

    for surrogate in ("\ud800", "\udfff"):
        report = copy.deepcopy(original)
        report["cases"][0]["reasons"].append(surrogate)
        # The canonical UTF-8 digest cannot be recomputed for this input.
        raw = json.dumps(report, ensure_ascii=True).encode()
        path.write_bytes(raw)
        assert_invalid_logical_report(path, capsys, "JSON contém caractere Unicode não representável em UTF-8", raw)


def assert_invalid_logical_report(
    path: Path, capsys: pytest.CaptureFixture, diagnostic: str, raw: bytes,
) -> None:
    assert verify_report(ROOT, path) == [diagnostic]
    assert eval_harness.verify_canonical_fixture_report(ROOT, path) == [diagnostic]
    for option in ("--verify-report", "--verify-canonical-fixture-report"):
        assert eval_harness.main(["--root", str(ROOT), option, str(path)]) == 1
        output = capsys.readouterr()
        assert output.err.strip() == f"REPORT_INVALID: {diagnostic}"
        assert not output.out
    assert path.read_bytes() == raw


def _canonical_report_cli(root: Path, path: Path) -> int:
    return eval_harness.main(["--root", str(root), "--verify-canonical-fixture-report", str(path)])


def test_canonical_fixture_report_replays_once_and_ignores_only_timestamp(
    tmp_path: Path, capsys: pytest.CaptureFixture, verification_reports: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report = copy.deepcopy(verification_reports["replay"])
    report["generated_at"] = "2001-01-01T00:00:00Z"
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    original = path.read_bytes()
    calls = []

    def record_replay(root, **kwargs):
        calls.append((root, kwargs))
        return run_evaluations(root, **kwargs)

    monkeypatch.setattr(eval_harness, "run_evaluations", record_replay)
    assert _canonical_report_cli(ROOT, path) == 0
    assert "equivalence verified (not behavioral approval)" in capsys.readouterr().out
    assert calls == [(ROOT, {"results_dir": ROOT / "evals" / "fixtures" / "results"})]
    assert path.read_bytes() == original


@pytest.mark.parametrize("mutation", [
    "omit_complete_case", "stale_case", "stale_result", "oracle_and_outcome",
    "reasons", "case_order", "input_order", "release", "json_number",
    "validate_only", "provider",
])
def test_canonical_fixture_report_rejects_rehashed_noncanonical_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture, verification_reports: dict, mutation: str,
) -> None:
    mode = {"validate_only": "validate-only", "provider": "provider"}.get(mutation, "replay")
    report = copy.deepcopy(verification_reports[mode])
    first = report["cases"][0]
    if mutation == "omit_complete_case":
        omitted = report["cases"].pop(0)["case_id"]
        report["inputs"] = [entry for entry in report["inputs"] if entry["case_id"] != omitted]
    elif mutation == "stale_case":
        report["inputs"][0]["case_sha256"] = "a" * 64
    elif mutation == "stale_result":
        report["inputs"][1]["result_sha256"] = "a" * 64
    elif mutation == "oracle_and_outcome":
        alternative = "BLOCK" if first["expected_outcome"] != "BLOCK" else "PASS"
        first.update(expected_outcome=alternative, observed_outcome=alternative)
    elif mutation == "reasons":
        first["reasons"] = ["replacement reason"]
    elif mutation == "case_order":
        report["cases"].reverse()
    elif mutation == "input_order":
        report["inputs"].reverse()
    elif mutation == "release":
        report["release_versions"] = ["unrelated-version"]
    elif mutation == "json_number":
        report["schema_version"] = 1.0
    _verify_rehashed_report(tmp_path, capsys, report, None)
    path = tmp_path / "report.json"
    assert _canonical_report_cli(ROOT, path) == 1
    assert "relatório diverge do replay integral dos fixtures canônicos" in capsys.readouterr().err


def test_canonical_fixture_report_checks_internal_consistency_before_replay(
    tmp_path: Path, capsys: pytest.CaptureFixture, verification_reports: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report = copy.deepcopy(verification_reports["replay"])
    report["content_sha256"] = "a" * 64
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")

    def unexpected(*args, **kwargs):
        pytest.fail("internally invalid report must not run a replay")

    monkeypatch.setattr(eval_harness, "run_evaluations", unexpected)
    assert _canonical_report_cli(ROOT, path) == 1
    assert "content_sha256 diverge" in capsys.readouterr().err


@pytest.mark.parametrize("mutation", ["changed", "missing", "directory"])
def test_canonical_fixture_report_refuses_fixture_drift_or_unavailability(
    tmp_path: Path, capsys: pytest.CaptureFixture, verification_reports: dict, mutation: str,
) -> None:
    root = tmp_path / "root"
    shutil.copytree(ROOT / "evals", root / "evals")
    path = tmp_path / "report.json"
    path.write_text(json.dumps(verification_reports["replay"]), encoding="utf-8")
    target = root / "evals" / "fixtures" / "results" / f"{CASE_ID}.json"
    if mutation == "changed":
        target.write_bytes(target.read_bytes() + b" ")
    else:
        target.unlink()
        if mutation == "directory":
            target.mkdir()
    assert eval_harness.main(["--root", str(root), "--verify-report", str(path)]) == 0
    capsys.readouterr()
    assert _canonical_report_cli(root, path) == 1
    err = capsys.readouterr().err
    assert "REPORT_INVALID:" in err
    assert "fixture" in err or "arquivos regulares" in err


def test_matching_canonical_failure_is_equivalence_not_quality_approval(
    tmp_path: Path, capsys: pytest.CaptureFixture,
) -> None:
    root = tmp_path / "root"
    shutil.copytree(ROOT / "evals", root / "evals")
    results = root / "evals" / "fixtures" / "results"
    target = results / f"{CASE_ID}.json"
    result = fixture_result()
    result["evidence"] = []
    raw = json.dumps(result).encode("utf-8")
    target.write_bytes(raw)
    manifest_path = results.parent / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["results"][target.name] = eval_harness.sha256_bytes(raw)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    report = run_evaluations(root, results_dir=results)
    assert report["summary"]["failed"] == 1
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    assert _canonical_report_cli(root, path) == 0
    assert "equivalence verified (not behavioral approval)" in capsys.readouterr().out


@pytest.mark.parametrize("option", [
    "--verify-report", "--results-dir", "--provider-command",
    "--provider-id", "--validate-only", "--report",
])
def test_canonical_fixture_verification_rejects_execution_options_before_replay(
    tmp_path: Path, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch, option: str,
) -> None:
    path = tmp_path / "not-read.json"
    output = tmp_path / "not-written.json"

    def unexpected(*args, **kwargs):
        pytest.fail("conflicting mode must not run or verify a report")

    monkeypatch.setattr(eval_harness, "run_evaluations", unexpected)
    monkeypatch.setattr(eval_harness, "verify_report", unexpected)
    monkeypatch.setattr(eval_harness, "verify_canonical_fixture_report", unexpected)
    extra = [option]
    if option != "--validate-only":
        extra.append("untrusted-command" if option == "--provider-id" else str(output))
    assert eval_harness.main(["--root", str(ROOT), "--verify-canonical-fixture-report", str(path), *extra]) == 1
    assert "não admite outros modos" in capsys.readouterr().err
    assert not output.exists()


def test_legacy_verify_report_keeps_consistency_only_mode_and_precedence(
    tmp_path: Path, capsys: pytest.CaptureFixture, verification_reports: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "report.json"
    path.write_text(json.dumps(verification_reports["provider"]), encoding="utf-8")
    output = tmp_path / "not-written.json"

    def unexpected(*args, **kwargs):
        pytest.fail("legacy verification must not run a replay")

    monkeypatch.setattr(eval_harness, "run_evaluations", unexpected)
    assert eval_harness.main(["--root", str(ROOT), "--verify-report", str(path),
        "--validate-only", "--report", str(output), "--provider-id", "untrusted-command"]) == 0
    assert "Evaluation report verification OK." in capsys.readouterr().out
    assert not output.exists()
