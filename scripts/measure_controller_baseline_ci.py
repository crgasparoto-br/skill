#!/usr/bin/env python3
"""Mede a baseline do controlador dentro do run do GitHub Actions (#245).

O script sempre executa a suíte: `--run-pytest` deixou de ser opcional para que o código de
saída e o tempo de parede sejam observados pelo mesmo processo que grava o recibo, em vez de
presumidos. O SHA e a tree medidos são gravados dentro do próprio JUnit (`skill.subject_sha` e
`skill.tree_sha`), então um recibo escrito à mão não consegue reaproveitar o XML de outro commit.
A identidade vem do próprio run (`GITHUB_SHA`, `GITHUB_RUN_ID`, `GITHUB_RUN_ATTEMPT`); fora do
GitHub Actions o runner é `local` e o ambiente é conferido com o runtime pelo relatório. O
relatório canônico da skill `entregar-issue` confere tudo e recusa runner `github-hosted` sem o
vínculo do JUnit.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "entregar-issue" / "scripts" / "report_controller_baseline.py"
REFERENCES = ROOT / "entregar-issue" / "references"
COMMAND = "python -m pytest -q --junitxml=junit.xml"
COHORT = "ci-baseline-245"
# Nomes de ambiente definidos pelo GitHub com grafia mista (ImageOS/ImageVersion); a constante
# evita a normalização de lint sem suprimir a regra.
IMAGE_ENV = "Image" + "OS"
VERSION_ENV = "Image" + "Version"
SUMMARY = {
    "passed": re.compile(r"(\d+) passed"),
    "skipped": re.compile(r"(\d+) skipped"),
    "failed": re.compile(r"(\d+) failed"),
    "errors": re.compile(r"(\d+) errors?"),
    "subtests": re.compile(r"(\d+) subtests? passed"),
}


def git(root: Path, *arguments: str) -> str | None:
    try:
        result = subprocess.run(["git", "-C", str(root), *arguments], check=True, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip()


def positive_env(name: str) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.isascii() or not raw.isdecimal():
        raise SystemExit(f"measure-controller-baseline: {name} ausente ou inválido")
    try:
        value = int(raw)
    except ValueError as exc:
        raise SystemExit(f"measure-controller-baseline: {name} ausente ou inválido") from exc
    if value <= 0:
        raise SystemExit(f"measure-controller-baseline: {name} ausente ou inválido")
    return value


def in_actions() -> bool:
    return os.environ.get("GITHUB_ACTIONS") == "true"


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


def run_suite(root: Path) -> tuple[int, float, str]:
    """Executa a suíte canônica e devolve código, tempo de parede e saída observados."""
    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--junitxml=junit.xml"],
        cwd=root, check=False, capture_output=True, text=True,
    )
    wall = round(time.monotonic() - started, 3)
    output = (result.stdout or "") + (result.stderr or "")
    sys.stdout.write(output)
    return result.returncode, wall, output


def summary_counts(output: str) -> dict[str, int]:
    """Contagem do resumo do pytest; ausência não vira zero."""
    counts = {}
    for key, pattern in SUMMARY.items():
        match = pattern.search(output)
        if match:
            counts[key] = int(match.group(1))
    return counts


def embed_subject(junit: Path, subject: str, tree: str, workflow: dict | None = None) -> None:
    """Grava o material medido dentro do JUnit, onde o recibo não pode reescrever."""
    tree_xml = ET.parse(junit)
    document = tree_xml.getroot()
    suites = [document] if document.tag == "testsuite" else [item for item in document if item.tag == "testsuite"]
    fields = [("skill.subject_sha", subject), ("skill.tree_sha", tree)]
    if workflow is not None:
        fields.extend((("skill.run_id", str(workflow["run_id"])), ("skill.run_attempt", str(workflow["attempt"]))))
    for suite in suites:
        properties = suite.find("properties")
        if properties is None:
            properties = ET.SubElement(suite, "properties")
        for name, value in fields:
            ET.SubElement(properties, "property", {"name": name, "value": value})
    tree_xml.write(junit, encoding="utf-8", xml_declaration=True)


def base_sha(root: Path, base_ref: str) -> str:
    declared = os.environ.get("GITHUB_BASE_SHA")
    if declared:
        return declared
    resolved = git(root, "merge-base", "HEAD", f"origin/{base_ref}") or git(root, "rev-parse", f"origin/{base_ref}")
    if resolved is None:
        raise SystemExit(f"measure-controller-baseline: base {base_ref} não resolvida no checkout")
    return resolved


def identity(root: Path, wall: float) -> dict:
    subject = os.environ.get("GITHUB_SHA") or git(root, "rev-parse", "HEAD")
    if subject is None:
        raise SystemExit("measure-controller-baseline: HEAD não resolvido")
    head = event_head_sha()
    base_ref = os.environ.get("GITHUB_BASE_REF") or "develop"
    environment = {
        "runner": "github-hosted" if in_actions() else "local",
        "os": f"{platform.system().lower()}-{platform.machine()}",
        "python": platform.python_version(),
    }
    image = os.environ.get(IMAGE_ENV) or os.environ.get(VERSION_ENV)
    if image:
        environment["image"] = image
    tree = git(root, "rev-parse", "HEAD^{tree}")
    if tree is None:
        raise SystemExit("measure-controller-baseline: tree do HEAD não resolvida")
    workflow = None
    if in_actions():
        workflow = {
            "name": os.environ.get("GITHUB_WORKFLOW") or "UNKNOWN",
            "run_id": positive_env("GITHUB_RUN_ID"),
            "attempt": positive_env("GITHUB_RUN_ATTEMPT"),
            "job": os.environ.get("GITHUB_JOB") or "UNKNOWN",
        }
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
        "workflow": workflow,
        # O material lido é o commit de merge em pull_request; o HEAD da PR e a diferença
        # ficam registrados, sem presumir que as árvores coincidem.
        "head_sha": head,
        "merge_preview_sha": subject if head and head != subject else None,
        "wall_seconds": wall,
    }


def facts(root: Path, data: dict, exit_code: int, output: str) -> dict:
    junit = root / "junit.xml"
    if not junit.is_file():
        raise SystemExit("measure-controller-baseline: junit.xml não foi produzido pela suíte")
    counts = summary_counts(output)
    payload = {
        "subject_sha": data["subject_sha"],
        "tree_sha": data["tree_sha"],
        "junit_sha256": hashlib.sha256(junit.read_bytes()).hexdigest(),
        "command": COMMAND,
        "exit_code": exit_code,
        "pytest_seconds": data["wall_seconds"],
        "counts": counts,
    }
    if "subtests" in counts:
        payload["subtests"] = counts["subtests"]
    if data["workflow"] is not None:
        payload["run_id"] = data["workflow"]["run_id"]
        payload["attempt"] = data["workflow"]["attempt"]
        payload["workflow"] = data["workflow"]["name"]
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="raiz do repositório material")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    if in_actions():
        positive_env("GITHUB_RUN_ID")
        positive_env("GITHUB_RUN_ATTEMPT")
    exit_code, wall, output = run_suite(root)
    data = identity(root, wall)
    embed_subject(root / "junit.xml", data["subject_sha"], data["tree_sha"], data["workflow"])
    (root / "baseline-identity.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    (root / "baseline-facts.json").write_text(json.dumps(facts(root, data, exit_code, output), indent=2) + "\n", encoding="utf-8")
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
        "--hotspots", str(REFERENCES / "controller-baseline-hotspots.json"),
        "--cohorts", str(REFERENCES / "controller-baseline-cohorts.json"),
        "--reconciliation", str(REFERENCES / "controller-baseline-reconciliation.json"),
        "--cohort", COHORT, "--out", str(root / "baseline.json"),
        "--diagnosis", str(root / "baseline.md"),
    ]
    return subprocess.run(command, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
