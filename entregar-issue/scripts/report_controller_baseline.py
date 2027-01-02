#!/usr/bin/env python3
"""Baseline reproduzível de eficiência e contexto do controlador (#245).

O relatório mede apenas fontes presentes e vinculadas: bytes de control planes e
referências contra o orçamento efetivo, casos e tempos do JUnit oficial, invocações
de pytest declaradas nos workflows e a identidade do material. Ausência de fonte
vira `UNKNOWN` com motivo, nunca zero, aprovação ou ganho.

As entradas são verificadas antes da medição: o SHA/tree da identidade precisa
coincidir com o checkout (ou ser um commit ancestral, quando o baseline é a
gravação durável de um material anterior), o JUnit precisa carregar o SHA medido
nas suas propriedades e o digest precisa coincidir com a identidade declarada, o
recibo de fatos (`test-execution-facts`) precisa apontar o mesmo HEAD, run e
suíte, totais declarados precisam fechar com os casos lidos e um ID de caso
repetido reprova a amostra. Execução local tem o ambiente declarado conferido com
o runtime; execução GitHub-hosted exige o recibo de fatos que amarra o JUnit ao
run/attempt. O relatório não autentica a execução: `provenance` distingue fixture
de observação e `runner` distingue GitHub-hosted de execução local.

Quando a identidade declara `head_sha` (HEAD da PR) e `merge_preview_sha` (commit
de merge), a diferença entre os três SHAs e a igualdade das árvores é registrada,
nunca presumida. Orçamentos por fase, candidatos de custo nomeados, o registro G0
com configuração e disparos de workflows, checks obrigatórios e reexecuções, e a
reconciliação das issues #112, #179 e #241 entram como entradas versionadas e são
conferidos antes de serem publicados.
"""
from __future__ import annotations

import argparse
import ast
import datetime
import hashlib
import json
import math
import platform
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
# Arquivos que a própria medição e o relatório gravam na raiz: eles não tornam o checkout sujo,
# mas qualquer outra alteração pendente impede provar que o material lido é o declarado.
MEASUREMENT_OUTPUTS = {
    "junit.xml", "baseline.json", "baseline.md", "baseline-facts.json",
    "baseline-identity.json", "baseline-artifact.json",
}
# Coletores declarados que executam pytest fora do passo visível: a presença do script conta como
# invocação indireta, e o tipo fica registrado em vez de somar o passo como se fosse direto.
INDIRECT_RUNNERS = {
    "run_main_evidence_tests.py": "isolated-pytest-collector",
    # O script de medição executa o pytest dentro do mesmo processo cronometrado; o passo não
    # contém a palavra `pytest`, então sem esta declaração o coletor ficaria invisível.
    "measure_controller_baseline_ci.py": "measured-suite",
}
# Argumentos que mudam o modo do coletor: `run_main_evidence_tests.py --verify` só lê recibos e
# não executa pytest, então o passo não pode ser somado à suíte.
INDIRECT_VERIFY_ONLY = {"run_main_evidence_tests.py": {"--verify"}}
REPOSITORY_PYTEST_RUNNER = "repository-pytest-runner"
FLOW_KINDS = {
    "plan", "check", "suite", "publish", "wait", "reuse", "retry", "resume", "escalate",
    "collect", "limit", "re-read", "re-query", "plan-deviation", "routing-failure", "recurrence",
}
FLOW_TRACE_FIELDS = ("phase", "cause", "anchor", "effect")
FLOW_TRACE_KINDS = {"re-read", "re-query", "plan-deviation", "routing-failure", "recurrence"}
HISTORY_DISPOSITIONS = {"informs-budget", "superseded", "not-comparable", "context-only"}
CHECKPOINTS = ("#246", "#247", "G5")
RISK_LEVELS = {"obligatory", "waste"}
MATERIAL_KINDS = {"plan", "check", "suite", "publish", "collect"}
DEFAULT_RETRY_LIMIT = 3
DECLARED_TOTALS = ("tests", "failures", "errors", "skipped")
BUDGET_UNITS = ("bytes", "seconds", "cases", "cycles", "attempts", "observations", "calls")
BUDGET_MEASURES = ("initial_load_bytes", "suite_cases", "suite_seconds", "UNKNOWN")
RECONCILIATION_ISSUES = {112, 179, 241}
RECONCILIATION_STATUSES = {"covered", "partial", "not-applicable", "deferred"}
# Candidatos de custo nomeados pela auditoria da rodada 2: a medição só existe quando o
# módulo correspondente aparece no JUnit; ausência é UNKNOWN, nunca zero.
CANDIDATES = (
    ("eval-harness", "eval_harness"),
    ("hygiene", "hygiene"),
    ("semantic-mutation-saturation", "semantic_mutation"),
    ("handoff-postcondition", "handoff"),
    ("codebase-grounding", "codebase_grounding"),
    ("publisher", "publisher"),
)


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


def validate_wall(wall: Any, field: str = "identity: wall_seconds") -> None:
    if wall is not None and (
        isinstance(wall, bool) or not isinstance(wall, (int, float)) or not 0 <= wall <= sys.float_info.max
    ):
        raise ValueError(f"{field} deve ser número finito não negativo quando declarado")


DIRECT_CONFIG = {
    ".github/workflows/controller-baseline.yml", "scripts/measure_controller_baseline_ci.py",
    "requirements.lock.txt", "entregar-issue/requirements-dev.lock.txt",
    "auditar-issue/requirements-dev.lock.txt", "pytest.ini",
}
DIRECT_PROFILE_FIELDS = ("comparison_profile_version", "route", "cohort", "command", "environment",
                         "workload", "cache_policy", "parallelism", "configuration_sources")
DIRECT_CACHE = "actions-dependency-cache-disabled:pip-no-cache-dir:pytest-cacheprovider-disabled"
HEX_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def profile_digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def direct_profile_digest(identity: dict[str, Any]) -> str:
    return profile_digest({key: identity[key] for key in DIRECT_PROFILE_FIELDS})


def validate_direct_workload(identity: dict[str, Any]) -> None:
    sources = identity["configuration_sources"]
    workload = identity["workload"]
    if (not isinstance(sources, dict) or set(sources) != DIRECT_CONFIG
            or not all(isinstance(digest, str) and HEX_SHA256.fullmatch(digest) for digest in sources.values())
            or not isinstance(workload, dict) or set(workload) != {"entrypoint", "covered_operations", "params"}
            or workload["entrypoint"] != "measure-controller-baseline-serial"
            or workload["covered_operations"] != ["full-pytest-serial"]):
        raise ValueError("identity: fontes/workload direct-main incompatíveis")
    params = workload["params"]
    if (not isinstance(params, dict) or set(params) != {"versions_sha256", "configuration_sha256"}
            or not all(isinstance(digest, str) and HEX_SHA256.fullmatch(digest) for digest in params.values())
            or params["configuration_sha256"] != profile_digest(sources)):
        raise ValueError("identity: digests do perfil direct-main incompatíveis")


def validate_observed_direct_environment(identity: dict[str, Any]) -> None:
    if identity["provenance"] != "observed":
        return
    environment = identity["environment"]
    if (environment["os"] != "linux-x86_64" or not isinstance(environment["python"], str)
            or not re.fullmatch(r"3\.12\.[0-9]+", environment["python"])
            or not isinstance(environment["image"], str)
            or not re.fullmatch(r"ubuntu-?[0-9]{2}(?:\.[0-9]{2})?/[0-9]+(?:\.[0-9]+)+", environment["image"])):
        raise ValueError("identity: ambiente efetivo direct-main não observado ou inválido")


def validate_direct_main_profile(identity: dict[str, Any]) -> None:
    new_fields = {"comparison_profile_version", "route", "workload", "cache_policy", "parallelism", "configuration_sources"}
    if not new_fields.intersection(identity):
        return
    if (not new_fields.issubset(identity) or identity["route"] != "direct-main"
            or not positive_int(identity["schema_version"]) or identity["schema_version"] != 1
            or not positive_int(identity["comparison_profile_version"]) or identity["comparison_profile_version"] != 1
            or identity["base_ref"] != "main" or identity["base_sha"] != identity["subject_sha"]
            or identity.get("head_sha") is not None or identity.get("merge_preview_sha") is not None
            or identity["cohort"] != "ci-baseline-245-direct-main"):
        raise ValueError("identity: perfil direct-main incompatível")
    environment, workflow = identity["environment"], identity.get("workflow") or {}
    if (set(environment) != {"runner", "os", "python", "image"}
            or environment.get("runner") != "github-hosted" or not non_empty(environment.get("image"))
            or not positive_int(workflow.get("attempt")) or workflow["attempt"] != 1 or workflow.get("job") != "measure"
            or workflow.get("name") != "Measure controller baseline"):
        raise ValueError("identity: runner/job/attempt direct-main incompatível")
    if not positive_int(identity["parallelism"]) or identity["parallelism"] != 1 or identity["cache_policy"] != DIRECT_CACHE:
        raise ValueError("identity: serial/cache direct-main incompatível")
    validate_observed_direct_environment(identity)
    validate_direct_workload(identity)
    prefix = "python -m pytest -q -c pytest.ini -n 0 -p no:cacheprovider --junitxml="
    output = identity["command"].removeprefix(prefix)
    if (not identity["command"].startswith(prefix)
            or not re.fullmatch(r"[A-Za-z0-9_./-]+/controller-baseline-direct-main/junit\.xml", output)):
        raise ValueError("identity: comando serial direct-main incompatível")


def validate_direct_configuration(root: Path, identity: dict[str, Any]) -> None:
    if identity.get("route") != "direct-main":
        return
    for path, expected in identity["configuration_sources"].items():
        try:
            result = subprocess.run(
                ["git", "-C", str(root), "show", f"{identity['subject_sha']}:{path}"],
                check=True, capture_output=True, timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("identity: fonte de configuração direct-main indisponível") from exc
        if hashlib.sha256(result.stdout).hexdigest() != expected:
            raise ValueError("identity: fonte de configuração direct-main diverge do material")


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
    if identity.get("merge_preview_sha") is not None and not SHA.fullmatch(str(identity["merge_preview_sha"])):
        raise ValueError("identity: merge_preview_sha deve ser SHA Git de 40 hex quando declarado")
    if identity.get("head_sha") is not None and not SHA.fullmatch(str(identity["head_sha"])):
        raise ValueError("identity: head_sha deve ser SHA Git de 40 hex quando declarado")
    if identity["provenance"] not in PROVENANCES:
        raise ValueError("identity: provenance deve ser observed ou fixture")
    environment = identity["environment"]
    if not isinstance(environment, dict) or environment.get("runner") not in RUNNERS:
        raise ValueError("identity: environment.runner deve ser github-hosted ou local")
    if not non_empty(environment.get("os")) or not non_empty(environment.get("python")):
        raise ValueError("identity: environment.os e environment.python são obrigatórios")
    if environment.get("image") is not None and not non_empty(environment["image"]):
        raise ValueError("identity: environment.image deve ser texto não vazio quando declarado")
    validate_workflow(environment, identity.get("workflow"))
    validate_artifact(identity.get("artifact"))
    validate_wall(identity.get("wall_seconds"))
    validate_direct_main_profile(identity)
    return identity


def runtime_environment() -> dict[str, str]:
    return {"os": f"{platform.system().lower()}-{platform.machine()}", "python": platform.python_version()}


def environment_binding(identity: dict[str, Any]) -> dict[str, Any]:
    """Execução local é conferida com o runtime; remota não é equivalente por declaração."""
    environment = identity["environment"]
    if environment["runner"] == "github-hosted":
        return {"status": "declared", "declared": environment,
                "reason": "ambiente remoto não é observado localmente; só o run/attempt o identifica"}
    runtime = runtime_environment()
    if environment["os"] != runtime["os"] or environment["python"] != runtime["python"]:
        raise ValueError(
            "environment-mismatch: identidade declara "
            f"{environment['os']}/{environment['python']} mas o runtime é {runtime['os']}/{runtime['python']}"
        )
    return {"status": "verified", "declared": environment, "runtime": runtime}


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
    dirty = dirty_paths(root)
    if dirty:
        # Arquivo modificado fora das saídas da medição pode ser exatamente o que foi lido; sem
        # árvore limpa, a tree declarada não prova o conteúdo medido.
        raise ValueError(f"checkout-dirty: alterações pendentes fora da medição: {', '.join(dirty)}")
    if head == identity["subject_sha"] and tree == identity["tree_sha"]:
        return {"status": "verified", "head": head, "tree": tree}
    # Um baseline durável é gravado em um commit posterior ao material medido: o commit do
    # material não pode conter o próprio SHA. O checkout precisa provar que o material existe e
    # é ancestral do HEAD, e que a árvore declarada é a árvore desse commit; caso contrário a
    # identidade é divergente e a amostra é recusada.
    subject = identity["subject_sha"]
    subject_tree = git_output(root, "rev-parse", f"{subject}^{{tree}}")
    if subject_tree is None:
        raise ValueError(
            "identity-diverges-from-checkout: "
            f"checkout {head}/{tree} difere de {subject}/{identity['tree_sha']} e o material não é ancestral"
        )
    if subject_tree != identity["tree_sha"]:
        raise ValueError(
            "identity-diverges-from-checkout: "
            f"tree declarada {identity['tree_sha']} difere da tree de {subject}: {subject_tree}"
        )
    if _is_ancestor(root, subject) is not True:
        raise ValueError(
            "identity-diverges-from-checkout: "
            f"material {subject} não é ancestral do checkout {head}"
        )
    # O HEAD do checkout muda a cada commit e não é o material medido: registrá-lo faria a
    # reprodução divergir do baseline versionado a cada commit posterior. Fica o material provado.
    return {"status": "stored-record", "subject_sha": subject, "subject_tree": subject_tree,
            "reason": "baseline gravada em commit posterior; o material medido é ancestral do HEAD"}


def dirty_paths(root: Path) -> list[str]:
    """Caminhos alterados no checkout, excluindo as saídas da própria medição."""
    status = git_output(root, "status", "--porcelain", "--untracked-files=all")
    if status is None:
        raise ValueError("checkout-unavailable: git status indisponível")
    paths = []
    for line in status.splitlines():
        parts = line.split(maxsplit=1)
        path = parts[1].strip().strip('"') if len(parts) == 2 else line.strip()
        if path not in MEASUREMENT_OUTPUTS:
            paths.append(path)
    return sorted(paths)


def _is_ancestor(root: Path, subject: str) -> bool | None:
    """Resultado explícito de `merge-base --is-ancestor`, sem converter falha em sucesso."""
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "merge-base", "--is-ancestor", subject, "HEAD"],
            check=False, capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.returncode == 0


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


def matches_declared_allowance(measured: dict[str, int], allowance: dict[str, Any]) -> bool:
    # Compare only the declared dimensions, never an unrelated default limit.
    comparisons = [
        measured[measurement] == allowance[limit]
        for limit, measurement in (("max_bytes", "bytes"), ("max_line_chars", "max_line_chars"))
        if limit in allowance
    ]
    return bool(comparisons) and all(comparisons)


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
                    "allowance_matches": (
                        matches_declared_allowance(measured, config["allowances"][relative]) if exception else None
                    ),
                    "exceeds_bytes": measured["bytes"] > limits["max_bytes"],
                    "exceeds_line_chars": measured["max_line_chars"] > limits["max_line_chars"],
                    "byte_utilization": round(measured["bytes"] / limits["max_bytes"], 4),
                })
    if not entries:
        raise ValueError("contexto: nenhuma control plane ou referência descoberta")
    control_planes = [item for item in entries if item["kind"] == "control_plane"]
    return {
        "config": config_path.relative_to(root).as_posix(),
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
    # Sem atributo `file`, o classname é o caminho do módulo; quando termina em classe de teste
    # (inicial maiúscula), o módulo é o prefixo. Cortar sempre o último componente transformaria
    # toda a suíte em um único módulo "tests" e esconderia o custo por arquivo.
    head, _, last = classname.rpartition(".")
    if head and last[:1].isupper():
        return head
    return classname or "unknown"


def parse_time(raw: str | None, case_id: str) -> float | None:
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"junit: tempo inválido em {case_id}") from exc
    if not math.isfinite(value):
        raise ValueError(f"junit: tempo não finito em {case_id}")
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
    run_binding = junit_run_binding(root, suites)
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
    declared, present = declared_totals(suites)
    properties = junit_properties(root)
    observed = {
        "tests": len(cases),
        "passed": sum(case["status"] == "passed" for case in cases),
        "failures": sum(case["status"] == "failed" for case in cases),
        "errors": sum(case["status"] == "error" for case in cases),
        "skipped": sum(case["status"] == "skipped" for case in cases),
    }
    reconcile_totals(declared, present, observed)
    ordered_modules, total, known = module_totals(cases)
    hotspots = rank_hotspots(cases)
    return {
        "cases": len(cases),
        "counts": observed,
        "declared_tests": declared["tests"] if "tests" in present else None,
        "junit_subject_sha": properties.get("skill.subject_sha"),
        "junit_tree_sha": properties.get("skill.tree_sha"),
        **run_binding,
        # O total declarado pode incluir subtestes do pytest-subtests sem um testcase por subteste.
        # Sem recibo de fatos com a contagem própria, a diferença é registrada como UNKNOWN, nunca
        # como número de subtestes nem somada aos casos.
        "subtests_declared": None,
        "sum_case_seconds": total,
        "cases_without_time": len(cases) - len(known),
        "modules": ordered_modules,
        "hotspots": [{"id": case["id"], "seconds": case["time"], "module": case["module"]} for case in hotspots],
        "_passed_ids": sorted(case["id"] for case in cases if case["status"] == "passed"),
    }


def junit_properties(root: ET.Element) -> dict[str, str]:
    """Propriedades gravadas no XML; o SHA medido viaja dentro do JUnit, não só no recibo."""
    values: dict[str, str] = {}
    for element in root.iter("property"):
        name = element.get("name")
        value = element.get("value")
        if name in {"skill.subject_sha", "skill.tree_sha"}:
            # O produtor grava a mesma identidade em cada suíte. Repetições
            # idênticas são válidas, mas uma propriedade posterior não pode
            # ocultar uma declaração de outro material ou malformada.
            if value is None or SHA.fullmatch(value) is None:
                raise ValueError("junit-subject-mismatch: declaração de identidade inválida no JUnit")
            if name in values and values[name] != value:
                raise ValueError("junit-subject-mismatch: declarações de identidade divergentes no JUnit")
        if name and value is not None:
            values[name] = value
    return values


def junit_run_binding(root: ET.Element, suites: list[ET.Element]) -> dict[str, str]:
    """Full hosted tuple declared once per suite, never shadowed by a nested property."""
    run_names = ("skill.run_id", "skill.run_attempt")
    names = {*run_names, "skill.subject_sha", "skill.tree_sha"}
    all_properties = [item for item in root.iter("property") if item.get("name") in names]
    if not any(item.get("name") in run_names for item in all_properties):
        return {}
    if list(root.iter("testsuite")) != suites:
        raise ValueError("junit-run-mismatch: suíte fora da estrutura diretamente vinculada")
    if list(root.iter("testcase")) != [case for suite in suites for case in suite.findall("testcase")]:
        raise ValueError("junit-run-mismatch: testcase fora de uma suíte diretamente vinculada")
    if not suites or len(all_properties) != len(names) * len(suites):
        raise ValueError("junit-run-mismatch: declaração de identidade incompleta ou repetida")
    values = {}
    for suite in suites:
        properties = [item for item in suite.findall("properties/property") if item.get("name") in names]
        if len(properties) != len(names) or {item.get("name") for item in properties} != names:
            raise ValueError("junit-run-mismatch: cada suíte exige identidade, run_id e run_attempt únicos")
        for item in properties:
            name, value = item.get("name"), item.get("value")
            pattern = r"[1-9][0-9]*" if name in run_names else r"[0-9a-f]{40}"
            if value is None or re.fullmatch(pattern, value) is None:
                raise ValueError("junit-run-mismatch: declaração de identidade não canônica")
            if name in values and values[name] != value:
                raise ValueError("junit-run-mismatch: declarações de identidade divergentes")
            values[name] = value
    return {"junit_run_id": values[run_names[0]], "junit_run_attempt": values[run_names[1]]}


def validate_junit_material(suite: dict[str, Any], identity: dict[str, Any]) -> None:
    embedded = suite.get("junit_subject_sha")
    hosted = identity["environment"]["runner"] == "github-hosted"
    if embedded is not None and embedded != identity["subject_sha"]:
        raise ValueError(
            "junit-subject-mismatch: o JUnit declara o material "
            f"{embedded}, não {identity['subject_sha']}"
        )
    if hosted and embedded is None:
        raise ValueError("junit-subject-mismatch: execução GitHub-hosted exige o SHA medido dentro do JUnit")
    if embedded is not None and suite.get("junit_tree_sha") not in {None, identity["tree_sha"]}:
        raise ValueError("junit-subject-mismatch: a tree declarada dentro do JUnit difere da identidade")
    if hosted:
        if suite.get("junit_tree_sha") != identity["tree_sha"]:
            raise ValueError("junit-subject-mismatch: execução GitHub-hosted exige a tree medida dentro do JUnit")
        workflow = identity["workflow"]
        if (suite.get("junit_run_id"), suite.get("junit_run_attempt")) != (str(workflow["run_id"]), str(workflow["attempt"])):
            raise ValueError("junit-run-mismatch: JUnit exige run_id e run_attempt exatos da identidade")


def declared_totals(suites: list[ET.Element]) -> tuple[dict[str, int], set[str]]:
    declared = dict.fromkeys(DECLARED_TOTALS, 0)
    present: set[str] = set()
    for suite in suites:
        for key, value in suite.items():
            if key not in declared:
                continue
            try:
                count = int(value)
            except ValueError as exc:
                raise ValueError(f"junit: atributo {key} inválido") from exc
            if count < 0:
                raise ValueError(f"junit: atributo {key} negativo")
            declared[key] += count
            present.add(key)
    return declared, present


def reconcile_totals(declared: dict[str, int], present: set[str], observed: dict[str, int]) -> None:
    """Total declarado e casos lidos precisam fechar; zero explícito não esconde falha real."""
    for key in ("failures", "errors", "skipped"):
        if key in present and declared[key] != observed[key]:
            raise ValueError(f"junit: total declarado de {key} difere dos casos lidos")
    if "tests" in present and declared["tests"] < observed["tests"]:
        raise ValueError("junit: total declarado menor que os casos lidos")


def module_totals(cases: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], float | None, list[float]]:
    known = [case["time"] for case in cases if case["time"] is not None]
    modules: dict[str, dict[str, Any]] = {}
    for case in cases:
        row = modules.setdefault(case["module"], {"module": case["module"], "cases": 0, "seconds": 0.0, "without_time": 0})
        row["cases"] += 1
        if case["time"] is None:
            row["without_time"] += 1
        else:
            row["seconds"] = round(row["seconds"] + case["time"], 6)
    total = round(sum(known), 6) if known else None
    if total is not None and not math.isfinite(total):
        raise ValueError("junit: soma dos tempos fora da faixa finita")
    for row in modules.values():
        if row["without_time"] == row["cases"]:
            # Nenhum caso do módulo trouxe tempo: zero seria ausência convertida em medição.
            row["seconds"] = None
    ordered = sorted(modules.values(), key=lambda item: (-(item["seconds"] or 0.0), item["module"]))
    for row in ordered:
        row["share"] = (round(row["seconds"] / total, 4)
                        if total and len(known) == len(cases) and row["seconds"] is not None else None)
    return ordered, total, known


def rank_hotspots(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    measured = (case for case in cases if case["time"] is not None)
    return sorted(measured, key=lambda case: (-case["time"], case["id"]))[:HOTSPOT_LIMIT]


def hotspot_report(suite: dict[str, Any], risks: dict[str, Any] | None) -> dict[str, Any]:
    """Hotspot com contribuição observada e classificação de risco declarada.

    O ranking sozinho não decide o que é obrigatório e o que é desperdício: cada caso recebe a
    regra declarada que o alcança, e o que nenhuma regra alcança fica UNKNOWN em vez de ser
    tratado como removível. A ação proposta é sempre conservadora: obrigatório é mantido,
    desperdício é candidato e o resto não é removido por custo.
    """
    if risks is None:
        return {"status": "UNKNOWN", "reason": "classificação de risco dos hotspots não fornecida", "rows": []}
    if risks.get("schema_version") != 1 or not isinstance(risks.get("rules"), list) or not risks["rules"]:
        raise ValueError("hotspots: schema_version 1 e rules são obrigatórios")
    rules = []
    for rule in risks["rules"]:
        if not isinstance(rule, dict) or not non_empty(rule.get("match")) or rule.get("risk") not in RISK_LEVELS \
                or not non_empty(rule.get("reason")):
            raise ValueError("hotspots: cada regra exige match, risk obrigatório/desperdício e reason")
        rules.append(rule)
    modules = {row["module"]: row for row in suite["modules"]}
    rows = []
    for hotspot in suite["hotspots"]:
        rule = next((item for item in rules if item["match"] in hotspot["id"]), None)
        module = modules.get(hotspot["module"], {})
        total = None if suite["cases_without_time"] else suite["sum_case_seconds"]
        rows.append({
            "id": hotspot["id"], "module": hotspot["module"], "seconds": hotspot["seconds"],
            "share": round(hotspot["seconds"] / total, 4) if total else None,
            "module_share": module.get("share"),
            "risk": rule["risk"] if rule else "UNKNOWN",
            "reason": rule["reason"] if rule else "nenhuma regra declarada alcança o caso",
            "action": {"obligatory": "keep", "waste": "candidate"}.get(rule["risk"], "UNKNOWN") if rule else "UNKNOWN",
        })
    return {"status": "declared", "rules": len(rules), "rows": rows,
            "unclassified": [row["id"] for row in rows if row["risk"] == "UNKNOWN"]}


def wall_comparison(wall: float | None, total: float | None, *, cases_without_time: int) -> dict[str, Any]:
    if total is None:
        return {"status": "UNKNOWN", "reason": "soma de casos indisponível: nenhum caso traz tempo"}
    if cases_without_time:
        return {"status": "UNKNOWN", "reason": "soma parcial: nem todos os casos trazem tempo"}
    if wall is None:
        return {"status": "UNKNOWN", "reason": "tempo de parede não instrumentado"}
    ratio = wall / total if total else None
    if ratio is not None and not math.isfinite(ratio):
        return {"status": "UNKNOWN", "reason": "razão entre parede e soma fora da faixa finita"}
    overhead = round(wall - total, 6)
    status = "parallel-or-overlap" if wall < total else "serial"
    return {
        "wall_seconds": wall, "sum_case_seconds": total, "overhead_seconds": overhead,
        "wall_to_sum_ratio": round(ratio, 4) if ratio is not None else None,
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
    workflow = identity.get("workflow") or {}
    hosted = identity["environment"]["runner"] == "github-hosted"
    for key in ("run_id", "attempt"):
        if hosted and not positive_int(facts.get(key)):
            raise ValueError(f"facts-identity-mismatch: execução GitHub-hosted exige {key} inteiro positivo no recibo")
        if facts.get(key) is not None and facts[key] != workflow.get(key):
            raise ValueError(f"facts-identity-mismatch: {key} difere do workflow declarado")
    if hosted:
        # O recibo remoto não pode ser um esqueleto: sem o SHA medido, o digest do JUnit e o
        # código de saída observado, o run/attempt sozinho não amarra a execução ao material.
        for key in ("subject_sha", "junit_sha256", "exit_code"):
            if facts.get(key) is None:
                raise ValueError(f"facts-identity-mismatch: execução GitHub-hosted exige {key} no recibo")
    if facts.get("exit_code") is None:
        # Ausência de código de saída não é sucesso: sem a observação, o recibo não amarra a
        # execução e a amostra não pode ser publicada como baseline.
        raise ValueError("facts-identity-mismatch: recibo sem exit_code observado")
    if facts["exit_code"] != 0 or isinstance(facts["exit_code"], bool):
        raise ValueError("facts-identity-mismatch: execução não terminou com sucesso")
    if facts.get("subtests") is not None and (not isinstance(facts["subtests"], int) or isinstance(facts["subtests"], bool) or facts["subtests"] < 0):
        raise ValueError("facts-identity-mismatch: subtests deve ser inteiro não negativo")
    if facts.get("tree_sha") is not None and facts["tree_sha"] != identity["tree_sha"]:
        raise ValueError("facts-identity-mismatch: tree_sha difere da identidade")
    validate_wall(facts.get("pytest_seconds"), "facts-identity-mismatch: pytest_seconds")
    if identity.get("route") == "direct-main" and (
        facts.get("comparison_profile_sha256") != direct_profile_digest(identity)
        or facts.get("tree_sha") != identity["tree_sha"] or facts.get("command") != identity["command"]
        or facts.get("pytest_seconds") != identity.get("wall_seconds")
    ):
        raise ValueError("facts-identity-mismatch: perfil direct-main diverge")
    return facts


def pytest_invocations(run: str) -> tuple[str, str] | None:
    # O wrapper possui só estas opções de execução e não aceita JUnit.
    # Tratar o alvo primeiro: uma raiz chamada "pytest" é argumento, não comando.
    command = run.strip()
    wrapper = re.match(r"python3?[ \t]+(?:\./)?scripts/run_tests_ci\.py(?=[ \t]|$)", command)
    if wrapper:
        options = re.fullmatch(
            r"(?:[ \t]+(?:--root[ \t]+[\w./][\w./-]*|--workers[ \t]+[+-]?[0-9]+"
            r"|--require-clean|--serial))*",
            command[wrapper.end():],
        )
        return ("indirect", REPOSITORY_PYTEST_RUNNER) if options else None
    if re.search(r"(?:^|[\s;&|'\"=])pytest(?:\s|$|['\"])", run) or re.search(r"-m\s+pytest(?:\s|$|['\"])", run):
        return "direct", "pytest"
    for script, runner in INDIRECT_RUNNERS.items():
        # O script precisa ser o alvo do `python`, não um caminho lido por `-c` ou citado em
        # argumento: ler IMAGE/TEST_COMMAND não executa a suíte e não é invocação indireta.
        target = re.compile(
            rf"(?:^|[\s;&|])python3?(?:\s+-[A-Za-z]+)*\s+\S*{re.escape(script)}(?=[\s;&|'\"]|$)"
        )
        match = target.search(run)
        if match is None or re.search(r"python3?\s+(?:-\S+\s+)*-c\s", run):
            continue
        arguments = set(re.split(r"[\s;&|]+", run[match.end():].strip()))
        if arguments & INDIRECT_VERIFY_ONLY.get(script, set()):
            # `--verify` apenas confere recibos gravados; não é uma segunda execução da suíte.
            continue
        return "indirect", runner
    return None


def classify_retry_event(
    event: dict[str, Any], latest_input_fingerprint: str | None, limit: int,
) -> tuple[str, str | None, str]:
    """Classifica a tentativa, a próxima entrada admitida e o motivo mecânico."""
    attempt = event.get("attempt")
    if attempt is not None and (not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 1):
        raise ValueError("flows: attempt deve ser inteiro positivo")
    if attempt is not None and attempt > limit:
        # A tentativa recusada pelo orçamento não altera a identidade anterior.
        return "limit-reached", latest_input_fingerprint, "retry-budget-exceeded"
    fingerprint = event.get("fingerprint")
    next_fingerprint = fingerprint if non_empty(fingerprint) else None
    if event.get("new_input") is True:
        classification, reason = "retry-with-new-input", "explicit-new-input"
    elif next_fingerprint is None or latest_input_fingerprint is None:
        classification, reason = "unknown-event", "missing-comparable-input"
    elif next_fingerprint != latest_input_fingerprint:
        classification, reason = "retry-with-new-input", "different-fingerprint"
    else:
        classification, reason = "retry-without-new-hypothesis", "same-fingerprint"
    return classification, next_fingerprint, reason


def declared_flow_event(event: dict[str, Any], kind: str) -> tuple[str, str]:
    """Não autentica o rótulo declarado nem a causalidade de uma recuperação."""
    if kind == "resume":
        if non_empty(event.get("checkpoint")):
            return "recovery-resume", "checkpoint-declared"
        return "resume-without-checkpoint", "missing-checkpoint"
    if kind == "wait":
        return "required-wait", "wait-declared"
    if kind == "limit":
        return "limit-reached", "limit-declared"
    return kind, "trace-declared" if kind in FLOW_TRACE_KINDS else "event-declared"


def classify_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    """Classifica eventos declarados sem transformar fixture em observação real."""
    events = scenario.get("events")
    if not isinstance(events, list) or not events:
        raise ValueError("flows: cenário sem eventos")
    limit = scenario.get("retry_limit", DEFAULT_RETRY_LIMIT)
    if not positive_int(limit):
        raise ValueError("flows: retry_limit deve ser inteiro positivo")
    counts: dict[str, int] = {}
    latest_input_fingerprint: str | None = None
    seen: dict[str, int] = {}
    unknown_events: list[int] = []
    event_trace: list[dict[str, Any]] = []

    def bump(key: str) -> None:
        counts[key] = counts.get(key, 0) + 1

    for index, event in enumerate(events, start=1):
        if not isinstance(event, dict) or event.get("kind") not in FLOW_KINDS:
            bump("unknown-event")
            # Evento fora da taxonomia não desaparece: o índice fica registrado e o cenário
            # passa a ter lacuna declarada, em vez de o relatório fingir que não houve evento.
            unknown_events.append(index)
            event_trace.append({"event_index": index, "classification": "unknown-event", "reason": "unknown-kind"})
            continue
        kind = event["kind"]
        fingerprint = event.get("fingerprint")
        if kind in FLOW_TRACE_KINDS:
            missing = [field for field in FLOW_TRACE_FIELDS if not non_empty(event.get(field))]
            if missing:
                raise ValueError(f"flows: {kind} exige {', '.join(missing)}")
        if kind == "retry":
            classification, latest_input_fingerprint, reason = classify_retry_event(
                event, latest_input_fingerprint, limit,
            )
            if classification == "unknown-event":
                unknown_events.append(index)
        else:
            classification, reason = declared_flow_event(event, kind)
        bump(classification)
        event_trace.append({"event_index": index, "classification": classification, "reason": reason})
        if kind in {"plan", "check"}:
            # A ordem cronológica prevalece; uma entrada sem identidade invalida
            # a comparação com identidades mais antigas.
            latest_input_fingerprint = fingerprint if non_empty(fingerprint) else None
        if non_empty(fingerprint):
            seen[fingerprint] = seen.get(fingerprint, 0) + 1
    repeated = sorted(key for key, count in seen.items() if count > 1)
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
        "re_read": counts.get("re-read", 0),
        "re_query": counts.get("re-query", 0),
        "plan_deviation": counts.get("plan-deviation", 0),
        "routing_failure": counts.get("routing-failure", 0),
        "recurrence": counts.get("recurrence", 0),
        "repeated_fingerprints": repeated,
        "unknown_events": unknown_events,
        "event_trace": event_trace,
    }


def flow_baseline(flows: dict[str, Any], identity: dict[str, Any]) -> dict[str, Any]:
    if flows.get("schema_version") != 1:
        raise ValueError("flows: schema_version deve ser 1")
    # Fixture versionada não pode carregar o SHA de cada commit: sem SHA declarado ela é
    # modelo declarado, não observação do material; com SHA, precisa coincidir com a identidade.
    if flows.get("subject_sha") is not None and flows["subject_sha"] != identity["subject_sha"]:
        raise ValueError("flows-identity-mismatch: subject_sha difere da identidade")
    scenarios = flows.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        raise ValueError("flows: nenhum cenário declarado")
    ids = [scenario.get("id") for scenario in scenarios if isinstance(scenario, dict)]
    if len(ids) != len(scenarios) or not all(non_empty(item) for item in ids) or len(set(ids)) != len(ids):
        raise ValueError("flows: cenários exigem id único e não vazio")
    # Digest do conteúdo JSON declarado, não autenticação da fonte nem anonimização.
    source = json.dumps(flows, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    rows = [{"scenario_index": index, **classify_scenario(scenario)}
            for index, scenario in enumerate(scenarios, start=1)]
    return {"provenance": "fixture", "template": flows.get("subject_sha") is None,
            "declared_source_sha256": sha256(source), "causal_proof": "UNKNOWN",
            "scenarios": rows}


def step_inventory(workflow: str, job_id: str, steps: list[Any], purpose: dict[str, Any] | None, trigger_names: list[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for index, step in enumerate(steps):
        run = step.get("run") if isinstance(step, dict) else None
        invocation = pytest_invocations(run) if isinstance(run, str) else None
        if not isinstance(run, str) or invocation is None:
            continue
        rows.append({
            "workflow": workflow, "kind": invocation[0], "runner": invocation[1],
            "job": job_id, "step": step.get("name") or f"step-{index + 1}",
            "triggers": trigger_names, "command": " ".join(run.split()),
            "junit_configured": invocation[1] != REPOSITORY_PYTEST_RUNNER and (
                any(option in run for option in JUNIT_OPTIONS) or invocation[1] == "measured-suite"
            ),
            "purpose": purpose.get("purpose") if purpose else "UNKNOWN",
            "ownership": purpose.get("ownership") if purpose else "UNKNOWN",
        })
    return rows


def declared_test_commands(workflow: str, job_id: str, job: dict[str, Any], purpose: dict[str, Any] | None, trigger_names: list[str]) -> list[dict[str, Any]]:
    """Comando de teste passado como entrada de workflow reutilizável também é invocação."""
    with_block = job.get("with")
    if not isinstance(with_block, dict):
        return []
    rows = []
    for key, value in with_block.items():
        if not isinstance(value, str) or "test-command" not in key:
            continue
        invocation = pytest_invocations(value)
        if invocation is None:
            continue
        rows.append({
            "workflow": workflow, "kind": invocation[0], "runner": invocation[1],
            "job": job_id, "step": f"with.{key}", "triggers": trigger_names,
            "command": " ".join(value.split()),
            "junit_configured": invocation[1] != REPOSITORY_PYTEST_RUNNER and any(option in value for option in JUNIT_OPTIONS),
            "purpose": purpose.get("purpose") if purpose else "UNKNOWN",
            "ownership": purpose.get("ownership") if purpose else "UNKNOWN",
        })
    return rows


def job_metadata(job: dict[str, Any]) -> dict[str, Any]:
    """Isolamento declarado do job: runner e container, sem presumir equivalência."""
    runs_on = job.get("runs-on")
    container = job.get("container")
    image = container if isinstance(container, str) else container.get("image") if isinstance(container, dict) else None
    return {
        "runs_on": runs_on if isinstance(runs_on, str) else "UNKNOWN",
        "container": container is not None,
        "container_image": image,
    }


def workflow_authority(data: dict[str, Any]) -> dict[str, Any]:
    permissions = data.get("permissions")
    if isinstance(permissions, dict) or permissions in {"read-all", "write-all"}:
        return {"permissions": permissions}
    return {"permissions": "UNKNOWN"}


def enrich_workflow_rows(rows: list[dict[str, Any]], data: dict[str, Any], raw: bytes,
                         purpose: dict[str, Any] | None, identity: dict[str, Any] | None,
                         merge_preview: str | None) -> list[dict[str, Any]]:
    """Cada linha carrega o material lido, o isolamento do job, a autoridade e o gate."""
    metadata = {job_id: job_metadata(job) for job_id, job in data["jobs"].items() if isinstance(job, dict)}
    authority = workflow_authority(data)
    digest = sha256(raw)
    gate = purpose.get("gate") if purpose and purpose.get("gate") is not None else "UNKNOWN"
    # O material lido depende do evento: `pull_request` lê o commit de merge, workflows que fazem
    # checkout explícito do HEAD leem o HEAD da PR. Declarar o merge para todos atribuía à
    # evidência um material que ela não executou.
    mode = purpose.get("material") if purpose else None
    if identity is not None and mode == "head":
        material, source = identity.get("head_sha") or "UNKNOWN", "head"
    elif identity is not None and mode == "merge":
        # `pull_request` executa o commit de merge; o SHA do merge preview é o material lido.
        # Sem ele declarado, o subject (checkout) não prova qual material o evento executou.
        material, source = (merge_preview, "merge") if merge_preview else ("UNKNOWN", "UNKNOWN")
    else:
        material, source = "UNKNOWN", "UNKNOWN"
    for row in rows:
        row.update({
            "workflow_sha256": digest,
            "material_sha": material,
            "material_source": source,
            "merge_preview_sha": merge_preview,
            "isolation": metadata.get(row["job"], {"runs_on": "UNKNOWN", "container": False, "container_image": None}),
            "authority": authority,
            "gate": gate,
        })
    return rows


def workflow_inventory(root: Path, mapping: dict[str, Any] | None,
                       identity: dict[str, Any] | None = None,
                       merge_preview: str | None = None) -> list[dict[str, Any]]:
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
        raw = read_bounded(path)
        data = yaml.safe_load(raw)
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), dict):
            continue
        triggers = data.get("on", data.get(True))
        trigger_names = sorted(triggers) if isinstance(triggers, dict) else [str(triggers)]
        purpose = declared.get(relative)
        if purpose is not None and (not isinstance(purpose, dict) or not non_empty(purpose.get("purpose"))):
            raise ValueError(f"workflow-map: {relative} sem purpose")
        if purpose is not None and purpose.get("gate") is not None and not isinstance(purpose["gate"], bool):
            raise ValueError(f"workflow-map: {relative} gate deve ser booleano")
        rows: list[dict[str, Any]] = []
        for job_id, job in data["jobs"].items():
            if not isinstance(job, dict):
                continue
            steps = job.get("steps") if isinstance(job.get("steps"), list) else []
            rows.extend(step_inventory(relative, job_id, steps, purpose, trigger_names))
            rows.extend(declared_test_commands(relative, job_id, job, purpose, trigger_names))
        if not rows and "pytest" in raw.decode("utf-8"):
            rows.append({
                "workflow": relative, "kind": "declared", "runner": "pytest", "job": "workflow-level",
                "step": "texto do workflow", "triggers": trigger_names, "command": "pytest (texto declarado)",
                "junit_configured": any(option in raw.decode("utf-8") for option in JUNIT_OPTIONS),
                "purpose": purpose.get("purpose") if purpose else "UNKNOWN",
                "ownership": purpose.get("ownership") if purpose else "UNKNOWN",
            })
        inventory.extend(enrich_workflow_rows(rows, data, raw, purpose, identity, merge_preview))
    return inventory


def mcp_inventory(root: Path) -> dict[str, Any]:
    directory = root / WORKFLOWS
    hits = []
    for path in sorted(list(directory.glob("*.yml")) + list(directory.glob("*.yaml"))):
        text = read_bounded(path).decode("utf-8")
        if re.search(r"\bmcp\b", text, re.IGNORECASE):
            hits.append(path.relative_to(root).as_posix())
    if not hits:
        return {"status": "UNKNOWN", "reason": "nenhum passo MCP declarado nos workflows lidos", "workflows": []}
    return {"status": "declared", "reason": "workflow cita MCP; suíte específica não é executada pelo pytest", "workflows": hits}


def merge_preview_binding(root: Path, identity: dict[str, Any]) -> dict[str, Any]:
    """HEAD da PR, merge preview e material lido: diferenças registradas, nunca presumidas."""
    preview = identity.get("merge_preview_sha")
    head = identity.get("head_sha")
    if preview is None:
        return {"status": "UNKNOWN", "head_sha": head,
                "reason": "merge preview não declarado; HEAD e merge SHA não são equivalentes por presunção"}
    binding: dict[str, Any] = {
        "status": "declared", "merge_preview_sha": preview, "head_sha": head,
        "subject_sha": identity["subject_sha"],
        "differs_from_head": preview != identity["subject_sha"],
        "head_differs_from_merge": None if head is None else head != preview,
    }
    preview_tree = git_output(root, "rev-parse", f"{preview}^{{tree}}")
    head_tree = git_output(root, "rev-parse", f"{head}^{{tree}}") if head else None
    if preview_tree is None or head_tree is None:
        binding["tree_equality"] = "UNKNOWN"
        binding["reason"] = "árvores não resolvidas no checkout; igualdade de tree não é presumida"
        return binding
    binding["merge_preview_tree"] = preview_tree
    binding["head_tree"] = head_tree
    binding["tree_equality"] = "equal" if preview_tree == head_tree else "different"
    return binding


def parse_timestamp(raw: Any, label: str) -> float:
    """Timestamp ISO 8601 com fuso, convertido para segundos desde a época."""
    if not non_empty(raw):
        raise ValueError(f"g0: {label} deve ser timestamp ISO 8601")
    text = str(raw).replace("Z", "+00:00")
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"g0: {label} inválido: {raw}") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"g0: {label} sem fuso horário")
    return parsed.timestamp()


def g0_workflows(root: Path | None, workflows: dict[str, Any]) -> tuple[list[dict[str, Any]], set[str]]:
    """Cada hash declarado é conferido contra o arquivo do checkout, não só contra o formato."""
    files = workflows["files"]
    verified: list[dict[str, Any]] = []
    dispatch: set[str] = set()
    for item in files:
        path = item["path"]
        if path.startswith("/") or ".." in Path(path).parts:
            raise ValueError(f"g0: caminho de workflow inválido: {path}")
        if item.get("dispatch"):
            dispatch.add(path)
        row = {**item, "hash_status": "UNKNOWN"}
        if root is not None:
            candidate = root / path
            if not candidate.is_file():
                raise ValueError(f"g0: workflow declarado não existe no checkout: {path}")
            actual = sha256(read_bounded(candidate))
            if actual != item["sha256"]:
                raise ValueError(f"g0: hash de {path} difere do arquivo do checkout")
            row["hash_status"] = "verified"
        verified.append(row)
    declared_dispatch = set(workflows.get("dispatch") or [])
    if declared_dispatch != dispatch:
        raise ValueError("g0: workflows.dispatch difere dos disparos declarados nos arquivos")
    return verified, dispatch


def g0_runs(runs: dict[str, Any]) -> tuple[list[dict[str, Any]], int | None, str]:
    """Runs e jobs observados; a soma só existe quando todos os jobs têm duração observada."""
    observed = runs["observed"]
    rows: list[dict[str, Any]] = []
    total = 0.0
    complete = True
    observed_jobs = 0
    for run in observed:
        if not isinstance(run, dict) or not positive_int(run.get("id")) or not SHA.fullmatch(str(run.get("head_sha", ""))):
            raise ValueError("g0: cada run exige id positivo e head_sha de 40 hex")
        if not non_empty(run.get("event")) or not non_empty(run.get("conclusion")):
            raise ValueError("g0: cada run exige event e conclusion")
        jobs = run.get("jobs")
        if not isinstance(jobs, list) or not jobs:
            raise ValueError(f"g0: run {run['id']} exige jobs observados")
        job_rows = []
        for job in jobs:
            if not isinstance(job, dict) or not positive_int(job.get("id")) or not non_empty(job.get("name")):
                raise ValueError(f"g0: job do run {run['id']} exige id positivo e name")
            if job.get("conclusion") == "skipped":
                # Job pulado não consumiu runner: os marcos dele não entram na soma.
                job_rows.append({**job, "duration_seconds": None, "duration_status": "skipped"})
                continue
            started = job.get("started_at")
            completed = job.get("completed_at")
            if not non_empty(started) or not non_empty(completed):
                # Job histórico sem um dos marcos: a duração fica UNKNOWN, nunca zero.
                job_rows.append({**job, "duration_seconds": None, "duration_status": "UNKNOWN"})
                complete = False
                continue
            start_at = parse_timestamp(started, "job.started_at")
            end_at = parse_timestamp(completed, "job.completed_at")
            if end_at < start_at:
                # Relógio do runner inconsistente: registra o estado, não inventa duração.
                job_rows.append({**job, "duration_seconds": None, "duration_status": "clock-skew"})
                complete = False
                continue
            duration = round(end_at - start_at, 3)
            observed_jobs += 1
            total += duration
            job_rows.append({**job, "duration_seconds": duration, "duration_status": "observed"})
        rows.append({**run, "jobs": job_rows})
    # Um único job sem duração torna a soma parcial; publicar a soma parcial como custo acumulado
    # seria uma métrica fabricada, então o total fica UNKNOWN com o estado explícito.
    status = "observed" if rows and complete and observed_jobs else "UNKNOWN"
    return rows, (round(total, 3) if status == "observed" else None), status


def g0_record(g0: dict[str, Any] | None, root: Path | None = None,
              identity: dict[str, Any] | None = None) -> dict[str, Any]:
    """Registro G0 da #119 é somente leitura; ausência vira UNKNOWN, nunca reconstrução."""
    if g0 is None:
        return {"status": "UNKNOWN", "reason": "registro G0 de #119 não fornecido; histórico indisponível não é reconstruído",
                "read_only": True}
    if g0.get("schema_version") != 1:
        raise ValueError("g0: schema_version deve ser 1")
    status = g0.get("status")
    if status not in {"observed", "UNKNOWN"}:
        raise ValueError("g0: status deve ser observed ou UNKNOWN")
    if status == "UNKNOWN":
        if not non_empty(g0.get("reason")):
            raise ValueError("g0: UNKNOWN exige motivo")
        return {**g0, "read_only": True}
    return {**g0_observed(g0, root), "read_only": True}


def g0_observed(g0: dict[str, Any], root: Path | None) -> dict[str, Any]:
    """Parte observada do G0: campos obrigatórios, hashes, checks, runs e captura."""
    for key in ("source", "identity", "availability", "workflows", "checks", "runs", "provenance"):
        if key not in g0:
            raise ValueError(f"g0: campo ausente: {key}")
    identity = g0.get("identity")
    if not isinstance(identity, dict) or not identity:
        # `identity={}` aceitaria uma coorte sem nenhuma identidade declarada.
        raise ValueError("g0: identity não pode ser vazio")
    for branch in ("develop", "main"):
        item = identity.get(branch)
        if not isinstance(item, dict) or not SHA.fullmatch(str(item.get("sha", ""))) \
                or not SHA.fullmatch(str(item.get("tree", ""))):
            raise ValueError(f"g0: identity.{branch} exige sha e tree de 40 hex")
    workflows = g0["workflows"]
    if not isinstance(workflows, dict) or not isinstance(workflows.get("files"), list) or not workflows["files"]:
        raise ValueError("g0: workflows.files é obrigatório")
    for item in workflows["files"]:
        if not isinstance(item, dict) or not non_empty(item.get("path")) or not non_empty(item.get("sha256")) \
                or not isinstance(item.get("triggers"), list):
            raise ValueError("g0: cada workflow exige path, sha256 e triggers")
    verified, dispatch = g0_workflows(root, workflows)
    measurement = workflows.get("measurement")
    if not non_empty(measurement) or measurement not in {item["path"] for item in verified}:
        raise ValueError("g0: workflows.measurement deve apontar um workflow declarado")
    if measurement not in dispatch:
        raise ValueError("g0: workflow de medição precisa ser disparável manualmente")
    if not non_empty(workflows.get("dispatch_reason")):
        raise ValueError("g0: workflows.dispatch_reason é obrigatório")
    checks = g0["checks"]
    if not isinstance(checks, dict) or not isinstance(checks.get("required"), list) or not checks["required"]:
        raise ValueError("g0: checks.required é obrigatório")
    runs = g0["runs"]
    if not isinstance(runs, dict) or not isinstance(runs.get("observed"), list):
        raise ValueError("g0: runs.observed é obrigatório")
    run_rows, job_seconds, job_status = g0_runs(runs)
    if not isinstance(g0["provenance"], dict) or not non_empty(g0["provenance"].get("captured_by")):
        raise ValueError("g0: provenance.captured_by é obrigatório")
    return {
        **g0,
        "workflows": {**workflows, "files": verified},
        "runs": {**runs, "observed": run_rows, "accumulated_job_seconds": job_seconds,
                 "job_seconds_status": job_status},
        "captured_at_check": g0_capture_check(g0, root, verified),
    }


def g0_capture_check(g0: dict[str, Any], root: Path | None, verified: list[dict[str, Any]]) -> str:
    """A captura precisa ser posterior ao último commit dos workflows que ela registra."""
    captured = parse_timestamp(g0.get("captured_at"), "captured_at")
    if root is None:
        return "UNKNOWN"
    times = [git_output(root, "log", "-1", "--format=%cI", "--", item["path"]) for item in verified]
    known = [parse_timestamp(value, "commit do workflow") for value in times if value is not None]
    if known and captured < max(known):
        raise ValueError("g0: captured_at antecede o commit do workflow registrado")
    return "verified" if known else "UNKNOWN"


def history_baseline(history: dict[str, Any] | None) -> dict[str, Any]:
    """Observações históricas declaradas ficam separadas da coorte medida."""
    if history is None:
        return {"status": "UNKNOWN", "reason": "histórico declarado não fornecido", "observations": []}
    if history.get("schema_version") != 1 or not isinstance(history.get("observations"), list):
        raise ValueError("history: schema_version 1 e observations são obrigatórios")
    if not history["observations"]:
        # Lista vazia não é um histórico declarado: a ausência vira UNKNOWN, não sucesso.
        return {"status": "UNKNOWN", "reason": "histórico declarado sem observações", "observations": []}
    rows = []
    ids: set[str] = set()
    for item in history["observations"]:
        if not isinstance(item, dict) or not non_empty(item.get("id")) or not non_empty(item.get("source")):
            raise ValueError("history: observação exige id e source")
        if item["id"] in ids:
            raise ValueError(f"history: id repetido: {item['id']}")
        ids.add(item["id"])
        if item.get("provenance") != "declared":
            raise ValueError("history: observação histórica não pode se declarar observed")
        if item.get("disposition") not in HISTORY_DISPOSITIONS:
            # Cada observação precisa de disposição individual: informa orçamento, foi superada,
            # não é comparável ou serve só de contexto. Sem isso, a #248 não sabe o que usar.
            raise ValueError(f"history: {item['id']} exige disposition em {sorted(HISTORY_DISPOSITIONS)}")
        rows.append(item)
    return {"status": "declared", "reason": "índice histórico, não benchmark nem coorte medida", "observations": rows}


def controls_mapping(controls: dict[str, Any] | None, passed: set[str]) -> dict[str, Any]:
    """Mapeamento teste/risco/oráculo da #112, quando observável."""
    if controls is None:
        return {"status": "UNKNOWN", "reason": "mapeamento teste/risco/oráculo da #112 não fornecido"}
    if controls.get("schema_version") != 1 or not isinstance(controls.get("controls"), list):
        raise ValueError("controls: schema_version 1 e controls são obrigatórios")
    if not controls["controls"]:
        # Zero controles não é cobertura completa; é ausência de mapeamento.
        return {"status": "UNKNOWN", "reason": "mapeamento declarado sem controles", "controls": []}
    rows = []
    tests: set[str] = set()
    for item in controls["controls"]:
        if not isinstance(item, dict) or not all(non_empty(item.get(key)) for key in ("area", "test", "risk", "oracle")):
            raise ValueError("controls: cada controle exige area, test, risk e oracle")
        if item["test"] in tests:
            raise ValueError(f"controls: teste repetido somaria o mesmo controle duas vezes: {item['test']}")
        tests.add(item["test"])
        rows.append({**item, "test_executed": item["test"] in passed})
    return {"status": "declared", "controls": rows,
            "not_executed": sorted(row["test"] for row in rows if not row["test_executed"])}


def cycle_cli_default(source: str, minimum: int, maximum: int) -> int | None:
    """Extrai só a declaração argparse reconhecida, sem executar código do checkout."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and node.func.attr == "add_argument"
             and node.args and isinstance(node.args[0], ast.Constant)
             and node.args[0].value == "--controller-cycle-limit"]
    if len(calls) != 1:
        return None
    call = calls[0]
    keywords = {item.arg: item.value for item in call.keywords}
    if (not isinstance(call.func.value, ast.Name) or call.func.value.id != "init"
            or None in keywords or len(keywords) != len(call.keywords)
            or not isinstance(keywords.get("type"), ast.Name) or keywords["type"].id != "int"):
        return None
    choice = keywords.get("choices")
    default = keywords.get("default")
    if (not isinstance(choice, ast.Call) or not isinstance(choice.func, ast.Name)
            or choice.func.id != "range" or choice.keywords or len(choice.args) != 2
            or not all(isinstance(arg, ast.Constant) and positive_int(arg.value) for arg in choice.args)
            or [arg.value for arg in choice.args] != [minimum, maximum + 1]):
        return None
    if not isinstance(default, ast.Constant) or not positive_int(default.value):
        return None
    return default.value if minimum <= default.value <= maximum else None


def cycle_policy(root: Path, identity: dict[str, Any], checkout: dict[str, Any]) -> dict[str, Any]:
    """Lê a declaração do material medido, inclusive quando a baseline é ancestral."""
    unknown = {"status": "UNKNOWN", "configured_limit": None,
               "reason": "política de ciclos do material não comprovada"}
    if checkout["status"] not in ("verified", "stored-record"):
        return unknown
    subject = identity["subject_sha"]
    schema_path = "entregar-issue/contracts/controller-context.schema.json"
    cli_path = "entregar-issue/scripts/controller_cli.py"
    schema = git_output(root, "show", f"{subject}:{schema_path}")
    cli = git_output(root, "show", f"{subject}:{cli_path}")
    schema_blob = git_output(root, "rev-parse", f"{subject}:{schema_path}")
    cli_blob = git_output(root, "rev-parse", f"{subject}:{cli_path}")
    if (schema is None or cli is None or not SHA.fullmatch(schema_blob or "")
            or not SHA.fullmatch(cli_blob or "")):
        return unknown
    try:
        limits = json.loads(schema)["properties"]["controller_cycle_limit"]
        minimum, maximum = limits["minimum"], limits["maximum"]
    except (ValueError, KeyError, TypeError):
        return unknown
    if (limits.get("type") != "integer" or not positive_int(minimum)
            or not positive_int(maximum) or minimum > maximum):
        return unknown
    default = cycle_cli_default(cli, minimum, maximum)
    if default is None:
        return unknown
    return {"status": "declared-policy", "subject_sha": subject, "tree_sha": identity["tree_sha"],
            "sources": [{"path": schema_path, "blob": schema_blob}, {"path": cli_path, "blob": cli_blob}],
            "minimum": minimum, "maximum": maximum, "default": default,
            "configured_limit": None, "reason": "contexto efetivo da execução não fornecido"}


def material_policy_sources(root: Path, subject: str, paths: tuple[str, ...]) -> tuple[list[dict], list[str]] | None:
    sources, contents = [], []
    for path in paths:
        try:
            content = git_output(root, "show", f"{subject}:{path}")
            blob = git_output(root, "rev-parse", f"{subject}:{path}")
        except UnicodeError:
            return None
        if content is None or not SHA.fullmatch(blob or ""):
            return None
        sources.append({"path": path, "blob": blob})
        contents.append(content)
    return sources, contents


def snapshot_policy(contents: list[str]) -> dict[str, int] | None:
    delivery, remediation, guidance = contents

    def unique_fields(pairs: list[tuple]) -> dict:
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("duplicate CI policy field")
        return value

    try:
        contract = json.loads(delivery, object_pairs_hook=unique_fields)
        modes = contract["modes"]
    except (ValueError, KeyError, TypeError):
        return None
    expected = {
        "delivery-snapshot": {
            "owner": "entregar-issue",
            "observation": "single-snapshot-per-material-sha",
            "waits_until_terminal": False,
            "pending_ends_remote_wait": True,
            "handoff_required_before_return": True,
            "may_rerun_or_dispatch": False
        },
        "ci-remediation-loop": {
            "owner": "corrigir-ci",
            "observation": "monitor-until-material-terminal",
            "waits_until_terminal": True,
            "pending_ends_remote_wait": False,
            "may_rerun_or_dispatch": False,
            "may_write_delivery_audit_artifacts": False,
            "post_material_green_transition": "return-to-caller:finalize-after-ci",
            "terminal_delivery_owner": "entregar-issue"
        }
    }
    if (delivery != remediation or not positive_int(contract.get("schema_version"))
            or contract["schema_version"] != 2
            or json.dumps(modes, sort_keys=True) != json.dumps(expected, sort_keys=True)
            or contract.get("mutual_exclusion") !=
            "Only one CI owner mode may be active for a material SHA at a time."
            or contract.get("governed_delivery_rule") !=
            "After material CI is terminal green, corrigir-ci closes CI ownership and returns a structured "
            "envelope to the existing entregar-issue controller. Only entregar-issue performs finalize-after-ci, "
            "post-write refreeze, result-only publication, and terminal handoff validation. corrigir-ci never "
            "recursively invokes entregar-issue from delegated mode."):
        return None
    if not all(text in guidance for text in (
            "faz no maximo **uma observacao inicial** de CI por SHA candidato",
            "Ler jobs, steps, logs e artefatos ja existentes faz parte desse snapshot.",
            "transferir imediatamente para `corrigir-ci` na mesma invocacao de nivel superior.",
            "Essa delegacao nao e custo proibido nem polling duplicado",
            "os owners sao mutuamente exclusivos.",
    )):
        return None
    return {"maximum": 1}


def replacement_policy(contents: list[str]) -> dict[str, int] | None:
    guidance, source = contents
    if (re.findall(r"replacement_pr_budget\s*=\s*([^\x60\s]+)", guidance) != ["1"] * 4
            or "Aplicar `replacement_pr_budget=1` por invocacao." not in guidance
            or "Nao abrir uma segunda PR substituta automaticamente." not in guidance):
        return None
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    mains = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main"]
    if len(mains) != 1:
        return None
    main = mains[0]
    # Match typed branch and exact return shape; no execution of historical source.
    closed = ast.parse('''
if args.pr_state != "open":
    return emit("replacement-required", "replacement-pr-last-resort",
                f"original-pr-{args.pr_state}", replacement_pr_budget=1)
''').body[0]
    sibling = ast.parse('''
return emit("ready", "replace-result-only-child-in-original-pr",
            "sibling-result-only-children-share-material-parent",
            material_head_sha=current_material, expected_remote_head_sha=args.current_head_sha,
            requires_force_ref_update=True, force_scope="branch-ref-only",
            requires_prepublication_terminal_simulation=True, replacement_pr_budget=0)
''').body[0]
    ordinary = ast.parse('''
return emit("ready", "publish-in-original-pr", "original-branch-still-at-material-head",
            material_head_sha=current_material, requires_force_ref_update=False,
            requires_prepublication_terminal_simulation=True)
''').body[0]
    declarations = [node for node in ast.walk(tree)
                    if isinstance(node, ast.keyword) and node.arg == "replacement_pr_budget"]
    conflicting = any(isinstance(node, ast.Constant) and node.value == "replacement_pr_budget"
                      for node in ast.walk(tree))
    if (len(declarations) != 2 or conflicting
            or not any(ast.dump(node) == ast.dump(closed) for node in main.body)
            or not any(ast.dump(node) == ast.dump(ordinary) for node in ast.walk(main))
            or ast.dump(main.body[-1]) != ast.dump(sibling)):
        return None
    return {"maximum": 1, "same_pr_sibling_budget": 0}


def effective_policy_dimensions(root: Path, identity: dict[str, Any],
                                checkout: dict[str, Any]) -> list[dict[str, Any]]:
    specs = (
        ("initial-ci-snapshot", "observations-per-material-sha", (
            "entregar-issue/contracts/ci-ownership.json",
            "corrigir-ci/contracts/ci-ownership.json",
            "entregar-issue/references/controller-execution-efficiency.md",
        ), snapshot_policy),
        ("replacement-pr", "prs-per-invocation", (
            "entregar-issue/references/result-only-pr-recovery.md",
            "entregar-issue/scripts/validate_result_only_pr_recovery.py",
        ), replacement_policy),
    )
    subject = identity["subject_sha"]
    rows = []
    for phase, unit, paths, parse in specs:
        row = {"phase": phase, "ownership": "entregar-issue", "unit": unit, "status": "UNKNOWN",
               "configured_limit": None, "consumption": None, "authority": "UNKNOWN",
               "reason": "política do material não comprovada"}
        if checkout["status"] in ("verified", "stored-record"):
            material = material_policy_sources(root, subject, paths)
            if material is not None:
                sources, contents = material
                # git_output strips text; only identical blobs prove byte-identical copies.
                copy_drift = phase == "initial-ci-snapshot" and sources[0]["blob"] != sources[1]["blob"]
                limits = None if copy_drift else parse(contents)
                if limits is not None:
                    row.update(limits, status="declared-policy", subject_sha=subject,
                               tree_sha=identity["tree_sha"], sources=sources,
                               reason="declaração do material; execução e autorização não observadas")
        rows.append(row)
    return rows


def budget_consumption(measure: str, context: dict[str, Any], suite: dict[str, Any]) -> int | float | None:
    """Consumo medido da fase; `UNKNOWN` declarado nunca vira zero."""
    if measure == "initial_load_bytes":
        return context["initial_load_bytes"]
    if measure == "suite_cases":
        return suite["cases"]
    if measure == "suite_seconds":
        return None if suite.get("cases_without_time", 0) else suite["sum_case_seconds"]
    return None


def seconds_reference_basis(item: dict[str, Any], history: dict[str, Any] | None) -> str:
    """A classificação é histórica declarada, não identidade de workload observado."""
    run = item.get("reference_run")
    if not positive_int(run) or history is None:
        return "UNKNOWN"
    rows = [row for row in history.get("observations", [])
            if str(row.get("source", "")).endswith(f"/actions/runs/{run}")
            and row.get("provenance") == "declared" and row.get("pytest_seconds") == item["reference_value"]]
    return "declared-pytest-wall" if len(rows) == 1 else "UNKNOWN"


def budgets_report(budgets: dict[str, Any] | None, context: dict[str, Any], suite: dict[str, Any],
                   *, policy: dict[str, Any] | None = None, wall_seconds: float | None = None,
                   history: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compara referências declaradas sem apresentá-las como política efetiva."""
    if budgets is None:
        return {"status": "UNKNOWN", "reason": "orçamentos por fase não fornecidos", "rows": []}
    if budgets.get("schema_version") != 1 or not isinstance(budgets.get("budgets"), list) or not budgets["budgets"]:
        raise ValueError("budgets: schema_version 1 e lista budgets são obrigatórios")
    rows = []
    for item in budgets["budgets"]:
        if not isinstance(item, dict) or not all(non_empty(item.get(key)) for key in ("phase", "ownership", "source")):
            raise ValueError("budgets: cada orçamento exige phase, ownership e source")
        if item.get("unit") not in BUDGET_UNITS:
            raise ValueError(f"budgets: unidade inválida em {item['phase']}")
        if item.get("measure") not in BUDGET_MEASURES:
            raise ValueError(f"budgets: medida inválida em {item['phase']}")
        if not positive_int(item.get("limit")):
            raise ValueError(f"budgets: limite deve ser inteiro positivo em {item['phase']}")
        consumption = budget_consumption(item["measure"], context, suite)
        status = "UNKNOWN" if consumption is None else ("within" if consumption <= item["limit"] else "exceeded")
        row = {**item, "consumption": consumption, "status": status, "limit_scope": "comparison-reference"}
        row["effective_policy"] = {"status": "UNKNOWN", "reason": "limite efetivo não vinculado ao material"}
        if ((item["phase"], item["ownership"], item["unit"], item["measure"]) == (
                "flow-cycles", "entregar-issue", "cycles", "UNKNOWN") and policy is not None):
            row["effective_policy"] = policy
        if item["measure"] == "suite_seconds":
            row["consumption_basis"] = "sum-case-seconds"
            row["wall_seconds"] = wall_seconds
        if item["measure"] == "suite_seconds" and suite.get("cases_without_time", 0) and suite["sum_case_seconds"] is not None:
            row["reason"] = "tempos parciais da suíte"
        # A origem numérica do orçamento é declarada e comparada com o consumo: citar um run antigo
        # sem registrar a diferença esconderia que o material medido consome outro valor.
        reference = item.get("reference_value")
        if reference is not None:
            if isinstance(reference, bool) or not isinstance(reference, (int, float)) or reference < 0:
                raise ValueError(f"budgets: reference_value inválido em {item['phase']}")
            row["reference_value"] = reference
            if item["measure"] == "suite_seconds":
                # A referência histórica pode ser tempo de execução pytest, não soma dos casos.
                row["reference_basis"] = seconds_reference_basis(item, history)
                row["reference_delta"] = None
                row["source_consistency"] = "UNKNOWN"
            else:
                row["reference_delta"] = None if consumption is None else round(consumption - reference, 6)
                row["source_consistency"] = (
                    "UNKNOWN" if consumption is None
                    else ("consistent" if row["reference_delta"] == 0 else "divergent")
                )
        rows.append(row)
    return {"status": "declared", "source": budgets.get("source") or "UNKNOWN", "rows": rows}


def candidate_costs(suite: dict[str, Any]) -> list[dict[str, Any]]:
    """Custo dos candidatos nomeados, medido só com tempos completos nos módulos correspondentes."""
    modules = {row["module"]: row for row in suite["modules"]}
    entries = []
    for name, needle in CANDIDATES:
        matched = sorted(module for module in modules if needle in module)
        known = [modules[module]["seconds"] for module in matched
                 if modules[module]["seconds"] is not None and not modules[module]["without_time"]]
        seconds = round(sum(known), 6) if matched and len(known) == len(matched) else None
        entries.append({
            "candidate": name, "match": needle, "modules": matched,
            "cases": sum(modules[module]["cases"] for module in matched),
            "seconds": seconds, "status": "measured" if seconds is not None else "UNKNOWN",
        })
    return entries


def reconciliation_record(recon: dict[str, Any] | None) -> dict[str, Any]:
    """Reconciliação declarada com as issues #112, #179 e #241; cada uma com evidência."""
    if recon is None:
        return {"status": "UNKNOWN", "reason": "reconciliação das issues #112/#179/#241 não fornecida", "entries": []}
    if recon.get("schema_version") != 1 or not isinstance(recon.get("entries"), list) or not recon["entries"]:
        raise ValueError("reconciliation: schema_version 1 e entries são obrigatórios")
    entries = []
    for item in recon["entries"]:
        if not isinstance(item, dict) or not positive_int(item.get("issue")):
            raise ValueError("reconciliation: cada entrada exige issue inteiro positivo")
        if not all(non_empty(item.get(key)) for key in ("title", "relevance")):
            raise ValueError("reconciliation: cada entrada exige title e relevance")
        if item.get("status") not in RECONCILIATION_STATUSES:
            raise ValueError(f"reconciliation: status inválido em #{item['issue']}")
        evidence = item.get("evidence")
        if not isinstance(evidence, list) or not evidence or not all(non_empty(path) for path in evidence):
            raise ValueError(f"reconciliation: #{item['issue']} exige evidência declarada")
        entries.append(item)
    if {item["issue"] for item in entries} != RECONCILIATION_ISSUES:
        raise ValueError("reconciliation: entradas para #112, #179 e #241 são obrigatórias")
    return {"status": "declared", "entries": entries}


def pending_cohort_material(item: dict[str, Any]) -> str:
    material = item.get("material_sha")
    if material is None or material == "UNKNOWN":
        return "UNKNOWN"
    if not isinstance(material, str) or not SHA.fullmatch(material):
        raise ValueError("cohorts: material_sha pendente deve ser SHA ou UNKNOWN")
    return material


def known_checkpoint_metadata(value: Any) -> bool:
    return non_empty(value) and value.strip().casefold() != "unknown"


def validate_checkpoint_observation(item: dict[str, Any], linked: dict[str, Any]) -> None:
    """Identidade/intervenção declarada não transforma a coorte em medida."""
    material = item.get("material_sha")
    if not isinstance(material, str) or not SHA.fullmatch(material):
        raise ValueError("cohorts: checkpoint observado exige material_sha válido")
    if not all(known_checkpoint_metadata(item.get(key)) for key in ("source", "disposition")):
        raise ValueError("cohorts: checkpoint observado exige source e disposition conhecidos")
    if material != linked["material_sha"]:
        raise ValueError("cohorts: checkpoint observado diverge do material da coorte")
    expected_phase = {"#246": "after-246", "#247": "after-247", "G5": "after-g5"}[item["after"]]
    if linked.get("phase") != expected_phase:
        raise ValueError("cohorts: checkpoint observado diverge da fase da coorte")


def checkpoint_material_record(item: dict[str, Any], linked: dict[str, Any]) -> dict[str, Any]:
    if item["status"] == "observed":
        validate_checkpoint_observation(item, linked)
    elif "material_sha" in item:
        material = pending_cohort_material(item)
        if material != "UNKNOWN" and linked["material_sha"] not in ("UNKNOWN", material):
            raise ValueError("cohorts: checkpoint pendente diverge do material da coorte")
        return {**item, "material_sha": material}
    return item


def cohorts_record(cohorts: dict[str, Any] | None, identity: dict[str, Any]) -> dict[str, Any]:
    """Coortes e checkpoints por intervenção, distintos da coorte medida.

    A baseline de engenharia é uma coorte; pré-migração G0, pós-cutover/pré-G5 e os checkpoints
    após #246, #247 e G5 são coortes próprias. Checkpoint sem amostra fica `pending` com motivo:
    ausência não vira zero nem é preenchida por reexecução.
    """
    if cohorts is None:
        return {"status": "UNKNOWN", "reason": "coortes e checkpoints não declarados", "cohorts": [], "checkpoints": []}
    if cohorts.get("schema_version") != 1 or not isinstance(cohorts.get("cohorts"), list) or not cohorts["cohorts"]:
        raise ValueError("cohorts: schema_version 1 e cohorts são obrigatórios")
    rows = []
    ids: set[str] = set()
    for item in cohorts["cohorts"]:
        if not isinstance(item, dict) or not COHORT.fullmatch(str(item.get("id", ""))):
            raise ValueError("cohorts: cada coorte exige id estável")
        if item["id"] in ids:
            raise ValueError(f"cohorts: id repetido: {item['id']}")
        ids.add(item["id"])
        if item.get("status") not in {"measured", "pending"}:
            raise ValueError(f"cohorts: status inválido em {item['id']}")
        material = item.get("material_sha")
        if item["status"] == "measured" and item.get("material") == "subject":
            # A fixture versionada não carrega o SHA do commit; o token resolve para o material
            # da identidade e é conferido contra ele, sem congelar um SHA no arquivo.
            material = identity["subject_sha"]
        if item["status"] == "measured" and material != identity["subject_sha"]:
            # Uma coorte medida com outro material não pode ser somada a esta baseline.
            raise ValueError(f"cohorts: {item['id']} mediu outro material")
        if item["status"] == "pending" and not non_empty(item.get("reason")):
            raise ValueError(f"cohorts: {item['id']} pendente exige motivo")
        if item["status"] == "pending":
            material = pending_cohort_material(item)
        rows.append({**item, "material_sha": material})
    if identity["cohort"] not in ids:
        raise ValueError(f"cohorts: a coorte medida {identity['cohort']} precisa estar declarada")
    linked_cohorts = {row["id"]: row for row in rows}
    checkpoints = cohorts.get("checkpoints")
    if not isinstance(checkpoints, list):
        raise ValueError("cohorts: checkpoints são obrigatórios")
    points = []
    after: set[str] = set()
    for item in checkpoints:
        if not isinstance(item, dict) or item.get("after") not in CHECKPOINTS or not COHORT.fullmatch(str(item.get("cohort", ""))):
            raise ValueError(f"cohorts: checkpoint exige after em {CHECKPOINTS} e coorte")
        if item["after"] in after:
            raise ValueError(f"cohorts: checkpoint repetido: {item['after']}")
        after.add(item["after"])
        if item.get("status") not in {"observed", "pending"}:
            raise ValueError(f"cohorts: status inválido no checkpoint {item['after']}")
        if item["status"] == "pending" and not non_empty(item.get("reason")):
            raise ValueError(f"cohorts: checkpoint {item['after']} pendente exige motivo")
        if item["cohort"] not in ids:
            raise ValueError(f"cohorts: checkpoint {item['after']} aponta coorte não declarada")
        points.append(checkpoint_material_record(item, linked_cohorts[item["cohort"]]))
    if after != set(CHECKPOINTS):
        raise ValueError("cohorts: checkpoints de #246, #247 e G5 são obrigatórios")
    return {"status": "declared", "cohorts": rows, "checkpoints": points}


def artifact_record(record: dict[str, Any] | None, identity: dict[str, Any], junit_digest: str) -> dict[str, Any]:
    """Amarra run, artefato oficial e JUnit quando a baseline é um registro armazenado.

    A identidade gravada no run não conhece o ID do artefato: ele só existe depois do upload.
    O registro é produzido por `scripts/record_baseline_artifact.py` a partir da API oficial e
    prova que o JUnit lido é o arquivo do artefato do run declarado, não um XML qualquer.
    """
    artifact = identity.get("artifact")
    if artifact is None:
        if record is not None:
            raise ValueError("artifact-record: registro sem artefato declarado na identidade")
        return {"status": "UNKNOWN", "reason": "identidade sem artefato oficial; vínculo JUnit/run não provado"}
    validate_artifact(artifact)
    if record is None:
        raise ValueError("artifact-record: identidade com artefato exige registro da API")
    if record.get("schema_version") != 1 or not positive_int(record.get("run_id")) or not positive_int(record.get("attempt")):
        raise ValueError("artifact-record: schema_version 1, run_id e attempt inteiros positivos são obrigatórios")
    workflow = identity.get("workflow") or {}
    if not positive_int(workflow.get("run_id")) or not positive_int(workflow.get("attempt")):
        raise ValueError("artifact-record: workflow exige run_id e attempt inteiros positivos")
    if record["run_id"] != workflow["run_id"] or record["attempt"] != workflow["attempt"]:
        raise ValueError("artifact-record: run/attempt diverge do workflow declarado")
    if record.get("head_sha") != identity["subject_sha"]:
        raise ValueError("artifact-record: head_sha diverge do material medido")
    artifact_data = record.get("artifact")
    if not isinstance(artifact_data, dict) or artifact_data.get("id") != artifact["id"] \
            or artifact_data.get("digest") != artifact["digest"]:
        raise ValueError("artifact-record: artefato diverge da identidade")
    files = record.get("files")
    if not isinstance(files, dict) or files.get("junit.xml") != junit_digest:
        raise ValueError("artifact-record: junit.xml do artefato difere dos bytes lidos")
    return {"status": "verified", "artifact_id": artifact["id"], "run_id": record["run_id"],
            "head_sha": record["head_sha"], "files": files}


def declared_discrepancy(suite: dict[str, Any]) -> dict[str, Any]:
    """Diferença entre total declarado e casos lidos é registrada, não somada nem omitida."""
    declared = suite["declared_tests"]
    if declared is None or declared <= suite["cases"]:
        return {"status": "consistent", "declared_tests": declared, "cases": suite["cases"]}
    difference = declared - suite["cases"]
    if suite.get("subtests_declared") == difference:
        # O recibo de fatos conta os subtestes executados pelo pytest-subtests; quando a diferença
        # coincide com essa contagem, ela é explicada pelo recibo, não inventada pelo relatório.
        return {"status": "subtests-declared", "declared_tests": declared, "cases": suite["cases"],
                "difference": difference, "subtests": difference}
    return {"status": "UNKNOWN", "declared_tests": declared, "cases": suite["cases"],
            "difference": difference,
            "reason": "total declarado excede os casos lidos sem recibo próprio de subtestes"}


def suite_binding(junit: Path, identity: dict[str, Any], facts: Path | None,
                  artifact: dict[str, Any] | None = None) -> tuple[str, dict[str, Any], set[str], dict[str, Any] | None, dict[str, Any], dict[str, Any]]:
    """JUnit, recibo de fatos e comparação de parede em um único passo verificável."""
    raw = read_bounded(junit)
    digest = sha256(raw)
    if facts is None and (identity["provenance"] == "observed" or identity["environment"]["runner"] == "github-hosted"):
        # Amostra observada sem recibo: não há código de saída, digest nem SHA medido para amarrar
        # a execução, então o relatório recusaria a métrica em vez de publicá-la.
        raise ValueError("facts-identity-mismatch: amostra observada exige recibo de fatos")
    artifact_binding = artifact_record(artifact, identity, digest)
    facts_data = None
    if facts is not None:
        facts_data = validate_facts(strict_object(read_bounded(facts), facts.as_posix()), identity, digest)
    suite = parse_junit(raw)
    validate_junit_material(suite, identity)
    passed_ids = set(suite.pop("_passed_ids"))
    if facts_data is not None and facts_data.get("subtests") is not None:
        suite["subtests_declared"] = facts_data["subtests"]
    wall = identity.get("wall_seconds")
    if wall is None and facts_data is not None:
        wall = facts_data.get("pytest_seconds")
    comparison = wall_comparison(wall, suite["sum_case_seconds"], cases_without_time=suite["cases_without_time"])
    return digest, suite, passed_ids, facts_data, comparison, artifact_binding


def suite_unknowns(suite: dict[str, Any], comparison: dict[str, Any], discrepancy: dict[str, Any],
                   preview: dict[str, Any], flow_report: dict[str, Any] | None) -> list[str]:
    unknowns: list[str] = []
    if comparison["status"] == "UNKNOWN":
        unknowns.append(f"wall_comparison: {comparison['reason']}")
    if suite["cases_without_time"]:
        unknowns.append("cases_without_time")
    if suite["subtests_declared"] is None:
        unknowns.append("subtest-identity: subtestes sem contagem própria no recibo de fatos")
    if discrepancy["status"] == "UNKNOWN":
        unknowns.append(f"declared-tests-above-cases: {discrepancy['difference']} declarados a mais sem recibo de subtestes")
    if preview["status"] == "UNKNOWN" or preview.get("tree_equality") == "UNKNOWN":
        unknowns.append("merge-preview: " + preview["reason"])
    if flow_report is not None:
        unknowns.append("flow-observation: cenários são fixture, não sessão real")
        if flow_report["template"]:
            unknowns.append("flow-identity: fixture de modelo sem SHA do material")
    return unknowns


def declared_unknowns(workflows: list[dict[str, Any]], mcp: dict[str, Any], g0: dict[str, Any],
                      history: dict[str, Any], controls: dict[str, Any], budgets: dict[str, Any],
                      recon: dict[str, Any]) -> list[str]:
    unknowns = [f"workflow-purpose:{row['workflow']}" for row in workflows if row["purpose"] == "UNKNOWN"]
    for key, report in (("mcp-suite", mcp), ("g0", g0), ("history", history),
                        ("controls-mapping", controls), ("budgets", budgets), ("reconciliation", recon)):
        if report["status"] == "UNKNOWN":
            unknowns.append(f"{key}: {report['reason']}")
    for row in budgets["rows"]:
        if row["status"] == "exceeded":
            unknowns.append(f"budget-exceeded:{row['phase']}")
        elif row["status"] == "UNKNOWN":
            unknowns.append(f"budget-unknown:{row['phase']}")
        if row.get("source_consistency") == "divergent":
            unknowns.append(
                f"budget-source-divergent:{row['phase']}:{row['reference_delta']}"
            )
    unknowns.extend(f"reconciliation:#{entry['issue']}:{entry['status']}"
                    for entry in recon["entries"] if entry["status"] in {"partial", "deferred"})
    if g0["status"] == "observed" and g0["runs"].get("job_seconds_status") != "observed":
        # Um job sem duração invalida a soma: o custo acumulado permanece UNKNOWN, não parcial.
        unknowns.append("g0: accumulated_job_seconds UNKNOWN (job sem duração observada)")
    return unknowns


def build_report(root: Path, identity: dict[str, Any], junit: Path, facts: Path | None,
                 context_config: Path, workflow_map: dict[str, Any] | None,
                 flows: dict[str, Any] | None = None, g0: dict[str, Any] | None = None,
                 history: dict[str, Any] | None = None, controls: dict[str, Any] | None = None,
                 budgets: dict[str, Any] | None = None, recon: dict[str, Any] | None = None,
                 hotspots: dict[str, Any] | None = None, cohorts: dict[str, Any] | None = None,
                 artifact: dict[str, Any] | None = None) -> dict[str, Any]:
    validate_identity(identity)
    environment = environment_binding(identity)
    digest, suite, passed_ids, facts_data, comparison, artifact_binding = suite_binding(junit, identity, facts, artifact)
    checkout = checkout_binding(root, identity)
    validate_direct_configuration(root, identity)
    if checkout["status"] == "unavailable" and identity["provenance"] == "observed":
        # Amostra observada sem repositório Git não prova o material lido; fail-closed.
        raise ValueError("checkout-unavailable: amostra observada exige checkout Git para provar o material")
    discrepancy = declared_discrepancy(suite)
    context = context_cost(root, context_config)
    preview = merge_preview_binding(root, identity)
    workflows = workflow_inventory(root, workflow_map, identity, identity.get("merge_preview_sha"))
    mcp = mcp_inventory(root)
    flow_report = flow_baseline(flows, identity) if flows is not None else None
    g0_report = g0_record(g0, root, identity)
    history_report = history_baseline(history)
    control_report = controls_mapping(controls, passed_ids)
    wall = identity.get("wall_seconds")
    if wall is None and facts_data is not None:
        wall = facts_data.get("pytest_seconds")
    policy = cycle_policy(root, identity, checkout) if budgets is not None else None
    budget_report = budgets_report(budgets, context, suite, policy=policy, wall_seconds=wall, history=history_report)
    if budgets is not None:
        budget_report["effective_policy_dimensions"] = effective_policy_dimensions(root, identity, checkout)
    recon_report = reconciliation_record(recon)
    hotspot_data = hotspot_report(suite, hotspots)
    cohort_data = cohorts_record(cohorts, identity)
    unknowns = suite_unknowns(suite, comparison, discrepancy, preview, flow_report)
    if checkout["status"] == "unavailable":
        unknowns.append("checkout: " + checkout["reason"])
    if artifact_binding["status"] == "UNKNOWN":
        unknowns.append("artifact: " + artifact_binding["reason"])
    if flow_report is not None:
        for row in flow_report["scenarios"]:
            if row["unknown_events"]:
                unknowns.append(f"flow-unknown-event:{row['id']}:{len(row['unknown_events'])}")
    unknowns += declared_unknowns(workflows, mcp, g0_report, history_report, control_report, budget_report, recon_report)
    unknowns.extend(f"hotspot-risk-unknown:{row['id']}" for row in hotspot_data["rows"] if row["risk"] == "UNKNOWN")
    if cohort_data["status"] == "declared":
        unknowns.extend(f"checkpoint-pending:{item['after']}" for item in cohort_data["checkpoints"] if item["status"] == "pending")
        unknowns.extend(f"cohort-pending:{item['id']}" for item in cohort_data["cohorts"] if item["status"] == "pending")
    else:
        unknowns.append("cohorts: " + cohort_data["reason"])
    unknowns.extend(f"control-not-executed:{test}" for test in control_report.get("not_executed", []))
    return {
        "schema_version": 1,
        "report": "controller-baseline",
        "identity": identity,
        "binding": {
            "checkout": checkout,
            "environment": environment,
            "junit_sha256": digest,
            "junit_subject_sha": suite.get("junit_subject_sha"),
            "config_sha256": config_digests(root),
            "facts": "validated" if facts_data is not None else "not-provided",
            "merge_preview": preview,
            "artifact": artifact_binding,
        },
        "context_cost": context,
        "suite": suite,
        "declared_discrepancy": discrepancy,
        "wall_comparison": comparison,
        "workflows": workflows,
        "mcp_suite": mcp,
        "flows": flow_report,
        "g0": g0_report,
        "history": history_report,
        "controls": control_report,
        "budgets": budget_report,
        "candidates": candidate_costs(suite),
        "hotspots": hotspot_data,
        "cohorts": cohort_data,
        "reconciliation": recon_report,
        "unknowns": sorted(set(unknowns)),
    }


def context_lines(report: dict[str, Any]) -> list[str]:
    identity = report["identity"]
    context = report["context_cost"]
    lines = [
        f"# Baseline de eficiência — {identity['cohort']}",
        "",
        f"- Repositório: `{identity['repository']}`",
        f"- Material: `{identity['subject_sha']}` (tree `{identity['tree_sha']}`)",
        f"- Base: `{identity['base_ref']}` em `{identity['base_sha']}`",
        f"- Proveniência: `{identity['provenance']}`; runner `{identity['environment']['runner']}`",
        f"- Comando: `{identity['command']}`",
        f"- Checkout: `{report['binding']['checkout']['status']}`; JUnit `{report['binding']['junit_sha256']}`",
        f"- Ambiente: `{report['binding']['environment']['status']}`; merge preview: `{report['binding']['merge_preview']['status']}`",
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
    return lines


def suite_lines(report: dict[str, Any]) -> list[str]:
    suite = report["suite"]
    counts = suite["counts"]
    total = "UNKNOWN" if suite["sum_case_seconds"] is None else f"{suite['sum_case_seconds']} s"
    subtests = "UNKNOWN" if suite["subtests_declared"] is None else suite["subtests_declared"]
    discrepancy = report["declared_discrepancy"]
    if discrepancy["status"] == "consistent":
        difference = "consistente"
    elif discrepancy["status"] == "subtests-declared":
        difference = f"explicado por {discrepancy['subtests']} subtestes declarados no recibo"
    else:
        difference = f"UNKNOWN: {discrepancy['reason']}"
    lines = [
        "",
        "## Suíte",
        "",
        f"Casos: {suite['cases']} (passados {counts['passed']}, "
        f"falhas {counts['failures']}, erros {counts['errors']}, skips {counts['skipped']}); "
        f"soma dos casos: {total}; subtestes declarados: {subtests}; "
        f"casos sem tempo: {suite['cases_without_time']}.",
        f"Total declarado x casos lidos: {difference}.",
        "",
        "| Módulo | Casos | Segundos | Participação |",
        "| --- | ---: | ---: | ---: |",
    ]
    for row in suite["modules"][:HOTSPOT_LIMIT]:
        seconds = "UNKNOWN" if row["seconds"] is None else row["seconds"]
        share = "UNKNOWN" if row["share"] is None else f"{row['share']:.2f}"
        lines.append(f"| `{row['module']}` | {row['cases']} | {seconds} | {share} |")
    if suite["cases_without_time"]:
        lines += ["", "Tempos disponíveis são subtotais observados; participação na suíte completa: UNKNOWN."]
    comparison = report["wall_comparison"]
    if comparison["status"] == "UNKNOWN":
        lines += ["", f"Tempo de parede: UNKNOWN ({comparison['reason']})."]
    else:
        lines += ["", f"Tempo de parede: {comparison['wall_seconds']} s; sobrecarga {comparison['overhead_seconds']} s; "
                      f"relação parede/soma {comparison['wall_to_sum_ratio']}; estado {comparison['status']}."]
    preview = report["binding"]["merge_preview"]
    if preview["status"] == "declared":
        head = preview.get("head_sha") or "UNKNOWN"
        head_differs = preview["head_differs_from_merge"]
        lines += ["", f"Merge preview: `{preview['merge_preview_sha']}`; HEAD `{head}`; "
                      f"diverge do material: {'sim' if preview['differs_from_head'] else 'não'}; "
                      f"HEAD diverge do merge: {'UNKNOWN' if head_differs is None else ('sim' if head_differs else 'não')}; "
                      f"árvores iguais: `{preview['tree_equality']}`."]
    return lines


def policy_dimension_lines(dimensions: list[dict[str, Any]]) -> list[str]:
    if not dimensions:
        return ["Política efetiva das demais fases: UNKNOWN no relatório."]
    lines = ["Política efetiva fora das declarações vinculadas: UNKNOWN no relatório."]
    for dimension in dimensions:
        limit = dimension.get("maximum", "UNKNOWN")
        sibling = dimension.get("same_pr_sibling_budget")
        extra = f"; filho irmão na mesma PR: {sibling}" if sibling is not None else ""
        lines.append(
            f"- {dimension['phase']} ({dimension['unit']}): limite declarado {limit}{extra}; "
            f"subject `{dimension.get('subject_sha', 'UNKNOWN')}`; "
            "configuração, consumo e autoridade UNKNOWN."
        )
    return lines


def cost_lines(report: dict[str, Any]) -> list[str]:
    lines = ["", "## Orçamentos por fase", ""]
    if report["budgets"]["status"] == "declared":
        lines += ["| Fase | Dono | Limite | Unidade | Consumo | Referência | Estado | Fonte |",
                  "| --- | --- | ---: | --- | ---: | ---: | --- | --- |"]
        for row in report["budgets"]["rows"]:
            consumption = "UNKNOWN" if row["consumption"] is None else row["consumption"]
            reference = row.get("reference_value", "—")
            lines.append(
                f"| {row['phase']} | {row['ownership']} | {row['limit']} | {row['unit']} | "
                f"{consumption} | {reference} | {row['status']} | {row['source']} |"
            )
        if any(row.get("limit_scope") == "comparison-reference" for row in report["budgets"]["rows"]):
            lines.append("")
            lines.append("Os limites da tabela são referências de comparação, não política efetiva.")
            for row in report["budgets"]["rows"]:
                policy = row.get("effective_policy", {})
                if policy.get("status") == "declared-policy":
                    lines.append(
                        f"- Política de ciclos do subject `{policy['subject_sha']}`: "
                        f"máximo {policy['maximum']}, padrão {policy['default']}; "
                        "limite configurado UNKNOWN."
                    )
                if row.get("consumption_basis") == "sum-case-seconds":
                    wall = row.get("wall_seconds")
                    lines.append(
                        f"- Tempo de suíte: soma dos casos; parede {wall if wall is not None else 'UNKNOWN'} s; "
                        f"base da referência `{row.get('reference_basis', 'UNKNOWN')}`; comparação UNKNOWN."
                    )
            lines.extend(policy_dimension_lines(report["budgets"].get("effective_policy_dimensions", [])))
    else:
        lines.append("UNKNOWN: " + report["budgets"]["reason"])
    lines += ["", "## Candidatos de custo", "", "| Candidato | Casos | Segundos | Estado |", "| --- | ---: | ---: | --- |"]
    for row in report["candidates"]:
        seconds = "UNKNOWN" if row["seconds"] is None else row["seconds"]
        lines.append(f"| {row['candidate']} | {row['cases']} | {seconds} | {row['status']} |")
    lines += ["", "## Hotspots com risco", ""]
    if report["hotspots"]["status"] == "declared":
        lines += ["| Caso | Segundos | Participação | Risco | Ação | Motivo |",
                  "| --- | ---: | ---: | --- | --- | --- |"]
        for row in report["hotspots"]["rows"]:
            share = "UNKNOWN" if row["share"] is None else f"{row['share']:.2f}"
            lines.append(f"| `{row['id']}` | {row['seconds']} | {share} | {row['risk']} | {row['action']} | {row['reason']} |")
        lines.append("")
        lines.append("Obrigatório é mantido; desperdício é candidato à #247; sem regra declarada não é removido por custo.")
    else:
        lines.append("UNKNOWN: " + report["hotspots"]["reason"])
    lines += ["", "## Reconciliação das issues", ""]
    if report["reconciliation"]["status"] == "declared":
        lines += ["| Issue | Status | Relevância | Evidência |", "| ---: | --- | --- | --- |"]
        for entry in report["reconciliation"]["entries"]:
            lines.append(f"| #{entry['issue']} | {entry['status']} | {entry['relevance']} | {', '.join(entry['evidence'])} |")
    else:
        lines.append("UNKNOWN: " + report["reconciliation"]["reason"])
    return lines


def flow_workflow_lines(report: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if report["flows"] is not None:
        lines += ["", "## Cenários de fluxo (fixture)", "",
                  "| Cenário | Eventos | Passos materiais | Repetição evitável | Retomada | Espera obrigatória | Limite | "
                  "Releitura | Reconsulta | Desvio | Roteamento | Recorrência | Eventos desconhecidos |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for row in report["flows"]["scenarios"]:
            lines.append(
                f"| {row['id']} | {row['events']} | {row['material_steps']} | {row['avoidable_repetition']} | "
                f"{row['recovery']} | {row['required_wait']} | {row['limit_reached']} | {row['re_read']} | "
                f"{row['re_query']} | {row['plan_deviation']} | {row['routing_failure']} | {row['recurrence']} | "
                f"{row['unknown_events'] or 'nenhum'} |"
            )
        lines.append("")
        lines.append("Fixture declarada: não é observação de sessão real nem prova de economia.")
        if "declared_source_sha256" in report["flows"]:
            lines.append(
                f"Fonte JSON declarada: `{report['flows']['declared_source_sha256']}`. "
                "Índices de cenário/evento e motivos mecânicos em `event_trace` no JSON; prova causal UNKNOWN."
            )
    lines += ["", "## Workflows com pytest", ""]
    if report["workflows"]:
        lines += ["| Workflow | Job | Passo | Tipo | JUnit | Propósito | Gate | Isolamento |", "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for row in report["workflows"]:
            isolation = row["isolation"]["runs_on"] + (" + container" if row["isolation"]["container"] else "")
            lines.append(f"| `{row['workflow']}` | `{row['job']}` | {row['step']} | {row['kind']} | {'sim' if row['junit_configured'] else 'não'} | {row['purpose']} | {row['gate']} | {isolation} |")
    else:
        lines.append("Nenhuma invocação de pytest encontrada nos workflows lidos.")
    lines += ["", f"Suíte MCP: `{report['mcp_suite']['status']}` ({report['mcp_suite']['reason']})."]
    return lines


def history_g0_lines(report: dict[str, Any]) -> list[str]:
    lines = ["", "## Histórico declarado (não é coorte medida)", ""]
    if report["history"]["observations"]:
        lines += ["| Observação | Fonte | Material | Disposição |", "| --- | --- | --- | --- |"]
        for row in report["history"]["observations"]:
            lines.append(f"| {row['id']} | {row['source']} | `{row.get('material_sha', 'UNKNOWN')}` | {row['disposition']} |")
    else:
        lines.append("UNKNOWN: " + report["history"]["reason"])
    lines += ["", "## Coortes e checkpoints", ""]
    if report["cohorts"]["status"] == "declared":
        lines += ["| Coorte | Estado | Material | Motivo |", "| --- | --- | --- | --- |"]
        for row in report["cohorts"]["cohorts"]:
            lines.append(f"| {row['id']} | {row['status']} | `{row.get('material_sha', 'UNKNOWN')}` | {row.get('reason', '—')} |")
        lines += ["", "| Checkpoint | Coorte | Estado | Motivo |", "| --- | --- | --- | --- |"]
        for row in report["cohorts"]["checkpoints"]:
            lines.append(f"| {row['after']} | {row['cohort']} | {row['status']} | {row.get('reason', '—')} |")
    else:
        lines.append("UNKNOWN: " + report["cohorts"]["reason"])
    lines += ["", "## Registro G0 (#119)", "", f"Status: `{report['g0']['status']}`."]
    if report["g0"]["status"] == "UNKNOWN":
        lines.append("Motivo: " + report["g0"]["reason"])
    else:
        workflows = report["g0"]["workflows"]
        lines += ["", f"Workflows: {len(workflows['files'])}; disparo manual: {workflows.get('dispatch', 'UNKNOWN')}; "
                      f"checks obrigatórios: {len(report['g0']['checks']['required'])}; "
                      f"runs observados: {len(report['g0']['runs']['observed'])}; reexecuções: {report['g0']['runs'].get('reruns', 'UNKNOWN')}; "
                      f"segundos de jobs: {report['g0']['runs'].get('accumulated_job_seconds', 'UNKNOWN')} "
                      f"({report['g0']['runs'].get('job_seconds_status', 'UNKNOWN')})."]
    return lines


def markdown(report: dict[str, Any]) -> str:
    lines = context_lines(report) + suite_lines(report) + cost_lines(report)
    lines += flow_workflow_lines(report) + history_g0_lines(report)
    lines += ["", "## UNKNOWN", ""]
    lines.extend(f"- `{item}`" for item in report["unknowns"])
    if not report["unknowns"]:
        lines.append("Nenhum.")
    return "\n".join(lines) + "\n"


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="raiz do repositório material")
    parser.add_argument("--identity", required=True)
    parser.add_argument("--junit", required=True)
    parser.add_argument("--facts", help="recibo oficial de execução (test-execution-facts)")
    parser.add_argument("--context-budget", default=str(CONTEXT_CONFIG))
    parser.add_argument("--workflow-map", help="propósitos declarados por workflow")
    parser.add_argument("--flows", help="cenários determinísticos de fluxo (fixture)")
    parser.add_argument("--g0", help="registro somente leitura G0 da #119")
    parser.add_argument("--history", help="observações históricas declaradas")
    parser.add_argument("--controls", help="mapeamento teste/risco/oráculo da #112")
    parser.add_argument("--budgets", help="orçamentos por fase e ownership")
    parser.add_argument("--reconciliation", help="reconciliação das issues #112/#179/#241")
    parser.add_argument("--hotspots", help="classificação de risco dos hotspots")
    parser.add_argument("--cohorts", help="coortes e checkpoints por intervenção")
    parser.add_argument("--artifact-record", help="registro oficial do artefato do run")
    parser.add_argument("--cohort", help="coorte esperada; divergência reprova a amostra")
    parser.add_argument("--out", required=True)
    parser.add_argument("--diagnosis", help="saída Markdown legível por humano")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    try:
        identity = strict_object(read_bounded(Path(args.identity)), "identity")
        if args.cohort is not None and identity.get("cohort") != args.cohort:
            raise ValueError(f"mixed-cohort: identidade {identity.get('cohort')} difere de {args.cohort}")
        optional = {}
        for key in ("workflow_map", "flows", "g0", "history", "controls", "budgets", "reconciliation",
                    "hotspots", "cohorts", "artifact_record"):
            value = getattr(args, key)
            optional[key] = strict_object(read_bounded(Path(value)), key) if value else None
        report = build_report(
            root, identity, Path(args.junit), Path(args.facts) if args.facts else None,
            root / args.context_budget, optional["workflow_map"], optional["flows"],
            optional["g0"], optional["history"], optional["controls"],
            optional["budgets"], optional["reconciliation"],
            optional["hotspots"], optional["cohorts"], optional["artifact_record"],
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
