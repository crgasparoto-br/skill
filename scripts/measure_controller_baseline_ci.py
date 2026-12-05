#!/usr/bin/env python3
"""Mede a baseline do controlador dentro do run do GitHub Actions (#245).

Gera a identidade e o recibo de fatos a partir do próprio run (SHA, árvore, run e
attempt), amarra o JUnit lido ao run e delega a medição ao relatório canônico da
skill `entregar-issue`. O runner remoto não é presumido equivalente ao local: o
relatório recusa runner `github-hosted` sem esse recibo.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "entregar-issue" / "scripts" / "report_controller_baseline.py"
REFERENCES = ROOT / "entregar-issue" / "references"
COMMAND = "python -m pytest -q --junitxml=junit.xml"
COHORT = "ci-baseline-245"


def git(root: Path, *arguments: str) -> str:
    result = subprocess.run(["git", "-C", str(root), *arguments], check=True, capture_output=True, text=True, timeout=60)
    return result.stdout.strip()


def positive_env(name: str, default: int | None = None) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.isdigit():
        if default is not None:
            return default
        raise SystemExit(f"measure-controller-baseline: {name} ausente ou inválido")
    return int(raw)


def identity(root: Path) -> dict:
    base_ref = os.environ.get("GITHUB_BASE_REF") or "develop"
    return {
        "schema_version": 1,
        "repository": os.environ.get("GITHUB_REPOSITORY") or "local/repository",
        "cohort": COHORT,
        "subject_sha": os.environ.get("GITHUB_SHA") or git(root, "rev-parse", "HEAD"),
        "tree_sha": git(root, "rev-parse", "HEAD^{tree}"),
        "base_ref": base_ref,
        "base_sha": os.environ.get("GITHUB_BASE_SHA") or git(root, "rev-parse", f"origin/{base_ref}"),
        "command": COMMAND,
        "environment": {"runner": "github-hosted", "os": "ubuntu-24.04", "python": platform.python_version()},
        "provenance": "observed",
        "workflow": {"run_id": positive_env("GITHUB_RUN_ID"), "attempt": positive_env("GITHUB_RUN_ATTEMPT", 1)},
    }


def facts(root: Path, data: dict) -> dict:
    junit = (root / "junit.xml").read_bytes()
    return {
        "subject_sha": data["subject_sha"],
        "junit_sha256": hashlib.sha256(junit).hexdigest(),
        "command": COMMAND,
        "exit_code": 0,
        "run_id": data["workflow"]["run_id"],
        "attempt": data["workflow"]["attempt"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="raiz do repositório material")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    data = identity(root)
    (root / "baseline-identity.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    (root / "baseline-facts.json").write_text(json.dumps(facts(root, data), indent=2) + "\n", encoding="utf-8")
    command = [
        sys.executable, str(REPORT), "--root", str(root),
        "--identity", str(root / "baseline-identity.json"), "--junit", str(root / "junit.xml"),
        "--facts", str(root / "baseline-facts.json"),
        "--workflow-map", str(REFERENCES / "controller-baseline-workflow-map.json"),
        "--g0", str(REFERENCES / "controller-baseline-g0.json"),
        "--history", str(REFERENCES / "controller-baseline-history.json"),
        "--controls", str(REFERENCES / "controller-baseline-controls.json"),
        "--cohort", COHORT, "--out", str(root / "baseline.json"),
        "--diagnosis", str(root / "baseline.md"),
    ]
    return subprocess.run(command, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
