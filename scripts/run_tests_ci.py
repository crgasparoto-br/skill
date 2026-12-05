#!/usr/bin/env python3
"""Executa a suíte no CI com bytecode fora do checkout e paralelismo fixo.

O lockfile é conferido antes de qualquer teste: a versão de pytest e xdist que roda no CI é
a versão registrada, não a que o runner resolveu por acaso. O bytecode é gravado num diretório
privado fora do repositório; assim a suíte fica rápida sem deixar `.pyc`, `.pytest_cache` ou
`.ruff_cache` no material auditado. A paralelização usa `--dist loadfile` para manter os testes
de um mesmo arquivo no mesmo worker e reduzir conflito de estado global.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PYTEST_CACHE = (".pytest_cache", ".ruff_cache")


def run(command: list[str], root: Path, env: dict[str, str]) -> int:
    """Executa um comando herdando o terminal, sem esconder a saída do CI."""
    completed = subprocess.run(command, cwd=root, env=env, check=False)
    return completed.returncode


def workers_for(requested: int | None) -> int:
    """Workers explícitos, limitados às CPUs disponíveis e nunca menores que um."""
    available = os.cpu_count() or 1
    if requested is None:
        return max(1, min(4, available))
    return max(1, min(requested, available))


def residue_problems(root: Path) -> list[str]:
    """Arquivos que a execução deixou no material auditado, nunca silenciados."""
    problems: list[str] = []
    for name in PYTEST_CACHE:
        if (root / name).exists():
            problems.append(f"cache no checkout: {name}")
    completed = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode:
        problems.append("git status indisponível para provar ausência de resíduo")
    elif completed.stdout.strip():
        problems.append("git status não está vazio:\n" + completed.stdout.strip())
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="raiz do repositório")
    parser.add_argument("--workers", type=int, help="workers do pytest-xdist")
    parser.add_argument("--require-clean", action="store_true", help="reprova resíduo no checkout")
    parser.add_argument("--serial", action="store_true", help="desliga o paralelismo")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    lock_check = run(
        [sys.executable, "scripts/lock_dependencies.py", "--root", str(root), "--check"],
        root,
        os.environ.copy(),
    )
    if lock_check:
        return lock_check

    prefix = Path(tempfile.mkdtemp(prefix="skill-pyc-"))
    temp = Path(tempfile.mkdtemp(prefix="skill-tmp-"))
    prefix.chmod(0o700)
    temp.chmod(0o700)
    environment = os.environ.copy()
    environment["PYTHONPYCACHEPREFIX"] = str(prefix)
    environment["TMPDIR"] = str(temp)
    environment.pop("PYTHONDONTWRITEBYTECODE", None)
    try:
        compiled = run(
            [sys.executable, "-m", "compileall", "-q", "-j", "0", "."], root, environment
        )
        if compiled:
            return compiled
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        workers = workers_for(args.workers)
        if not args.serial and workers > 1:
            command.extend(["-n", str(workers), "--dist", "loadfile"])
        tested = run(command, root, environment)
    finally:
        shutil.rmtree(prefix, ignore_errors=True)
        shutil.rmtree(temp, ignore_errors=True)

    if args.require_clean:
        problems = residue_problems(root)
        if problems:
            print("RESÍDUO DA SUÍTE:", file=sys.stderr)
            for problem in problems:
                print("- " + problem, file=sys.stderr)
            return 1
    return tested


if __name__ == "__main__":
    sys.exit(main())
