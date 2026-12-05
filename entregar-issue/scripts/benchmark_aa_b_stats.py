#!/usr/bin/env python3
"""Estatistica robusta e regra decisoria do benchmark A/A/B (#248).

O modulo concentra apenas a matematica que precisa ser rederivada pela auditoria:
resumo robusto (mediana e desvio absoluto mediano), ruido A/A, limiar de
materialidade e classificacao. O limiar e conservador: alem do ruido A/A, entram
a dispersao de todos os bracos (escalada para equivalente normal) e a relevancia
pre-declarada. Nao le arquivos nem conhece o schema do plano.
"""
from __future__ import annotations

import math
import statistics
from typing import Any

DIRECTIONS = ("lower-is-better", "higher-is-better", "informational")
EPSILON = 1e-12
MAD_SCALE = 1.4826


def is_number(value: Any) -> bool:
    """Aceitar somente numero finito nao negativo; booleano nao e amostra."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def median(values: list[float]) -> float:
    return float(statistics.median(values))


def mad(values: list[float]) -> float:
    center = median(values)
    return float(statistics.median([abs(value - center) for value in values]))


def summarize(values: list[float]) -> dict[str, Any]:
    """Resumo robusto: a media nao entra porque um outlier nao pode virar ganho."""
    center = median(values)
    deviation = mad(values)
    return {
        "samples": len(values),
        "median": center,
        "mad": deviation,
        "relative_mad": (deviation * MAD_SCALE) / abs(center) if abs(center) > EPSILON else 0.0,
        "min": float(min(values)),
        "max": float(max(values)),
    }


def sequence_errors(sequence: Any, rounds: int, min_rounds: int) -> list[str]:
    """Exigir rodadas A/A/B intercaladas e rotacionadas, nao blocos A depois B."""
    errors: list[str] = []
    if not isinstance(rounds, int) or isinstance(rounds, bool) or rounds < min_rounds:
        return ["measurement.rounds precisa ser inteiro >= min_rounds"]
    if not isinstance(sequence, list) or len(sequence) != 3 * rounds:
        return [f"measurement.sequence precisa ter {3 * rounds} posicoes para {rounds} rodadas"]
    if any(value not in ("A", "B") for value in sequence):
        errors.append("measurement.sequence aceita apenas A ou B")
        return errors
    positions: list[int] = []
    for index in range(rounds):
        block = sequence[3 * index:3 * index + 3]
        if sorted(block) != ["A", "A", "B"]:
            errors.append(f"rodada {index + 1} precisa de duas medicoes A e uma B")
            continue
        positions.append(block.index("B"))
    if rounds >= 3 and set(positions) != {0, 1, 2}:
        errors.append("a posicao de B precisa rotacionar entre 0, 1 e 2 nas rodadas")
    return errors


def relative_delta(baseline: float, candidate: float) -> float:
    if abs(baseline) <= EPSILON:
        return 0.0 if abs(candidate) <= EPSILON else math.copysign(math.inf, candidate)
    return (candidate - baseline) / abs(baseline)


def noise_estimate(
    aa_a: list[float], aa_b: list[float], relevance: float,
    baseline: list[float] | None = None, candidate: list[float] | None = None,
) -> dict[str, Any]:
    """Ruido A/A observado e dispersao de todos os bracos; o limiar e o maior valor."""
    first = summarize(aa_a)
    second = summarize(aa_b)
    denominator = max(abs(first["median"]), abs(second["median"]), EPSILON)
    aa_delta = abs(first["median"] - second["median"]) / denominator
    dispersions = [first["relative_mad"], second["relative_mad"]]
    for values in (baseline, candidate):
        if values:
            dispersions.append(summarize(values)["relative_mad"])
    dispersion = max(dispersions)
    threshold = max(aa_delta, dispersion, relevance)
    return {
        "arm_a": first,
        "arm_b": second,
        "aa_delta": aa_delta,
        "dispersion": dispersion,
        "relevance": relevance,
        "threshold": threshold,
    }


def classify(delta: float, threshold: float, direction: str) -> str:
    if direction not in DIRECTIONS:
        raise ValueError(f"direcao desconhecida: {direction!r}")
    if direction == "informational":
        return "reported"
    if direction == "lower-is-better":
        if delta <= -threshold:
            return "improvement"
        if delta >= threshold:
            return "regression"
        return "within-noise"
    if delta >= threshold:
        return "improvement"
    if delta <= -threshold:
        return "regression"
    return "within-noise"
