#!/usr/bin/env python3
"""Schema fail-closed do plano pre-declarado de benchmark A/A/B (#248).

Valida coorte, workload, ambiente, comando, SHAs, rodadas, sequencia, metricas,
denominadores, digests, checkpoints, intervencoes, qualidade e promocao antes
da medicao; material pendente e pre-declaracao, nunca amostra, e amostra sem
digest, stale ou com denominador misturado e recusada antes do delta.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from benchmark_aa_b_stats import DIRECTIONS, is_number, sequence_errors

SHA = re.compile(r"[0-9a-f]{40}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
EVIDENCE = re.compile(r"(?P<path>[^\s#]+)#sha256:(?P<digest>[0-9a-f]{64})\Z")
PLACEHOLDER = re.compile(r"^(?:<[^>]+>|todo|tbd|pending|unknown|placeholder)\Z", re.IGNORECASE)
ARM_STATUSES = ("declared", "pending")
PROVENANCES = ("observed", "fixture")
CLAIMS = ("real-execution", "fixture-validation")
SOURCES = ("suite", "workflow", "context", "delivery", "promotion", "end-to-end", "quality", "other")
AGGREGATIONS = ("standalone", "component", "end-to-end")
SCENARIOS = ("normal", "transient-error", "uncertain-write", "resume", "limit-reached")
CHECKPOINT_STATUSES = ("pending", "measured", "read-only")
ATTRIBUTIONS = ("isolated", "combined")
ENVIRONMENT_KEYS = ("os", "python", "image")
ARM_KEYS = (
    "cohort", "repository", "subject_sha", "tree_sha", "provenance", "runner",
    "environment", "command", "workload", "cache_policy", "parallelism",
)
QUALITY_FLAGS = (
    "controls_preserved", "functional_regression", "oracle_unchanged",
    "validation_abandoned", "duplicate_writes", "rate_limit_ignored", "coverage_reduced",
)
PROMOTION_CHAIN = ("develop_protected", "main_protected", "authenticated_chain", "novel_content")
DIRECT_MAIN = "direct-main"
NOT_APPLICABLE = "not-applicable"
PROMOTION_CHECKPOINTS = {"G5": "post-g5", "main-promotion": "main-promotion"}
DIRECT_MAIN_SOURCES = ("workflow", "delivery", "end-to-end")


def text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not PLACEHOLDER.match(value.strip())


def flag(value: Any) -> bool:
    return isinstance(value, bool)


def sha(value: Any) -> bool:
    return isinstance(value, str) and bool(SHA.fullmatch(value))


def evidence(value: Any) -> bool:
    return isinstance(value, str) and bool(EVIDENCE.fullmatch(value.strip()))


def positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def values_digest(values: list[float]) -> str:
    canonical = json.dumps(values, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_workload(label: str, workload: Any, errors: list[str]) -> dict[str, Any] | None:
    if not isinstance(workload, dict):
        errors.append(f"{label}.workload obrigatorio")
        return None
    if not text(workload.get("entrypoint")):
        errors.append(f"{label}.workload.entrypoint obrigatorio")
    operations = workload.get("covered_operations")
    if not isinstance(operations, list) or not operations or not all(text(item) for item in operations):
        errors.append(f"{label}.workload.covered_operations precisa listar operacoes")
    elif len(set(operations)) != len(operations):
        errors.append(f"{label}.workload.covered_operations tem duplicata")
    params = workload.get("params")
    if not isinstance(params, dict):
        errors.append(f"{label}.workload.params precisa ser objeto (vazio quando nao houver parametro)")
    elif any(not isinstance(value, (str, int, float, bool)) or isinstance(value, float) for value in params.values()):
        errors.append(f"{label}.workload.params aceita apenas valores escalares")
    return workload


def validate_arm(label: str, arm: Any, errors: list[str]) -> dict[str, Any] | None:
    if not isinstance(arm, dict):
        errors.append(f"{label}: objeto obrigatorio")
        return None
    status = arm.get("status", "declared")
    if status not in ARM_STATUSES:
        errors.append(f"{label}.status invalido: {status!r}")
        return None
    if status == "pending":
        if not text(arm.get("reason")):
            errors.append(f"{label}.reason obrigatorio para material pendente")
        return {"status": "pending", "reason": arm.get("reason")}
    for key in ARM_KEYS:
        if key not in arm:
            errors.append(f"{label}.{key} ausente")
    for key in ("cohort", "repository", "runner", "command", "cache_policy"):
        if key in arm and not text(arm[key]):
            errors.append(f"{label}.{key} invalido")
    for key in ("subject_sha", "tree_sha"):
        if key in arm and not sha(arm[key]):
            errors.append(f"{label}.{key} precisa ser SHA de 40 hex")
    if arm.get("provenance") not in PROVENANCES:
        errors.append(f"{label}.provenance invalido")
    if "parallelism" in arm and not positive_int(arm["parallelism"]):
        errors.append(f"{label}.parallelism precisa ser inteiro positivo")
    environment = arm.get("environment")
    if not isinstance(environment, dict) or set(environment) != set(ENVIRONMENT_KEYS):
        errors.append(f"{label}.environment precisa declarar {', '.join(ENVIRONMENT_KEYS)}")
    elif any(not text(str(value)) for value in environment.values()):
        errors.append(f"{label}.environment tem valor vazio")
    arm = dict(arm)
    arm["status"] = "declared"
    validate_workload(label, arm.get("workload"), errors)
    return arm


def validate_measurement(measurement: Any, errors: list[str]) -> dict[str, Any]:
    if not isinstance(measurement, dict):
        errors.append("measurement: objeto obrigatorio")
        return {}
    rounds = measurement.get("rounds")
    minimum = measurement.get("min_rounds")
    if not positive_int(minimum) or minimum < 3:
        errors.append("measurement.min_rounds precisa ser inteiro >= 3")
        minimum = 3
    if not positive_int(rounds) or rounds < minimum:
        errors.append("measurement.rounds precisa ser inteiro >= min_rounds")
        rounds = minimum
    if measurement.get("noise_basis") != "aa":
        errors.append("measurement.noise_basis precisa ser 'aa': A/A e obrigatorio")
    warmup = measurement.get("warmup_rounds")
    if not isinstance(warmup, int) or isinstance(warmup, bool) or warmup < 0:
        errors.append("measurement.warmup_rounds precisa ser inteiro >= 0")
    relevance = measurement.get("relevance")
    if not is_number(relevance) or not 0 < relevance < 1:
        errors.append("measurement.relevance precisa ser numero entre 0 e 1")
    errors.extend(sequence_errors(measurement.get("sequence"), rounds, minimum))
    return {"rounds": rounds, "min_rounds": minimum, "relevance": relevance, "sequence": measurement.get("sequence")}


def validate_group(
    label: str, group: Any, arm_sha: str, denominator: str, rounds: int, errors: list[str],
) -> list[float] | None:
    if not isinstance(group, dict):
        errors.append(f"{label}: grupo de amostras obrigatorio")
        return None
    values = group.get("values")
    if not isinstance(values, list) or len(values) != rounds:
        errors.append(f"{label}.values precisa ter exatamente {rounds} amostras")
        return None
    if any(not is_number(value) for value in values):
        errors.append(f"{label}.values tem amostra nao numerica, negativa ou nao finita")
        return None
    if group.get("subject_sha") != arm_sha:
        errors.append(f"{label} stale: subject_sha diverge do material medido")
    if group.get("denominator", denominator) != denominator:
        errors.append(f"{label} mistura denominador")
    digest = group.get("values_sha256")
    if digest is None:
        errors.append(f"{label}.values_sha256 obrigatorio: amostra sem digest nao e aceita")
    elif digest != values_digest(values):
        errors.append(f"{label}.values_sha256 nao confere: amostra adulterada")
    return [float(value) for value in values]


def validate_metric_fields(metric: dict[str, Any], label: str, errors: list[str]) -> None:
    for key in ("id", "source", "unit", "direction", "primary", "denominator", "aggregation", "provenance"):
        if key not in metric:
            errors.append(f"{label}.{key} ausente")
    if not text(metric.get("id")):
        errors.append(f"{label}.id invalido")
    if metric.get("source") not in SOURCES:
        errors.append(f"{label}.source invalido")
    if not text(metric.get("unit")):
        errors.append(f"{label}.unit invalido")
    if metric.get("direction") not in DIRECTIONS:
        errors.append(f"{label}.direction invalido")
    if not flag(metric.get("primary")):
        errors.append(f"{label}.primary precisa ser booleano")
    if not text(metric.get("denominator")):
        errors.append(f"{label}.denominator obrigatorio")
    if metric.get("aggregation") not in AGGREGATIONS:
        errors.append(f"{label}.aggregation invalido")
    if metric.get("scenario", "normal") not in SCENARIOS:
        errors.append(f"{label}.scenario invalido")
    hotspot = metric.get("hotspot")
    if hotspot is not None and not text(hotspot):
        errors.append(f"{label}.hotspot invalido")
    elif hotspot is not None and metric.get("source") != "suite":
        errors.append(f"{label}.hotspot exige source suite")
    if metric.get("provenance") not in PROVENANCES:
        errors.append(f"{label}.provenance invalido")
    relevance = metric.get("relevance")
    if "relevance" in metric and not (is_number(relevance) and 0 < relevance < 1):
        errors.append(f"{label}.relevance precisa ser numero entre 0 e 1")
    reference = metric.get("baseline_reference")
    if reference is not None and (
        not isinstance(reference, dict)
        or not is_number(reference.get("value"))
        or not text(reference.get("source"))
    ):
        errors.append(f"{label}.baseline_reference exige value numerico e source rastreavel")


def validate_metric_samples(
    metric: dict[str, Any], label: str, measurement: dict[str, Any],
    baseline: dict | None, candidate: dict | None, errors: list[str],
) -> None:
    groups = {key: metric.get(key) for key in ("aa", "baseline", "candidate")}
    if all(value is None for value in groups.values()):
        return
    if baseline is None or candidate is None or baseline.get("status") != "declared" or candidate.get("status") != "declared":
        errors.append(f"{label}: amostra declarada exige os dois materiais declarados")
        return
    if groups["baseline"] is None or groups["candidate"] is None:
        errors.append(f"{label}: baseline e candidate precisam ser medidos juntos")
        return
    aa = groups["aa"]
    if not isinstance(aa, list) or len(aa) != 2:
        errors.append(f"{label}.aa exige exatamente dois bracos A/A")
        return
    rounds = measurement.get("rounds")
    denominator = str(metric.get("denominator"))
    aa_values = validate_group(f"{label}.aa[0]", aa[0], baseline["subject_sha"], denominator, rounds, errors)
    validate_group(f"{label}.aa[1]", aa[1], baseline["subject_sha"], denominator, rounds, errors)
    base_values = validate_group(f"{label}.baseline", groups["baseline"], baseline["subject_sha"], denominator, rounds, errors)
    validate_group(f"{label}.candidate", groups["candidate"], candidate["subject_sha"], denominator, rounds, errors)
    if aa_values is not None and base_values is not None and aa_values != base_values:
        errors.append(f"{label}.baseline diverge do braco A/A: ruido e baseline precisam medir o mesmo material")


def validate_metric(
    metric: Any, index: int, measurement: dict[str, Any], baseline: dict | None,
    candidate: dict | None, errors: list[str],
) -> None:
    label = f"metrics[{index}]"
    if not isinstance(metric, dict):
        errors.append(f"{label}: objeto obrigatorio")
        return
    validate_metric_fields(metric, label, errors)
    validate_metric_samples(metric, label, measurement, baseline, candidate, errors)


def validate_quality_evidence(quality: dict[str, Any], quality_errors: list[str]) -> None:
    for key in ("semantic_evidence", "junit_evidence", "control_map"):
        if not evidence(quality.get(key)):
            quality_errors.append(f"quality.{key} precisa ser arquivo#sha256:<hex>")
    adversarial = quality.get("adversarial_controls")
    if not isinstance(adversarial, list) or not adversarial or not all(
        isinstance(item, str) and re.fullmatch(r"#[1-9][0-9]*/[a-z0-9][a-z0-9-]*", item) for item in adversarial
    ):
        quality_errors.append("quality.adversarial_controls precisa listar controles executados")
    elif len(set(adversarial)) != len(adversarial):
        quality_errors.append("quality.adversarial_controls tem duplicata")


def validate_quality(quality: Any, errors: list[str], quality_errors: list[str]) -> dict[str, Any]:
    if not isinstance(quality, dict):
        errors.append("quality: objeto obrigatorio")
        return {"status": "declared"}
    status = quality.get("status", "declared")
    if status not in ARM_STATUSES:
        errors.append("quality.status invalido")
        return {"status": "declared"}
    if status == "pending":
        return {"status": "pending", "reason": quality.get("reason")}
    quality = dict(quality)
    quality["status"] = "declared"
    for key in QUALITY_FLAGS:
        if not flag(quality.get(key)):
            errors.append(f"quality.{key} precisa ser booleano")
    validate_quality_evidence(quality, quality_errors)
    coverage = quality.get("coverage")
    if not isinstance(coverage, dict):
        errors.append("quality.coverage obrigatorio")
        return {"status": "declared"}
    baseline_cases = coverage.get("baseline_cases")
    candidate_cases = coverage.get("candidate_cases")
    if not isinstance(baseline_cases, int) or isinstance(baseline_cases, bool) or baseline_cases <= 0:
        errors.append("quality.coverage.baseline_cases precisa ser inteiro positivo")
    if not isinstance(candidate_cases, int) or isinstance(candidate_cases, bool) or candidate_cases <= 0:
        errors.append("quality.coverage.candidate_cases precisa ser inteiro positivo")
    equivalent = coverage.get("equivalent")
    if not flag(equivalent):
        errors.append("quality.coverage.equivalent precisa ser booleano")
    mapping = coverage.get("mapping")
    if mapping is not None and not text(mapping):
        errors.append("quality.coverage.mapping invalido")
    if equivalent is False and (not mapping or candidate_cases != baseline_cases):
        quality_errors.append("cobertura reduzida sem mapeamento de equivalencia")
    if equivalent is True and candidate_cases < baseline_cases:
        quality_errors.append("supressao de caso com cobertura declarada equivalente")
    for key in ("controls_preserved", "oracle_unchanged"):
        if quality.get(key) is not True:
            quality_errors.append(f"quality.{key} falso: garantia perdida")
    for key in ("functional_regression", "validation_abandoned", "duplicate_writes", "rate_limit_ignored", "coverage_reduced"):
        if quality.get(key) is True:
            quality_errors.append(f"quality.{key} verdadeiro: ganho aparente recusado")
    return quality


def validate_checkpoints(
    checkpoints: Any, errors: list[str], *, direct_main: bool = False,
) -> list[dict[str, Any]]:
    if not isinstance(checkpoints, list) or not checkpoints:
        errors.append("checkpoints: lista nao vazia obrigatoria")
        return []
    seen: set[str] = set()
    for index, item in enumerate(checkpoints):
        label = f"checkpoints[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label}: objeto obrigatorio")
            continue
        if not text(item.get("id")) or not text(item.get("cohort")):
            errors.append(f"{label}: id e cohort obrigatorios")
            continue
        if item["id"] in seen:
            errors.append(f"{label}: checkpoint duplicado")
        seen.add(item["id"])
        if direct_main and item["id"] in PROMOTION_CHECKPOINTS:
            if (set(item) != {"id", "cohort", "status", "reason"}
                    or item.get("cohort") != PROMOTION_CHECKPOINTS[item["id"]]
                    or item.get("status") != NOT_APPLICABLE
                    or not text(item.get("reason"))):
                errors.append(f"{label}: promocao/G5 exige not-applicable e motivo")
        elif direct_main and item["cohort"] in PROMOTION_CHECKPOINTS.values():
            errors.append(f"{label}: coorte historica de promocao reservada ao checkpoint not-applicable")
        elif item.get("status") not in CHECKPOINT_STATUSES:
            errors.append(f"{label}.status invalido")
        if "G0" in item["id"].upper() and item.get("status") == "measured":
            errors.append(f"{label}: G0 e somente leitura e nao pode ser remedido aqui")
    if direct_main and not set(PROMOTION_CHECKPOINTS).issubset(seen):
        errors.append("checkpoints: G5 e main-promotion precisam manter disposicao explicita")
    return checkpoints


def validate_interventions(
    interventions: Any, sum_claim: Any, checkpoints: list[dict[str, Any]], errors: list[str],
) -> list[dict[str, Any]]:
    if not isinstance(interventions, list):
        errors.append("interventions: lista obrigatoria")
        return []
    if sum_claim is not None and not flag(sum_claim):
        errors.append("sum_individual_gains precisa ser booleano")
    ids = {item.get("id") for item in interventions if isinstance(item, dict)}
    cohorts = {item.get("id"): item.get("cohort") for item in checkpoints}
    overlapping = False
    for index, item in enumerate(interventions):
        label = f"interventions[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label}: objeto obrigatorio")
            continue
        for key in ("id", "checkpoint", "cohort"):
            if not text(item.get(key)):
                errors.append(f"{label}.{key} obrigatorio")
        if item.get("checkpoint") not in cohorts:
            errors.append(f"{label}.checkpoint referencia checkpoint inexistente")
        elif item.get("cohort") != cohorts[item.get("checkpoint")]:
            errors.append(f"{label}.cohort diverge do checkpoint declarado")
        if item.get("attribution") not in ATTRIBUTIONS:
            errors.append(f"{label}.attribution invalido")
        overlaps = item.get("overlaps", [])
        if not isinstance(overlaps, list) or any(not text(value) for value in overlaps):
            errors.append(f"{label}.overlaps invalido")
            overlaps = []
        unknown = [value for value in overlaps if value not in ids]
        if unknown:
            errors.append(f"{label}.overlaps referencia intervencao inexistente: {unknown}")
        if overlaps:
            overlapping = True
            if item.get("attribution") != "combined":
                errors.append(f"{label}: sobreposicao exige atribuicao combinada, nao isolada")
    if sum_claim is True and overlapping:
        errors.append("sum_individual_gains proibido com intervencoes sobrepostas: ganho combinado nao e soma")
    return interventions


def validate_promotion(
    promotion: Any, errors: list[str], quality_errors: list[str], *, direct_main: bool = False,
) -> dict[str, Any]:
    if not isinstance(promotion, dict):
        errors.append("promotion: objeto obrigatorio")
        return {"status": "declared"}
    status = promotion.get("status", "declared")
    if direct_main:
        if (
            set(promotion) != {"status", "reason", "evidence", "repository"}
            or status != NOT_APPLICABLE
            or not text(promotion.get("reason"))
            or not evidence(promotion.get("evidence"))
            or not text(promotion.get("repository"))
        ):
            errors.append("promotion: direct-main exige not-applicable, motivo e evidencia por digest, sem cadeia ficticia")
        return promotion
    if status not in ARM_STATUSES:
        errors.append("promotion.status invalido")
        return {"status": "declared"}
    if status == "pending":
        return {"status": "pending", "reason": promotion.get("reason")}
    promotion = dict(promotion)
    promotion["status"] = "declared"
    if promotion.get("main_reexecution") != "none":
        quality_errors.append("promotion.main_reexecution precisa ser 'none': reexecucao redundante na main recusada")
    if not evidence(promotion.get("evidence")):
        errors.append("promotion.evidence precisa ser arquivo#sha256:<hex>")
    chain = promotion.get("chain")
    if not isinstance(chain, dict) or set(chain) != set(PROMOTION_CHAIN):
        errors.append(f"promotion.chain precisa declarar {', '.join(PROMOTION_CHAIN)}")
    else:
        for key in ("develop_protected", "main_protected", "authenticated_chain"):
            if chain.get(key) is not True:
                quality_errors.append(f"promotion.chain.{key} falso: cadeia autenticada incompleta")
        if chain.get("novel_content") is not False:
            quality_errors.append("promotion.chain.novel_content verdadeiro: conteudo inedito recusado")
    if not flag(promotion.get("guarantee_preserved")):
        errors.append("promotion.guarantee_preserved precisa ser booleano")
    elif promotion["guarantee_preserved"] is False:
        quality_errors.append("promotion.guarantee_preserved falso: nivel de garantia perdido")
    return promotion


def validate_meta(meta: Any, metrics: list[Any], errors: list[str]) -> None:
    if not isinstance(meta, dict):
        errors.append("meta: objeto obrigatorio")
        return
    target = meta.get("target_reduction")
    if not is_number(target) or not 0 < target < 1:
        errors.append("meta.target_reduction precisa ser numero entre 0 e 1")
    metric_id = meta.get("metric")
    found = next((item for item in metrics if isinstance(item, dict) and item.get("id") == metric_id), None)
    if found is None:
        errors.append("meta.metric precisa referenciar metrica declarada")
    elif found.get("direction") != "lower-is-better" or found.get("primary") is not True:
        errors.append("meta.metric precisa ser primaria e lower-is-better")


def validate_metrics_collection(
    metrics: Any, measurement: dict[str, Any], baseline: dict | None,
    candidate: dict | None, errors: list[str],
) -> list[Any]:
    if not isinstance(metrics, list) or not metrics:
        errors.append("metrics: lista nao vazia obrigatoria")
        return []
    for index, metric in enumerate(metrics):
        validate_metric(metric, index, measurement, baseline, candidate, errors)
    ids = [item.get("id") for item in metrics if isinstance(item, dict)]
    if len(ids) != len(set(ids)):
        errors.append("metrics: id duplicado")
    if not any(isinstance(item, dict) and item.get("primary") is True for item in metrics):
        errors.append("metrics: pelo menos uma metrica primaria obrigatoria")
    ends = [item.get("source") for item in metrics if isinstance(item, dict) and item.get("aggregation") == "end-to-end"]
    if len(ends) != len(set(ends)):
        errors.append("metrics: mais de um indicador end-to-end para a mesma fonte")
    return metrics


def validate_plan_requirements(
    plan: dict[str, Any], metrics: list[Any], errors: list[str], quality_errors: list[str], *, direct_main: bool = False,
) -> dict[str, Any]:
    scenarios = {
        item.get("scenario", "normal") for item in metrics if isinstance(item, dict)
        and (not direct_main or (item.get("source") != "promotion" and "applicability" not in item))
    }
    if "normal" not in scenarios:
        errors.append("metrics: cenario normal obrigatorio")
    if not scenarios - {"normal"}:
        errors.append("metrics: cenario de falha ou retomada obrigatorio")
    limitations = plan.get("limitations")
    if not isinstance(limitations, list) or not limitations or not all(text(item) for item in limitations):
        errors.append("limitations: lista nao vazia obrigatoria para limites de atribuicao")
    quality = validate_quality(plan.get("quality"), errors, quality_errors)
    if quality.get("status") == "pending" and any(
        isinstance(item, dict) and any(item.get(key) is not None for key in ("aa", "baseline", "candidate"))
        for item in metrics
    ):
        errors.append("amostra declarada exige quality.status 'declared'")
    checkpoints = validate_checkpoints(plan.get("checkpoints"), errors, direct_main=direct_main)
    promotion = validate_promotion(plan.get("promotion"), errors, quality_errors, direct_main=direct_main)
    interventions = validate_interventions(plan.get("interventions"), plan.get("sum_individual_gains"), checkpoints, errors)
    validate_meta(plan.get("meta"), metrics, errors)
    return {"quality": quality, "checkpoints": checkpoints, "promotion": promotion, "interventions": interventions}


def validate_comparability(baseline: dict[str, Any], candidate: dict[str, Any], errors: list[str]) -> None:
    if baseline["repository"] != candidate["repository"]:
        errors.append("baseline e candidate pertencem a repositorios diferentes")
    if baseline.get("cohort") != candidate.get("cohort"):
        errors.append("coortes diferentes: baseline e candidate precisam da mesma coorte comparavel")
    for key in ("command", "runner", "cache_policy", "parallelism", "environment"):
        if baseline.get(key) != candidate.get(key):
            errors.append(f"comparabilidade: {key} difere entre baseline e candidate")
    if baseline["workload"] != candidate["workload"]:
        errors.append("workload: entrypoint, operacoes ou parametros diferem entre baseline e candidate")


def validate_direct_main_metric(metric: dict[str, Any], errors: list[str]) -> None:
    if metric.get("source") == "promotion":
        if (
            metric.get("id") != "promotion.seconds"
            or metric.get("primary") is not False
            or metric.get("applicability") != NOT_APPLICABLE
            or metric.get("scenario", "normal") != "normal"
            or not set(metric).issubset({"id", "source", "unit", "direction", "primary", "denominator",
                                        "aggregation", "provenance", "scenario", "applicability"})
        ):
            errors.append("promotion.seconds: apenas disposicao not-applicable, sem amostras ou referencias numericas")
    elif "applicability" in metric or metric.get("id") == "promotion.seconds":
        errors.append("not-applicable reservado a metrica de promocao")
    elif metric.get("source") in DIRECT_MAIN_SOURCES:
        denominator = metric.get("denominator")
        if metric.get("route_scope") != DIRECT_MAIN or not isinstance(denominator, str) or not denominator.startswith("direct-main: "):
            errors.append("metricas da rota direta exigem route_scope e denominador direct-main")


def validate_direct_main_arm(label: str, arm: Any, repository: Any, errors: list[str]) -> None:
    if not isinstance(arm, dict) or arm.get("route") != DIRECT_MAIN:
        errors.append(f"{label}.route precisa ser direct-main")
        return
    if arm.get("repository") != repository:
        errors.append(f"{label}.repository diverge da disposicao de rota")
    if arm.get("status", "declared") == "pending":
        return
    workload = arm.get("workload")
    params = workload.get("params") if isinstance(workload, dict) else None
    for key in ("versions_sha256", "configuration_sha256"):
        value = params.get(key) if isinstance(params, dict) else None
        if not isinstance(value, str) or not DIGEST.fullmatch(value):
            errors.append(f"{label}.workload.params.{key} exige digest de versoes/configuracao comparaveis")


def validate_direct_main(plan: dict[str, Any], metrics: list[Any], errors: list[str]) -> None:
    if plan.get("route") != DIRECT_MAIN:
        errors.append("schema_version 2 exige route direct-main")
    promotion = plan.get("promotion")
    repository = promotion.get("repository") if isinstance(promotion, dict) else None
    for label in ("baseline", "candidate"):
        validate_direct_main_arm(label, plan.get(label), repository, errors)
    for metric in metrics:
        if isinstance(metric, dict):
            validate_direct_main_metric(metric, errors)
    if not any(isinstance(metric, dict) and metric.get("source") == "promotion" for metric in metrics):
        errors.append("metrics: promocao not-applicable precisa ser registrada")
    interventions = plan.get("interventions")
    if isinstance(interventions, list) and any(
        isinstance(item, dict) and (
            item.get("checkpoint") in PROMOTION_CHECKPOINTS or item.get("id") in PROMOTION_CHECKPOINTS
            or item.get("cohort") in PROMOTION_CHECKPOINTS.values()
        ) for item in interventions
    ):
        errors.append("intervencoes de promocao/G5 nao podem contribuir na rota direta")


def validate_plan(plan: Any) -> tuple[list[str], list[str], dict[str, Any]]:
    errors: list[str] = []
    quality_errors: list[str] = []
    if not isinstance(plan, dict):
        return ["plano precisa ser objeto JSON"], [], {}
    direct_main = type(plan.get("schema_version")) is int and plan["schema_version"] == 2
    if not direct_main and plan.get("schema_version") != 1:
        errors.append("schema_version precisa ser 1")
    errors += ["issue obrigatoria"] if not text(plan.get("issue")) else []
    if plan.get("claim") not in CLAIMS:
        errors.append("claim precisa ser real-execution ou fixture-validation")
    baseline = validate_arm("baseline", plan.get("baseline"), errors)
    candidate = validate_arm("candidate", plan.get("candidate"), errors)
    measurement = validate_measurement(plan.get("measurement"), errors)
    metrics = validate_metrics_collection(plan.get("metrics"), measurement, baseline, candidate, errors)
    requirements = validate_plan_requirements(plan, metrics, errors, quality_errors, direct_main=direct_main)
    if direct_main:
        validate_direct_main(plan, metrics, errors)
    declared = baseline and candidate and baseline.get("status") == "declared" and candidate.get("status") == "declared"
    workloads = (
        baseline.get("workload") if isinstance(baseline, dict) else None,
        candidate.get("workload") if isinstance(candidate, dict) else None,
    )
    if declared and all(isinstance(workload, dict) for workload in workloads):
        validate_comparability(baseline, candidate, errors)
    context = {
        "baseline": baseline, "candidate": candidate, "measurement": measurement,
        **requirements,
    }
    return errors, quality_errors, context
