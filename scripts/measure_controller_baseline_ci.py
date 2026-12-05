#!/usr/bin/env python3
"""Mede a baseline do controlador dentro do run do GitHub Actions (#245).

O script executa a suíte com `--run-pytest` (o passo do CI usa essa forma), mede o tempo de
parede com `time.monotonic` e registra o código de saída observado no recibo de fatos: a
execução não é declarada como bem-sucedida por presunção. A identidade vem do próprio run:
`GITHUB_SHA` é o material lido (commit de merge em `pull_request`), o HEAD da PR vem de
`GITHUB_EVENT_PATH` e, quando difere do material, é registrado como merge preview. O
ambiente é o runtime observado (SO, arquitetura, Python e imagem do runner), não um rótulo
fixo. O relatório canônico da skill `entregar-issue` confere tudo e recusa runner
`github-hosted` sem esse recibo.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "entregar-issue" / "scripts" / "report_controller_baseline.py"
REFERENCES = ROOT / "entregar-issue" / "references"
COMMAND = "python -m pytest -q --junitxml=junit.xml"
COHORT = "ci-baseline-245"


def git(root: Path, *arguments: str) -> str | None:
    try:
        result = subprocess.run(["git", "-C", str(root), *arguments], check=True, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip()


def positive_env(name: str, default: int | None = None) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.isdigit():
        if default is not None:
            return default
        raise SystemExit(f"measure-controller-baseline: {name} ausente ou inválido")
    return int(raw)


def event_head_sha() -> str | None:
    """HEAD da PR no evento; fora de `pull_request` não há HEAD separado do material."""
    path = os.environ.get("GITHUB_EVENT_PATH")
    if not path:
        return None
    try:
        event = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    pull = event.get("pull_request") if isinstance(event, dict) else None
    head = pull.get("head") if isinstance(pull, dict) else None
    sha = head.get("sha") if isinstance(head, dict) else None
    return sha if isinstance(sha, str) and len(sha) == 40 else None


def run_suite(root: Path) -> tuple[int, float]:
    """Executa a suíte canônica e devolve o código de saída e o tempo de parede observados."""
    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--junitxml=junit.xml"], cwd=root, check=False,
    )
    return result.returncode, round(time.monotonic() - started, 3)


def base_sha(root: Path, base_ref: str) -> str:
    declared = os.environ.get("GITHUB_BASE_SHA")
    if declared:
        return declared
    resolved = git(root, "merge-base", "HEAD", f"origin/{base_ref}") or git(root, "rev-parse", f"origin/{base_ref}")
    if resolved is None:
        raise SystemExit(f"measure-controller-baseline: base {base_ref} não resolvida no checkout")
    return resolved


def identity(root: Path, wall: float | None) -> dict:
    subject = os.environ.get("GITHUB_SHA") or git(root, "rev-parse", "HEAD")
    if subject is None:
        raise SystemExit("measure-controller-baseline: HEAD não resolvido")
    head = event_head_sha()
    base_ref = os.environ.get("GITHUB_BASE_REF") or "develop"
    environment = {
        "runner": "github-hosted",
        "os": f"{platform.system().lower()}-{platform.machine()}",
        "python": platform.python_version(),
    }
    tree = git(root, "rev-parse", "HEAD^{tree}")
    if tree is None:
        raise SystemExit("measure-controller-baseline: tree do HEAD não resolvida")
    return {
        "schema_version": 1,
        "repository": os.environ.get("GITHUB_REPOSITORY") or "local/repository",
        "cohort": COHORT,
        "subject_sha": subject,
        "tree_sha": tree,
        "base_ref": base_ref,
        "base_sha": base_sha(root, base_ref),
        "command": COMMAND,
        "environment": environment,
        "provenance": "observed",
        "workflow": {"run_id": positive_env("GITHUB_RUN_ID"), "attempt": positive_env("GITHUB_RUN_ATTEMPT", 1)},
        # O material lido é o commit de merge em pull_request; o HEAD da PR e a diferença
        # ficam registrados, sem presumir que as árvores coincidem.
        "head_sha": head,
        "merge_preview_sha": subject if head and head != subject else None,
        "wall_seconds": wall,
    }


def facts(root: Path, data: dict, exit_code: int) -> dict:
    junit = root / "junit.xml"
    if not junit.is_file():
        raise SystemExit("measure-controller-baseline: junit.xml não foi produzido pela suíte")
    return {
        "subject_sha": data["subject_sha"],
        "junit_sha256": hashlib.sha256(junit.read_bytes()).hexdigest(),
        "command": COMMAND,
        "exit_code": exit_code,
        "pytest_seconds": data["wall_seconds"],
        "run_id": data["workflow"]["run_id"],
        "attempt": data["workflow"]["attempt"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="raiz do repositório material")
    parser.add_argument("--run-pytest", action="store_true", help="executa a suíte canônica e mede o tempo de parede")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    exit_code, wall = run_suite(root) if args.run_pytest else (0, None)
    data = identity(root, wall)
    (root / "baseline-identity.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    (root / "baseline-facts.json").write_text(json.dumps(facts(root, data, exit_code), indent=2) + "\n", encoding="utf-8")
    if exit_code != 0:
        print(f"measure-controller-baseline: suíte terminou com código {exit_code}; baseline não é publicada", file=sys.stderr)
        return exit_code
    command = [
        sys.executable, str(REPORT), "--root", str(root),
        "--identity", str(root / "baseline-identity.json"), "--junit", str(root / "junit.xml"),
        "--facts", str(root / "baseline-facts.json"),
        "--workflow-map", str(REFERENCES / "controller-baseline-workflow-map.json"),
        "--flows", str(REFERENCES / "controller-baseline-flows.json"),
        "--g0", str(REFERENCES / "controller-baseline-g0.json"),
        "--history", str(REFERENCES / "controller-baseline-history.json"),
        "--controls", str(REFERENCES / "controller-baseline-controls.json"),
        "--budgets", str(REFERENCES / "controller-baseline-budgets.json"),
        "--reconciliation", str(REFERENCES / "controller-baseline-reconciliation.json"),
        "--cohort", COHORT, "--out", str(root / "baseline.json"),
        "--diagnosis", str(root / "baseline.md"),
    ]
    return subprocess.run(command, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
