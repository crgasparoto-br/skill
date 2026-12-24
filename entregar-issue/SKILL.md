---
name: entregar-issue
description: "Conduzir a entrega ponta a ponta de issues em repositorios de software com um unico controlador, plano e estado: revisar readiness quando necessario, implementar codigo/testes/schemas/configuracao/documentacao, validar durante a edicao, aplicar higiene limitada ao diff, acionar especialidades condicionais, executar gates finais, congelar o candidato, acompanhar CI ate estado terminal por delegacao automatica a corrigir-ci, remediar falhas sem novo prompt e preparar auditoria independente.
   Usar quando o usuario informar uma issue, PR, branch ou pedir 'implementar pendências' (com ou sem 'todas'), incluindo pendências provenientes de auditoria, instruções da issue, checklist, critérios de aceite ou revisão. Exigir fechamento integral verificável na mesma execução, sem encerrar após commits parciais ou CI iniciada. Nunca fazer merge nem declarar auditoria independente no mesmo contexto."
---

# Entregar Issue

## Objetivo

Um candidato minimo, completo, rastreavel e localmente verde. Controlador possui ciclo/identidade/contrato/plano/implementacao/validacoes/higiene/gates/freeze/remediacao/handoff; nao delegar etapa que recrie estado ou releia problema.

Concluir a entrega em **uma unica invocacao de nivel superior**, salvo impedimento real. Estado de CI `pending-no-run`, `queued`, `waiting` ou `in_progress` nunca e motivo para devolver o controle ao usuario: transferir a propriedade temporaria da CI para `corrigir-ci`, aguardar o terminal e retomar automaticamente a entrega.

A verificacao executada no mesmo contexto e interna. Somente `auditar-issue` em contexto realmente separado pode liberar aprovacao operacional.

## Fechamento integral obrigatório de pendências

"Implementar pendências", "implementar todas as pendências", "corrigir tudo": **todos** acionáveis. `references/finding-completion-gate.md` integral: inventário ID antes edição, P0/P1 primeiro, teste/CI exact-HEAD, prova independente por caso quando exigida. Continuar executáveis; documentação/fixture/CI não substituem correção. Conclusão só zero acionáveis não validadas; impedimento real por ID.

## Modelo arquitetural

Usar uma unica camada de controle:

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

Lista completa de delegacoes: nunca invocar skill que nao apareca nele nem presumir skill externa. Demais etapas internas ou impedimento real.

## Carregamento progressivo

Ler sempre:

- `references/controller-execution-efficiency.md`;
- `references/finding-completion-gate.md`;
- `references/composition-contract.md`;
- `references/implementation-workflow.md`;
- `references/delivery-target-binding.md`.

Ler somente quando aplicavel:

- transicao, recorrencia ou decisao: `references/controller-loop-protocol.md`;
- risco e perfil: `references/execution-profiles.md`;
- autorizacao ou persistencia: `references/persistence-authorization-gates.md`;
- resolvedor, executor, retry/fallback, adapter ou provider em runtime: `references/runtime-contract-gates.md`;
- impacto visual: `references/visual-gate.md`;
- input parser: `references/input-parser-gate.md` e `references/controller-input-parser-controls.md`;
- entrada nao confiavel: `references/implementation-untrusted-input-contract.md`;
- chamada a provider: `references/implementation-provider-call-governance.md`;
- PR aberta, publicacao, CI ou coleta remota: `references/remote-gate.md`, `references/pr-conflict-resolution.md`, `contracts/ci-ownership.json`, `contracts/github-actions-policy.md`, `references/finalize-after-ci.md`, `references/native-github-audit-contract.md` e, quando `audit_transport=certified-handoff`, `references/terminal-handoff.md`;
- correcao de handoff `result-only` em PR ja aberta ou decisao sobre PR substituta: `references/result-only-pr-recovery.md`;
- auditoria interna: `references/controller-audit-contract.md` e `references/controller-single-invocation.md`;
- controle negativo: `references/controller-adversarial-evidence.md`;
- codigo ou testes tocados: `references/codebase-grounding-gate.md`;
- arquivo de codigo novo ou ampliado: `references/code-growth-gate.md`;
- matriz requisito -> ataque: `references/requirement-attack-matrix.md`;
- parsers/gates: `references/semantic-mutation-saturation.md`; executar `semantic-mutation-saturation` com pairwise e SHA exato antes do handoff;
- referencias persistidas entre etapas: `references/reference-liveness-gate.md`;
- saturacao e readiness da auditoria: `references/risk-saturation-gate.md` e `references/audit-readiness-exhaustive.md`;
- controles herdados de auditorias anteriores: `references/cumulative-audit-controls.md`;
- evidencia/revisao/aprovacao que restringe efeitos, operacoes ou recursos posteriores: `references/evidence-effect-scope-gate.md`;
- catalogo reutilizavel de escapes: `references/audit-escape-pattern-catalog.md`;
- requisito estrutural, caminho canonico, precedencia, dependencia proibida, fonte unica ou compatibilidade semantica entre registros ligados: `references/structural-invariant-gate.md`;
- requisito ou controle quantitativo, benchmark, percentil, throughput, cardinalidade, custo ou outra medicao exact-SHA: `references/evidence-freshness-gate.md`;
- latencia, metricas por etapa, caminho critico, operacao nao essencial, lazy loading ou reducao de I/O: `references/performance-critical-path-gate.md`;
- deriva semantica documental por mudanca normativa, autorizacao/default/policy: `references/documentation-semantic-drift-gate.md`;
- melhoria de Skill: `references/controller-skill-improvement.md`;
- generalizacao de aprendizado apos rejeicao: `references/learning-generalization.md`;
- certificado de handoff independente: `references/handoff-certificate.md`;
- runtime `connector-only` ou recuperacao de certificado ausente/stale: `references/connector-only-handoff.md`;
- GH Actions: `references/github-actions-evidence.md`, `scripts/prepare_actions_handoff.py`, `scripts/build_test_candidate_index.py`, `scripts/produce_actions_handoff_evidence.py`, `scripts/require_actions_handoff_certificate.py`, `scripts/publish_actions_handoff.py`;
- checkout local indisponivel com escrita GitHub por conector: `references/github-connector-write-fallback.md`;
- artefato JSON grande, limite de payload do connector ou publicacao por blobs: `references/large-artifact-transport.md`;
- finding independente contra candidato antes aprovado internamente: `references/audit-escape-closure.md`;
- calculo, relatorio, projecao ou destino de mutacao dependente de periodo/data/futuro: `references/temporal-consistency-gate.md`;
- registry/ativacao de gates: `contracts/gate-registry.json` e `references/gate-registry.md`;
- resposta final: `references/controller-result-template.md`.
- reconciliação autorizada dos critérios de aceite:
  `references/acceptance-criteria-publication.md` e
  `scripts/reconcile_issue_acceptance_criteria.py`.

Nao carregar referencias condicionais por antecipacao.

## Gate de completude de remediacao

`references/finding-completion-gate.md` obrigatório antes primeira edição e resultado; ledger único (issue/PR/auditoria/comentários/checklist/critérios). Toda obrigação verificada ou impedimento real; commit parcial/CI iniciado não encerra.
## Autoridade e invariantes

1. Um único controlador possui identidade, `controller_cycle`, plano, estado, work items, freeze, findings e decisao; `references/composition-contract.md`. Calcular o plano uma vez; nao enfraquecer requisito, risco, gate, severidade ou cobertura; `write_owner` único.
5. Por requisito: positivo, negativo discriminante e regressao de acordo com `evidence_profile`; `standard` default, `critical` matriz/saturacao/herdados, `light` closure/gates aplicaveis. Aplicar `references/requirement-closure-gate.md` para `obligation_control_map`, `control_type=test`, `scope_reduction_review`, `pass_c` e nenhum terminal `pending`.
6. Checks focados nos ajustes; suite completa somente gate final agregado no material head.
7. `references/remote-gate.md`: CI nao verde transfere ownership exclusivo `delivery-snapshot` → `ci-remediation-loop`, sem polling/rerun/dispatch concorrentes. `corrigir-ci` **nao pode invocar `entregar-issue` de volta**; retorno envelope exact-SHA `return_control_to=entregar-issue`, `next_phase=finalize-after-ci`, `ci_owner_closed=true`. Retomar conforme `references/finalize-after-ci.md`; conflito antes escrita e gate final/CI conforme `references/pr-conflict-resolution.md`.
8. `internal-adversarial-gate` no maximo `INTERNALLY_APPROVED`; mesmo contexto nao e independente, auditoria fora do state graph.
9. Publicar somente candidato material localmente verde; qualquer escrita material pos-freeze invalida a prova, ativa `material_dirty_since_freeze`, exige novo gate/freeze. Somente filho `result-only-child` allowlisted preserva material em certified; native sem `.audit`. `recovery_scope`/`requires_refreeze` da auditoria sao **piso de recuperacao**; classificar via `scripts/classify_handoff_recovery.py` com leitura remota fresca, nunca rebaixar. Nenhuma saida apta com latch ativo; aplicar `references/controller-loop-protocol.md`.
10. Quando `audit_transport=certified-handoff`, nenhum retorno apto a auditoria independente ocorre sem `handoff-ready.json` do material final; aplicar `references/terminal-handoff.md` como **barreira universal pos-escrita**, com `validate_terminal_handoff.py` favoravel e igualdade de `published_handoff_head_sha` e `current_head_sha` obtido por nova leitura remota; drift material exige `post-write-refreeze`. Em `native-github-audit`, aplicar fechamento GitHub-native exact-SHA de `references/native-github-audit-contract.md`, sem `.audit/entregar-issue`.
10.1. Preservar a PR original em recuperacoes de handoff; aplicar `references/result-only-pr-recovery.md`, force somente entre filhos irmaos prevalidado e releitura, nunca material; `replacement_pr_budget=1`.
10.2. Para localizacoes `arquivo:linha[-linha]` exigidas pelo perfil executar `scripts/validate_evidence_source_locations.py` antes do freeze e handoff certificado, conforme `references/handoff-certificate.md`; endereco invalido bloqueia, CI verde nao substitui este gate.
11. Quantitativo exige `subject_sha == material_head_sha`, `freshness_policy=exact-material-head`; drift torna stale. Nenhum `observed` ou `literal_case.observed` pode apresentar SHA ancestral como atual; aplicar `references/evidence-freshness-gate.md`.
12. Gates especializados permanecem nas referencias/registry: input parser, performance critical path, evidence-effect-scope, reference-liveness, temporal consistency, structural invariants e documentation semantic drift. Nao duplicar suas regras detalhadas no control plane.
13. Rejeicao independente: aplicar `references/learning-generalization.md`: `rejection_id`, `audit-escape-closure.json`, `learning-closure.json`; `implementation-only` dispensa só promocao global. Novo invariant: `references/gate-registry.md`, sem acoplamento concreto.
15. Antes reuso `.audit/entregar-issue` aplicar `references/delivery-target-binding.md`; reclassificar `artifact_reuse` apos mudanca alvo/publicacao. `foreign-target`, `inherited-base-artifact`, `partial-current-target`, `unbound-or-invalid` → `reuse_allowed=false`.
16. Nao fazer merge, fechar issue, alterar producao, dados, segredos ou credenciais sem autorizacao explicita.
16.1. Depois de parecer independente validado e autenticado, registrar as
decisões por critério em comentário append-only da issue, idempotente por
fingerprint, vinculado ao parecer, ao SHA e ao digest do contrato. Confirmar a
publicação por nova leitura autenticada. Preservar o corpo; checkbox só pode ser
espelhado quando houver CAS atômico comprovado. Nenhum comentário ou marcação
concede aprovação, merge, fechamento ou release.
17. Nova tela, pagina, rota navegavel, dashboard ou composicao visual operada pelo usuario sempre implica impacto visual material: `design-interface` nao e opcional; `guidance` antes edicao e `internal-verification` pos-diff antes gate final, mesmo sem requisito estetico.

## Estado e contratos

Quando `audit_transport=certified-handoff`, carregar e manter o inventario integral de `.audit/entregar-issue/`, incluindo `risk-saturation.json`, conforme `references/handoff-certificate.md` antes de inicializar estado.
Quando `audit_transport=native-github-audit`, manter estado equivalente apenas no runtime/workspace efemero e evidencias GitHub-native canonicas; nao criar nem publicar `.audit/entregar-issue/` no repositorio.

Em certificado, `plain-json` ou `base64-shards-v1`: conteudo logico e autoridade, leitores usam `scripts/audit_artifact_io.py`; nunca reduzir cobertura por transporte.

Uma vez `scripts/controller_cli.py init-context`, `artifact_reuse` antes reuso. Agrupar `refresh-context`, reclassificar alvo mesmo sem mudanca; reconstruido `foreign-target`, exigir `artifact_reuse.status=current-target` ou equivalente connector. Metricas/reuso conforme `references/delivery-target-binding.md`, timestamps/telemetria nao invalidam; KPIs `scripts/report_controller_efficiency.py`.

Usar `controller_mode=delivery-single-invocation`.

## Fluxo deterministico

### 0. Preflight unico

1. Resolver repositorio, issue, branch, PR, base, instrucoes, permissoes: fonte do alvo, nunca `.audit` herdado.
1.1. Antes de qualquer script, `scripts/runtime_resource_preflight.py`; `FAIL` (recurso ausente) impede runtime, nao reescrever/presumir comportamento.
2. Classificar uma vez `local-git`, `connector-only` ou `artifact-bundle`; checkout/dependencias indisponiveis: nao repetir clone/instalacao/tentativa equivalente sem evidencia nova.
2.1. Se checkout falhar mas connector permitir leitura/escrita, **continuar implementacao pelo conector** conforme `references/github-connector-write-fallback.md`; preservar SHA/branch, CAS, diff minimo, readback e evidencias exact-SHA. Sem ferramenta local, nao atestar teste verde; gates remotos e CI de `corrigir-ci` sem relaxar cobertura.
3. Antes de reutilizar artefatos, executar o preflight de `references/delivery-target-binding.md`, inclusive comparacao de base SHA em `connector-only`.
4. Se `reuse_allowed=false`, reconstruir artefatos correntes sem apagar historico.
5. Criar contexto, manifesto de fontes, baseline, ledger e inventario de workflows uma unica vez.
6. Antes escrita: `observed_head_before_work` = `work_item_start_sha` imutavel, nunca base/HEAD posterior. Reuso fingerprints + `artifact_reuse.status=current-target`. `issue_number=controller.issue`, `pull_request_number=controller.pull_request` distintos. `references/delivery-target-binding.md` e PR aberta `references/pr-conflict-resolution.md` com head/base frescos: conflito mesma PR; baseline integrado antes escrita, posterior invalida descendentes preservando rastro.
7. Nao perguntar novamente por informacao ja disponivel na conversa, repositorio, issue ou auditoria anterior.

### 1. Readiness e contrato

1. Antes editar: `references/specification-snapshot.md` e `references/requirement-closure-gate.md` integrais (`scripts/build_specification_snapshot.py`, `scripts/init_requirement_closure.py`, uma vez). Derivar todos requisitos/invariantes `must_not`, `must_reuse`, `must_be_single_source`, `must_not_depend_on`, `precedence_invariants`, `forbidden_implementation`, preservar fonte e prova por candidato. revisar-issue so se falta decisao material.
2. Antes editar: `plausible_wrong_implementation` e `risk_surfaces` por obrigacao, `requirement-attack-matrix.json`, `audit-escape-pattern-catalog.json`; `references/risk-saturation-gate.md` integral, `source_texts`, `required_attack_dimensions` piso, `authorization`/`tenant-isolation` separadas.
7. `continua valido/acessivel`, `revalidar`, `apos aprovacao`, `no momento de release/execucao` ou equivalente → `reference-liveness`. `futuro`, `passado`, `semana`, `periodo`, `vigencia` ou data de destino → gate temporal mesmo sem calculo. Cobertura/qualidade/`availableFrom/availableTo`/`complete|partial`/janela/retencao → `temporal-consistency:reporting-availability-window`, `TEMP-COVERAGE-001`, `coverage_contract` por tier. Purge isolado nao prova cobertura. Antes editar: `references/reference-liveness-gate.md`/`references/temporal-consistency-gate.md`.
8. Latencia/desempenho, percentis, `*_ms`, instrumentacao, benchmark, caminho critico/remocao trabalho → `references/performance-critical-path-gate.md`, `performance-critical-path`. `stage-attribution-completeness`, `critical-path-necessity`, `benchmark-path-fidelity`, `performance_contract` no readiness conforme `references/controller-adversarial-evidence.md`. Metrica observada exige `evidence-provenance.json` exact-material-head mesmo se `evidence_kind` omitido.
9. Efeito/operacao/recurso vinculado a evidencia, revisao/aprovacao ou decisao anterior: `authorization:evidence-effect-scope`, aplicar `references/evidence-effect-scope-gate.md` inclusive emergencia/override/excecao.
10. Mudanca normativa (autorizacao, permissao, default, provisionamento, disponibilidade, rota, estado, automatico): ativar `references/documentation-semantic-drift-gate.md`, registrar claims antigos/novos no readiness.

### 2. Plano unico

Executar `scripts/plan_execution.py` uma vez com contexto, requisitos, plano anterior, paths e work items (`schemas/execution-plan.schema.json`). Aplicar integralmente plano de `references/composition-contract.md`: fingerprints, `implementation_scope` != `produced_diff`, `write_owner`, `work_item_fingerprint`, `run|reuse-candidate|not-applicable|conditional`. Impacto visual derivado do contrato e paths planejados: `guidance` pre-implementation e `internal-verification` post-implementation. Diff proprio atualiza descendentes, nao reabre implementacao; timestamps/telemetria nao invalidam.

### 3. Implementar internamente

Seguir `references/implementation-workflow.md`.

0. Visual: `mode=guidance` antes primeira edicao, `references/domain-delegation.md`, preservar `write_owner`.
1. Antes da primeira edicao material de cada work item, `references/controller-adversarial-evidence.md`: `plausible_wrong_implementation + risk_surfaces`, positivo, controle negativo primario por `risk_family + surface`, regressao; provar discriminacao quando automatizavel. `evidence-effect-scope`, `semantic-identity-propagation`, `relational-semantic-integrity`/`REL-SEM-001` exigem boundary real.
2. Desempenho: `references/performance-critical-path-gate.md`/adversarial, `performance_contract.operations`, `optimized_branch`, `PERF-STAGE-ATTR-001`, `PERF-CRITICAL-WORK-001`, `PERF-BENCH-PATH-001` se benchmark; A/A/B pre-declarado `references/benchmark-aa-b-plan.json` e `scripts/benchmark_aa_b.py`: `PERF-BENCH-NOISE-001`, `PERF-BENCH-DECISION-001`, `PERF-BENCH-COHORT-001`; UNKNOWN nunca ganho.
3. Menor conjunto coeso, comportamento ponta a ponta, checks focados. Fechar cada obrigacao: `obligation_control_map`, `test_coverage_contract`, provas em `requirement-attack-matrix.json`; exigir `references/structural-invariant-gate.md` quando aplicavel.
4. `REF-LIVE-001`, `TEMP-PERIOD-001`, `TEMP-DEST-001`, por tier `coverage_contract.retained_tiers` conforme gates. Ao estabilizar diff, reconciliacao pos-diff (`scripts/map_runtime_consumers.py`, `coverage.complete=false` implica `UNKNOWN`); reabrir mesmo work item sem recalcular o plano inteiro.
7. Descobrir todos os erros baratos relacionados antes de devolver a rodada; depois do primeiro finding, percorrer tambem requisitos/familias ainda sem controle discriminante para colher blockers independentes baratos no mesmo ciclo.
8. Atualizar documentacao simples por delta no mesmo recorte. Quando houver mudanca semantica normativa, executar `DOC-SEMANTIC-DRIFT-001`: buscar fora do diff, classificar todas as alegacoes antigas relevantes e reabrir o work item se surgir fonte canonica concorrente.
9. Permanecer em correcao enquanto houver falha executavel, requisito sem prova, familia de risco material nao saturada, superficie pos-diff sem controle ou controle herdado nao executado. O gate final confirma cobertura; nao deve ser a primeira etapa a descobrir ataque barato derivavel do contrato ou do diff.

### 4. Higiene interna limitada

Aplicar `references/hygiene.md` somente depois da implementacao funcional e antes do gate final.

Quando o plano exigir `codebase-grounding`, fechar `codebase-grounding.json` nesta etapa e executar `scripts/validate_codebase_grounding.py` no gate final sobre o SHA congelado. Quando exigir `code-growth`, executar `scripts/check_code_growth.py` no mesmo ponto. Resultado diferente de `READY` em qualquer um bloqueia o freeze.

Inspecionar apenas arquivos tocados e consumidores diretos; safe-fix limitada, aceitar `no-change`, nao refatorar/reformatar amplo, reexecutar somente checks invalidados conforme `references/hygiene.md`.

### 5. Especialidades condicionais

Seguir `references/domain-delegation.md`.

- `design-interface`: impacto visual (toda nova tela/pagina/rota) exige `mode=guidance` antes edicao, `mode=internal-verification` pos-diff antes gate final, fingerprints distintos.
- `fluxos-conversacionais`: callbacks, filas, retry, idempotencia, expiracao, cancelamento, concorrencia ou continuidade persistida.
- `documentacao-repositorio`: impacto amplo/ADR/runbook/API/contradicao global.

Aplicar `references/domain-delegation.md`; `skill + requirements + paths + input_fingerprint`, `reuse-candidate` somente com hash/identidade/resultado/artefato.

### 6. Gate final e freeze

0. Reconsultar base/head e `references/pr-conflict-resolution.md`; resolver conflito na mesma PR antes gate/freeze, head resultante e material novo. Nenhum freeze sobre PR `dirty`.
1. Executar uma vez gates finais do perfil `scripts/run_attested_gate.py`, working tree limpa, comandos, cwd, SHA, tempos, exit code e hashes.
3. `internal-adversarial-gate` e todos os controles aplicaveis no SHA final conforme `references/audit-readiness-exhaustive.md`; visual exige `internal-verification`. Reaplicar `CANON-DIVERGENCE-001`, `REL-SEM-001`, temporal/liveness, `AUTH-EFFECT-SCOPE-001`, `PERF-STAGE-ATTR-001`, `PERF-CRITICAL-WORK-001`, `PERF-BENCH-PATH-001`, `PERF-BENCH-NOISE-001`, `PERF-BENCH-DECISION-001`, `PERF-BENCH-COHORT-001`, escapes/herdados/casos irmaos, quando aplicaveis.
4. Executar validadores do protocolo (flags exatas): `validate_specification_coverage.py`, `validate_requirement_attack_matrix.py`, `validate_risk_saturation.py`, `validate_inherited_controls.py`, `validate_handoff_readiness.py`, `validate_audit_escape_lineage.py`, `validate_independent_rejection_closure.py`, `validate_evidence_freshness.py`. Nenhum terminal `pending`, SHA ancestral como atual, superficie sem controle; `obligation_control_map`, `test_coverage_contract`, `documentation_consistency.status=passed`, `evidence-provenance.json`, herdados.
5. Aplicar fechamento integral de `references/audit-readiness-exhaustive.md`: se filho `result-only-child` alterar herdados/escapes, comparar tambem material parent; blocker-harvest todos requisitos atomicos; `DOC-SEMANTIC-DRIFT-001` e `documentation:canonical-claims` quando mudanca normativa. Congelar **material head SHA** somente com requisitos/gates favoraveis; filho autorizado nao muda identidade. Findings agrupados por causa, invalidar apenas descendentes. `quantitative` exige `subject_sha` do material head final, nunca equivalencia estrutural.

### 7. Remediacao eficiente

1. Agrupar findings relacionados pela mesma causa raiz.
2. Auditoria estruturada anterior: validar identidade, converter findings com ID/severidade/causa/remediacao em work items sem redescoberta; preservar `reason`, `recovery_scope`, `requires_refreeze`, material/current head. `scripts/classify_handoff_recovery.py` antes fast path com leitura fresca; piso nunca rebaixado. Aplicar `references/controller-loop-protocol.md`: colher erros irmaos, nao repetir sem hipotese/input/evidencia, incrementar ciclo so apos verificacao, causa raiz se fingerprint repetido.
7. Antes de parecer interno favoravel, repetir gate final completo no SHA final. `failed_gate.deterministic=true`: replay do **mesmo comando** `failed_gate.command`, SHA, exit code zero, evidencia real e `audit-remediation.json` validado antes handoff. Aplicar `references/implementation-workflow.md`; gate que consome certificacao exige `references/certificate-postconditions.md`.
7.1. Preservar ordem dos checks aplicaveis; posterior a falha fica `not-reached`, nunca verde por inferencia. `connector-only` exige evidencia remota do gate especifico antes de fixed.
8. Escape: classificar `targeted-remediation|systemic-remediation`; targeted caso literal/superficies, systemic classe com casos irmaos, prevencao/deteccao e controle reutilizavel; nunca promover local por escape apenas. Aplicar `references/learning-generalization.md`.
9. Fechar `audit-escape-closure.json` cumulativo por escape conforme `references/audit-escape-closure.md`, `status=passed`, `required_attack_dimensions`, preservar IDs e catalogo/controles herdados antes freeze/handoff.
10. Reexecutar cumulativamente todos os controles herdados ainda aplicaveis conforme `references/cumulative-audit-controls.md`; comparar `inherited-controls.json` anterior, preservar `source_audits` e cada ID ativo ou aposentadoria comprovada exact-head. Nunca `not-applicable` para risco ainda exigido, `superseded` exige controle equivalente ativo.
11. Toda nova rejeicao independente consome `rejection_id` e produz `learning-closure.json` conforme `references/learning-generalization.md`; `same-finding-still-open` continua evento anterior, sem duplicar. Somente `systemic-escape` exige promocao generica; nunca inventar ID.
12. Alteracao permanente de Skill exige `scripts/validate_skill_genericity.py --skill-root .` e aplicar integralmente os controles de genericidade de `references/learning-generalization.md`.
13. Saturacao familias afetadas + blocker-harvest; **nao reenviar para nova auditoria** com blocker/classe aberta. `documentation-claim-drift`: `DOC-SEMANTIC-DRIFT-001` >=2 superficies sinteticas/transferiveis conforme drift gate. Fingerprint igual sem nova evidencia: causa raiz.
14. Novo material: medicao stale, reexecutar protocolo pre-refreeze; nunca só reancorar `head_sha`.

### 8. Remoto, CI autopilot e handoff

Antes do remoto, aplicar `references/remote-gate.md`, `references/pr-conflict-resolution.md` (reconsultar base/head, conflito mesma PR, sem force material), `references/result-only-pr-recovery.md` (quando filho stale, `scripts/validate_result_only_pr_recovery.py`, `replacement_pr_budget=1`, simulacao antes escrita) e `references/large-artifact-transport.md` (commit material atomico, filho so apos CI verde salvo checkpoint nao auditavel real).
1. Uma observacao somente leitura `delivery-snapshot`; `pending-no-run`, `queued`, `in_progress`, `waiting`, `completed/failure`, `cancelled` ou outra nao verde: ownership `corrigir-ci`, `ci-remediation-loop`, sem novo prompt, envelope completo; `actionable-delivery` remediado, sem callback.
2. `ci_state=green`, `ci_owner_closed=true`: `scripts/finalize_after_ci_checkpoint.py`, `references/finalize-after-ci.md`; mesmo material preserva provas, mudanca `material_dirty_since_freeze`, `reason=post-ci-refreeze`. Impedimento real `bloqueado-por-impedimento-real`, `Libera auditoria: NAO`.
7. Somente depois **material head verde em CI**, `scripts/classify_audit_transport.py` no contrato canonico trusted anchor.
   - `native-github-audit`: `references/native-github-audit-contract.md`, **nao** gerar `.audit/entregar-issue`, `handoff-ready.json` ou `result-only-child`; identidade/changed paths/checks exact-head, `terminal_native_audit_ready=READY`.
   - `certified-handoff`: `references/handoff-certificate.md` integral: pacote neutro, `handoff-ready.json`, issue-local diff, simular filho exato antes escrita remota; publicar apos `READY`, validar parent + allowlist.
8. Em `certified-handoff`, guardar `published_handoff_head_sha` retornado e aplicar integralmente `references/terminal-handoff.md` com nova leitura remota. Em `native-github-audit`, depois da ultima escrita material exigir `current_head_sha == material_head_sha` congelado e checks/runs obrigatorios verdes; drift exige revalidacao/refreeze.
9. Auditoria somente contexto separado, CI material verde, terminal `terminal_handoff=READY` certificado ou `terminal_native_audit_ready=READY` native. `scripts/validate_delivery_completion.py` (certificado: `terminal-handoff-proof.json` de `validate_terminal_handoff.py`, `standard-evidence`/matriz/saturacao por perfil). `BLOCK`, identidade stale, escrita material posterior ou impedimento real: `Libera auditoria: NAO`.

## Fast paths

Aplicar integralmente selecao e precondicoes de `references/controller-loop-protocol.md`:
- `finalize-after-ci`: checkpoint sem redescoberta/plano/suite, refreeze se material mudou.
- `post-ci-refreeze`/`recovery_scope=post-write-refreeze`/`requires_refreeze=true`: refazer invalidacoes/gate/freeze; novo filho apenas certificado, `next_phase=finalize-after-ci`.
- Filho stale: `validate_result_only_pr_recovery.py` antes branch/PR nova; `handoff-not-produced|handoff-stale` classificar por `scripts/classify_handoff_recovery.py` com identidade/piso frescos, `handoff-only` exige classificacao explicita, mesmo target, sem refreeze; foreign reconstrucao, drift refreeze.
- Auditoria estruturada: usar os findings como work items prontos; runtime indisponivel nao repetir clone; PR `dirty` mesma PR, novo freeze/CI; CI pendente `corrigir-ci` sem ping-pong.
- Documentacao/assets isolados `light`; config/schema/testes/gerados gates aplicaveis; novo finding novo `work_item_fingerprint`.

## Fechamento obrigatorio

`handoff-not-produced|handoff-stale` **nao seleciona fast path sozinho**; aplicar sempre o classificador e respeitar o piso de recuperacao da auditoria.

Antes do resultado terminal, executar `references/delivery-obligation-completion-gate.md`.

Saida por **obrigacao**, nao commits. Apos cada patch listar abertas e executar proxima enquanto houver escrita/validacao; CI pendente nao bloqueia patch independente. Encerrar globalmente so com prova de impedimento por cada aberta (`DELIVERY-EXECUTABLE-007`), nunca narrar pendencia executavel como retorno.

## Saida

Declarar exatamente um estado:

- `aprovado-operacionalmente-sem-ressalvas`: somente com `external-audit.json` assinado por `auditar-issue` em contexto separado para o material head corrente e aceito por `<auditar-issue>/scripts/validate_external_audit_report.py <external-audit.json> --trusted-auditors <registro>`, com registro de auditores que o candidato nao pode alterar; parecer apenas textual nunca basta;
- `aprovado-internamente-pendente-auditoria-independente`;
- `bloqueado-por-impedimento-real`.

Trocar Skill nao cria independencia. `references/controller-result-template.md` obrigatório: interno pendente exige CI material verde e terminal READY da rota exact-head (native trusted anchor sem `.audit/entregar-issue`). CI pendente/`limite-atingido-com-pendencias` nao sao saida voluntaria; impedimento concreto `bloqueado-por-impedimento-real`, `Libera auditoria: NAO`. Relatar requisitos/arquivos/comandos/evidencias/findings/SHA/remoto/proximo gate.

## Contrato canonico

Legado interno usa `contracts/version.json`. Native nao emite certificado/handoff `.audit`; certificado para auditor usa `contract_version=2026-08-20.3` (default `build_handoff_certificate.py`), nunca divergente do exigido. `scripts/controller_cli.py validate-contracts` + testes focados; reportar drift preexistente separadamente, nao trocar numero para mascarar.
