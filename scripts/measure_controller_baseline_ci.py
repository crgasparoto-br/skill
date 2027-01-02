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
import importlib.metadata
import json
import os
import platform
import re
import shlex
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
DIRECT_COHORT = "ci-baseline-245-direct-main"
DIRECT_OUTPUT = "controller-baseline-direct-main"
DIRECT_MAX_BYTES = 16 * 1024 * 1024
DIRECT_FILES = {"baseline.json", "baseline.md", "junit.xml", "baseline-facts.json", "baseline-identity.json"}
DIRECT_CONFIG = (
    ".github/workflows/controller-baseline.yml", "scripts/measure_controller_baseline_ci.py",
    "requirements.lock.txt", "entregar-issue/requirements-dev.lock.txt",
    "auditar-issue/requirements-dev.lock.txt", "pytest.ini",
)
DIRECT_CACHE = "actions-dependency-cache-disabled:pip-no-cache-dir:pytest-cacheprovider-disabled"
PROFILE_FIELDS = ("comparison_profile_version", "route", "cohort", "command", "environment",
                  "workload", "cache_policy", "parallelism", "configuration_sources")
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


def suite_arguments(root: Path, output: Path | None = None) -> list[str]:
    if output is None:
        return ["-m", "pytest", "-q", "--junitxml=junit.xml"]
    junit = os.path.relpath(output / "junit.xml", root)
    return ["-m", "pytest", "-q", "-c", "pytest.ini", "-n", "0", "-p", "no:cacheprovider",
            f"--junitxml={junit}"]


def run_suite(root: Path, output: Path | None = None) -> tuple[int, float, str]:
    """Executa a suíte canônica e devolve código, tempo de parede e saída observados."""
    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, *suite_arguments(root, output)],
        cwd=root, check=False, capture_output=True, text=True,
        env=None if output is None else {**os.environ, "PIP_NO_CACHE_DIR": "1"},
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


def identity(root: Path, wall: float, *, direct: bool = False) -> dict:
    subject = os.environ.get("GITHUB_SHA") or git(root, "rev-parse", "HEAD")
    if subject is None:
        raise SystemExit("measure-controller-baseline: HEAD não resolvido")
    head = event_head_sha()
    base_ref = "main" if direct else (os.environ.get("GITHUB_BASE_REF") or "develop")
    environment = {
        "runner": "github-hosted" if in_actions() else "local",
        "os": f"{platform.system().lower()}-{platform.machine()}",
        "python": platform.python_version(),
    }
    image = os.environ.get(IMAGE_ENV) or os.environ.get(VERSION_ENV)
    if direct:
        image_os, image_version = os.environ.get(IMAGE_ENV), os.environ.get(VERSION_ENV)
        if (not re.fullmatch(r"ubuntu-?[0-9]{2}(?:\.[0-9]{2})?", image_os or "")
                or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", image_version or "")):
            raise SystemExit("direct-main: identidade efetiva da imagem do runner inválida")
        if environment["os"] != "linux-x86_64" or not re.fullmatch(r"3\.12\.[0-9]+", environment["python"]):
            raise SystemExit("direct-main: ambiente efetivo do runner inválido")
        image = f"{image_os}/{image_version}"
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
        "cohort": DIRECT_COHORT if direct else COHORT,
        "subject_sha": subject,
        "tree_sha": tree,
        "base_ref": base_ref,
        "base_sha": subject if direct else base_sha(root, base_ref),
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


def canonical_digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def direct_profile(root: Path) -> dict:
    sources = {path: hashlib.sha256((root / path).read_bytes()).hexdigest() for path in DIRECT_CONFIG}
    versions: dict[str, str] = {}
    for distribution in importlib.metadata.distributions():
        name, version = distribution.metadata["Name"], distribution.version
        if not name or not version:
            raise SystemExit("direct-main: inventário de versões incompleto")
        key = re.sub(r"[-_.]+", "-", name).lower()
        if key in versions:
            raise SystemExit("direct-main: inventário de distribuição ambíguo")
        versions[key] = version
    if not versions:
        raise SystemExit("direct-main: inventário de versões vazio")
    return {
        "comparison_profile_version": 1,
        "route": "direct-main",
        "workload": {
            "entrypoint": "measure-controller-baseline-serial",
            "covered_operations": ["full-pytest-serial"],
            "params": {"versions_sha256": canonical_digest(versions),
                       "configuration_sha256": canonical_digest(sources)},
        },
        "cache_policy": DIRECT_CACHE,
        "parallelism": 1,
        "configuration_sources": sources,
    }


def verify_direct_event(expected: str, repository: str) -> None:
    path = os.environ.get("GITHUB_EVENT_PATH")
    if not path:
        raise SystemExit("direct-main: evento original ausente")
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        event = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit("direct-main: evento original inválido") from exc
    if len(raw) > 1024 * 1024 or not isinstance(event, dict):
        raise SystemExit("direct-main: evento original inválido")
    inputs, repo = event.get("inputs"), event.get("repository")
    if (event.get("ref") not in ("main", "refs/heads/main")
            or not isinstance(repo, dict) or repo.get("full_name") != repository
            or not isinstance(inputs, dict) or inputs.get("expected_sha") != expected
            or (inputs.get("direct_main") is not True and inputs.get("direct_main") != "true")
            or event.get("pull_request") is not None):
        raise SystemExit("direct-main: evento original diverge da autorização")


def direct_admission(root: Path) -> dict:
    """Read-only identity checks shared by the producer and its synthetic browser qualification."""
    expected = os.environ.get("CONTROLLER_BASELINE_EXPECTED_SHA", "")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    guards = {
        "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "workflow_dispatch",
        "CONTROLLER_BASELINE_DIRECT_MAIN": "true",
        "GITHUB_REF": "refs/heads/main", "RUNNER_ENVIRONMENT": "github-hosted",
        "RUNNER_OS": "Linux", "RUNNER_ARCH": "X64",
        "GITHUB_WORKFLOW_REF": f"{repository}/.github/workflows/controller-baseline.yml@refs/heads/main",
        "GITHUB_WORKFLOW_SHA": expected, "GITHUB_SHA": expected,
    }
    if repository != "crgasparoto-br/skill" or not re.fullmatch(r"[0-9a-f]{40}", expected):
        raise SystemExit("direct-main: repositório/SHA esperado inválido")
    if any(os.environ.get(key) != value for key, value in guards.items()):
        raise SystemExit("direct-main: evento/ref/runner/workflow/material diverge")
    if positive_env("GITHUB_RUN_ATTEMPT") != 1:
        raise SystemExit("direct-main: somente primeira tentativa")
    positive_env("GITHUB_RUN_ID")
    verify_direct_event(expected, repository)
    if any(os.environ.get(key) for key in ("GITHUB_BASE_REF", "GITHUB_HEAD_REF", "PYTEST_ADDOPTS",
                                          "PYTEST_PLUGINS", "PYTEST_DISABLE_PLUGIN_AUTOLOAD", "PYTHONPATH", "PYTHONHOME")):
        raise SystemExit("direct-main: contexto/override de suíte incompatível")
    if git(root, "rev-parse", "HEAD") != expected or git(root, "rev-parse", "refs/remotes/origin/main") != expected:
        raise SystemExit("direct-main: checkout main não coincide com SHA esperado")
    if git(root, "status", "--porcelain", "--untracked-files=all") != "":
        raise SystemExit("direct-main: checkout inicial não está limpo")
    if os.environ.get("GITHUB_JOB") != "measure" or os.environ.get("GITHUB_WORKFLOW") != "Measure controller baseline":
        raise SystemExit("direct-main: job de medição diverge")
    data = identity(root, 0.0, direct=True)
    if data["head_sha"] is not None or not re.fullmatch(r"[0-9a-f]{40}", data["tree_sha"]):
        raise SystemExit("direct-main: identidade da árvore ou evento incompatível")
    return data


def direct_preflight(root: Path) -> tuple[dict, Path]:
    data = direct_admission(root)
    data.update(direct_profile(root))
    runner_temp = os.environ.get("RUNNER_TEMP")
    if not runner_temp:
        raise SystemExit("direct-main: RUNNER_TEMP ausente")
    output = Path(runner_temp).resolve(strict=True) / DIRECT_OUTPUT
    if output.is_relative_to(root) or output.exists() or output.is_symlink():
        raise SystemExit("direct-main: diretório de saída não é novo e isolado")
    output.mkdir(mode=0o700)
    data["command"] = shlex.join(["python", *suite_arguments(root, output)])
    return data, output


def verify_direct_postflight(root: Path, data: dict) -> None:
    keys = ("comparison_profile_version", "route", "workload", "cache_policy", "parallelism", "configuration_sources")
    if (git(root, "rev-parse", "HEAD") != data["subject_sha"]
            or git(root, "rev-parse", "HEAD^{tree}") != data["tree_sha"]
            or git(root, "status", "--porcelain", "--untracked-files=no") != ""
            or direct_profile(root) != {key: data[key] for key in keys}):
        raise SystemExit("direct-main: material/configuração/versões mudaram durante a suíte")


def verify_direct_outputs(output: Path) -> None:
    entries = list(output.iterdir())
    if output.is_symlink() or {path.name for path in entries} != DIRECT_FILES or any(
        path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size <= 0
        for path in entries
    ):
        raise SystemExit("direct-main: conjunto de saídas nativas inválido")
    if sum(path.stat().st_size for path in entries) > DIRECT_MAX_BYTES:
        raise SystemExit("direct-main: saídas nativas excedem limite")


def facts(root: Path, data: dict, exit_code: int, output: str) -> dict:
    junit = root / "junit.xml"
    if not junit.is_file():
        raise SystemExit("measure-controller-baseline: junit.xml não foi produzido pela suíte")
    counts = summary_counts(output)
    payload = {
        "subject_sha": data["subject_sha"],
        "tree_sha": data["tree_sha"],
        "junit_sha256": hashlib.sha256(junit.read_bytes()).hexdigest(),
        "command": data["command"],
        "exit_code": exit_code,
        "pytest_seconds": data["wall_seconds"],
        "counts": counts,
    }
    if "subtests" in counts:
        payload["subtests"] = counts["subtests"]
    if data.get("route") == "direct-main":
        payload["comparison_profile_sha256"] = canonical_digest({key: data[key] for key in PROFILE_FIELDS})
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
    mode = os.environ.get("CONTROLLER_BASELINE_DIRECT_MAIN", "false")
    if mode not in ("true", "false"):
        raise SystemExit("direct-main: modo inválido")
    if mode == "true":
        data, destination = direct_preflight(root)
        exit_code, wall, output = run_suite(root, destination)
        verify_direct_postflight(root, data)
        data["wall_seconds"] = wall
        if exit_code != 0:
            return exit_code
    else:
        destination = root
        exit_code, wall, output = run_suite(root)
        data = identity(root, wall)
    junit = destination / "junit.xml"
    if mode == "true" and (destination.is_symlink() or {path.name for path in destination.iterdir()} != {"junit.xml"}
                           or junit.is_symlink() or not junit.is_file() or junit.stat().st_nlink != 1):
        raise SystemExit("direct-main: JUnit nativo ausente ou saída não isolada")
    embed_subject(junit, data["subject_sha"], data["tree_sha"], data["workflow"])
    (destination / "baseline-identity.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    (destination / "baseline-facts.json").write_text(
        json.dumps(facts(destination, data, exit_code, output), indent=2) + "\n", encoding="utf-8",
    )
    if exit_code != 0:
        print(f"measure-controller-baseline: suíte terminou com código {exit_code}; baseline não é publicada", file=sys.stderr)
        return exit_code
    command = [
        sys.executable, str(REPORT), "--root", str(root),
        "--identity", str(destination / "baseline-identity.json"), "--junit", str(destination / "junit.xml"),
        "--facts", str(destination / "baseline-facts.json"),
        "--workflow-map", str(REFERENCES / "controller-baseline-workflow-map.json"),
        "--flows", str(REFERENCES / "controller-baseline-flows.json"),
        *(["--g0", str(REFERENCES / "controller-baseline-g0.json")] if mode == "false" else []),
        "--history", str(REFERENCES / "controller-baseline-history.json"),
        "--controls", str(REFERENCES / "controller-baseline-controls.json"),
        "--budgets", str(REFERENCES / "controller-baseline-budgets.json"),
        "--hotspots", str(REFERENCES / "controller-baseline-hotspots.json"),
        *(["--cohorts", str(REFERENCES / "controller-baseline-cohorts.json")] if mode == "false" else []),
        "--reconciliation", str(REFERENCES / "controller-baseline-reconciliation.json"),
        "--cohort", data["cohort"], "--out", str(destination / "baseline.json"),
        "--diagnosis", str(destination / "baseline.md"),
    ]
    result = subprocess.run(command, check=False).returncode
    if mode == "true" and result == 0:
        verify_direct_outputs(destination)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
