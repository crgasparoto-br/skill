---
name: entregar-issue
description: "Conduzir a entrega ponta a ponta de issues em repositorios de software com um unico controlador, plano e estado: revisar readiness quando necessario,
  implementar codigo/testes/schemas/configuracao/documentacao, validar durante a edicao, aplicar higiene limitada ao diff, acionar especialidades condicionais,
  executar gates finais, congelar o candidato, acompanhar CI ate estado terminal por delegacao automatica a corrigir-ci, remediar falhas sem novo prompt
  e preparar auditoria independente. Usar quando o usuario informar uma issue, PR, branch ou pedir 'implementar pendências' (com ou sem 'todas'), incluindo
  pendências provenientes de auditoria, instruções da issue, checklist, critérios de aceite ou revisão. Exigir fechamento integral verificável na mesma execução,
  sem encerrar após commits parciais ou CI iniciada. Nunca fazer merge nem declarar auditoria independente no mesmo contexto."
---

# Entregar Issue

## Objetivo

Produzir o menor candidato completo, rastreavel e localmente verde para uma issue, possuindo ciclo, identidade, contrato, plano, implementacao, validacoes, higiene limitada, gates, freeze, remediacao e handoff, sem delegar etapas internas a Skills que recriem estado.

Concluir em **uma unica invocacao de nivel superior**, salvo impedimento real: CI `pending-no-run`, `queued`, `waiting` ou `in_progress` nunca e motivo para devolver o controle ao usuario, porque a propriedade temporaria passa a `corrigir-ci` ate o terminal.

Verificacao no mesmo contexto e interna; somente `auditar-issue` em contexto separado libera aprovacao operacional. A vista de `references/stage-context.md` orienta, nao concede autoridade nem dispensa fonte obrigatoria.

## Fechamento integral obrigatorio de pendencias

"Implementar pendências", "implementar todas as pendências", "corrigir tudo" e equivalentes exigem executar **todos** os itens acionaveis da issue, criterios de aceite, revisao/auditoria, comentarios e CI; nao selecionar apenas itens faceis, nao encerrar com P1 aberto e nao substituir correcoes por documentacao das pendencias.

Aplicar `references/finding-completion-gate.md` antes da primeira edicao e antes de declarar resultado, com um unico ledger por finding (ID, evidencia, escopo, criterio, estado, bloqueio, dependencias), P0/P1 primeiro. Declarar entrega integral so sem pendencias acionaveis nao validadas, com total, concluidas, bloqueadas e prova por ID; bloqueio externo registra motivo e desbloqueio na PR.

Anti-padroes proibidos: corrigir so itens simples; corpus rotulado sem fonte como certificado; documentacao como pendencia de implementacao; devolver por CI pendente; concluir com P1 aberto.

## Modelo arquitetural

```text
entregar-issue
  -> revisar-issue                 somente se readiness falhar materialmente
  -> design-interface (guidance)   antes da primeira edicao de recorte visual
  -> gate de conflitos da PR       antes da primeira escrita e antes do freeze/CI
  -> implementacao interna         sempre que houver work item executavel
  -> documentacao interna por delta para alteracoes pequenas
  -> documentacao-repositorio      somente para impacto documental amplo
  -> design-interface (verify)     apos o diff visual e antes do freeze
  -> fluxos-conversacionais        somente para continuidade assincrona material
  -> gate adversarial interno
  -> corrigir-ci (CI subroutine)   apos publicacao do candidato, ate CI material terminal
  -> finalize-after-ci              retoma no controlador superior; nunca reentra em corrigir-ci por callback
  -> post-write-refreeze           somente se o SHA material mudou durante a subrotina
  -> selecionar audit transport    certified-handoff | native-github-audit
  -> result-only + handoff          somente em certified-handoff
  -> native audit-ready             somente em native-github-audit
  -> handoff/encaminhamento para auditar-issue independente
```

Usar uma unica camada de controle. Este modelo e a lista completa de delegacoes: nunca invocar skill que nao apareca nele nem presumir que uma skill externa exista; etapa sem skill listada e executada internamente ou bloqueada como impedimento real.

## Carregamento progressivo

Ler sempre: `references/controller-execution-efficiency.md`, `references/finding-completion-gate.md`, `references/composition-contract.md`, `references/implementation-workflow.md`, `references/delivery-target-binding.md` e `references/controller-invariants.md`.

Ler somente quando aplicavel:

- transicao, recorrencia ou decisao: `references/controller-loop-protocol.md`; risco e perfil: `references/execution-profiles.md`; etapa corrente, retomada, preflight de capacidades, retry, reconciliacao pos-escrita ou diagnostico: `references/stage-context.md` e `references/preflight-recovery.md`;
- autorizacao ou persistencia: `references/persistence-authorization-gates.md`; resolvedor, executor, retry/fallback, adapter ou provider em runtime: `references/runtime-contract-gates.md`;
- impacto visual: `references/visual-gate.md`; input parser: `references/input-parser-gate.md` e `references/controller-input-parser-controls.md`; entrada nao confiavel: `references/implementation-untrusted-input-contract.md`; chamada a provider: `references/implementation-provider-call-governance.md`;
- PR, publicacao, CI ou coleta remota: `references/remote-gate.md`, `references/pr-conflict-resolution.md`, `contracts/ci-ownership.json`, `contracts/github-actions-policy.md`, `references/finalize-after-ci.md`, `references/native-github-audit-contract.md`, `references/remote-ci-handoff.md` e, com `audit_transport=certified-handoff`, `references/terminal-handoff.md`;
- correcao de handoff `result-only` ou decisao sobre PR substituta: `references/result-only-pr-recovery.md`; remediacao de findings: `references/remediation-loop.md`;
- auditoria interna: `references/controller-audit-contract.md` e `references/controller-single-invocation.md`; controle negativo: `references/controller-adversarial-evidence.md`;
- codigo ou testes tocados: `references/codebase-grounding-gate.md`; codigo novo ou ampliado: `references/code-growth-gate.md`; matriz requisito -> ataque: `references/requirement-attack-matrix.md`; parsers/gates: `references/semantic-mutation-saturation.md`, executando `semantic-mutation-saturation` com pairwise e SHA exato antes do handoff;
- referencias persistidas entre etapas: `references/reference-liveness-gate.md`; saturacao e readiness: `references/risk-saturation-gate.md` e `references/audit-readiness-exhaustive.md`; controles herdados: `references/cumulative-audit-controls.md`; evidencia/revisao/aprovacao que restrinja efeitos, operacoes ou recursos posteriores: `references/evidence-effect-scope-gate.md`;
- requisito estrutural, caminho canonico, precedencia, dependencia proibida, fonte unica ou compatibilidade semantica: `references/structural-invariant-gate.md`; requisito ou controle quantitativo, benchmark, percentil, throughput, cardinalidade, custo ou medicao exact-SHA: `references/evidence-freshness-gate.md`;
- latencia, metricas por etapa, caminho critico, operacao nao essencial, lazy loading ou reducao de I/O: `references/performance-critical-path-gate.md`; calculo, relatorio, projecao ou destino dependente de periodo/data/futuro: `references/temporal-consistency-gate.md`;
- deriva semantica documental: `references/documentation-semantic-drift-gate.md`; melhoria de Skill: `references/controller-skill-improvement.md`; generalizacao apos rejeicao: `references/learning-generalization.md`; finding independente contra candidato antes aprovado internamente: `references/audit-escape-closure.md`; catalogo reutilizavel de escapes: `references/audit-escape-pattern-catalog.md`;
- certificado de handoff: `references/handoff-certificate.md`; runtime `connector-only` ou certificado ausente/stale: `references/connector-only-handoff.md`; checkout local indisponivel com escrita GitHub por conector: `references/github-connector-write-fallback.md`; artefato grande ou publicacao por blobs: `references/large-artifact-transport.md`;
- GH Actions: `references/github-actions-evidence.md`, `scripts/prepare_actions_handoff.py`, `scripts/build_test_candidate_index.py`, `scripts/produce_actions_handoff_evidence.py`, `scripts/require_actions_handoff_certificate.py`, `scripts/publish_actions_handoff.py`;
- registry/ativacao de gates: `contracts/gate-registry.json` e `references/gate-registry.md`; reconciliacao de criterios de aceite: `references/acceptance-criteria-publication.md` e `scripts/reconcile_issue_acceptance_criteria.py`; compactacao: `references/context-equivalence.md` e `references/context-measurements.json`; resposta final: `references/controller-result-template.md`.

Nao carregar referencias condicionais por antecipacao.

## Autoridade e invariantes

As invariantes abaixo sao normativas; o procedimento detalhado de cada uma, com condicoes de bloqueio e evidencias, esta em `references/controller-invariants.md`, carregado antes de publicar, remediar, recuperar ou fechar handoff.

1. Autoridade unica: identidade, `controller_cycle`, plano, estado, work items, freeze, findings e decisao pertencem a este controlador; o plano e calculado uma vez por inputs materiais e o `produced_diff` nao reabre a implementacao.
2. Um `write_owner` por caminho; Skills condicionais nao recriam plano/estado; nunca enfraquecer requisito, risco, gate, severidade ou cobertura para concluir.
3. Cada requisito comportamental fecha com evidencia positiva, controle negativo discriminante e regressao no nivel do `evidence_profile`, com `obligation_control_map` e `test_coverage_contract` completos e nenhum gate terminal `pending` em `requirement-closure.json`.
4. Checks focados durante ajustes; a suite completa roda uma vez no gate final agregado do material head.
5. GitHub Actions em `delivery-snapshot` cobre so a primeira observacao do material SHA; depois, `corrigir-ci` e o unico owner ate o terminal, sem polling, rerun, dispatch ou devolucao ao usuario, e devolve envelope v2 com `return_control_to=entregar-issue` e `next_phase=finalize-after-ci`.
6. Em `finalize-after-ci`, novo material ativa `material_dirty_since_freeze` e exige `post-write-refreeze`; SHA identico reutiliza gates e freeze.
7. PR `dirty` ou merge probe conflitado e escrita material a resolver na mesma PR; `blocked`, `behind` e `unstable` nao sao conflitos.
8. Verificacao no mesmo contexto nunca e independente: `internal-adversarial-gate` produz no maximo `INTERNALLY_APPROVED`.
9. Escrita material apos freeze invalida certificado e evidencias exact-head; somente o `result-only-child` allowlisted preserva a identidade material.
10. `recovery_scope` e `requires_refreeze` da auditoria sao **piso de recuperacao**; `handoff-stale` nunca rebaixa o piso e prevalece o escopo mais conservador.
11. Em `certified-handoff`, nenhum retorno apto a auditoria independente ocorre sem `handoff-ready.json` e `validate_terminal_handoff.py` favoravel com `published_handoff_head_sha` e `current_head_sha` de nova leitura remota; em `native-github-audit`, vale a barreira GitHub-native exact-SHA sem `.audit/entregar-issue`.
12. Preservar a PR original; force-update so entre filhos `result-only` irmaos do mesmo material; PR substituta com `replacement_pr_budget=1` e sem segunda substituta automatica.
13. Localizacoes `arquivo:linha[-linha]` sao revalidadas no SHA material antes do freeze/handoff; zero ancoras obrigatorias, linha invalida ou basename ambiguo bloqueiam. Evidencia quantitativa fecha requisito apenas com `subject_sha == material_head_sha` e `freshness_policy=exact-material-head`; medicao stale e reexecutada.
14. Gates especializados ficam no registry; novo invariant usa risk family/gate existente.
15. Toda rejeicao independente possui `rejection_id` estavel, entra em `audit-escape-closure.json` e produz `learning-closure.json`; nenhuma regra permanente pode depender de issue, PR, branch, SHA ou path concreto.
16. Reuso de `.audit/entregar-issue` exige vinculo com o alvo atual; `inherited-base-artifact`, `foreign-target`, `partial-current-target` e `unbound-or-invalid` implicam `reuse_allowed=false` e reconstrucao.
17. Sem merge, fechamento, producao, dados, segredos ou credenciais sem autorizacao explicita; comentario append-only de criterios confirmado por nova leitura nao concede aprovacao, merge, fechamento ou release.
18. Nova tela, pagina, rota navegavel, dashboard ou composicao visual operada pelo usuario e impacto visual material, com `design-interface` em `guidance` antes da edicao e `internal-verification` depois da implementacao.
19. Preflight de capacidade, retry, reconciliacao de escrita incerta e diagnostico seguem `references/preflight-recovery.md` e `references/stage-context.md`; nao existe novo controlador, segundo ledger, servico de longa duracao ou chamada de IA externa.

## Estado e contratos

Em `certified-handoff`, manter em `.audit/entregar-issue/` os artefatos listados em `references/composition-contract.md` (identidade, especificacao, fechamento, risco, plano, documentacao, evidencia, saturacao, controles herdados, escapes, aprendizado, `handoff-ready.json`, atestacoes, freeze, historico e handoff). Em `native-github-audit`, manter estado equivalente apenas no runtime/workspace efemero e nas evidencias GitHub-native; nao criar nem publicar `.audit/entregar-issue/` no repositorio.

Artefatos JSON canonicos podem ser `plain-json` ou `base64-shards-v1`; o conteudo logico e a autoridade e todos os leitores usam `scripts/audit_artifact_io.py`, sem reduzir cobertura para caber no transporte.

Inicializar contexto uma vez por `scripts/controller_cli.py init-context`, que registra `artifact_reuse`; `refresh-context` atualiza identidade, fontes, baseline, workflows e metricas contra `repository/base_ref/branch/PR` atuais, exigindo `artifact_reuse.status=current-target` (ou equivalente via `delivery_target_binding.py` em `connector-only`).

Registrar `planning_runs`, `subskill_calls`, `focused_checks`, `full_suites`, `remote_collections`, `material_commits`, `handoff_commits` e reuso; timestamps e telemetria nao invalidam etapas. KPIs com `scripts/report_controller_efficiency.py`; usar `controller_mode=delivery-single-invocation`.

## Fluxo deterministico

Cada etapa abaixo e uma acao do controlador; o detalhe normativo (condicoes, evidencias e bloqueios) esta na referencia indicada e em `references/stage-context.md`. Entrada invalida, identidade divergente ou precondicao falha bloqueiam a etapa, sem avancar nem perguntar o que ja esta documentado.

### 0. Preflight unico (`references/preflight-recovery.md`, `references/delivery-target-binding.md`)

1. Resolver repositorio, issue, branch, PR, base, instrucoes locais e permissoes; essa resolucao, nunca os `.audit` herdados, define o alvo.
2. Rodar `scripts/runtime_resource_preflight.py` antes de qualquer script; `FAIL` (script ausente) bloqueia.
3. Classificar uma unica vez a capacidade como `local-git`, `connector-only` ou `artifact-bundle`, nao repetir clone, instalacao ou tentativa equivalente sem evidencia nova, e executar o preflight de capacidades por etapa com PASS/FAIL/SKIP/UNKNOWN, evidencia, impacto e fallback.
4. Sem checkout, seguir pelo conector de leitura e escrita (`references/github-connector-write-fallback.md`); falta de Prettier/Chrome local nao atesta teste verde.
5. Aplicar `artifact_reuse`: `inherited-base-artifact`, `foreign-target`, `partial-current-target` ou `unbound-or-invalid` implicam `reuse_allowed=false` e reconstrucao, sem apagar historico.
6. Criar contexto, manifesto, baseline, ledger e inventario de workflows uma unica vez; capturar `work_item_start_sha` antes da primeira escrita material; manter `issue_number` separado de `pull_request_number`.
7. Com PR aberta, executar o primeiro `conflict_gate` antes da primeira escrita; conflito real e resolvido na mesma PR.
8. Nao perguntar informacao ja disponivel na conversa, repositorio, issue ou auditoria imediatamente anterior.

### 1. Readiness e contrato (`references/specification-snapshot.md`, `references/activation-triggers.md`)

1. Derivar requisitos testaveis, criterios, caminhos e riscos, separando comportamento de invariantes estruturais (`must_not`, `must_reuse`, `must_be_single_source`, `must_not_depend_on`, `precedence_invariants`, `forbidden_implementation`).
2. Separar requisitos, premissas comprovadas, decisoes delegaveis e decisoes materiais abertas (`references/audit-readiness-exhaustive.md`); localizar respostas nas fontes e invocar `revisar-issue` so quando faltar decisao material.
3. Construir snapshot e fechamento uma vez com `scripts/build_specification_snapshot.py` e `scripts/init_requirement_closure.py`.
4. Fechar `requirement-closure.json` com prova esperada por requisito antes de editar, preservando `source_id`, `source_sha256`, `source_line`, `source_text` e `flags`.
5. Formular por requisito material uma `plausible_wrong_implementation` e derivar familia de ataque e `risk_surfaces` acessiveis.
6. Inicializar `requirement-attack-matrix.json` e ativar `audit-escape-pattern-catalog.json` com `required_attack_dimensions` como piso; rederivar familias e superficies de `source_texts` (idempotency, `authorization:session-target-binding`, `public-boundary:request-target-override`, `tenant-isolation:tenant-scope-isolation`, `structural-contract:canonical-source-consistency`, `structural-contract:specified-test-matrix`, `structural-contract:semantic-identity-propagation`, `structural-contract:relational-semantic-integrity`).
7. Ativar `reference-liveness` para `continua valido/acessivel`, `revalidar`, `apos aprovacao` ou `no momento de release/execucao`; gate temporal para `futuro`, `passado`, `semana`, `periodo`, `vigencia` ou data de destino; `temporal-consistency:reporting-availability-window`/`TEMP-COVERAGE-001` para cobertura, `availableFrom/availableTo`, `complete|partial` ou retencao.
8. Ativar `references/performance-critical-path-gate.md` para latencia, percentis, `*_ms`, instrumentacao, benchmark ou caminho critico, com `stage-attribution-completeness`, `critical-path-necessity` e `benchmark-path-fidelity`; metrica exige `evidence-provenance.json` exact-material-head.
9. Ativar `references/evidence-effect-scope-gate.md` e `authorization:evidence-effect-scope` quando operacao, recurso ou mutacao depender de evidencia, escopo revisado ou decisao anterior, incluindo branches emergenciais/override.
10. Ativar `references/documentation-semantic-drift-gate.md` quando a mudanca alterar regra normativa de autorizacao, permissao, default, provisionamento, disponibilidade, rota, estado ou comportamento automatico.

### 2. Plano unico

Calcular o plano uma vez com `scripts/plan_execution.py` a partir de contexto, requisitos, caminhos, plano anterior e work items; o formato e `schemas/execution-plan.schema.json`.

O plano separa fingerprints de fontes, baseline, workflows, politica, permissoes e identidade; detecta impacto visual pelo contrato **e** caminhos planejados (duas chamadas de `design-interface`); mantem `implementation_scope` separado de `produced_diff`; atribui `write_owner` unico; produz `run`, `reuse-candidate`, `not-applicable` ou `conditional`; inclui `work_item_fingerprint` em remediacao. O diff atualiza evidencia e gates descendentes sem transformar a implementacao em `run`.

Derivar o contexto da etapa com `scripts/stage_runtime.py derive-context` conforme `references/stage-context.md`; plano, fingerprint, politica ou identidade divergentes bloqueiam a retomada.

### 3. Implementar internamente (`references/implementation-workflow.md`)

Antes da primeira edicao material de cada work item, o controle positivo, o controle negativo primario por `risk_family + surface` e a regressao derivam de `plausible_wrong_implementation + risk_surfaces`.

1. `design-interface` em `pre-implementation` (`mode=guidance`, rotas/cenarios, design system, `input_fingerprint`) antes de qualquer edicao visual.
2. Desempenho: inventariar o caminho produtivo pelo entrypoint real, preencher `performance_contract.operations`, executar `PERF-STAGE-ATTR-001`/`PERF-CRITICAL-WORK-001` e, com benchmark, `PERF-BENCH-PATH-001`, `PERF-BENCH-NOISE-001`, `PERF-BENCH-DECISION-001`, `PERF-BENCH-COHORT-001` e o plano A/A/B; fixture, UNKNOWN ou projecao nunca viram ganho.
3. Alterar o menor conjunto coeso, validar durante a edicao e fechar cada requisito em `requirement-attack-matrix.json` (`obligation_control_map`, `test_coverage_contract` e `references/structural-invariant-gate.md`).
4. Com `produced_diff` estavel, executar uma unica reconciliacao pos-diff (`scripts/map_runtime_consumers.py`); superficie nova reabre o work item com controle focado, sem recalcular o plano inteiro.
5. Atualizar documentacao por delta; mudanca semantica normativa executa `DOC-SEMANTIC-DRIFT-001` fora do diff.
6. Permanecer em correcao enquanto houver falha executavel, requisito sem prova, familia nao saturada, superficie sem controle ou controle herdado nao executado; o gate final confirma cobertura e nao deve ser a primeira etapa a descobrir ataque barato.

### 4. Higiene interna limitada

Aplicar `references/hygiene.md` somente depois da implementacao funcional e antes do gate final. Quando o plano exigir `codebase-grounding`, fechar `codebase-grounding.json` e executar `scripts/validate_codebase_grounding.py` no gate final sobre o SHA congelado; quando exigir `code-growth`, executar `scripts/check_code_growth.py` no mesmo ponto; resultado diferente de `READY` bloqueia o freeze.

Inspecionar so arquivos tocados e consumidores diretos; corrigir so duplicidade, codigo morto, dependencia sem uso ou complexidade introduzida; aceitar `no-change` sem chamada externa; nada de refatoracao ampla, reformatacao global ou melhoria opcional; reexecutar so checks invalidados.

### 5. Especialidades condicionais (`references/domain-delegation.md`)

- `design-interface`: para impacto visual material, duas fases com fingerprints distintos — `mode=guidance`, `phase=pre-implementation` antes da primeira edicao visual; `mode=internal-verification`, `phase=post-implementation` depois do diff estabilizar e antes do gate final; cobrir hierarquia/acao primaria, estados, responsividade, teclado/foco/acessibilidade e design system real.
- `fluxos-conversacionais`: uma vez por fingerprint quando houver continuidade persistida, callbacks, filas, retry, idempotencia, expiracao, cancelamento ou concorrencia.
- `documentacao-repositorio`: somente para reorganizacao ampla, ADR/runbook/API, contradicao global ou impacto que exceda o delta local.

Canonicalizar pedidos por `skill + requirements + paths + input_fingerprint`; para `reuse-candidate`, verificar hash, identidade, resultado e artefato antes de pular a chamada.

### 6. Gate final e freeze (`references/requirement-closure-gate.md`)

1. Com PR, reconsultar base/head e repetir `references/pr-conflict-resolution.md`; conflito novo reinicia o gate final e nenhum freeze vale sobre PR `dirty`.
2. Executar uma unica vez `scripts/run_attested_gate.py` (working tree limpa, comandos, cwd, SHA, exit code, hashes) e os validadores de `references/requirement-closure-gate.md`: `validate_specification_coverage.py`, `validate_requirement_attack_matrix.py`, `validate_risk_saturation.py` sobre `risk-saturation.json` e `validate_inherited_controls.py`.

   Em remediacao, acrescentar `--previous-inherited-controls`, `validate_audit_escape_lineage.py --previous-closure ... --require-previous` e `validate_independent_rejection_closure.py`; evidencia quantitativa executa `validate_evidence_freshness.py` com `evidence-provenance.json` exact-material-head.
3. Exigir `design-interface` em `internal-verification` para o SHA corrente, `internal-adversarial-gate` proporcional ao risco e os controles especializados de `references/gate-registry.md` e `references/audit-readiness-exhaustive.md`, incluindo `AUTH-EFFECT-SCOPE-001`, `DOC-SEMANTIC-DRIFT-001`, gate temporal, `coverage_contract`, `reference-liveness` e os `PERF-*` com A/A/B.
4. Fazer blocker-harvest final em requisitos atomicos e familias canonicas, exigindo `documentation:canonical-claims` na matriz e na saturacao quando houver mudanca normativa; congelar o **material head SHA** so com todos os gates favoraveis; finding cria work items por causa e invalida so descendentes afetados.

### 7. Remediacao eficiente (`references/remediation-loop.md`)

Auditar **um candidato** por vez: cada remediacao fecha a classe do escape antes de novo envio.

1. Agrupar findings pela causa raiz e usar os findings como work items prontos quando houver entrada de auditoria estruturada imediatamente anterior, preservando `recovery_scope`, `requires_refreeze` e `material_head_sha`; fast path de handoff exige `scripts/classify_handoff_recovery.py` com leitura remota fresca e nunca rebaixa `post-write-refreeze`.
2. Executar os checks baratos de erros irmaos antes de nova edicao e repetir o gate final completo; `failed_gate.deterministic=true` exige o **mesmo comando** com replay, SHA e exit code zero em `audit-remediation.json`.
3. Audit escape `systemic-remediation` fecha a **classe do escape** com casos irmaos, teste preventivo e controle reutilizavel; `audit-escape-closure.json` cumulativo preserva todos os `escape_id` e alimenta `inherited-controls.json` (`references/audit-escape-closure.md`, `references/cumulative-audit-controls.md`).
4. Reexecutar cumulativamente os controles herdados no novo SHA; so aceitar `superseded` por controle ativo equivalente.
5. Nova rejeicao independente consome o `rejection_id` da auditoria e produz `learning-closure.json` com `source_event.kind=independent-rejection`; `same-finding-still-open` continua o mesmo evento.
6. Regra de bloqueio: nao reenviar para nova auditoria com a classe de escape ou blocker aplicavel aberto; novo material head apos medicao quantitativa exige reexecucao antes do refreeze.

### 8. Remoto, CI autopilot e handoff (`references/remote-ci-handoff.md`)

`ci_mode=delivery-snapshot` somente para a primeira observacao do material SHA; run nao terminal verde transfere a propriedade para `corrigir-ci` e o retorno retoma em `finalize-after-ci`.

1. Reconsultar head/base, resolver conflitos na mesma PR (`references/pr-conflict-resolution.md`) e publicar uma rodada multi-arquivo em um unico commit material; `result-only-child` stale so recupera pela excecao estreita de `references/result-only-pr-recovery.md` (`replacement_pr_budget=1`, sem segunda substituta).
2. Fazer uma unica observacao inicial do material SHA sob `delivery-snapshot`, somente leitura; nunca polling, `sleep`, rerun ou dispatch enquanto `entregar-issue` for owner.
3. CI `completed/success`: seguir. Qualquer outro estado (`completed/failure`, `pending-no-run`, `queued`, `in_progress`, `waiting`, `cancelled`) transfere imediatamente a propriedade para `corrigir-ci` com envelope de retomada (`actionable-delivery`, `return_control_to=entregar-issue`), que continua o `ci-remediation-loop` sem novo prompt e sem editar `.audit/entregar-issue/*`; essa subrotina nao pode invocar `entregar-issue` de volta.
4. Com `ci_state=green` e `ci_owner_closed=true`, executar `scripts/finalize_after_ci_checkpoint.py`; novo material ativa `material_dirty_since_freeze`, consome `reason=post-ci-refreeze` e exige `post-write-refreeze`.
5. Resolver `audit_transport` com `scripts/classify_audit_transport.py` (`references/finalize-after-ci.md`): `native-github-audit` sem `.audit/entregar-issue` (`terminal_native_audit_ready=READY`); `certified-handoff` com pacote neutro, issue-local diff, `handoff-ready.json`, `validate_terminal_handoff.py` e a barreira universal pos-escrita de `published_handoff_head_sha`.
6. Encaminhar a `auditar-issue` so em contexto separado, com `terminal_handoff=READY` ou `terminal_native_audit_ready=READY` e `current_head_sha == material_head_sha`, confirmado por `scripts/validate_delivery_completion.py`; qualquer `BLOCK` encerra com `Libera auditoria: NAO`.

## Fast paths

- `finalize-after-ci`: obrigatorio apos `corrigir-ci`; validar o checkpoint, proibir discovery/readiness/planejamento/suite repetidos, refazer `post-write-refreeze` so se o material SHA mudou, resolver `audit_transport` e fechar `result-only-child` + handoff so em `certified-handoff`; em `native-github-audit`, `terminal_native_audit_ready=READY` sem `.audit`.
- `post-ci-refreeze`, `recovery_scope=post-write-refreeze`, `requires_refreeze=true` ou qualquer pos-escrita material: mesmo `post-write-refreeze` de `references/terminal-handoff.md`; invalidar descendentes do delta, refazer gate final/freeze e publicar novo result-only child, selecionado por `next_phase=finalize-after-ci`, sem callback da subskill.
- correcao exclusiva de `result-only-child` em PR aberta: executar `scripts/validate_result_only_pr_recovery.py`; `replace-result-only-child-in-original-pr` exige prevalidar o filho e substituir somente o ref da PR original conforme `references/result-only-pr-recovery.md`; `publish-in-original-pr` publica normalmente.
- `handoff-not-produced|handoff-stale`: executar `scripts/classify_handoff_recovery.py` com certificado, identidade remota e piso de auditoria frescos; `handoff-only` exige retorno explicito, mesmo target e nenhum refreeze pendente; `foreign-target` exige reconstrucao; material drift exige `post-write-refreeze`.
- documentacao/assets isolados: perfil `light`, so com gates aplicaveis; finding novo nos mesmos arquivos exige novo `work_item_fingerprint`, porque igualdade de paths nao autoriza reuso.
- falha transitoria/rate limit, escrita incerta ou divergencia de identidade: aplicar `references/preflight-recovery.md`; retry somente para operacao elegivel do owner corrente, com limite, backoff/jitter, `Retry-After`, deadline e estado terminal; escrita confirmada nao se repete e identidade stale bloqueia antes de escrever.

## Fechamento obrigatorio

`handoff-not-produced|handoff-stale` **nao seleciona fast path sozinho**; aplicar sempre o classificador e respeitar o piso de recuperacao da auditoria. Antes do resultado terminal, executar `references/delivery-obligation-completion-gate.md` e emitir a saida compacta de `scripts/stage_runtime.py emit-result` conforme `references/stage-context.md`.

O controle de saida e por **obrigacao**, nao por quantidade de commits: apos cada patch, listar obrigacoes abertas e executar a proxima enquanto houver caminho de escrita/validacao, porque CI pendente nao bloqueia patch independente; bloqueio global so encerra com evidencias de impedimento por obrigacao aberta, conforme `DELIVERY-EXECUTABLE-007`.

## Saida

Declarar exatamente um estado:

- `aprovado-operacionalmente-sem-ressalvas`: somente com `external-audit.json` assinado por `auditar-issue` em contexto separado para o material head corrente e aceito por `<auditar-issue>/scripts/validate_external_audit_report.py <external-audit.json> --trusted-auditors <registro>`, com registro de auditores que o candidato nao pode alterar; parecer apenas textual nunca basta;
- `aprovado-internamente-pendente-auditoria-independente`;
- `bloqueado-por-impedimento-real`.

Nunca afirmar independencia por trocar de Skill no mesmo contexto. Qualquer saida `aprovado-internamente-pendente-auditoria-independente` exige CI material terminal verde.

Quando `audit_transport=certified-handoff`, nenhum retorno apto a auditoria independente ocorre sem `handoff-ready.json`, `artifact_reuse` sem foreign target ativo e `terminal_handoff=READY` com `repository/work_item/PR`, `material_head_sha` e `published_handoff_head_sha`. Quando `audit_transport=native-github-audit`, manter estado equivalente apenas no runtime/workspace efemero e nas evidencias GitHub-native, com contrato canonico confiavel no trusted anchor, `terminal_native_audit_ready=READY`, identidade remota exact-head e nenhuma dependencia de `.audit/entregar-issue`.

Nao usar CI pendente como estado final voluntario nem o rotulo `limite-atingido-com-pendencias`; se nao puder continuar, descrever o impedimento concreto em `bloqueado-por-impedimento-real` e `Libera auditoria: NAO`. Entregar requisitos fechados/abertos, arquivos, comandos, evidencias, findings agrupados, SHA congelado, estado remoto e proximo gate real.

## Contrato canonico

Artefatos legados usam `contracts/version.json`; em `native-github-audit`, nenhum certificado/handoff `.audit` e emitido. Em `certified-handoff`, para o certificado consumido por `auditar-issue`, usar `contract_version=2026-08-20.3` (default de `build_handoff_certificate.py`); nunca emitir `contract_version` diferente da exigida pelo auditor. Executar `scripts/controller_cli.py validate-contracts` e testes focados; drift preexistente e reportado separadamente, nao mascarado por troca de numero.
