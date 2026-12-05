#!/usr/bin/env python3
"""Baseline reproduzível de eficiência e contexto do controlador (#245).

O relatório mede apenas fontes presentes e vinculadas: bytes de control planes e
referências contra o orçamento efetivo, casos e tempos do JUnit oficial, invocações
de pytest declaradas nos workflows e a identidade do material. Ausência de fonte
vira `UNKNOWN` com motivo, nunca zero, aprovação ou ganho.

As entradas são verificadas antes da medição: o SHA/tree da identidade precisa
coincidir com o checkout quando ele é um repositório Git, o digest do JUnit precisa
coincidir com a identidade declarada, o recibo de fatos (`test-execution-facts`)
precisa apontar o mesmo HEAD e a mesma suíte, e um ID de caso repetido reprova a
amostra porque somaria o mesmo tempo duas vezes. O relatório não autentica a
execução: `provenance` distingue fixture de observação e `runner` distingue
GitHub-hosted de execução local.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

SHA = re.compile(r"[0-9a-f]{40}\Z")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
COHORT = re.compile(r"[a-z0-9][a-z0-9._-]{2,63}\Z")
MAX_INPUT = 64 * 1024 * 1024
REQUIRED_IDENTITY = (
    "repository", "cohort", "subject_sha", "tree_sha", "base_ref", "base_sha",
    "command", "environment", "provenance",
)
RUNNERS = ("github-hosted", "local")
PROVENANCES = ("observed", "fixture")
HOTSPOT_LIMIT = 10
CONTEXT_CONFIG = Path("config") / "context-budget.json"
WORKFLOWS = Path(".github") / "workflows"
JUNIT_OPTIONS = ("--junitxml", "--junit-xml")
# Coletores declarados que executam pytest fora do passo visível: a presença do script conta como
# invocação indireta, e o tipo fica registrado em vez de somar o passo como se fosse direto.
INDIRECT_RUNNERS = {"run_main_evidence_tests.py": "isolated-pytest-collector"}
FLOW_KINDS = {"plan", "check", "suite", "publish", "wait", "reuse", "retry", "resume", "escalate", "collect", "limit"}
MATERIAL_KINDS = {"plan", "check", "suite", "publish", "collect"}
DEFAULT_RETRY_LIMIT = 3


def read_bounded(path: Path) -> bytes:
    data = path.read_bytes()
    if len(data) > MAX_INPUT:
        raise ValueError(f"entrada excede o limite de leitura: {path}")
    return data


def strict_object(raw: bytes, label: str) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} não é JSON válido: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} deve ser um objeto JSON")
    return value


def positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def non_empty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def sha256(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def validate_workflow(environment: dict[str, Any], workflow: Any) -> None:
    if environment["runner"] == "github-hosted":
        if not isinstance(workflow, dict) or not positive_int(workflow.get("run_id")) or not positive_int(workflow.get("attempt")):
            raise ValueError("identity: runner GitHub-hosted exige workflow.run_id e workflow.attempt")
        if workflow.get("job_id") is not None and not positive_int(workflow["job_id"]):
            raise ValueError("identity: workflow.job_id deve ser inteiro positivo quando declarado")
    elif workflow is not None and (not isinstance(workflow, dict) or not non_empty(workflow.get("name"))):
        raise ValueError("identity: workflow local exige name quando declarado")


def validate_artifact(artifact: Any) -> None:
    if artifact is not None and (not isinstance(artifact, dict) or not positive_int(artifact.get("id"))
                                 or not DIGEST.fullmatch(str(artifact.get("digest", "")))):
        raise ValueError("identity: artifact exige id positivo e digest sha256")


def validate_wall(wall: Any) -> None:
    if wall is not None and (isinstance(wall, bool) or not isinstance(wall, (int, float)) or wall < 0):
        raise ValueError("identity: wall_seconds deve ser número não negativo quando declarado")


def validate_identity(identity: dict[str, Any]) -> dict[str, Any]:
    """Rejeita identidade incompleta ou de forma inválida, sem completar lacunas."""
    if identity.get("schema_version") != 1:
        raise ValueError("identity: schema_version deve ser 1")
    missing = [key for key in REQUIRED_IDENTITY if key not in identity]
    if missing:
        raise ValueError(f"identity: campos ausentes: {', '.join(missing)}")
    for key in ("repository", "base_ref", "command"):
        if not non_empty(identity[key]):
            raise ValueError(f"identity: {key} deve ser texto não vazio")
    if not COHORT.fullmatch(str(identity["cohort"])):
        raise ValueError("identity: cohort deve ser um identificador estável")
    for key in ("subject_sha", "tree_sha", "base_sha"):
        if not SHA.fullmatch(str(identity[key])):
            raise ValueError(f"identity: {key} deve ser SHA Git de 40 hex")
    if identity["provenance"] not in PROVENANCES:
        raise ValueError("identity: provenance deve ser observed ou fixture")
    environment = identity["environment"]
    if not isinstance(environment, dict) or environment.get("runner") not in RUNNERS:
        raise ValueError("identity: environment.runner deve ser github-hosted ou local")
    if not non_empty(environment.get("os")) or not non_empty(environment.get("python")):
        raise ValueError("identity: environment.os e environment.python são obrigatórios")
    validate_workflow(environment, identity.get("workflow"))
    validate_artifact(identity.get("artifact"))
    validate_wall(identity.get("wall_seconds"))
    return identity


def git_output(root: Path, *arguments: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *arguments], check=True, capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip()


def checkout_binding(root: Path, identity: dict[str, Any]) -> dict[str, Any]:
    """Confere que a identidade declarada é o material realmente lido do checkout."""
    if not (root / ".git").exists():
        return {"status": "unavailable", "reason": "checkout sem repositório Git"}
    head = git_output(root, "rev-parse", "HEAD")
    tree = git_output(root, "rev-parse", "HEAD^{tree}")
    if head is None or tree is None:
        return {"status": "unavailable", "reason": "git indisponível no ambiente"}
    if head != identity["subject_sha"] or tree != identity["tree_sha"]:
        raise ValueError(
            "identity-diverges-from-checkout: "
            f"checkout {head}/{tree} difere de {identity['subject_sha']}/{identity['tree_sha']}"
        )
    return {"status": "verified", "head": head, "tree": tree}


def config_digests(root: Path) -> dict[str, str]:
    paths = [CONTEXT_CONFIG, Path("pytest.ini")]
    paths.extend(sorted(path.relative_to(root) for path in (root / WORKFLOWS).glob("*.yml")))
    paths.extend(sorted(path.relative_to(root) for path in (root / WORKFLOWS).glob("*.yaml")))
    digests: dict[str, str] = {}
    for relative in paths:
        path = root / relative
        if path.is_file():
            digests[relative.as_posix()] = sha256(read_bounded(path))
    return digests


def effective_limits(config: dict[str, Any], kind: str, relative: str) -> tuple[dict[str, int], bool]:
    defaults = config.get("defaults", {}).get(kind)
    if not isinstance(defaults, dict) or not positive_int(defaults.get("max_bytes")) or not positive_int(defaults.get("max_line_chars")):
        raise ValueError(f"{CONTEXT_CONFIG.as_posix()}: defaults de {kind} inválidos")
    allowance = config.get("allowances", {}).get(relative)
    if allowance is None:
        return {"max_bytes": defaults["max_bytes"], "max_line_chars": defaults["max_line_chars"]}, False
    if not isinstance(allowance, dict) or not non_empty(allowance.get("reason")):
        raise ValueError(f"{CONTEXT_CONFIG.as_posix()}: exceção de {relative} sem motivo")
    limits = dict(defaults)
    for key in ("max_bytes", "max_line_chars"):
        if key in allowance:
            if not positive_int(allowance[key]) or allowance[key] <= defaults[key]:
                raise ValueError(f"{CONTEXT_CONFIG.as_posix()}: exceção de {relative} não eleva {key}")
            limits[key] = allowance[key]
    return limits, True


def measure_file(path: Path) -> dict[str, int]:
    raw = read_bounded(path)
    text = raw.decode("utf-8")
    return {"bytes": len(raw), "max_line_chars": max((len(line) for line in text.splitlines()), default=0)}


def context_cost(root: Path, config_path: Path) -> dict[str, Any]:
    config = strict_object(read_bounded(config_path), config_path.as_posix())
    discovery = config.get("discovery")
    if not isinstance(discovery, dict) or not isinstance(discovery.get("control_plane"), list) or not isinstance(discovery.get("reference"), list):
        raise ValueError(f"{config_path.as_posix()}: discovery inválido")
    entries: list[dict[str, Any]] = []
    seen: set[Path] = set()
    for kind in ("control_plane", "reference"):
        for pattern in discovery[kind]:
            if not non_empty(pattern):
                raise ValueError(f"{config_path.as_posix()}: padrão de descoberta vazio")
            for path in sorted(root.glob(pattern)):
                if not path.is_file() or path in seen or ".git" in path.parts:
                    continue
                seen.add(path)
                relative = path.relative_to(root).as_posix()
                limits, exception = effective_limits(config, kind, relative)
                measured = measure_file(path)
                entries.append({
                    "path": relative, "kind": kind, **measured, "limit": limits,
                    "exception": exception,
                    "allowance_matches": None if not exception else measured["bytes"] == limits["max_bytes"],
                    "exceeds_bytes": measured["bytes"] > limits["max_bytes"],
                    "exceeds_line_chars": measured["max_line_chars"] > limits["max_line_chars"],
                    "byte_utilization": round(measured["bytes"] / limits["max_bytes"], 4),
                })
    if not entries:
        raise ValueError("contexto: nenhuma control plane ou referência descoberta")
    control_planes = [item for item in entries if item["kind"] == "control_plane"]
    return {
        "config": config_path.as_posix(),
        "entries": entries,
        "control_planes": len(control_planes),
        "references": len(entries) - len(control_planes),
        "initial_load_bytes": sum(item["bytes"] for item in control_planes),
        "exceptions": [item["path"] for item in entries if item["exception"]],
        "exceeding": [item["path"] for item in entries if item["exceeds_bytes"] or item["exceeds_line_chars"]],
    }


def case_status(element: ET.Element) -> str:
    tags = {child.tag for child in element}
    if "error" in tags:
        return "error"
    if "failure" in tags:
        return "failed"
    if "skipped" in tags:
        return "skipped"
    return "passed"


def module_of(classname: str, file_name: str | None) -> str:
    if file_name:
        return file_name.replace("\\", "/")
    return classname.rpartition(".")[0] or classname or "unknown"


def parse_time(raw: str | None, case_id: str) -> float | None:
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"junit: tempo inválido em {case_id}") from exc
    if value < 0:
        raise ValueError(f"junit: tempo negativo em {case_id}")
    return value


def parse_junit(raw: bytes) -> dict[str, Any]:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"junit: XML inválido: {exc}") from exc
    suites = [root] if root.tag == "testsuite" else [item for item in root if item.tag == "testsuite"]
    if root.tag not in {"testsuites", "testsuite"}:
        raise ValueError("junit: raiz deve ser testsuites ou testsuite")
    cases: list[dict[str, Any]] = []
    ids: set[str] = set()
    for element in root.iter("testcase"):
        classname = element.get("classname", "")
        name = element.get("name", "")
        case_id = f"{classname}::{name}"
        if case_id in ids:
            raise ValueError(f"junit: ID de caso repetido somaria o mesmo tempo duas vezes: {case_id}")
        ids.add(case_id)
        time = parse_time(element.get("time"), case_id)
        cases.append({
            "id": case_id, "name": name, "classname": classname,
            "module": module_of(classname, element.get("file")),
            "status": case_status(element), "time": time,
        })
    if not cases:
        raise ValueError("junit: nenhum caso coletado; a ausência não é zero")
    declared = declared_totals(suites)
    observed = {
        "tests": len(cases),
        "passed": sum(case["status"] == "passed" for case in cases),
        "failures": sum(case["status"] == "failed" for case in cases),
        "errors": sum(case["status"] == "error" for case in cases),
        "skipped": sum(case["status"] == "skipped" for case in cases),
    }
    reconcile_totals(declared, observed)
    # pytest-subtests conta subtestes no atributo `tests` sem emitir um testcase por subteste. A
    # diferença é registrada como subtestes declarados, não somada a casos nem tratada como prova.
    subtests = declared["tests"] - observed["tests"] if declared["tests"] else 0
    ordered_modules, total, known = module_totals(cases)
    hotspots = rank_hotspots(cases)
    return {
        "cases": len(cases),
        "counts": observed,
        "subtests_declared": subtests,
        "sum_case_seconds": total,
        "cases_without_time": len(cases) - len(known),
        "modules": ordered_modules,
        "hotspots": [{"id": case["id"], "seconds": case["time"], "module": case["module"]} for case in hotspots],
    }


def declared_totals(suites: list[ET.Element]) -> dict[str, int]:
    declared = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    for suite in suites:
        for key, value in suite.items():
            if key not in declared:
                continue
            try:
                declared[key] += int(value)
            except ValueError as exc:
                raise ValueError(f"junit: atributo {key} inválido") from exc
    return declared


def reconcile_totals(declared: dict[str, int], observed: dict[str, int]) -> None:
    for key in ("failures", "errors", "skipped"):
        if declared[key] not in {0, observed[key]}:
            raise ValueError(f"junit: total declarado de {key} difere dos casos lidos")
    if declared["tests"] and declared["tests"] < observed["tests"]:
        raise ValueError("junit: total declarado menor que os casos lidos")


def module_totals(cases: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], float, list[float]]:
    known = [case["time"] for case in cases if case["time"] is not None]
    modules: dict[str, dict[str, Any]] = {}
    for case in cases:
        row = modules.setdefault(case["module"], {"module": case["module"], "cases": 0, "seconds": 0.0, "without_time": 0})
        row["cases"] += 1
        if case["time"] is None:
            row["without_time"] += 1
        else:
            row["seconds"] = round(row["seconds"] + case["time"], 6)
    ordered = sorted(modules.values(), key=lambda item: (-item["seconds"], item["module"]))
    total = round(sum(known), 6)
    for row in ordered:
        row["share"] = round(row["seconds"] / total, 4) if total else None
    return ordered, total, known


def rank_hotspots(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    measured = (case for case in cases if case["time"] is not None)
    return sorted(measured, key=lambda case: (-case["time"], case["id"]))[:HOTSPOT_LIMIT]


def wall_comparison(wall: float | None, total: float) -> dict[str, Any]:
    if wall is None:
        return {"status": "UNKNOWN", "reason": "tempo de parede não instrumentado"}
    overhead = round(wall - total, 6)
    status = "parallel-or-overlap" if wall < total else "serial"
    return {
        "wall_seconds": wall, "sum_case_seconds": total, "overhead_seconds": overhead,
        "wall_to_sum_ratio": round(wall / total, 4) if total else None,
        "status": status,
    }


def validate_facts(facts: dict[str, Any], identity: dict[str, Any], junit_digest: str) -> dict[str, Any]:
    if facts.get("subject_sha") not in {None, identity["subject_sha"]}:
        raise ValueError("facts-identity-mismatch: subject_sha difere da identidade")
    if facts.get("material_head_sha") not in {None, identity["subject_sha"]}:
        raise ValueError("facts-identity-mismatch: material_head_sha difere da identidade")
    if facts.get("junit_sha256") is not None:
        expected = junit_digest.removeprefix("sha256:")
        if facts["junit_sha256"] != expected:
            raise ValueError("facts-identity-mismatch: junit_sha256 difere dos bytes lidos")
    if facts.get("command") not in {None, identity["command"]}:
        raise ValueError("facts-identity-mismatch: comando difere da identidade")
    if facts.get("exit_code") not in {None, 0}:
        raise ValueError("facts-identity-mismatch: execução não terminou com sucesso")
    return facts


def junit_digest_binding(identity: dict[str, Any], digest: str) -> None:
    artifact = identity.get("artifact")
    if artifact is not None and artifact["digest"] != digest:
        raise ValueError("artifact-digest-mismatch: o JUnit lido não é o artefato declarado")


def pytest_invocations(run: str) -> tuple[str, str] | None:
    if re.search(r"(?:^|[\s;&|])pytest(?:\s|$)", run) or re.search(r"-m\s+pytest(?:\s|$)", run):
        return "direct", "pytest"
    for script, runner in INDIRECT_RUNNERS.items():
        if re.search(rf"(?:^|[\s;&|/]){re.escape(script)}(?:\s|$)", run):
            return "indirect", runner
    return None


def classify_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    """Classifica eventos declarados sem transformar fixture em observação real."""
    events = scenario.get("events")
    if not isinstance(events, list) or not events:
        raise ValueError("flows: cenário sem eventos")
    limit = scenario.get("retry_limit", DEFAULT_RETRY_LIMIT)
    if not positive_int(limit):
        raise ValueError("flows: retry_limit deve ser inteiro positivo")
    counts: dict[str, int] = {}
    last: dict[str, str | None] = {}

    def bump(key: str) -> None:
        counts[key] = counts.get(key, 0) + 1

    for event in events:
        if not isinstance(event, dict) or event.get("kind") not in FLOW_KINDS:
            bump("unknown-event")
            continue
        kind = event["kind"]
        fingerprint = event.get("fingerprint")
        if kind == "retry":
            attempt = event.get("attempt")
            if attempt is not None and (not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 1):
                raise ValueError("flows: attempt deve ser inteiro positivo")
            if attempt is not None and attempt > limit:
                bump("limit-reached")
            elif event.get("new_input") is True or fingerprint != last.get("check", last.get("plan")):
                bump("retry-with-new-input")
            else:
                bump("retry-without-new-hypothesis")
        elif kind == "resume":
            bump("recovery-resume" if non_empty(event.get("checkpoint")) else "resume-without-checkpoint")
        elif kind == "reuse":
            bump("reuse")
        elif kind == "wait":
            bump("required-wait")
        elif kind == "limit":
            bump("limit-reached")
        else:
            bump(kind)
        last[kind] = fingerprint
    return {
        "id": scenario["id"],
        "events": len(events),
        "counts": dict(sorted(counts.items())),
        "material_steps": sum(counts.get(kind, 0) for kind in MATERIAL_KINDS),
        "avoidable_repetition": counts.get("retry-without-new-hypothesis", 0),
        "recovery": counts.get("recovery-resume", 0),
        "required_wait": counts.get("required-wait", 0),
        "reuse": counts.get("reuse", 0),
        "limit_reached": counts.get("limit-reached", 0),
    }


def flow_baseline(flows: dict[str, Any], identity: dict[str, Any]) -> dict[str, Any]:
    if flows.get("schema_version") != 1:
        raise ValueError("flows: schema_version deve ser 1")
    if flows.get("subject_sha") != identity["subject_sha"]:
        raise ValueError("flows-identity-mismatch: subject_sha difere da identidade")
    scenarios = flows.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        raise ValueError("flows: nenhum cenário declarado")
    ids = [scenario.get("id") for scenario in scenarios if isinstance(scenario, dict)]
    if len(ids) != len(scenarios) or not all(non_empty(item) for item in ids) or len(set(ids)) != len(ids):
        raise ValueError("flows: cenários exigem id único e não vazio")
    return {"provenance": "fixture", "scenarios": [classify_scenario(scenario) for scenario in scenarios]}


def workflow_inventory(root: Path, mapping: dict[str, Any] | None) -> list[dict[str, Any]]:
    import yaml

    directory = root / WORKFLOWS
    if not directory.is_dir():
        return []
    declared = mapping or {}
    unknown_paths = sorted(set(declared) - {path.relative_to(root).as_posix() for path in directory.glob("*.y*ml")})
    if unknown_paths:
        raise ValueError(f"workflow-map: caminhos inexistentes: {', '.join(unknown_paths)}")
    inventory: list[dict[str, Any]] = []
    for path in sorted(list(directory.glob("*.yml")) + list(directory.glob("*.yaml"))):
        relative = path.relative_to(root).as_posix()
        data = yaml.safe_load(read_bounded(path))
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), dict):
            continue
        triggers = data.get("on", data.get(True))
        trigger_names = sorted(triggers) if isinstance(triggers, dict) else [str(triggers)]
        purpose = declared.get(relative)
        if purpose is not None and (not isinstance(purpose, dict) or not non_empty(purpose.get("purpose"))):
            raise ValueError(f"workflow-map: {relative} sem purpose")
        for job_id, job in data["jobs"].items():
            steps = job.get("steps") if isinstance(job, dict) else None
            if not isinstance(steps, list):
                continue
            for index, step in enumerate(steps):
                run = step.get("run") if isinstance(step, dict) else None
                invocation = pytest_invocations(run) if isinstance(run, str) else None
                if not isinstance(run, str) or invocation is None:
                    continue
                inventory.append({
                    "workflow": relative,
                    "kind": invocation[0],
                    "runner": invocation[1],
                    "job": job_id,
                    "step": step.get("name") or f"step-{index + 1}",
                    "triggers": trigger_names,
                    "command": " ".join(run.split()),
                    "junit_configured": any(option in run for option in JUNIT_OPTIONS),
                    "purpose": purpose.get("purpose") if purpose else "UNKNOWN",
                    "ownership": purpose.get("ownership") if purpose else "UNKNOWN",
                })
    return inventory


def build_report(root: Path, identity: dict[str, Any], junit: Path, facts: Path | None,
                 context_config: Path, workflow_map: dict[str, Any] | None,
                 flows: dict[str, Any] | None = None) -> dict[str, Any]:
    validate_identity(identity)
    raw = read_bounded(junit)
    digest = sha256(raw)
    junit_digest_binding(identity, digest)
    facts_data = None
    if facts is not None:
        facts_data = validate_facts(strict_object(read_bounded(facts), facts.as_posix()), identity, digest)
    suite = parse_junit(raw)
    wall = identity.get("wall_seconds")
    if wall is None and facts_data is not None:
        wall = facts_data.get("pytest_seconds")
    unknowns: list[str] = []
    comparison = wall_comparison(wall, suite["sum_case_seconds"])
    if comparison["status"] == "UNKNOWN":
        unknowns.append("wall_seconds")
    if suite["cases_without_time"]:
        unknowns.append("cases_without_time")
    if suite["subtests_declared"]:
        unknowns.append("subtest-identity: subtestes contados pelo total declarado, sem ID individual")
    workflows = workflow_inventory(root, workflow_map)
    for row in workflows:
        if row["purpose"] == "UNKNOWN":
            unknowns.append(f"workflow-purpose:{row['workflow']}")
    flow_report = flow_baseline(flows, identity) if flows is not None else None
    if flow_report is not None:
        unknowns.append("flow-observation: cenários são fixture, não sessão real")
    return {
        "schema_version": 1,
        "report": "controller-baseline",
        "identity": identity,
        "binding": {
            "checkout": checkout_binding(root, identity),
            "junit_sha256": digest,
            "config_sha256": config_digests(root),
            "facts": "validated" if facts_data is not None else "not-provided",
        },
        "context_cost": context_cost(root, context_config),
        "suite": suite,
        "wall_comparison": comparison,
        "workflows": workflows,
        "flows": flow_report,
        "unknowns": sorted(set(unknowns)),
    }


def markdown(report: dict[str, Any]) -> str:
    identity = report["identity"]
    context = report["context_cost"]
    suite = report["suite"]
    lines = [
        f"# Baseline de eficiência — {identity['cohort']}",
        "",
        f"- Repositório: `{identity['repository']}`",
        f"- Material: `{identity['subject_sha']}` (tree `{identity['tree_sha']}`)",
        f"- Base: `{identity['base_ref']}` em `{identity['base_sha']}`",
        f"- Proveniência: `{identity['provenance']}`; runner `{identity['environment']['runner']}`",
        f"- Comando: `{identity['command']}`",
        f"- Checkout: `{report['binding']['checkout']['status']}`; JUnit `{report['binding']['junit_sha256']}`",
        "",
        "## Custo de contexto",
        "",
        f"Control planes: {context['control_planes']}; referências: {context['references']}; "
        f"carga inicial: {context['initial_load_bytes']} bytes; exceções: {len(context['exceptions'])}.",
        "",
        "| Arquivo | Bytes | Limite | Uso | Exceção |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    for item in context["entries"]:
        lines.append(
            f"| `{item['path']}` | {item['bytes']} | {item['limit']['max_bytes']} | "
            f"{item['byte_utilization']:.2f} | {'sim' if item['exception'] else 'não'} |"
        )
    counts = suite["counts"]
    lines += [
        "",
        "## Suíte",
        "",
        f"Casos: {suite['cases']} (passados {counts['passed']}, "
        f"falhas {counts['failures']}, erros {counts['errors']}, skips {counts['skipped']}); "
        f"soma dos casos: {suite['sum_case_seconds']} s; subtestes declarados: {suite['subtests_declared']}; "
        f"casos sem tempo: {suite['cases_without_time']}.",
        "",
        "| Módulo | Casos | Segundos | Participação |",
        "| --- | ---: | ---: | ---: |",
    ]
    for row in suite["modules"][:HOTSPOT_LIMIT]:
        share = "UNKNOWN" if row["share"] is None else f"{row['share']:.2f}"
        lines.append(f"| `{row['module']}` | {row['cases']} | {row['seconds']} | {share} |")
    comparison = report["wall_comparison"]
    if comparison["status"] == "UNKNOWN":
        lines += ["", f"Tempo de parede: UNKNOWN ({comparison['reason']})."]
    else:
        lines += ["", f"Tempo de parede: {comparison['wall_seconds']} s; sobrecarga {comparison['overhead_seconds']} s; "
                      f"relação parede/soma {comparison['wall_to_sum_ratio']}; estado {comparison['status']}."]
    if report["flows"] is not None:
        lines += ["", "## Cenários de fluxo (fixture)", "", "| Cenário | Eventos | Passos materiais | Repetição evitável | Retomada | Espera obrigatória | Limite |", "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for row in report["flows"]["scenarios"]:
            lines.append(f"| {row['id']} | {row['events']} | {row['material_steps']} | {row['avoidable_repetition']} | {row['recovery']} | {row['required_wait']} | {row['limit_reached']} |")
        lines.append("")
        lines.append("Fixture declarada: não é observação de sessão real nem prova de economia.")
    lines += ["", "## Workflows com pytest", ""]
    if report["workflows"]:
        lines += ["| Workflow | Job | Passo | Tipo | JUnit | Propósito |", "| --- | --- | --- | --- | --- | --- |"]
        for row in report["workflows"]:
            lines.append(f"| `{row['workflow']}` | `{row['job']}` | {row['step']} | {row['kind']} | {'sim' if row['junit_configured'] else 'não'} | {row['purpose']} |")
    else:
        lines.append("Nenhuma invocação de pytest encontrada nos workflows lidos.")
    lines += ["", "## UNKNOWN", ""]
    if report["unknowns"]:
        lines.extend(f"- `{item}`" for item in report["unknowns"])
    else:
        lines.append("Nenhum.")
    return "\n".join(lines) + "\n"


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="raiz do repositório material")
    parser.add_argument("--identity", required=True)
    parser.add_argument("--junit", required=True)
    parser.add_argument("--facts", help="recibo oficial de execução (test-execution-facts)")
    parser.add_argument("--context-budget", default=str(CONTEXT_CONFIG))
    parser.add_argument("--workflow-map", help="propósitos declarados por workflow")
    parser.add_argument("--flows", help="cenários determinísticos de fluxo (fixture)")
    parser.add_argument("--cohort", help="coorte esperada; divergência reprova a amostra")
    parser.add_argument("--out", required=True)
    parser.add_argument("--diagnosis", help="saída Markdown legível por humano")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    try:
        identity = strict_object(read_bounded(Path(args.identity)), "identity")
        if args.cohort is not None and identity.get("cohort") != args.cohort:
            raise ValueError(f"mixed-cohort: identidade {identity.get('cohort')} difere de {args.cohort}")
        mapping = None
        if args.workflow_map:
            mapping = strict_object(read_bounded(Path(args.workflow_map)), "workflow-map")
        flows = strict_object(read_bounded(Path(args.flows)), "flows") if args.flows else None
        report = build_report(
            root, identity, Path(args.junit), Path(args.facts) if args.facts else None,
            root / args.context_budget, mapping, flows,
        )
    except (OSError, ValueError) as exc:
        print(f"baseline: {exc}", file=sys.stderr)
        return 2
    write_json(Path(args.out), report)
    if args.diagnosis:
        Path(args.diagnosis).parent.mkdir(parents=True, exist_ok=True)
        Path(args.diagnosis).write_text(markdown(report), encoding="utf-8")
    print(Path(args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
