# Baseline de eficiência — ci-baseline-245

- Repositório: `crgasparoto-br/skill`
- Material: `61b7b97f767dd3636e3cf1fde6a36e7b1c4d8f4d` (tree `52193bb7e8cf1db1cb83c6d423208b188e655b5a`)
- Base: `develop` em `55109d288d75f10f953846369fdf18212f19a570`
- Proveniência: `observed`; runner `github-hosted`
- Comando: `python -m pytest -q --junitxml=junit.xml`
- Checkout: `verified`; JUnit `sha256:1f0365d8538cbc03b7f326368003993a891081c04714abccd4bb57419e89b005`
- Ambiente: `declared`; merge preview: `UNKNOWN`

## Custo de contexto

Control planes: 8; referências: 107; carga inicial: 166457 bytes; exceções: 7.

| Arquivo | Bytes | Limite | Uso | Exceção |
| --- | ---: | ---: | ---: | --- |
| `auditar-issue/SKILL.md` | 40009 | 40009 | 1.00 | sim |
| `corrigir-ci/SKILL.md` | 15360 | 32768 | 0.47 | sim |
| `design-interface/SKILL.md` | 6674 | 32768 | 0.20 | não |
| `documentacao-repositorio/SKILL.md` | 5082 | 32768 | 0.16 | não |
| `entregar-issue/SKILL.md` | 67071 | 67071 | 1.00 | sim |
| `fluxos-conversacionais/SKILL.md` | 5434 | 32768 | 0.17 | não |
| `higienizar-repositorio/SKILL.md` | 20523 | 32768 | 0.63 | não |
| `revisar-issue/SKILL.md` | 6304 | 32768 | 0.19 | não |
| `auditar-issue/references/acceptance-criteria-reconciliation.md` | 3099 | 17408 | 0.18 | não |
| `auditar-issue/references/adversarial-control-design.md` | 6840 | 17408 | 0.39 | não |
| `auditar-issue/references/audit-checklist.md` | 16406 | 17408 | 0.94 | não |
| `auditar-issue/references/audit-completeness-gate.md` | 6333 | 17408 | 0.36 | não |
| `auditar-issue/references/audit-escape-feedback.md` | 3675 | 17408 | 0.21 | não |
| `auditar-issue/references/blocker-harvest.md` | 5265 | 17408 | 0.30 | não |
| `auditar-issue/references/code-growth-audit.md` | 1123 | 17408 | 0.06 | não |
| `auditar-issue/references/codebase-grounding-audit.md` | 3739 | 17408 | 0.21 | não |
| `auditar-issue/references/controller-evidence-contract.md` | 1363 | 17408 | 0.08 | não |
| `auditar-issue/references/controller-mode.md` | 1260 | 17408 | 0.07 | não |
| `auditar-issue/references/delivery-contract.md` | 1621 | 17408 | 0.09 | não |
| `auditar-issue/references/delivery-saturation-preflight.md` | 1730 | 17408 | 0.10 | não |
| `auditar-issue/references/evidence-profiles-audit.md` | 1264 | 17408 | 0.07 | não |
| `auditar-issue/references/evidence-rules.md` | 13804 | 17408 | 0.79 | não |
| `auditar-issue/references/external-audit-contract.md` | 13639 | 17408 | 0.78 | não |
| `auditar-issue/references/finding-disposition-contract.md` | 2001 | 17408 | 0.11 | não |
| `auditar-issue/references/gate-preflight.md` | 5723 | 17408 | 0.33 | não |
| `auditar-issue/references/handoff-certificate-preflight.md` | 9383 | 17408 | 0.54 | não |
| `auditar-issue/references/input-parser-audit.md` | 3208 | 17408 | 0.18 | não |
| `auditar-issue/references/large-artifact-consumption.md` | 1538 | 17408 | 0.09 | não |
| `auditar-issue/references/native-github-audit-contract.md` | 5208 | 17408 | 0.30 | não |
| `auditar-issue/references/offline-git-bundle.md` | 4367 | 17408 | 0.25 | não |
| `auditar-issue/references/provider-call-and-secret-audit.md` | 2825 | 17408 | 0.16 | não |
| `auditar-issue/references/quantitative-evidence-audit.md` | 1512 | 17408 | 0.09 | não |
| `auditar-issue/references/reaudit-readiness.md` | 5122 | 17408 | 0.29 | não |
| `auditar-issue/references/report-template.md` | 18200 | 18200 | 1.00 | sim |
| `auditar-issue/references/runtime-resource-resolution.md` | 9481 | 17408 | 0.54 | não |
| `auditar-issue/references/semantic-mutation-saturation.md` | 7031 | 17408 | 0.40 | não |
| `corrigir-ci/references/ci-loop.md` | 4164 | 17408 | 0.24 | não |
| `corrigir-ci/references/handoff-recertification.md` | 1741 | 17408 | 0.10 | não |
| `design-interface/references/delivery-contract.md` | 1365 | 17408 | 0.08 | não |
| `design-interface/references/interface-standards.md` | 12289 | 17408 | 0.71 | não |
| `design-interface/references/screen-patterns.md` | 9936 | 17408 | 0.57 | não |
| `design-interface/references/visual-audit.md` | 6160 | 17408 | 0.35 | não |
| `design-interface/references/visual-direction.md` | 5542 | 17408 | 0.32 | não |
| `documentacao-repositorio/references/contradiction-scan.md` | 2347 | 17408 | 0.13 | não |
| `documentacao-repositorio/references/delivery-contract.md` | 1507 | 17408 | 0.09 | não |
| `documentacao-repositorio/references/impact-matrix.md` | 2363 | 17408 | 0.14 | não |
| `documentacao-repositorio/references/impact-record.md` | 3285 | 17408 | 0.19 | não |
| `documentacao-repositorio/references/source-completeness.md` | 1380 | 17408 | 0.08 | não |
| `entregar-issue/references/acceptance-criteria-publication.md` | 7218 | 17408 | 0.41 | não |
| `entregar-issue/references/audit-escape-closure.md` | 14343 | 17408 | 0.82 | não |
| `entregar-issue/references/audit-escape-pattern-catalog.md` | 3088 | 17408 | 0.18 | não |
| `entregar-issue/references/audit-readiness-exhaustive.md` | 2562 | 17408 | 0.15 | não |
| `entregar-issue/references/certificate-postconditions.md` | 6389 | 17408 | 0.37 | não |
| `entregar-issue/references/code-growth-gate.md` | 2248 | 17408 | 0.13 | não |
| `entregar-issue/references/codebase-grounding-gate.md` | 16039 | 17408 | 0.92 | não |
| `entregar-issue/references/composition-contract.md` | 4000 | 17408 | 0.23 | não |
| `entregar-issue/references/connector-only-handoff.md` | 7104 | 17408 | 0.41 | não |
| `entregar-issue/references/controller-adversarial-evidence.md` | 6996 | 17408 | 0.40 | não |
| `entregar-issue/references/controller-audit-contract.md` | 4303 | 17408 | 0.25 | não |
| `entregar-issue/references/controller-execution-efficiency.md` | 16370 | 17408 | 0.94 | não |
| `entregar-issue/references/controller-input-parser-controls.md` | 956 | 17408 | 0.05 | não |
| `entregar-issue/references/controller-loop-protocol.md` | 3636 | 17408 | 0.21 | não |
| `entregar-issue/references/controller-result-template.md` | 2724 | 17408 | 0.16 | não |
| `entregar-issue/references/controller-single-invocation.md` | 2307 | 17408 | 0.13 | não |
| `entregar-issue/references/controller-skill-improvement.md` | 3098 | 17408 | 0.18 | não |
| `entregar-issue/references/critical-closure-gates.md` | 9157 | 17408 | 0.53 | não |
| `entregar-issue/references/cumulative-audit-controls.md` | 3194 | 17408 | 0.18 | não |
| `entregar-issue/references/delivery-obligation-completion-gate.md` | 3210 | 17408 | 0.18 | não |
| `entregar-issue/references/delivery-target-binding.md` | 5267 | 17408 | 0.30 | não |
| `entregar-issue/references/documentation-semantic-drift-gate.md` | 3325 | 17408 | 0.19 | não |
| `entregar-issue/references/domain-delegation.md` | 1965 | 17408 | 0.11 | não |
| `entregar-issue/references/evidence-effect-scope-gate.md` | 3172 | 17408 | 0.18 | não |
| `entregar-issue/references/evidence-freshness-gate.md` | 3572 | 17408 | 0.21 | não |
| `entregar-issue/references/execution-profiles.md` | 2912 | 17408 | 0.17 | não |
| `entregar-issue/references/finalize-after-ci.md` | 2600 | 17408 | 0.15 | não |
| `entregar-issue/references/finding-completion-gate.md` | 12113 | 17408 | 0.70 | não |
| `entregar-issue/references/gate-registry.md` | 837 | 17408 | 0.05 | não |
| `entregar-issue/references/github-actions-evidence.md` | 17388 | 17408 | 1.00 | não |
| `entregar-issue/references/github-connector-write-fallback.md` | 4506 | 17408 | 0.26 | não |
| `entregar-issue/references/handoff-certificate.md` | 12931 | 17408 | 0.74 | sim |
| `entregar-issue/references/hygiene.md` | 916 | 17408 | 0.05 | não |
| `entregar-issue/references/implementation-fechamento-alto-risco.md` | 5423 | 17408 | 0.31 | não |
| `entregar-issue/references/implementation-fechamento-contrato.md` | 3798 | 17408 | 0.22 | não |
| `entregar-issue/references/implementation-fechamento-infraestrutura-runtime.md` | 2611 | 17408 | 0.15 | não |
| `entregar-issue/references/implementation-fechamento-leitura-consistencia.md` | 2675 | 17408 | 0.15 | não |
| `entregar-issue/references/implementation-provider-call-governance.md` | 2995 | 17408 | 0.17 | não |
| `entregar-issue/references/implementation-untrusted-input-contract.md` | 5018 | 17408 | 0.29 | não |
| `entregar-issue/references/implementation-workflow.md` | 10857 | 17408 | 0.62 | não |
| `entregar-issue/references/input-parser-gate.md` | 1771 | 17408 | 0.10 | não |
| `entregar-issue/references/large-artifact-transport.md` | 4126 | 17408 | 0.24 | não |
| `entregar-issue/references/learning-generalization.md` | 4344 | 17408 | 0.25 | não |
| `entregar-issue/references/native-github-audit-contract.md` | 5075 | 17408 | 0.29 | não |
| `entregar-issue/references/performance-critical-path-gate.md` | 12127 | 17408 | 0.70 | não |
| `entregar-issue/references/persistence-authorization-gates.md` | 2583 | 17408 | 0.15 | não |
| `entregar-issue/references/pr-conflict-resolution.md` | 3912 | 17408 | 0.22 | não |
| `entregar-issue/references/reference-liveness-gate.md` | 1816 | 17408 | 0.10 | não |
| `entregar-issue/references/remote-gate.md` | 4969 | 17408 | 0.29 | não |
| `entregar-issue/references/requirement-attack-matrix.md` | 17112 | 17408 | 0.98 | não |
| `entregar-issue/references/requirement-closure-gate.md` | 11506 | 17408 | 0.66 | não |
| `entregar-issue/references/result-only-pr-recovery.md` | 4454 | 17408 | 0.26 | não |
| `entregar-issue/references/risk-saturation-gate.md` | 8907 | 17408 | 0.51 | não |
| `entregar-issue/references/runtime-contract-gates.md` | 5153 | 17408 | 0.30 | não |
| `entregar-issue/references/semantic-mutation-saturation.md` | 13457 | 17408 | 0.77 | não |
| `entregar-issue/references/specification-snapshot.md` | 2563 | 17408 | 0.15 | não |
| `entregar-issue/references/structural-invariant-gate.md` | 5161 | 17408 | 0.30 | não |
| `entregar-issue/references/temporal-consistency-gate.md` | 6041 | 17408 | 0.35 | não |
| `entregar-issue/references/terminal-handoff.md` | 13631 | 17408 | 0.78 | sim |
| `entregar-issue/references/visual-gate.md` | 2155 | 17408 | 0.12 | não |
| `fluxos-conversacionais/references/delivery-contract.md` | 1471 | 17408 | 0.08 | não |
| `higienizar-repositorio/references/global-hygiene-profile.md` | 22330 | 22330 | 1.00 | sim |
| `higienizar-repositorio/references/test-lifecycle-hygiene.md` | 2211 | 17408 | 0.13 | não |
| `revisar-issue/references/delivery-contract.md` | 1409 | 17408 | 0.08 | não |
| `revisar-issue/references/github-review-governance.md` | 6527 | 17408 | 0.37 | não |
| `revisar-issue/references/invariant-taxonomy.md` | 1291 | 17408 | 0.07 | não |
| `revisar-issue/references/specification-standard.md` | 7244 | 17408 | 0.42 | não |

## Suíte

Casos: 4174 (passados 4174, falhas 0, erros 0, skips 0); soma dos casos: 335.308 s; subtestes declarados: 76; casos sem tempo: 0.
Total declarado x casos lidos: explicado por 76 subtestes declarados no recibo.

| Módulo | Casos | Segundos | Participação |
| --- | ---: | ---: | ---: |
| `tests.test_eval_harness` | 114 | 130.476 | 0.39 |
| `tests.test_semantic_mutation_saturation_gate` | 32 | 38.658 | 0.12 |
| `higienizar-repositorio.tests.test_hygiene_profile` | 224 | 36.185 | 0.11 |
| `entregar-issue.tests.test_handoff_postcondition` | 19 | 30.83 | 0.09 |
| `entregar-issue.tests.test_publish_actions_handoff` | 88 | 26.242 | 0.08 |
| `entregar-issue.tests.test_codebase_grounding` | 47 | 13.928 | 0.04 |
| `entregar-issue.tests.test_handoff_certificate_contract` | 16 | 4.192 | 0.01 |
| `entregar-issue.tests.test_canonical_rejection_terminal` | 15 | 3.745 | 0.01 |
| `entregar-issue.tests.test_bind_grounding_execution` | 27 | 3.424 | 0.01 |
| `tests.test_main_evidence_isolation` | 73 | 3.228 | 0.01 |

Tempo de parede: 339.575 s; sobrecarga 4.267 s; relação parede/soma 1.0127; estado serial.

## Orçamentos por fase

| Fase | Dono | Limite | Unidade | Consumo | Referência | Estado | Fonte |
| --- | --- | ---: | --- | ---: | ---: | --- | --- |
| context-load | entregar-issue | 262144 | bytes | 166457 | — | within | carga inicial das control planes medidas pelo relatório; teto declarado de 256 KiB |
| suite-cases | validate | 5000 | cases | 4174 | 3689 | within | teto declarado; referência histórica de 3689 casos no run 46415950120 é comparada com o consumo do material medido |
| suite-seconds | validate | 600 | seconds | 335.308 | 417.57 | within | teto declarado; referência histórica de 417,57 s de pytest no run 46415950120 é comparada com o consumo do material medido |
| flow-cycles | entregar-issue | 12 | cycles | UNKNOWN | — | UNKNOWN | ciclos por tarefa não são instrumentados pelo relatório; ausência é UNKNOWN, não zero |
| retry-attempts | entregar-issue | 6 | attempts | UNKNOWN | — | UNKNOWN | tentativas de retry não são instrumentadas; os cenários de fluxo são fixture declarada |
| observations | entregar-issue | 40 | observations | UNKNOWN | — | UNKNOWN | observações de sessão não são contadas pelo relatório |
| github-calls | validate | 200 | calls | UNKNOWN | — | UNKNOWN | chamadas à API do GitHub não são instrumentadas pelo pytest |
| materializations | entregar-issue | 600 | seconds | UNKNOWN | — | UNKNOWN | tempo de materialização de ambiente não é separado do tempo de parede |
| pr-substitution | operator | 60000 | bytes | UNKNOWN | — | UNKNOWN | substituição do corpo da PR não é cronometrada nem medida pelo relatório |
| audit | auditar-issue | 1800 | seconds | UNKNOWN | — | UNKNOWN | sessão de auditoria independente não é cronometrada pelo relatório |
| correction | entregar-issue | 1800 | seconds | UNKNOWN | — | UNKNOWN | sessão de correção não é cronometrada pelo relatório |
| review | operator | 900 | seconds | UNKNOWN | — | UNKNOWN | publicação do parecer não é cronometrada pelo relatório |

## Candidatos de custo

| Candidato | Casos | Segundos | Estado |
| --- | ---: | ---: | --- |
| eval-harness | 114 | 130.476 | measured |
| hygiene | 224 | 36.185 | measured |
| semantic-mutation-saturation | 32 | 38.658 | measured |
| handoff-postcondition | 522 | 68.433 | measured |
| codebase-grounding | 47 | 13.928 | measured |
| publisher | 2 | 0.023 | measured |

## Reconciliação das issues

| Issue | Status | Relevância | Evidência |
| ---: | --- | --- | --- |
| #112 | covered | mapeia os testes de recusa da baseline a risco e oráculo, com o resultado de execução lido do JUnit | entregar-issue/references/controller-baseline-controls.json, entregar-issue/tests/test_controller_baseline.py |
| #241 | covered | o relatório confere digest, totais e IDs do JUnit, o orçamento de contexto do pacote e a execução dos controles antes de publicar | entregar-issue/scripts/report_controller_baseline.py, entregar-issue/tests/test_controller_baseline.py, entregar-issue/references/controller-baseline-controls.json |
| #179 | not-applicable | a baseline não usa o check benchmark-path-fidelity: a identidade do material é conferida por SHA e tree do checkout, não por caminho | entregar-issue/scripts/report_controller_baseline.py, entregar-issue/tests/test_controller_baseline.py |

## Cenários de fluxo (fixture)

| Cenário | Eventos | Passos materiais | Repetição evitável | Retomada | Espera obrigatória | Limite |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| normal | 4 | 4 | 0 | 0 | 0 | 0 |
| remediation | 5 | 3 | 1 | 0 | 0 | 0 |
| recovery | 5 | 2 | 0 | 1 | 1 | 0 |
| limit | 3 | 0 | 0 | 0 | 0 | 1 |

Fixture declarada: não é observação de sessão real nem prova de economia.

## Workflows com pytest

| Workflow | Job | Passo | Tipo | JUnit | Propósito | Gate | Isolamento |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `.github/workflows/controller-baseline.yml` | `measure` | Run skill tests and measure controller baseline | indirect | sim | medição da baseline em workflow sob demanda: executa a suíte uma única vez, cronometrada, e publica JSON, Markdown, JUnit e recibos do SHA medido | False | ubuntu-latest |
| `.github/workflows/handoff-evidence.yml` | `collect` | with.test-command | direct | sim | coleta de evidência de handoff com pytest exato no HEAD via workflow reutilizável; produz o check obrigatório collect | True | UNKNOWN |
| `.github/workflows/main-native-evidence.yml` | `collect` | Run exact material tests in isolated no-network runtime | indirect | não | coletor protegido de evidência nativa da main, com pytest executado por script próprio em job sem rede (sem container declarado) | False | ubuntu-24.04 |
| `.github/workflows/main-native-evidence.yml` | `verify` | Verify authenticated exact-main evidence, without approving | indirect | não | coletor protegido de evidência nativa da main, com pytest executado por script próprio em job sem rede (sem container declarado) | False | ubuntu-24.04 |
| `.github/workflows/reusable-handoff.yml` | `workflow-level` | texto do workflow | declared | sim | workflow reutilizável que executa o comando de teste declarado no HEAD e publica JUnit de evidência | True | UNKNOWN |
| `.github/workflows/validate.yml` | `validate` | Run skill tests | direct | não | validação oficial em push e pull_request: catálogo, contratos, docs, higiene, reachability, budget, lint e suíte | True | ubuntu-latest |

Suíte MCP: `declared` (workflow cita MCP; suíte específica não é executada pelo pytest).

## Histórico declarado (não é coorte medida)

| Observação | Fonte | Material |
| --- | --- | --- |
| validate-46415950120 | https://github.com/crgasparoto-br/skill/actions/runs/46415950120 | `34cd305bec95ff6de2065aa127550796dce22906` |
| run-46339077927 | https://github.com/crgasparoto-br/skill/actions/runs/46339077927 | `40bb54dd257b8f3732b4e252e57d46875491790e` |
| run-46252397976 | https://github.com/crgasparoto-br/skill/actions/runs/46252397976 | `b37dd1b0951b3c698c4cdd6d397d06c0539b8604` |
| pr-234-junit-15375211195 | https://github.com/crgasparoto-br/skill/actions/runs/46411288673/artifacts/15375211195 | `0d5cde421834c14e19a49ce7663b9933e0dc926f` |
| snapshot-2026-11-30 | https://github.com/crgasparoto-br/skill/compare/main...develop | `UNKNOWN` |

## Registro G0 (#119)

Status: `observed`.

Workflows: 15; disparo manual: ['.github/workflows/controller-baseline.yml', '.github/workflows/dependency-audit.yml', '.github/workflows/github-audit-mcp-lock.yml', '.github/workflows/github-audit-mcp.yml']; checks obrigatórios: 2; runs observados: 7; reexecuções: UNKNOWN: cobertura limitada aos runs observados; nenhum declara attempt > 1, o que não prova ausência de reexecução no histórico; segundos de jobs: 3076.0.

## UNKNOWN

- `budget-source-divergent:suite-cases:485`
- `budget-source-divergent:suite-seconds:-82.262`
- `budget-unknown:audit`
- `budget-unknown:correction`
- `budget-unknown:flow-cycles`
- `budget-unknown:github-calls`
- `budget-unknown:materializations`
- `budget-unknown:observations`
- `budget-unknown:pr-substitution`
- `budget-unknown:retry-attempts`
- `budget-unknown:review`
- `flow-identity: fixture de modelo sem SHA do material`
- `flow-observation: cenários são fixture, não sessão real`
- `merge-preview: merge preview não declarado; HEAD e merge SHA não são equivalentes por presunção`
