"""Controles do runner de CI: workers limitados e resíduo nunca silenciado."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_tests_ci  # noqa: E402 - importado depois de inserir scripts no sys.path


@pytest.fixture(autouse=True)
def isolated_pytest_options(monkeypatch) -> None:
    # Direct pytest may select this module using a parent option. The nested
    # canonical runner is a separate invocation; only explicit negatives inherit it.
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


def test_workers_never_exceed_available_cpus(monkeypatch) -> None:
    monkeypatch.setattr(os, "cpu_count", lambda: 2)
    assert run_tests_ci.workers_for(8) == 2
    assert run_tests_ci.workers_for(None) == 2
    assert run_tests_ci.workers_for(0) == 1


def test_cache_left_in_checkout_is_reported(tmp_path: Path) -> None:
    (tmp_path / ".pytest_cache").mkdir()
    problems = run_tests_ci.residue_problems(tmp_path)
    assert any(".pytest_cache" in problem for problem in problems)


def test_clean_git_checkout_has_no_residue(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "audit@example.invalid"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Audit"], cwd=tmp_path, check=True)
    (tmp_path / "tracked.txt").write_text("ok\n", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.txt"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=tmp_path, check=True)
    assert run_tests_ci.residue_problems(tmp_path) == []


def test_untracked_file_in_checkout_is_reported(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "residuo.pyc").write_bytes(b"x")
    problems = run_tests_ci.residue_problems(tmp_path)
    assert any("residuo.pyc" in problem for problem in problems)


@pytest.mark.parametrize("name", ["TMPDIR", "TEMP", "TMP"])
def test_checkout_temp_rejected_before_lock(tmp_path: Path, name: str) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    environment = {key: value for key, value in os.environ.items() if key not in {"TMPDIR", "TEMP", "TMP"}}
    environment[name] = str(checkout)
    result = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts/run_tests_ci.py"), "--root", str(checkout), "--require-clean"],
        env=environment, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 1
    assert "dentro do checkout" in result.stderr
    assert list(checkout.iterdir()) == []


@pytest.mark.parametrize("codes", [(0, 0, 0), (9,), (0, 7), (0, 0, 5)])
def test_external_lifecycle_and_return_codes(tmp_path: Path, monkeypatch, codes: tuple[int, ...]) -> None:
    checkout, external = tmp_path / "checkout", tmp_path / "external"
    checkout.mkdir()
    external.mkdir()
    monkeypatch.setenv("TMPDIR", str(external))
    monkeypatch.setenv("TEMP", str(checkout))
    monkeypatch.setenv("TMP", str(checkout))
    calls = []

    def fake_run(command, root, environment):
        assert root == checkout
        temp = Path(environment["TMPDIR"])
        prefix = Path(environment["PYTHONPYCACHEPREFIX"])
        assert temp.is_dir() and prefix.is_dir()
        assert temp.parent == prefix.parent and temp.parent.parent == external
        assert environment["TEMP"] == environment["TMP"] == str(temp)
        assert "PYTHONDONTWRITEBYTECODE" not in environment
        (temp / "marker").write_text("temporary", encoding="utf-8")
        calls.append(command)
        return codes[len(calls) - 1]

    monkeypatch.setattr(run_tests_ci, "run", fake_run)
    assert run_tests_ci.main(["--root", str(checkout), "--serial"]) == codes[-1]
    assert len(calls) == len(codes)
    assert calls[0][1:] == ["scripts/lock_dependencies.py", "--root", str(checkout), "--check"]
    if len(calls) > 1:
        assert calls[1][1:] == ["-m", "compileall", "-q", "-j", "0", "."]
    if len(calls) > 2:
        assert calls[2][1:] == ["-m", "pytest", "-q", "-p", "no:cacheprovider"]
    assert list(external.iterdir()) == []
    assert list(checkout.iterdir()) == []


def test_failed_preparation_cleans_parent(tmp_path: Path, monkeypatch, capsys) -> None:
    checkout, external = tmp_path / "checkout", tmp_path / "external"
    checkout.mkdir()
    external.mkdir()
    monkeypatch.setenv("TMPDIR", str(external))
    original_mkdir = Path.mkdir
    calls = []

    def fail_mkdir(path, *args, **kwargs):
        if path.name == "tmp" and path.parent.name.startswith("skill-ci-"):
            raise OSError("synthetic prepare failure")
        return original_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", fail_mkdir)
    monkeypatch.setattr(run_tests_ci, "run", lambda *args: calls.append(args) or 0)
    assert run_tests_ci.main(["--root", str(checkout)]) == 1
    assert "synthetic prepare failure" in capsys.readouterr().err
    assert not calls
    assert list(external.iterdir()) == []


def test_failed_cleanup_cannot_return_success(tmp_path: Path, monkeypatch, capsys) -> None:
    checkout, external = tmp_path / "checkout", tmp_path / "external"
    checkout.mkdir()
    external.mkdir()
    monkeypatch.setenv("TMPDIR", str(external))
    original_rmtree = shutil.rmtree
    monkeypatch.setattr(run_tests_ci, "run", lambda *args: 0)

    def fail_cleanup(path, *args, **kwargs):
        if Path(path).parent == external:
            if kwargs.get("ignore_errors"):
                return None
            raise PermissionError("synthetic cleanup failure")
        return original_rmtree(path, *args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(shutil, "rmtree", fail_cleanup)
        # Baseline imports shutil and allocates by the cached tempfile default.
        scoped.setattr(run_tests_ci.tempfile, "tempdir", str(external))
        result = run_tests_ci.main(["--root", str(checkout)])
    assert result == 1
    assert "synthetic cleanup failure" in capsys.readouterr().err


def test_real_cli_uses_external_temp_and_keeps_git_clean(tmp_path: Path) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    # O forkserver usa sockets AF_UNIX com limite de tamanho do caminho.
    # Não aninhe o temporário deste teste dentro do tmp_path longo da suíte.
    parent = "/tmp" if os.name != "nt" and Path("/tmp").is_dir() else None
    with tempfile.TemporaryDirectory(prefix="s288-", dir=parent) as directory:
        external = Path(directory).resolve()
        (checkout / "scripts").mkdir()
        probe = """import os
from pathlib import Path
root = Path.cwd().resolve()
temp = Path(os.environ["TMPDIR"]).resolve()
prefix = Path(os.environ["PYTHONPYCACHEPREFIX"]).resolve()
assert not temp.is_relative_to(root)
assert temp.parent == prefix.parent
assert os.environ["TEMP"] == os.environ["TMP"] == str(temp)
assert temp.is_dir() and prefix.is_dir()
(temp / "probe").write_text("ok", encoding="utf-8")
        """
        (checkout / "scripts/lock_dependencies.py").write_text(probe, encoding="utf-8")
        (checkout / "test_probe.py").write_text(
            "import os\nfrom pathlib import Path\n\ndef test_probe():\n"
            "    assert (Path(os.environ['TMPDIR']) / 'probe').read_text() == 'ok'\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "init", "-q"], cwd=checkout, check=True)
        subprocess.run(["git", "add", "."], cwd=checkout, check=True)
        subprocess.run(
            ["git", "-c", "user.email=audit@example.invalid", "-c", "user.name=Audit", "commit", "-qm", "fixture"],
            cwd=checkout, check=True,
        )
        environment = os.environ.copy()
        environment["PYTEST_ADDOPTS"] = ""
        environment.update(TMPDIR=str(external), TEMP=str(checkout), TMP=str(checkout))
        result = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts/run_tests_ci.py"), "--root", str(checkout),
             "--serial", "--require-clean"],
            env=environment, capture_output=True, text=True, check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout
        assert list(external.iterdir()) == []
        assert run_tests_ci.residue_problems(checkout) == []

        # The actual runner previously accepted inherited collection-only options:
        # the subprocess returned zero without executing the probe. Keep the same
        # isolated checkout and real runner, changing only the external option.
        environment["PYTEST_ADDOPTS"] = "--collect-only"
        refused = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts/run_tests_ci.py"), "--root", str(checkout),
             "--serial", "--require-clean"],
            env=environment, capture_output=True, text=True, check=False,
        )
        assert refused.returncode == 1, refused.stdout + refused.stderr
        assert "PYTEST_ADDOPTS" in refused.stderr
        assert list(external.iterdir()) == []
        assert run_tests_ci.residue_problems(checkout) == []


@pytest.mark.parametrize("override", ["--collect-only", "-k test_probe"])
def test_inherited_pytest_options_rejected_before_preparation(tmp_path: Path, monkeypatch, capsys, override: str) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    monkeypatch.setenv("PYTEST_ADDOPTS", override)
    calls = []
    monkeypatch.setattr(run_tests_ci, "temporary_parent", lambda *args: calls.append("prepare"))
    monkeypatch.setattr(run_tests_ci, "run", lambda *args: calls.append("run") or 0)
    assert run_tests_ci.main(["--root", str(checkout), "--serial"]) == 1
    assert calls == []
    assert "PYTEST_ADDOPTS" in capsys.readouterr().err
    assert list(checkout.iterdir()) == []


def test_symlink_to_checkout_temp_is_rejected(tmp_path: Path, monkeypatch, capsys) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    alias = tmp_path / "external-alias"
    alias.symlink_to(checkout, target_is_directory=True)
    monkeypatch.setenv("TMPDIR", str(alias))
    calls = []
    monkeypatch.setattr(run_tests_ci, "run", lambda *args: calls.append(args) or 0)
    assert run_tests_ci.main(["--root", str(checkout)]) == 1
    assert "dentro do checkout" in capsys.readouterr().err
    assert calls == []
    assert list(checkout.iterdir()) == []
