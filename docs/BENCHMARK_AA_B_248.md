# Benchmark A/A/B — #248

- Veredito: **inconclusive**
- Alegacao: `real-execution`
- Ganho comprovado: nao
- Meta de reducao de 30%: `unknown`
- Plano: `entregar-issue/references/benchmark-aa-b-plan.json`; digest: `sha256:97ea5238de839fd6f2f2f8580ec2d3425ce75e094e6a1c0706187029310fb409`; script: `entregar-issue/scripts/benchmark_aa_b.py`.

## Coortes e checkpoints

| Checkpoint | Coorte | Status |
| --- | --- | --- |
| #245/G0 | g0-pre-migration | read-only |
| #245/engineering-baseline | ci-baseline-245 | measured |
| #246 | post-246 | pending |
| #247 | post-247 | pending |
| G5 | post-g5 | pending |
| main-promotion | main-promotion | pending |

## Comparabilidade

- `same_repository`: UNKNOWN
- `same_environment`: UNKNOWN
- `same_command`: UNKNOWN
- `same_cache_policy`: UNKNOWN
- `same_parallelism`: UNKNOWN
- `same_cohort`: UNKNOWN
- `workload`: UNKNOWN

## Regra decisoria

- Rodadas: 6; ruido: aa; relevancia: 0.05.
- material se |delta| >= max(ruido A/A, dispersao MAD escalada de todos os bracos, relevancia pre-declarada).
- Cache `UNKNOWN`; paralelismo `UNKNOWN`; cache e paralelismo precisam ser iguais; efeito deles nao e atribuido a otimizacao; relevance da metrica pode substituir a global e o limiar efetivo aparece na tabela.

## Metricas

| Metrica | Fonte | Cenario | Primaria | Mediana A1 | Mediana A2 | Mediana B | Delta rel. | Delta abs. | Ruido A/A | Dispersao | Limiar | Classificacao | Aceito |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| `suite.wall_seconds` | suite | normal | True | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `suite.sum_case_seconds` | suite | normal | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `suite.cases` | suite | normal | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `suite.skipped` | suite | normal | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `context.initial_load_bytes` | context | normal | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `quality.control_overhead_seconds` | quality | normal | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `context.repeated_commands` | context | normal | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `workflow.accumulated_minutes` | workflow | normal | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `workflow.reexecutions` | workflow | normal | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `workflow.transient_error.seconds` | workflow | transient-error | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `workflow.uncertain_write.seconds` | workflow | uncertain-write | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `workflow.resume.seconds` | workflow | resume | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `workflow.limit_reached.seconds` | workflow | limit-reached | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `workflow.redundant_calls` | workflow | normal | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `hotspot.tests.test_eval_harness.seconds` | suite | normal | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `delivery.seconds` | delivery | normal | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `promotion.seconds` | promotion | normal | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |
| `end_to_end.seconds` | end-to-end | normal | False | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | unknown | nao |

## Hotspots

- `tests.test_eval_harness`: `hotspot.tests.test_eval_harness.seconds` — unknown; UNKNOWN; nenhuma conclusao permitida.

## Amostras brutas

- `suite.wall_seconds`: sem amostra; referencia baseline {'value': 375.675, 'source': 'baseline.json#identity.wall_seconds'}.
- `suite.sum_case_seconds`: sem amostra; referencia baseline {'value': 369.427, 'source': 'baseline.json#suite.sum_case_seconds'}.
- `suite.cases`: sem amostra; referencia baseline {'value': 4194, 'source': 'baseline.json#suite.cases'}.
- `suite.skipped`: sem amostra; referencia baseline {'value': 0, 'source': 'baseline.json#suite.counts.skipped'}.
- `context.initial_load_bytes`: sem amostra; referencia baseline {'value': 166457, 'source': 'baseline.json#context_cost.initial_load_bytes'}.
- `quality.control_overhead_seconds`: sem amostra; referencia baseline UNKNOWN.
- `context.repeated_commands`: sem amostra; referencia baseline UNKNOWN.
- `workflow.accumulated_minutes`: sem amostra; referencia baseline UNKNOWN.
- `workflow.reexecutions`: sem amostra; referencia baseline UNKNOWN.
- `workflow.transient_error.seconds`: sem amostra; referencia baseline UNKNOWN.
- `workflow.uncertain_write.seconds`: sem amostra; referencia baseline UNKNOWN.
- `workflow.resume.seconds`: sem amostra; referencia baseline UNKNOWN.
- `workflow.limit_reached.seconds`: sem amostra; referencia baseline UNKNOWN.
- `workflow.redundant_calls`: sem amostra; referencia baseline UNKNOWN.
- `hotspot.tests.test_eval_harness.seconds`: sem amostra; referencia baseline {'value': 57.135, 'source': 'baseline.json#suite.hotspots[0].seconds'}.
- `delivery.seconds`: sem amostra; referencia baseline UNKNOWN.
- `promotion.seconds`: sem amostra; referencia baseline UNKNOWN.
- `end_to_end.seconds`: sem amostra; referencia baseline UNKNOWN.

## Qualidade e preservacao semantica

- Status: `pending`; controles preservados: None.
- Evidencia semantica: UNKNOWN; JUnit: UNKNOWN.
- Mapa de controles: UNKNOWN; adversariais: UNKNOWN.
- Cobertura: UNKNOWN.
- Promocao: status `pending`; reexecucao na main: UNKNOWN; cadeia: UNKNOWN; garantia preservada: UNKNOWN.

## Custo e tempo por etapa

| Metrica | Denominador | Antes | Depois | Delta | Classificacao |
| --- | --- | ---: | ---: | ---: | --- |
| `delivery.seconds` | one pull request from open to merge in develop | UNKNOWN | UNKNOWN | UNKNOWN | unknown |
| `promotion.seconds` | one develop-to-main promotion | UNKNOWN | UNKNOWN | UNKNOWN | unknown |
| `end_to_end.seconds` | one issue from branch to main publication | UNKNOWN | UNKNOWN | UNKNOWN | unknown |
- End-to-end nao e somado a delivery/promotion; tempo humano e filas nao observaveis ficam UNKNOWN.

## Meta de reducao de 30%

- Metrica: `suite.wall_seconds`; alvo de reducao: 0.3; delta observado: UNKNOWN; status: `unknown`.
- Motivo: metrica nao medida; projecao nao substitui observacao.
- Disposicao: objetivo de eficiencia nao comprovado; registrar disposicao explicita na epica #244 e nao autorizar nova exclusao sem a governanca #112.

## Atribuicao e coortes

- #246: checkpoint #246, coorte post-246, atribuicao combined, sobreposicoes ['#247']; efeito combinado nao isola intervencao nem pode ser somado.
- #247: checkpoint #247, coorte post-247, atribuicao combined, sobreposicoes ['#246']; efeito combinado nao isola intervencao nem pode ser somado.
- G5: checkpoint G5, coorte post-g5, atribuicao combined, sobreposicoes ['#246', '#247']; efeito combinado nao isola intervencao nem pode ser somado.
- Nenhuma repeticao de auditoria e induzida apenas para gerar amostra.

## Resumo por fonte

| Fonte | Total | Ganho | Regressao | Ruido | UNKNOWN |
| --- | ---: | ---: | ---: | ---: | ---: |
| context | 2 | 0 | 0 | 0 | 2 |
| delivery | 1 | 0 | 0 | 0 | 1 |
| end-to-end | 1 | 0 | 0 | 0 | 1 |
| promotion | 1 | 0 | 0 | 0 | 1 |
| quality | 1 | 0 | 0 | 0 | 1 |
| suite | 5 | 0 | 0 | 0 | 5 |
| workflow | 7 | 0 | 0 | 0 | 7 |

## Limites

- tempo humano e filas de operador nao sao observaveis no GitHub Actions
- historico anterior a #245 nao e reconstruido; G0 permanece somente leitura
- projecao de 30% nao substitui resultado observado
- cache e paralelismo declarados nao sao registrados na baseline #245; a comparabilidade desses campos permanece UNKNOWN ate a reexecucao #247

## Erros e UNKNOWN

- UNKNOWN: suite.wall_seconds, suite.sum_case_seconds, suite.cases, suite.skipped, context.initial_load_bytes, quality.control_overhead_seconds, context.repeated_commands, workflow.accumulated_minutes, workflow.reexecutions, workflow.transient_error.seconds, workflow.uncertain_write.seconds, workflow.resume.seconds, workflow.limit_reached.seconds, workflow.redundant_calls, hotspot.tests.test_eval_harness.seconds, delivery.seconds, promotion.seconds, end_to_end.seconds.
