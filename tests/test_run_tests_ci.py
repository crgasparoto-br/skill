"""Controles do runner de CI: workers limitados e resíduo nunca silenciado."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_tests_ci  # noqa: E402 - importado depois de inserir scripts no sys.path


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
