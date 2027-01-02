#!/usr/bin/env python3
"""Benchmark A/A/B com ruido, regra decisoria pre-declarada e preservacao semantica (#248).

Consome um plano pre-declarado, valida identidade, comparabilidade, sequencia
intercalada, amostras brutas, digest, proveniencia, qualidade e promocao, e
classifica cada metrica como `improvement`, `regression`, `within-noise`,
`invalid-sample`, `fixture-only`, `rejected-gain` ou `unknown`. Ganho so e aceito
com proveniencia observada, qualidade preservada e SHA exato; ausencia permanece
UNKNOWN e nunca vira zero. Qualquer metrica recusada (primaria ou secundaria)
impede o veredito `approved`.

Exit codes: 0 approved, 2 rejected, 3 inconclusive/UNKNOWN.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path, PurePosixPath
from typing import Any

from benchmark_aa_b_plan import EVIDENCE, NOT_APPLICABLE, SOURCES, validate_plan
from benchmark_aa_b_stats import classify, is_number, noise_estimate, relative_delta, summarize
from report_controller_baseline import DIGEST, positive_int, validate_identity

MAX_INPUT = 64 * 1024 * 1024
SAMPLE_KEYS = ("aa", "baseline", "candidate")
STAGES = tuple(source for source in SOURCES if source in ("delivery", "promotion", "end-to-end"))
REJECTED = ("regression", "invalid-sample", "fixture-only", "rejected-gain")
DISPOSITIONS = {
    "improvement": "ganho comprovado; sustentado por controles preservados",
    "regression": "regressao material; remediar antes de qualquer conclusao",
    "within-noise": "sem ganho material; nao declarar economia",
    "reported": "indicador informativo; nao decide aprovacao",
    "fixture-only": "fixture nao comprova execucao real",
    "rejected-gain": "ganho aparente recusado por perda de garantia",
    "invalid-sample": "amostra invalida ou sem identidade; repetir a medicao",
    "unknown": "UNKNOWN; nenhuma conclusao permitida",
}


def read_json(path: Path) -> Any:
    data = path.read_bytes()
    if len(data) > MAX_INPUT:
        raise ValueError(f"entrada excede o limite de leitura: {path}")
    return json.loads(data.decode("utf-8"))


def has_samples(metric: dict[str, Any]) -> bool:
    return any(metric.get(key) is not None for key in SAMPLE_KEYS)


def evaluate_metric(
    metric: dict[str, Any], measurement: dict[str, Any], baseline: dict[str, Any],
    candidate: dict[str, Any], claim: str, quality_ok: bool | None,
) -> dict[str, Any]:
    declared = metric.get("relevance")
    relevance = declared if is_number(declared) else measurement["relevance"]
    base_values = [float(value) for value in metric["baseline"]["values"]]
    cand_values = [float(value) for value in metric["candidate"]["values"]]
    aa_first = [float(value) for value in metric["aa"][0]["values"]]
    aa_second = [float(value) for value in metric["aa"][1]["values"]]
    base = summarize(base_values)
    cand = summarize(cand_values)
    noise = noise_estimate(aa_first, aa_second, relevance, base_values, cand_values)
    provenance = metric["provenance"]
    arms_consistent = provenance == baseline.get("provenance") == candidate.get("provenance")
    delta = relative_delta(base["median"], cand["median"])
    if not arms_consistent or base["median"] <= 0:
        classification = "invalid-sample"
        delta = None
    else:
        classification = classify(delta, noise["threshold"], metric["direction"])
        if claim == "real-execution" and provenance == "fixture":
            classification = "fixture-only"
    accepted = (
        classification == "improvement" and quality_ok is True
        and claim == "real-execution" and provenance == "observed" and arms_consistent
    )
    if quality_ok is False and classification == "improvement":
        classification = "rejected-gain"
        accepted = False
    return {
        "id": metric["id"],
        "source": metric["source"],
        "unit": metric["unit"],
        "direction": metric["direction"],
        "primary": metric["primary"],
        "aggregation": metric["aggregation"],
        "scenario": metric.get("scenario", "normal"),
        "hotspot": metric.get("hotspot"),
        "denominator": metric["denominator"],
        "provenance": provenance,
        "relevance": relevance,
        "baseline_reference": metric.get("baseline_reference"),
        "baseline": base,
        "candidate": cand,
        "noise": noise,
        "delta": delta,
        "delta_absolute": None if delta is None else cand["median"] - base["median"],
        "classification": classification,
        "accepted_gain": accepted,
        "disposition": DISPOSITIONS[classification],
        "claim_scope": "real-execution" if claim == "real-execution" and provenance == "observed" else "fixture",
        "samples": {
            "aa[0]": aa_first,
            "aa[1]": aa_second,
            "baseline": base_values,
            "candidate": cand_values,
        },
    }


def unknown_metric(metric: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "id": metric.get("id"), "source": metric.get("source"), "primary": metric.get("primary"),
        "denominator": metric.get("denominator"), "unit": metric.get("unit"),
        "scenario": metric.get("scenario", "normal"), "hotspot": metric.get("hotspot"),
        "classification": "unknown", "accepted_gain": False, "reason": reason,
        "disposition": DISPOSITIONS["unknown"], "baseline_reference": metric.get("baseline_reference"),
    }


def unavailable_metric(metric: dict[str, Any], reason: str) -> dict[str, Any]:
    item = unknown_metric(metric, reason)
    if metric.get("applicability") == NOT_APPLICABLE:
        item.update({
            "classification": NOT_APPLICABLE,
            "reason": "promocao pura nao integra a rota direta em main",
            "disposition": "not-applicable; sem amostra, zero ou ganho",
        })
    return item


def evaluate_meta(meta: dict[str, Any], metrics: list[dict[str, Any]]) -> dict[str, Any]:
    target = meta["target_reduction"]
    found = next((item for item in metrics if item["id"] == meta["metric"]), None)
    result = {
        "metric": meta["metric"], "target_reduction": target, "label": f"Meta de reducao de {target:.0%}",
        "observed_delta": None, "status": "unknown",
    }
    if found is None or found["classification"] == "unknown":
        result["reason"] = "metrica nao medida; projecao nao substitui observacao"
    else:
        result["observed_delta"] = found["delta"]
        if found["classification"] == "improvement" and found["accepted_gain"]:
            result["status"] = "attained" if found["delta"] <= -target else "not-attained"
        elif found["classification"] == "within-noise":
            result["status"] = "not-attained"
            result["reason"] = "variacao dentro do ruido A/A"
        elif found["classification"] == "regression":
            result["status"] = "not-attained"
            result["reason"] = "regressao material"
        else:
            result["status"] = "inconclusive"
            result["reason"] = f"classificacao {found['classification']}"
    if result["status"] != "attained":
        result["disposition"] = (
            "objetivo de eficiencia nao comprovado; registrar disposicao explicita na epica #244 "
            "e nao autorizar nova exclusao sem a governanca #112"
        )
    return result


def summarize_sources(metrics: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    summary: dict[str, dict[str, int]] = {}
    for item in metrics:
        counts = summary.setdefault(item["source"], {})
        key = item["classification"]
        counts[key] = counts.get(key, 0) + 1
        counts["total"] = counts.get("total", 0) + 1
    return summary


def evidence_errors(items: dict[str, str], root: Path | None) -> list[str]:
    """Conferir no CLI que cada evidencia declarada existe e casa com o digest."""
    errors: list[str] = []
    if root is None:
        return errors
    for label, value in items.items():
        path, _, digest = (value if isinstance(value, str) else "").partition("#sha256:")
        target = root / path
        if path.startswith("/") or ".." in PurePosixPath(path).parts:
            errors.append(f"{label}: evidencia precisa ser caminho relativo sem '..' ({path})")
        elif not target.is_file():
            errors.append(f"{label}: arquivo de evidencia ausente ({path})")
        elif target.stat().st_size > MAX_INPUT:
            errors.append(f"{label}: evidencia excede o limite de leitura ({path})")
        elif "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest() != "sha256:" + digest:
            errors.append(f"{label}: digest da evidencia nao confere ({path})")
    return errors


def read_baseline_reference(source: object, root: Path | None) -> tuple[dict[str, Any], str]:
    match = EVIDENCE.fullmatch(source) if isinstance(source, str) else None
    if match is None or root is None:
        raise ValueError("direct-main: referência exige arquivo local e SHA-256")
    relative, expected = match.group("path"), match.group("digest")
    if relative.startswith("/") or ".." in PurePosixPath(relative).parts:
        raise ValueError("direct-main: caminho de referência inválido")
    target = root / relative
    if target.is_symlink() or not target.resolve().is_relative_to(root.resolve()) or not target.is_file():
        raise ValueError("direct-main: referência não é arquivo regular confinado")
    with target.open("rb") as stream:
        raw = stream.read(16 * 1024 * 1024 + 1)
    if len(raw) > 16 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("direct-main: bytes/digest da referência divergem")
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("direct-main: referência exige objeto JSON")
    return value, "sha256:" + expected


def reference_arm_matches(identity: dict[str, Any], arm: dict[str, Any]) -> bool:
    keys = ("cohort", "repository", "subject_sha", "tree_sha", "provenance",
            "command", "workload", "route", "cache_policy", "parallelism")
    environment = identity["environment"]
    return (arm.get("status") == "declared" and all(identity.get(key) == arm.get(key) for key in keys)
            and environment["runner"] == arm.get("runner")
            and {key: environment.get(key) for key in ("os", "python", "image")} == arm.get("environment"))


def reference_metric_value(report: dict[str, Any], metric: dict[str, Any]) -> int | float:
    suite, wall = report["suite"], report["wall_comparison"]
    metric_id, denominator = metric["id"], metric["denominator"]
    if metric["source"] != "suite" or metric["unit"] != "seconds":
        raise ValueError("direct-main: fonte/unidade não corresponde à baseline serial")
    if (metric_id, denominator) == ("suite.wall_seconds", "one full pytest run"):
        value = wall.get("wall_seconds")
        if (wall.get("status") not in ("serial", "parallel-or-overlap")
                or value != report["identity"].get("wall_seconds")
                or wall.get("sum_case_seconds") != suite.get("sum_case_seconds")):
            raise ValueError("direct-main: tempo de parede diverge da identidade")
    elif (metric_id, denominator) == ("suite.sum_case_seconds", "sum of case seconds in one full pytest run"):
        value = suite.get("sum_case_seconds")
        missing = suite.get("cases_without_time")
        if not isinstance(missing, int) or isinstance(missing, bool) or missing != 0 or not positive_int(suite.get("cases")):
            raise ValueError("direct-main: soma de casos sem denominador completo")
    else:
        raise ValueError("direct-main: métrica/denominador não suportado pela referência")
    if not is_number(value) or value < 0:
        raise ValueError("direct-main: métrica da referência indisponível")
    return value


def validate_reference_receipt(record: dict[str, Any], report: dict[str, Any], digest: str) -> None:
    identity = report["identity"]
    artifact, files = record.get("artifact"), record.get("files")
    workflow = identity["workflow"]
    attempt_path = f"actions/runs/{workflow['run_id']}/attempts/{workflow['attempt']}"
    expected_source = f"gh api {attempt_path}, {attempt_path}/jobs e actions/runs/{workflow['run_id']}/artifacts"
    if record.get("source") != expected_source:
        raise ValueError("direct-main: fonte canônica do recibo de aquisição diverge")
    expected_files = {"baseline.json", "baseline.md", "junit.xml", "baseline-facts.json", "baseline-identity.json"}
    if (set(record) != {"schema_version", "source", "run_id", "attempt", "head_sha", "artifact", "files", "job_id", "route"}
            or not positive_int(record.get("schema_version")) or record["schema_version"] != 1
            or record.get("route") != "direct-main" or not positive_int(record.get("job_id"))
            or not positive_int(record.get("run_id")) or record["run_id"] != workflow["run_id"]
            or not positive_int(record.get("attempt")) or record["attempt"] != workflow["attempt"]
            or record.get("head_sha") != identity["subject_sha"]
            or not isinstance(artifact, dict) or set(artifact) != {"id", "digest", "size_in_bytes"}
            or not positive_int(artifact.get("id"))
            or not positive_int(artifact.get("size_in_bytes")) or artifact["size_in_bytes"] > 16 * 1024 * 1024 + 65536
            or not DIGEST.fullmatch(str(artifact.get("digest", "")))
            or not isinstance(files, dict) or set(files) != expected_files
            or not all(isinstance(value, str) and DIGEST.fullmatch(value) for value in files.values())
            or files["baseline.json"] != digest or files["junit.xml"] != report["binding"]["junit_sha256"]):
        raise ValueError("direct-main: recibo de aquisição diverge da referência original")


def bind_direct_reference(metric: dict[str, Any], arm: dict[str, Any], claim: str,
                          root: Path | None) -> dict[str, Any]:
    reference = metric["baseline_reference"]
    report, digest = read_baseline_reference(reference["source"], root)
    if report.get("report") != "controller-baseline" or not positive_int(report.get("schema_version")) or report["schema_version"] != 1:
        raise ValueError("direct-main: referência não é relatório baseline v1")
    identity = validate_identity(report["identity"])
    if (identity.get("route") != "direct-main" or identity.get("artifact") is not None
            or not reference_arm_matches(identity, arm) or metric["provenance"] != identity["provenance"]):
        raise ValueError("direct-main: identidade/workload da referência difere do braço")
    binding = report["binding"]
    checkout = binding["checkout"]
    if (checkout.get("status") != "verified" or checkout.get("head") != identity["subject_sha"]
            or checkout.get("tree") != identity["tree_sha"] or binding.get("facts") != "validated"
            or not DIGEST.fullmatch(str(binding.get("junit_sha256", "")))):
        raise ValueError("direct-main: referência sem vínculo material/JUnit/fatos")
    if reference_metric_value(report, metric) != reference["value"]:
        raise ValueError("direct-main: valor declarado diverge da referência")
    if identity["provenance"] == "observed":
        if set(reference) != {"source", "value", "artifact_record"}:
            raise ValueError("direct-main: referência observada exige recibo original")
        receipt, receipt_digest = read_baseline_reference(reference["artifact_record"], root)
        validate_reference_receipt(receipt, report, digest)
    else:
        if claim != "fixture-validation" or set(reference) != {"source", "value"}:
            raise ValueError("direct-main: fixture não é referência de execução real")
        receipt_digest = None
    return {"metric": metric["id"], "source_sha256": digest, "receipt_sha256": receipt_digest,
            "subject_sha": identity["subject_sha"], "tree_sha": identity["tree_sha"],
            "provenance": identity["provenance"], "scope": "reference-only-not-sample",
            "status": "source-compatible-declaration"}


def bind_direct_references(plan: dict[str, Any], arm: dict[str, Any],
                           root: Path | None, errors: list[str]) -> list[dict[str, Any]]:
    rows = []
    for metric in plan["metrics"]:
        if metric.get("baseline_reference") is None:
            continue
        try:
            rows.append(bind_direct_reference(metric, arm, plan["claim"], root))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
            errors.append(f"{metric['id']}: referência direct-main inválida ({exc})")
    return rows


def verdict_of(metrics: list[dict[str, Any]], quality_errors: list[str]) -> str:
    if quality_errors or any(item["classification"] in REJECTED for item in metrics):
        return "rejected"
    primary = [item for item in metrics if item["primary"]]
    if not primary or any(item["classification"] == "unknown" for item in primary):
        return "inconclusive"
    return "approved"


def append_unavailable(report: dict[str, Any], metric: dict[str, Any], reason: str, direct_main: bool) -> None:
    item = unavailable_metric(metric, reason) if direct_main else unknown_metric(metric, reason)
    report["metrics"].append(item)
    if item["classification"] == "unknown":
        report["unknowns"].append(metric["id"])


def comparability(baseline: dict[str, Any], candidate: dict[str, Any], pending: bool) -> dict[str, Any]:
    if pending:
        return dict.fromkeys((
            "same_repository", "same_environment", "same_command",
            "same_cache_policy", "same_parallelism", "same_cohort", "workload",
        ), "UNKNOWN")
    return {
        "same_repository": baseline.get("repository") == candidate.get("repository"),
        "same_environment": baseline.get("environment") == candidate.get("environment"),
        "same_command": baseline.get("command") == candidate.get("command"),
        "same_cache_policy": baseline.get("cache_policy") == candidate.get("cache_policy"),
        "same_parallelism": baseline.get("parallelism") == candidate.get("parallelism"),
        "same_cohort": baseline.get("cohort") == candidate.get("cohort"),
        "workload": "identical" if baseline.get("workload") == candidate.get("workload") else "differs",
    }


def direct_main_evidence_ok(
    report: dict[str, Any], promotion: dict[str, Any], root: Path | None, pending: bool,
    plan: dict[str, Any], baseline: dict[str, Any],
) -> bool:
    route_errors = evidence_errors({"promotion.evidence": promotion["evidence"]}, root)
    if root is None and report["claim"] == "real-execution" and not pending:
        route_errors.append("direct-main: evidencia de aplicabilidade exige leitura do arquivo")
    report["quality_errors"].extend(route_errors)
    references = bind_direct_references(plan, baseline, root, report["errors"])
    if references:
        report["baseline_reference_bindings"] = references
    return not report["quality_errors"] and not report["errors"]


def evaluate(plan: Any, source: str | None = None, root: Path | None = None) -> dict[str, Any]:
    report: dict[str, Any] = {
        "schema_version": 1, "issue": plan.get("issue") if isinstance(plan, dict) else None,
        "claim": plan.get("claim") if isinstance(plan, dict) else None,
        "plan": {"source": source, "sha256": "sha256:" + hashlib.sha256(
            json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest() if isinstance(plan, dict) else None},
        "verdict": "rejected", "gain_claimed": False,
        "errors": [], "quality_errors": [],
        "metrics": [], "unknowns": [], "summary_by_source": {},
        "checkpoints": [], "interventions": [],
        "limitations": plan.get("limitations", []) if isinstance(plan, dict) else [],
    }
    errors, quality_errors, context = validate_plan(plan)
    report["errors"], report["quality_errors"] = errors, quality_errors
    if errors:
        return report
    direct_main = plan.get("schema_version") == 2
    if direct_main:
        report.update({"schema_version": 2, "route": plan["route"]})
    baseline, candidate = context["baseline"], context["candidate"]
    quality, promotion = context["quality"], context["promotion"]
    pending = (
        baseline["status"] == "pending" or candidate["status"] == "pending"
        or quality["status"] == "pending" or promotion["status"] == "pending"
    )
    report["checkpoints"] = context["checkpoints"]
    report["interventions"] = context["interventions"]
    report["baseline"] = {key: baseline.get(key) for key in ("cohort", "subject_sha", "tree_sha", "status", "provenance", "runner")}
    report["candidate"] = {key: candidate.get(key) for key in ("cohort", "subject_sha", "tree_sha", "status", "provenance", "runner")}
    report["promotion"] = promotion
    if direct_main and not direct_main_evidence_ok(report, promotion, root, pending, plan, baseline):
        return report
    report["comparability"] = comparability(baseline, candidate, pending)
    report["decision"] = {
        "noise_basis": "aa", "relevance": context["measurement"].get("relevance"),
        "rounds": context["measurement"].get("rounds"),
        "cache_policy": baseline.get("cache_policy") if not pending else "UNKNOWN",
        "parallelism": baseline.get("parallelism") if not pending else "UNKNOWN",
        "rule": "material se |delta| >= max(ruido A/A, dispersao MAD escalada de todos os bracos, relevancia pre-declarada)",
        "note": "cache e paralelismo precisam ser iguais; efeito deles nao e atribuido a otimizacao; "
                "relevance da metrica pode substituir a global e o limiar efetivo aparece na tabela",
    }
    if pending:
        report["verdict"] = "inconclusive"
        report["quality"] = {"status": "pending", "reason": quality.get("reason")}
        for metric in plan.get("metrics", []):
            append_unavailable(report, metric, "material, qualidade ou promocao pendente", direct_main)
        report["summary_by_source"] = summarize_sources(report["metrics"])
        report["meta"] = evaluate_meta(plan["meta"], report["metrics"])
        return report
    quality_errors.extend(evidence_errors({
        "quality.semantic_evidence": quality.get("semantic_evidence") or "",
        "quality.junit_evidence": quality.get("junit_evidence") or "",
        "quality.control_map": quality.get("control_map") or "",
        **({} if direct_main else {"promotion.evidence": promotion.get("evidence") or ""}),
    }, root))
    report["limitations"] = report["limitations"] + [
        "digests de evidencia sao conferidos pelo CLI; a cadeia de promocao e declaracao tipada verificada pela auditoria independente"
    ]
    quality_ok = not quality_errors
    report["quality"] = {
        "status": "declared", "controls_preserved": quality.get("controls_preserved"),
        "semantic_evidence": quality.get("semantic_evidence"),
        "junit_evidence": quality.get("junit_evidence"), "control_map": quality.get("control_map"),
        "adversarial_controls": quality.get("adversarial_controls"),
        "functional_regression": quality.get("functional_regression"),
        "oracle_unchanged": quality.get("oracle_unchanged"),
        "coverage": quality.get("coverage"), "errors": quality_errors,
    }
    for metric in plan["metrics"]:
        if not has_samples(metric):
            append_unavailable(report, metric, "metrica pre-declarada sem amostra observada", direct_main)
            continue
        report["metrics"].append(evaluate_metric(metric, context["measurement"], baseline, candidate, plan["claim"], quality_ok))
    report["summary_by_source"] = summarize_sources(report["metrics"])
    report["meta"] = evaluate_meta(plan["meta"], report["metrics"])
    report["verdict"] = verdict_of(report["metrics"], quality_errors)
    report["gain_claimed"] = report["verdict"] != "rejected" and any(
        item["primary"] and item.get("accepted_gain") for item in report["metrics"]
    )
    return report


def fmt(value: Any) -> str:
    if value is None:
        return "UNKNOWN"
    if isinstance(value, float):
        return "inf" if value == float("inf") else f"{value:.6f}"
    return str(value)


def before_after(item: dict[str, Any]) -> tuple[str, str]:
    if item["classification"] == NOT_APPLICABLE:
        return "N/A", "N/A"
    if item["classification"] == "unknown":
        reference = item.get("baseline_reference") or {}
        return fmt(reference.get("value")), "UNKNOWN"
    return fmt(item["baseline"]["median"]), fmt(item["candidate"]["median"])


def _header_lines(report: dict[str, Any]) -> list[str]:
    meta = report.get("meta") or {}
    plan = report.get("plan") or {}
    return [
        f"# Benchmark A/A/B — {report.get('issue')}", "",
        f"- Veredito: **{report['verdict']}**",
        f"- Alegacao: `{report.get('claim')}`",
        f"- Ganho comprovado: {'sim' if report.get('gain_claimed') else 'nao'}",
        f"- {meta.get('label', 'Meta')}: `{meta.get('status', 'unknown')}`",
        f"- Plano: `{plan.get('source') or 'UNKNOWN'}`; digest: `{plan.get('sha256') or 'UNKNOWN'}`; script: `entregar-issue/scripts/benchmark_aa_b.py`.", "",
    ]


def _cohort_lines(report: dict[str, Any]) -> list[str]:
    lines = ["## Coortes e checkpoints", "", "| Checkpoint | Coorte | Status |", "| --- | --- | --- |"]
    for item in report.get("checkpoints") or []:
        lines.append(f"| {item.get('id')} | {item.get('cohort')} | {item.get('status')} |")
    lines.append("")
    return lines


def _comparability_lines(report: dict[str, Any]) -> list[str]:
    lines = ["## Comparabilidade", ""]
    for key, value in (report.get("comparability") or {}).items():
        lines.append(f"- `{key}`: {value}")
    return lines


def _decision_lines(report: dict[str, Any]) -> list[str]:
    decision = report.get("decision") or {}
    return [
        "", "## Regra decisoria", "",
        f"- Rodadas: {decision.get('rounds')}; ruido: {decision.get('noise_basis')}; relevancia: {decision.get('relevance')}.",
        f"- {decision.get('rule')}.",
        f"- Cache `{decision.get('cache_policy')}`; paralelismo `{decision.get('parallelism')}`; {decision.get('note')}.",
    ]


def _metric_table_lines(report: dict[str, Any]) -> list[str]:
    lines = ["", "## Metricas", "", "| Metrica | Fonte | Cenario | Primaria | Mediana A1 | Mediana A2 | Mediana B | Delta rel. | Delta abs. | Ruido A/A | Dispersao | Limiar | Classificacao | Aceito |", "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |"]
    for item in report["metrics"]:
        if item["classification"] == NOT_APPLICABLE:
            lines.append(f"| `{item['id']}` | promotion | {item.get('scenario')} | False | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | not-applicable | nao |")
            continue
        if item["classification"] == "unknown":
            lines.append(f"| `{item['id']}` | {item.get('source')} | {item.get('scenario')} | {item.get('primary')} | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |")
            continue
        noise = item["noise"]
        lines.append(
            f"| `{item['id']}` | {item['source']} | {item['scenario']} | {item['primary']} | "
            f"{fmt(item['baseline']['median'])} | {fmt(noise['arm_b']['median'])} | {fmt(item['candidate']['median'])} | "
            f"{fmt(item['delta'])} | {fmt(item.get('delta_absolute'))} | {fmt(noise['aa_delta'])} | {fmt(noise['dispersion'])} | "
            f"{fmt(noise['threshold'])} | {item['classification']} | {'sim' if item['accepted_gain'] else 'nao'} |"
        )
    return lines


def _hotspot_lines(report: dict[str, Any]) -> list[str]:
    lines = ["", "## Hotspots", ""]
    hotspots = [item for item in report["metrics"] if item.get("hotspot")]
    for item in hotspots:
        lines.append(f"- `{item['hotspot']}`: `{item['id']}` — {item['classification']}; {item['disposition']}.")
    if not hotspots:
        lines.append("- Nenhum hotspot declarado.")
    return lines


def _sample_lines(report: dict[str, Any]) -> list[str]:
    lines = ["", "## Amostras brutas", ""]
    for item in report["metrics"]:
        if item["classification"] == NOT_APPLICABLE:
            lines.append(f"- `{item['id']}`: N/A; nenhuma amostra de promocao.")
            continue
        if item["classification"] == "unknown":
            lines.append(f"- `{item['id']}`: sem amostra; referencia baseline {item.get('baseline_reference') or 'UNKNOWN'}.")
            continue
        samples = item["samples"]
        lines.append(f"- `{item['id']}`: A1={samples['aa[0]']}; A2={samples['aa[1]']}; B={samples['candidate']} (candidato).")
    return lines


def _quality_lines(report: dict[str, Any]) -> list[str]:
    quality = report.get("quality") or {}
    promotion = report.get("promotion") or {}
    lines = [
        "", "## Qualidade e preservacao semantica", "",
        f"- Status: `{quality.get('status')}`; controles preservados: {quality.get('controls_preserved')}.",
        f"- Evidencia semantica: {quality.get('semantic_evidence') or 'UNKNOWN'}; JUnit: {quality.get('junit_evidence') or 'UNKNOWN'}.",
        f"- Mapa de controles: {quality.get('control_map') or 'UNKNOWN'}; adversariais: {quality.get('adversarial_controls') or 'UNKNOWN'}.",
        f"- Cobertura: {quality.get('coverage') or 'UNKNOWN'}.",
    ]
    if quality.get("errors"):
        lines.append(f"- Falhas: {'; '.join(quality['errors'])}.")
    if promotion.get("status") == NOT_APPLICABLE:
        lines.append(f"- Promocao: N/A; motivo: {promotion.get('reason')}; evidencia: {promotion.get('evidence')}.")
        return lines
    lines.append(f"- Promocao: status `{promotion.get('status')}`; reexecucao na main: {promotion.get('main_reexecution', 'UNKNOWN')}; cadeia: {promotion.get('chain', 'UNKNOWN')}; garantia preservada: {promotion.get('guarantee_preserved', 'UNKNOWN')}.")
    return lines


def _stage_lines(report: dict[str, Any]) -> list[str]:
    lines = ["", "## Custo e tempo por etapa", "", "| Metrica | Denominador | Antes | Depois | Delta | Classificacao |", "| --- | --- | ---: | ---: | ---: | --- |"]
    for item in report["metrics"]:
        if item["source"] not in STAGES:
            continue
        before, after = before_after(item)
        delta = {"unknown": "UNKNOWN", NOT_APPLICABLE: "N/A"}.get(item["classification"])
        if delta is None:
            delta = fmt(item["delta"])
        lines.append(f"| `{item['id']}` | {item['denominator']} | {before} | {after} | {delta} | {item['classification']} |")
    lines.append("- End-to-end nao e somado a delivery/promotion; tempo humano e filas nao observaveis ficam UNKNOWN.")
    return lines


def _meta_lines(report: dict[str, Any]) -> list[str]:
    meta = report.get("meta") or {}
    lines = ["", f"## {meta.get('label', 'Meta')}", "",
             f"- Metrica: `{meta.get('metric')}`; alvo de reducao: {meta.get('target_reduction')}; delta observado: {fmt(meta.get('observed_delta'))}; status: `{meta.get('status')}`."]
    if meta.get("reason"):
        lines.append(f"- Motivo: {meta['reason']}.")
    if meta.get("disposition"):
        lines.append(f"- Disposicao: {meta['disposition']}.")
    return lines


def _attribution_lines(report: dict[str, Any]) -> list[str]:
    lines = ["", "## Atribuicao e coortes", ""]
    for item in report.get("interventions") or []:
        lines.append(f"- {item.get('id')}: checkpoint {item.get('checkpoint')}, coorte {item.get('cohort')}, atribuicao {item.get('attribution')}, sobreposicoes {item.get('overlaps') or []}; efeito combinado nao isola intervencao nem pode ser somado.")
    if not report.get("interventions"):
        lines.append("- Nenhuma intervencao declarada.")
    lines.append("- Nenhuma repeticao de auditoria e induzida apenas para gerar amostra.")
    return lines


def _summary_lines(report: dict[str, Any]) -> list[str]:
    lines = ["", "## Resumo por fonte", "", "| Fonte | Total | Ganho | Regressao | Ruido | UNKNOWN |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for source, counts in sorted((report.get("summary_by_source") or {}).items()):
        lines.append(f"| {source} | {counts.get('total', 0)} | {counts.get('improvement', 0)} | {counts.get('regression', 0)} | {counts.get('within-noise', 0)} | {counts.get('unknown', 0)} |")
    if report.get("schema_version") == 2:
        lines.append("- N/A: " + str(sum(counts.get(NOT_APPLICABLE, 0) for counts in report["summary_by_source"].values())) + " (nao e UNKNOWN nem ganho).")
    return lines


def _limit_lines(report: dict[str, Any]) -> list[str]:
    lines = ["", "## Limites", ""]
    lines += [f"- {item}" for item in report.get("limitations") or []] or ["- UNKNOWN."]
    return lines


def _error_lines(report: dict[str, Any]) -> list[str]:
    lines = ["", "## Erros e UNKNOWN", ""]
    lines += [f"- Erro: {error}" for error in report.get("errors") or []]
    lines += [f"- Qualidade: {error}" for error in report.get("quality_errors") or []]
    if report.get("unknowns"):
        lines.append(f"- UNKNOWN: {', '.join(report['unknowns'])}.")
    if not (report.get("errors") or report.get("quality_errors") or report.get("unknowns")):
        lines.append("- Nenhum.")
    return lines


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    for section in (
        _header_lines, _cohort_lines, _comparability_lines, _decision_lines, _metric_table_lines,
        _hotspot_lines, _sample_lines, _quality_lines, _stage_lines, _meta_lines,
        _attribution_lines, _summary_lines, _limit_lines, _error_lines,
    ):
        lines.extend(section(report))
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--markdown", type=Path)
    args = parser.parse_args(argv)
    try:
        plan = read_json(args.plan)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"plano invalido: {exc}", file=sys.stderr)
        return 2
    report = evaluate(plan, str(args.plan), args.plan.parent)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    if args.markdown:
        args.markdown.write_text(render_markdown(report), encoding="utf-8")
    print(f"veredito: {report['verdict']}")
    for error in report["errors"]:
        print(f"erro: {error}", file=sys.stderr)
    return {"approved": 0, "rejected": 2}.get(report["verdict"], 3)


if __name__ == "__main__":
    raise SystemExit(main())
