---
name: entregar-issue
description: "Conduzir a entrega ponta a ponta de issues em repositorios de software com um unico controlador, plano e estado: revisar readiness quando necessario, implementar codigo/testes/schemas/configuracao/documentacao, validar durante a edicao, aplicar higiene limitada ao diff, acionar especialidades condicionais, executar gates finais, congelar o candidato, acompanhar CI ate estado terminal por delegacao automatica a corrigir-ci, remediar falhas sem novo prompt e preparar auditoria independente.
   Usar quando o usuario informar uma issue, PR, branch ou pedir 'implementar pendências' (com ou sem 'todas'), incluindo pendências provenientes de auditoria, instruções da issue, checklist, critérios de aceite ou revisão. Exigir fechamento integral verificável na mesma execução, sem encerrar após commits parciais ou CI iniciada. Nunca fazer merge nem declarar auditoria independente no mesmo contexto."
---

# Entregar Issue

## Objetivo

Produzir o menor candidato completo, rastreavel e localmente verde para uma issue. Possuir diretamente ciclo, identidade, contrato, plano, implementacao, validacoes, higiene limitada, gates, freeze, remediacao e handoff. Nao delegar etapas internas para Skills que recriem estado ou releiam o problema.

Concluir a entrega em **uma unica invocacao de nivel superior**, salvo impedimento real. Estado de CI `pending-no-run`, `queued`, `waiting` ou `in_progress` nunca e motivo para devolver o controle ao usuario: transferir a propriedade temporaria da CI para `corrigir-ci`, aguardar o terminal e retomar automaticamente a entrega.

A verificacao executada no mesmo contexto e interna. Somente `auditar-issue` em contexto realmente separado pode liberar aprovacao operacional.

## Fechamento integral obrigatório de pendências

"Implementar pendências", "implementar todas as pendências", "corrigir tudo" e equivalentes exigem executar **todos** os itens acionáveis. Aplicar integralmente `references/finding-completion-gate.md`: inventário por ID antes da edição, bloqueadores P0/P1 primeiro, teste e CI exact-HEAD, evidência independente por caso quando exigida. Continuar todos os itens executáveis; não substituir correção por documentação, fixture ou CI. Só declarar conclusão integral com zero pendências acionáveis não validadas; registrar impedimento real por ID.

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

Este modelo e a lista completa de delegacoes: nunca invocar skill que nao apareca nele nem presumir que uma skill externa exista; etapa sem skill listada e executada internamente ou bloqueada como impedimento real.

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

Para qualquer pedido de 'implementar pendências', 'implementar todas as pendências' ou equivalente, seja a fonte uma auditoria, issue, PR, comentários, checklist ou critérios de aceite, aplicar obrigatoriamente `references/finding-completion-gate.md` antes da primeira edição e antes de declarar resultado. Unificar todas as fontes em um ledger e executar cada obrigação aplicável até verificação ou impedimento real comprovado. Publicação de commit, CI iniciada ou CI verde isolada não constitui entrega integral.
   Aprovacao independente exige contexto separado, mas não impede que toda correção executável seja concluída primeiro. Um commit parcial ou CI iniciado nunca encerram o ledger de achados. 
## Autoridade e invariantes

1. Possuir com exclusividade identidade, `controller_cycle`, plano, estado, work items, freeze, findings globais e decisao.
2. Calcular o plano uma vez por conjunto de inputs materiais; o `produced_diff` nao reabre a propria implementacao. Reabrir apenas por novo `work_item_fingerprint` ou mudanca material de fonte, contrato ou identidade.
3. Definir um unico `write_owner` por caminho. Skills condicionais nao recriam plano/estado nem disputam arquivos com o nucleo.
4. Nao enfraquecer requisito, risco, gate, severidade ou cobertura para concluir; requisitos estruturais sao de primeira classe.
5. Exigir por requisito comportamental evidencia positiva, controle negativo discriminante e regressao no nivel definido pelo `evidence_profile`. `standard` e o perfil padrao e usa `standard-evidence.json`; `critical` adiciona matriz de ataques, saturacao e controles herdados; `light` preserva somente closure/gates aplicaveis. Em `obligation_control_map`, permitir reutilizar o mesmo controle primario apenas entre obrigacoes semanticamente equivalentes cuja familia/superficie derivada aceite o mesmo ataque; obrigacoes heterogeneas continuam exigindo controles distintos.
   Clausula canonica que enumere cenarios de teste exige um `control_type=test` distinto por caso enumerado. Nenhum gate terminal de `requirement-closure.json` pode permanecer `pending`; `scope_reduction_review` e `pass_c` devem estar `passed`, e os demais fechamentos terminais devem estar `passed|not-applicable`.
6. Nao executar suite completa durante ajustes intermediarios; usar checks focados e um gate final agregado no material head.
7. Aplicar `references/remote-gate.md`: `ci_mode=delivery-snapshot` somente ate primeira observacao material; CI nao terminal verde transfere ownership exclusivamente para `corrigir-ci` em `ci-remediation-loop`. Nunca intercalar polling, rerun/dispatch ou devolver CI pendente se a subrotina puder continuar.
7.1. `corrigir-ci` **nao pode invocar `entregar-issue` de volta** em modo delegado. Ao atingir CI verde, devolver exatamente um envelope validado `return_control_to=entregar-issue`, `next_phase=finalize-after-ci`, `ci_owner_closed=true`, identidade material e evidencias exact-SHA conforme `references/finalize-after-ci.md`.
7.2. Retomar diretamente em `finalize-after-ci`: aplicar refreeze se material mudou, preservar gates validos se nao mudou; resolver transporte no trusted anchor e fechar somente pela rota aplicavel, sem `.audit` em `native-github-audit`.
7.3. PR aberta: executar `references/pr-conflict-resolution.md` no preflight e antes gate final/primeira observacao de CI. `dirty` ou merge Git conflitado exige resolucao na mesma PR; `blocked`, `behind`, `unstable` nao sao conflitos por si so. Resolucao e escrita material, nunca `result-only-child`.
8. Nao chamar verificacao do mesmo contexto de independente. O estagio `internal-adversarial-gate` pode produzir no maximo `INTERNALLY_APPROVED`; auditoria independente fica fora do state graph desta Skill.
9. Publicar somente candidato material localmente verde. Em `certified-handoff`, qualquer escrita material apos freeze invalida o certificado e exige `post-write-refreeze`; somente o `result-only-child` allowlisted preserva a identidade material. Em `native-github-audit`, qualquer escrita material apos freeze invalida as evidencias exact-head e exige revalidacao equivalente, sem criar artefato `.audit`.
9.1. Tratar `recovery_scope` e `requires_refreeze` vindos de `auditar-issue` como **piso de recuperacao**, nunca como sugestao. `recovery_scope=post-write-refreeze` ou `requires_refreeze=true` proibe `handoff-only` ate existir novo freeze no head material corrente. O motivo generico `handoff-stale` nunca pode rebaixar esse piso. Antes de escolher fast path, combinar a orientacao da auditoria com identidade remota fresca via `scripts/classify_handoff_recovery.py`; prevalece sempre o escopo mais conservador.
9.2. Manter um latch conceitual `material_dirty_since_freeze`: qualquer commit/path material criado ou observado depois do freeze o ativa. O latch so pode ser limpo por gate final + novo freeze no SHA material resultante; publicar um filho `result-only` nao limpa material drift anterior. Nenhuma saida apta a auditoria e permitida enquanto o latch estiver ativo.
10. Quando `audit_transport=certified-handoff`, nenhum retorno apto a auditoria independente ocorre sem `handoff-ready.json` do material final; aplicar `references/terminal-handoff.md` como **barreira universal pos-escrita**, com `validate_terminal_handoff.py` favoravel e igualdade de `published_handoff_head_sha` e `current_head_sha` obtido por nova leitura remota; drift material exige `post-write-refreeze`. Em `native-github-audit`, aplicar fechamento GitHub-native exact-SHA de `references/native-github-audit-contract.md`, sem `.audit/entregar-issue`.
10.1. Preservar a PR original em recuperacoes de handoff. Aplicar estritamente `references/result-only-pr-recovery.md`; force-update permitido somente entre filhos `result-only` irmaos do mesmo material, apos prevalidacao e releitura remota, nunca reescrever material; `replacement_pr_budget=1`.
10.2. Para localizacoes `arquivo:linha[-linha]` exigidas pelo perfil executar `scripts/validate_evidence_source_locations.py` antes do freeze e handoff certificado, conforme `references/handoff-certificate.md`; endereco invalido bloqueia, CI verde nao substitui este gate.
11. Evidencia quantitativa fecha requisito apenas com `subject_sha == material_head_sha` e `freshness_policy=exact-material-head`; mudanca material posterior torna a medicao stale. Controles ativos e escapes revalidados nao podem afirmar em `observed`/`literal_case.observed` que um SHA ancestral e o candidato/material head atual; narrativa contraditoria invalida o fechamento mesmo quando os campos estruturados apontam para o SHA correto.
12. Gates especializados permanecem nas referencias/registry: input parser, performance critical path, evidence-effect-scope, reference-liveness, temporal consistency, structural invariants e documentation semantic drift. Nao duplicar suas regras detalhadas no control plane.
13. Toda rejeicao independente deve possuir `rejection_id` estavel, aparecer explicitamente em `audit-escape-closure.json` e produzir `learning-closure.json`; `implementation-only` dispensa apenas promocao global, nunca o fechamento do escape. Nunca criar regra permanente acoplada a repositorio, produto, issue, PR, branch, SHA ou path concreto.
14. Antes de adicionar novo invariant global, tentar representa-lo em risk family/gate existente conforme `references/gate-registry.md`.
15. Antes de reutilizar qualquer `.audit/entregar-issue`, aplicar integralmente `references/delivery-target-binding.md`. Reclassificar `artifact_reuse` apos mudanca de alvo e depois de publicar; `foreign-target`, `inherited-base-artifact`, `partial-current-target` ou `unbound-or-invalid` implicam `reuse_allowed=false`.
16. Nao fazer merge, fechar issue, alterar producao, dados, segredos ou credenciais sem autorizacao explicita.
16.1. Depois de parecer independente validado e autenticado, registrar as
decisões por critério em comentário append-only da issue, idempotente por
fingerprint, vinculado ao parecer, ao SHA e ao digest do contrato. Confirmar a
publicação por nova leitura autenticada. Preservar o corpo; checkbox só pode ser
espelhado quando houver CAS atômico comprovado. Nenhum comentário ou marcação
concede aprovação, merge, fechamento ou release.
17. Tratar criacao de nova tela, pagina, rota navegavel, dashboard ou composicao visual operada pelo usuario como impacto visual material por definicao. Para esse recorte, `design-interface` nao e opcional: executar `guidance` antes da primeira edicao visual e `internal-verification` depois da implementacao, antes do gate final. Ausencia de requisito estetico explicito nao torna design `not-applicable`.

## Estado e contratos

Quando `audit_transport=certified-handoff`, carregar e manter o inventario integral de `.audit/entregar-issue/`, incluindo `risk-saturation.json`, conforme `references/handoff-certificate.md` antes de inicializar estado.
Quando `audit_transport=native-github-audit`, manter estado equivalente apenas no runtime/workspace efemero do controlador e nas evidencias GitHub-native exigidas pelo contrato canonico; nao criar nem publicar `.audit/entregar-issue/` no repositorio.

Artefatos JSON canonicos do modo `certified-handoff` podem ser fisicamente `plain-json` ou `base64-shards-v1`. O conteudo logico e a autoridade: todos os leitores devem usar `scripts/audit_artifact_io.py`; nunca reduzir cobertura para caber no transporte.

Inicializar contexto uma vez por `scripts/controller_cli.py init-context`; o comando deve registrar `artifact_reuse` classificando qualquer pacote `.audit/entregar-issue` existente antes de permitir reuso. Atualizar identidade, fontes, baseline, workflows e metricas em uma unica chamada `refresh-context` quando possivel; `refresh-context` deve reclassificar o pacote contra `repository/base_ref/branch/PR` atuais mesmo quando nenhum outro campo material mudou.
   Depois de reconstruir/publicar um pacote que antes era `foreign-target`, executar `refresh-context` novamente e exigir `artifact_reuse.status=current-target` no modo com contexto local, ou a classificacao equivalente via `delivery_target_binding.py` em `connector-only`. Registrar `planning_runs`, `subskill_calls`, `focused_checks`, `full_suites`, `remote_collections`, `material_commits`, `handoff_commits` e reuso; timestamps e telemetria nao invalidam etapas. Gerar KPIs com `scripts/report_controller_efficiency.py` quando avaliar performance do controlador.

Usar `controller_mode=delivery-single-invocation`.

## Fluxo deterministico

### 0. Preflight unico

1. Resolver repositorio, issue, branch, PR, base, instrucoes locais e permissoes; essa resolucao e a fonte de verdade do alvo, nunca os arquivos `.audit` herdados.
1.1. Antes de executar qualquer script desta Skill, rodar `scripts/runtime_resource_preflight.py`; `FAIL` (script referenciado ausente no pacote) e impedimento real de runtime, nunca motivo para reescrever ou presumir o comportamento do script.
2. Classificar uma unica vez a capacidade de execucao como `local-git`, `connector-only` ou `artifact-bundle`. Se checkout/dependencias nao estiverem utilizaveis, nao repetir clone, instalacao ou tentativa equivalente sem evidencia nova de que o impedimento mudou.
2.1. Se o checkout falhar mas GitHub connector permitir leitura e escrita, **continuar implementacao pelo conector** conforme `references/github-connector-write-fallback.md`, preservando SHA/branch, diff minimo, CAS por blob/ref, leitura pos-escrita e verificacao exact-SHA. Falha de `git clone`, DNS ou ambiente local nao encerra a rodada enquanto houver alternativa remota executavel. Falta de Prettier/Chrome local nao permite atestar teste verde; consumir gates canonicos remotos e delegar CI a `corrigir-ci`, sem relaxar cobertura ou evidencias.
3. Antes de reutilizar artefatos, executar o preflight de `references/delivery-target-binding.md`, inclusive comparacao de base SHA em `connector-only`.
4. Se `reuse_allowed=false`, reconstruir artefatos correntes sem apagar historico.
5. Criar contexto, manifesto de fontes, baseline, ledger e inventario de workflows uma unica vez.
6. Capturar `observed_head_before_work` como `work_item_start_sha` imutavel antes da primeira escrita material. Nunca substituir esse SHA pela base da PR nem pelo head corrente depois da implementacao. Reutilizar descoberta somente quando os fingerprints **e** `artifact_reuse.status=current-target` permitirem; `fresh` significa trabalho novo, nao reuso.
6.1. Manter identidade canonica separada: `issue_number=controller.issue` e `pull_request_number=controller.pull_request`. Quando a entrada vier como PR, resolver a issue entregue pela relacao remota/closure/handoff; nunca usar o numero da PR como `specification-snapshot.issue`.
6.2. Se PR aberta, aplicar `references/pr-conflict-resolution.md` antes da primeira escrita material, com head/base remotos frescos; conflito real resolvido na mesma PR.
6.3. Capturar `observed_head_before_work` no head integrado se antes da implementacao; preservar rastreabilidade e invalidar descendentes se posterior, conforme referencia.
7. Nao perguntar novamente por informacao ja disponivel na conversa, repositorio, issue ou auditoria imediatamente anterior.

### 1. Readiness e contrato

1. Derivar requisitos testaveis, criterios, caminhos e riscos. Separar explicitamente comportamento de invariantes estruturais: `must_not`, `must_reuse`, `must_be_single_source`, `must_not_depend_on`, `precedence_invariants` e `forbidden_implementation` quando presentes.
2. Invocar `revisar-issue` somente quando faltar decisao material capaz de produzir implementacoes divergentes.
3. Construir snapshot e fechamento uma vez, com `scripts/build_specification_snapshot.py` conforme `references/specification-snapshot.md` e `scripts/init_requirement_closure.py` conforme `references/requirement-closure-gate.md`. Recalcular somente por mudanca material.
4. Antes de editar, produzir `requirement-closure.json` com prova por requisito e executar integralmente `references/requirement-closure-gate.md`: nenhum candidato normativo omitido; preservar `source_id`, `source_sha256`, `source_line`, `source_text`, `flags`. Toda lista normativa conta; excluir seções explicitamente nao normativas. Exigir teste transferivel de verbo desconhecido e ausência de item da closure.
5. Para cada requisito material, formular antes da implementacao uma `plausible_wrong_implementation` que passaria no caminho feliz e derivar a familia de ataque e todas as `risk_surfaces` tecnicamente acessiveis correspondentes. Se varias obrigacoes forem ligadas ao mesmo requisito, manter a atomizacao de verificacao por obrigacao; nao usar a agregacao do requisito para reduzir numero de ataques.
6. Inicializar `requirement-attack-matrix.json`, consultar `audit-escape-pattern-catalog.json` e rederivar aplicabilidade de `source_texts` conforme `references/risk-saturation-gate.md` **antes de editar**. `required_attack_dimensions` e piso, nunca limite de cobertura. Tratar `authorization` e `tenant-isolation` separadamente; inferir concorrencia e reporting apenas de sinais concretos.
7. Se o contrato contiver `continua valido/acessivel`, `revalidar`, `apos aprovacao`, `no momento de release/execucao` ou equivalente, ativar `reference-liveness`. Se contiver `futuro`, `passado`, `semana`, `periodo`, `vigencia` ou data de destino, ativar o gate temporal mesmo sem calculo. Se uma consulta/relatorio declarar cobertura, qualidade, `availableFrom/availableTo`, `complete|partial`, janela disponivel ou retencao, ativar `temporal-consistency:reporting-availability-window` e exigir `TEMP-COVERAGE-001`; teste de purge/retencao isolado nao comprova o rotulo de cobertura.
   Aplicar os gates correspondentes e `references/temporal-consistency-gate.md` para `coverage_contract` por tier antes da edicao.
8. Latencia/desempenho, percentis, `*_ms`, instrumentacao, benchmark, caminho critico ou remocao de trabalho ativam `references/performance-critical-path-gate.md` e `performance-critical-path`. Derivar `stage-attribution-completeness`, `critical-path-necessity`, `benchmark-path-fidelity` conforme sinais e preencher `performance_contract` segundo `references/controller-adversarial-evidence.md` no readiness. Metrica observada exige `evidence-provenance.json` exact-material-head mesmo se `evidence_kind` omitido.
9. Se o contrato disser que uma operacao, restricao, recurso ou mutacao deve estar relacionada a evidencia, escopo revisado/aprovado ou decisao anterior, ativar `references/evidence-effect-scope-gate.md`, declarar `authorization:evidence-effect-scope` e incluir explicitamente branches emergenciais/override/excecao entre os casos discriminantes quando existirem.
10. Se o contrato ou a implementacao pretendida alterar regra normativa de autorizacao, permissao, default, provisionamento, disponibilidade, rota, estado ou comportamento automatico, ativar `references/documentation-semantic-drift-gate.md`; registrar desde o readiness os termos/claims antigos e novos que deverao ser reconciliados no SHA final.

### 2. Plano unico

Executar `scripts/plan_execution.py` uma vez com contexto, requisitos, caminhos, plano anterior e work items; o formato do plano e `schemas/execution-plan.schema.json`.

O plano deve:

- separar fingerprints de fontes, baseline, workflows, politica, permissoes e identidade;
- detectar impacto visual a partir do contrato **e** dos caminhos planejados, sem depender do diff ja produzido; qualquer nova pagina/tela/rota navegavel ou arquivo de UI planejado cria duas chamadas de `design-interface`: `guidance` em `pre-implementation` e `internal-verification` em `post-implementation`;
- manter `implementation_scope` separado de `produced_diff`;
- atribuir `write_owner` unico por caminho;
- produzir `run`, `reuse-candidate`, `not-applicable` ou `conditional` para especialidades;
- incluir `work_item_fingerprint` em toda remediacao;
- ignorar timestamps e telemetria para invalidacao.

O diff da propria implementacao atualiza evidencia e gates descendentes, mas nao transforma automaticamente a implementacao em `run` novamente.

### 3. Implementar internamente

Seguir `references/implementation-workflow.md`.

0. `design-interface` em `pre-implementation`: executar `mode=guidance` antes da primeira edicao visual, com requisitos, caminhos, cenarios, design system e fingerprint conforme `references/domain-delegation.md`; preservar `write_owner`.
1. Antes da primeira edicao material de cada work item, aplicar integralmente `references/controller-adversarial-evidence.md`: converter `plausible_wrong_implementation + risk_surfaces` em testes positivos, controle negativo primario por `risk_family + surface` (discriminante) e regressao; provar que distinguem a implementacao errada quando automatizavel. Especialmente `evidence-effect-scope`, `semantic-identity-propagation`, `relational-semantic-integrity` (`REL-SEM-001`), nunca substituir boundary real por mock ou fixture.
2. Desempenho/latencia: aplicar `references/performance-critical-path-gate.md` e procedimento de `references/controller-adversarial-evidence.md` no entrypoint produtivo, preencher `performance_contract.operations`, `optimized_branch`; executar `PERF-STAGE-ATTR-001`/`PERF-CRITICAL-WORK-001` e `PERF-BENCH-PATH-001` se benchmark. A/A/B pre-declarado em `references/benchmark-aa-b-plan.json`, `scripts/benchmark_aa_b.py`, `PERF-BENCH-NOISE-001`, `PERF-BENCH-DECISION-001`, `PERF-BENCH-COHORT-001`; UNKNOWN nunca ganho.
3. Alterar o menor conjunto coeso que entregue o comportamento ponta a ponta e executar validacoes focadas durante a edicao.
4. Fechar por requisito e por obrigacao com prova positiva, negativa por `risk_surfaces`, casos irmaos e regressao em `requirement-attack-matrix.json`, conforme `references/requirement-closure-gate.md`. `obligation_control_map` e `test_coverage_contract` completos; para requisito estrutural executar `references/structural-invariant-gate.md`, efeito correto nao substitui forma exigida.
5. Referencia posterior: `REF-LIVE-001`; destino temporal: `TEMP-PERIOD-001`/`TEMP-DEST-001` conforme aplicabilidade. Reporting retido: `coverage_contract.retained_tiers`, controle proprio por tier no entrypoint real e probe de borda/timezone, conforme `references/temporal-consistency-gate.md`.
6. Quando `produced_diff` estabilizar, executar uma reconciliacao pos-diff das superficies conforme `references/implementation-workflow.md`, incluindo `scripts/map_runtime_consumers.py`, `coverage.complete=false` implica `UNKNOWN`. Nova superficie reabre o mesmo work item sem recalcular o plano inteiro.
7. Descobrir todos os erros baratos relacionados antes de devolver a rodada; depois do primeiro finding, percorrer tambem requisitos/familias ainda sem controle discriminante para colher blockers independentes baratos no mesmo ciclo.
8. Atualizar documentacao simples por delta no mesmo recorte. Quando houver mudanca semantica normativa, executar `DOC-SEMANTIC-DRIFT-001`: buscar fora do diff, classificar todas as alegacoes antigas relevantes e reabrir o work item se surgir fonte canonica concorrente.
9. Permanecer em correcao enquanto houver falha executavel, requisito sem prova, familia de risco material nao saturada, superficie pos-diff sem controle ou controle herdado nao executado. O gate final confirma cobertura; nao deve ser a primeira etapa a descobrir ataque barato derivavel do contrato ou do diff.

### 4. Higiene interna limitada

Aplicar `references/hygiene.md` somente depois da implementacao funcional e antes do gate final.

Quando o plano exigir `codebase-grounding`, fechar `codebase-grounding.json` nesta etapa e executar `scripts/validate_codebase_grounding.py` no gate final sobre o SHA congelado. Quando exigir `code-growth`, executar `scripts/check_code_growth.py` no mesmo ponto. Resultado diferente de `READY` em qualquer um bloqueia o freeze.

- Inspecionar apenas arquivos tocados e consumidores diretos.
- Corrigir somente duplicidade, codigo morto, dependencia sem uso ou complexidade introduzida/agravada pela entrega.
- Aceitar `no-change` sem chamada externa.
- Nao iniciar refatoracao ampla, reformatacao global ou melhoria opcional.
- Reexecutar apenas checks invalidados pelo safe-fix.

### 5. Especialidades condicionais

Seguir `references/domain-delegation.md`.

- `design-interface`: duas fases com fingerprints distintos, `mode=guidance` antes primeira edicao visual e `mode=internal-verification` apos diff e antes gate final. Nova tela/pagina/rota navegavel sempre impacto visual material; aplicar verificacao integral em `references/domain-delegation.md`.
- `fluxos-conversacionais`: continuidade persistida, callbacks, filas, retry, idempotencia, expiracao, cancelamento ou concorrencia.
- `documentacao-repositorio`: somente impacto amplo, ADR/runbook/API ou contradicao global.

Canonicalizar por `skill + requirements + paths + input_fingerprint`; `reuse-candidate` exige hash, identidade, resultado e artefato.

### 6. Gate final e freeze

0. Quando houver PR, reconsultar base/head e executar novamente `references/pr-conflict-resolution.md`. Se a base avancou e criou conflito, resolver primeiro na mesma PR, considerar o head resultante materialmente novo e somente entao iniciar/reiniciar o gate final. Nenhum freeze e valido sobre uma PR `dirty`.
1. Executar uma unica vez o conjunto final exigido pelo perfil com `scripts/run_attested_gate.py`.
2. Exigir working tree limpa, comandos, cwd, SHA, tempos, exit code e hashes.
3. Executar `internal-adversarial-gate` e todos os controles especializados aplicaveis no SHA final conforme `references/audit-readiness-exhaustive.md`. Impacto visual exige `internal-verification`; guidance nao fecha. Reaplicar `CANON-DIVERGENCE-001`, `REL-SEM-001`, gates temporal/liveness, `AUTH-EFFECT-SCOPE-001`, `PERF-STAGE-ATTR-001`, `PERF-CRITICAL-WORK-001`, `PERF-BENCH-PATH-001` e A/A/B com `PERF-BENCH-NOISE-001`, `PERF-BENCH-DECISION-001`, `PERF-BENCH-COHORT-001` quando aplicaveis; audit escape reexecuta controles herdados e casos irmaos.
4. Executar integralmente o protocolo de validadores e saturacao de `references/audit-readiness-exhaustive.md` no SHA final: `validate_specification_coverage.py`, `validate_requirement_attack_matrix.py`, `validate_risk_saturation.py`, `validate_inherited_controls.py`, `validate_handoff_readiness.py`, `validate_audit_escape_lineage.py`, `validate_independent_rejection_closure.py`, `validate_evidence_freshness.py` conforme condicoes ali explicitadas; nenhuma closure terminal `pending`, evidencia ancestral como atual ou superficie material sem controle.
   Preservar `obligation_control_map`, `test_coverage_contract`, `documentation_consistency.status=passed`, `evidence-provenance.json`, histórico herdado e flags exatas.
   Antes de liberar o handoff publicado, se o `result-only-child` tocar `inherited-controls.json` ou `audit-escape-closure.json`, comparar os artefatos publicados tambem contra as versoes do **material parent**. A comparacao historica externa nao substitui essa prova local de monotonicidade do filho de resultados.
5. Fazer blocker-harvest final barato: varrer todos os requisitos atômicos e familias canonicas ainda sem ataque, mesmo que um blocker anterior ja torne o candidato reprovavel. Quando houver mudanca normativa, executar `DOC-SEMANTIC-DRIFT-001` no SHA final e bloquear se `documentation_consistency` nao tiver termos antigos/novos, busca fora do diff, inventario completo ou se `documentation:canonical-claims` estiver ausente da matriz/saturacao.
6. Congelar o **material head SHA** somente depois de requisitos, documentacao, especialidades, controles de escape, controles herdados, matriz de ataques, saturacao e gates estarem favoraveis. O commit posterior que contenha somente o pacote de handoff autorizado nao muda essa identidade material.
7. Se houver finding, criar work items agrupados por causa e invalidar apenas descendentes afetados.
8. Antes do freeze, rejeitar toda evidencia `quantitative` cujo `subject_sha` seja diferente do material head final. Nao aceitar equivalencia estrutural do delta como substituto de reexecucao da medicao.

### 7. Remediacao eficiente

1. Agrupar findings relacionados pela mesma causa raiz.
2. Quando a entrada vier de auditoria estruturada imediatamente anterior, validar a identidade uma vez e converter findings com ID, severidade, causa e remediacao em work items sem redescobrir requisitos nao afetados. Preservar tambem `reason`, `recovery_scope`, `requires_refreeze`, `material_head_sha`/`certified_material_head_sha` e `current_head_sha` informados pela auditoria.
   Antes de qualquer fast path de handoff, executar `scripts/classify_handoff_recovery.py` com leitura remota fresca; `post-write-refreeze`/`requires_refreeze=true` e um piso que nao pode ser rebaixado por `handoff-stale` ou pela ausencia de finding funcional.
3. Executar todos os checks baratos que possam revelar erros irmaos antes de iniciar nova edicao.
4. Nao repetir comando ou mudanca sem nova hipotese, input alterado ou evidencia adicional.
5. Incrementar ciclo somente depois de verificacao que exija nova implementacao.
6. Se o mesmo fingerprint reaparecer, parar tentativa cega e executar causa raiz.
7. Antes de parecer interno favoravel, repetir gate final completo no SHA final. `failed_gate.deterministic=true`: replay do **mesmo comando** `failed_gate.command`, SHA, exit code zero, evidencia real e `audit-remediation.json` validado antes handoff. Aplicar `references/implementation-workflow.md`; gate que consome certificacao exige `references/certificate-postconditions.md`.
7.1. Preservar ordem dos checks aplicaveis; posterior a falha fica `not-reached`, nunca verde por inferencia. `connector-only` exige evidencia remota do gate especifico antes de fixed.
8. Se uma auditoria independente encontrou finding bloqueante em candidato antes aprovado internamente, classificar primeiro `targeted-remediation|systemic-remediation`. Para targeted, fechar exatamente o caso literal e superficies diretamente impactadas; para systemic, fechar a **classe do escape** com casos irmaos, teste preventivo, controle adversarial reutilizavel e fortalecimento de prevencao + deteccao. Nao promover um defeito local a sistemico apenas porque houve audit escape.
9. Fechar `audit-escape-closure.json` cumulativo por escape conforme `references/audit-escape-closure.md`, `status=passed`, `required_attack_dimensions`, preservar IDs e catalogo/controles herdados antes freeze/handoff.
10. Reexecutar cumulativamente todos os controles herdados ainda aplicaveis conforme `references/cumulative-audit-controls.md`; comparar `inherited-controls.json` anterior, preservar `source_audits` e cada ID ativo ou aposentadoria comprovada exact-head. Nunca `not-applicable` para risco ainda exigido, `superseded` exige controle equivalente ativo.
11. Toda nova rejeicao independente consome `rejection_id` e produz `learning-closure.json` conforme `references/learning-generalization.md`; `same-finding-still-open` continua evento anterior, sem duplicar. Somente `systemic-escape` exige promocao generica; nunca inventar ID.
12. Alteracao permanente de Skill exige `scripts/validate_skill_genericity.py --skill-root .` e aplicar integralmente os controles de genericidade de `references/learning-generalization.md`.
13. Depois da remediacao, repetir a saturacao completa das familias afetadas e a colheita barata de blockers antes de consumir outra auditoria independente; **nao reenviar para nova auditoria** enquanto a classe de escape ou qualquer blocker aplicavel permanecer aberto. Para escape `documentation-claim-drift`, a classe so fecha depois de `DOC-SEMANTIC-DRIFT-001` encontrar e reconciliar alegacoes antigas em pelo menos duas superficies documentais sinteticas/transferiveis, sem depender do caso original. Fingerprints iguais sem nova evidencia exigem causa raiz, nao nova tentativa cega.
14. Se a remediacao criar novo material head depois de uma medicao quantitativa, marcar a medicao stale e reexecutar o protocolo no novo SHA antes do refreeze; nao reancorar o resultado antigo apenas alterando `head_sha` na matriz.

### 8. Remoto, CI autopilot e handoff

Usar `ci_mode=delivery-snapshot` somente para a primeira observacao do material SHA, transferir automaticamente a propriedade temporaria para `corrigir-ci` quando o run ainda nao estiver terminal verde e, no retorno, retomar obrigatoriamente em `finalize-after-ci`. Antes do fechamento terminal, resolver `audit_transport` conforme `references/native-github-audit-contract.md`; carregar `references/terminal-handoff.md` somente para `certified-handoff`.

1. Reconsultar head/base e executar `references/pr-conflict-resolution.md`; PR `dirty` exige resolucao material na mesma PR e novo gate/freeze. Reconciliar delta externo sem force-push para restaurar SHA material antigo. Para correcao exclusiva de `result-only-child` stale, aplicar a excecao estreita de `references/result-only-pr-recovery.md` e `scripts/validate_result_only_pr_recovery.py`; nunca force material.
1.1. PR substituta somente se preservacao segura impossivel, `replacement_pr_budget=1`; aplicar `references/result-only-pr-recovery.md` antes de criar branch/PR, e simular antes de publicar resultados.
2. Publicar rodada multi-arquivo atomicamente em um commit material quando API permitir. Filho `result-only` terminal somente apos resultado CI material (salvo checkpoint nao auditavel por impedimento real de runtime). Antes de blobs por connector, aplicar `references/large-artifact-transport.md`.
3. Fazer uma unica observacao inicial somente leitura sob `delivery-snapshot`; aplicar integralmente a transferencia de ownership de `references/remote-gate.md`.
4. CI nao verde (`pending-no-run`, `queued`, `in_progress`, `waiting`, `completed/failure`, `cancelled` ou outro terminal nao verde): transferir imediatamente para `corrigir-ci` em `ci_mode=ci-remediation-loop` na mesma invocacao, sem novo prompt.
5. Passar o envelope completo de `references/remote-gate.md`; `actionable-delivery` e remediado pela subrotina, que nao chama `entregar-issue` de volta.
6. Recebido `ci_state=green` e `ci_owner_closed=true`, executar imediatamente `scripts/finalize_after_ci_checkpoint.py` e aplicar `references/finalize-after-ci.md`: reconsultar PR/head, preservar gates validos se material identico; caso contrario `material_dirty_since_freeze` e `reason=post-ci-refreeze`. Impedimento real implica `bloqueado-por-impedimento-real`, `Libera auditoria: NAO`.
7. Somente depois de existir **material head verde em CI**, resolver `audit_transport` usando o contrato canonico no trusted anchor e `scripts/classify_audit_transport.py`.
   - `native-github-audit`: seguir `references/native-github-audit-contract.md`; **nao** gerar `.audit/entregar-issue`, `handoff-ready.json` ou `result-only-child`. Reconsultar identidade remota, changed paths e checks/runs exact-head e emitir `terminal_native_audit_ready=READY` vinculado ao material head corrente.
   - `certified-handoff`: depois de CI material verde, aplicar integralmente `references/handoff-certificate.md` para gerar pacote neutro, `handoff-ready.json`, certificar issue-local diff e simular o `result-only-child` exato antes da primeira escrita remota; publicar somente apos `READY`. Validar parent + allowlist.
8. Em `certified-handoff`, guardar `published_handoff_head_sha` retornado e aplicar integralmente `references/terminal-handoff.md` com nova leitura remota. Em `native-github-audit`, depois da ultima escrita material exigir `current_head_sha == material_head_sha` congelado e checks/runs obrigatorios verdes; drift exige revalidacao/refreeze.
9. Encaminhar para `auditar-issue` somente em contexto separado, CI material verde e um fechamento terminal valido para o transporte selecionado: `terminal_handoff=READY` em `certified-handoff` ou `terminal_native_audit_ready=READY` em `native-github-audit`. Confirmar esse fechamento com `scripts/validate_delivery_completion.py` (passando `terminal-handoff-proof.json` emitido por `validate_terminal_handoff.py` em `certified-handoff`); qualquer `BLOCK` impede a saida apta a auditoria. No modo certificado, manter os requisitos de `standard-evidence`/matriz/saturacao conforme perfil.
   Qualquer identidade stale, commit material posterior ou impedimento real encerra com `Libera auditoria: NAO`.

## Fast paths

- `finalize-after-ci`: validar checkpoint e aplicar `references/finalize-after-ci.md`, sem repetir discovery/readiness/plano/suite material; refreeze somente se material mudou, rota nativa sem `.audit`.
- `post-ci-refreeze`, `recovery_scope=post-write-refreeze`, `requires_refreeze=true` ou qualquer pos-escrita material: usar o mesmo `post-write-refreeze` de `references/terminal-handoff.md`; invalidar apenas descendentes do delta, refazer gate final/freeze no head material corrente e publicar novo result-only child. O envelope v2 de `corrigir-ci` seleciona este recorte por `next_phase=finalize-after-ci`; nao existe callback da subskill para o controlador.
- correcao exclusiva de `result-only-child` em PR aberta: aplicar `references/result-only-pr-recovery.md` e `scripts/validate_result_only_pr_recovery.py` antes de branch/PR nova.
- `handoff-not-produced|handoff-stale`: executar `scripts/classify_handoff_recovery.py` com certificado, identidade remota e piso de auditoria frescos. `handoff-only` exige retorno explicito do classificador, mesmo target e nenhum refreeze pendente; `foreign-target` exige reconstrucao, e material drift exige `post-write-refreeze`.
- findings estruturados de auditoria imediatamente anterior: usar os findings como work items prontos; nao repetir discovery, readiness ou decomposicao integral da issue.
- ambiente sem checkout executavel: selecionar uma vez `connector-only` ou `artifact-bundle`; nao repetir clone/instalacao sem evidencia material nova.
- PR `dirty`/conflitada: aplicar `references/pr-conflict-resolution.md` antes gate final/CI, mesma branch/PR; resolucao material invalida freeze/CI descendentes.
- CI nao terminal no material head: aplicar `references/remote-gate.md`, delegar automaticamente a `corrigir-ci`, retomar em `finalize-after-ci`; nunca novo acionamento, discovery ou ping-pong.
- documentacao/assets isolados: perfil `light`; config/schema, testes ou gerados preservam apenas os gates aplicaveis.
- finding novo nos mesmos arquivos: novo `work_item_fingerprint`; igualdade de paths nao autoriza reuso.

## Fechamento obrigatorio

`handoff-not-produced|handoff-stale` **nao seleciona fast path sozinho**; aplicar sempre o classificador e respeitar o piso de recuperacao da auditoria.

Antes do resultado terminal, executar `references/delivery-obligation-completion-gate.md`.

O controle de saida e por **obrigacao**, nao por quantidade de commits: apos cada patch, listar obrigacoes abertas e executar a proxima enquanto houver caminho de escrita/validacao disponivel. CI pendente nao bloqueia patch independente. Um bloqueio global so pode encerrar a rodada com evidencias de impedimento por cada obrigacao aberta, conforme `DELIVERY-EXECUTABLE-007`. Nunca transformar pendencia executavel em justificativa narrativa de retorno.

## Saida

Declarar exatamente um estado:

- `aprovado-operacionalmente-sem-ressalvas`: somente com `external-audit.json` assinado por `auditar-issue` em contexto separado para o material head corrente e aceito por `<auditar-issue>/scripts/validate_external_audit_report.py <external-audit.json> --trusted-auditors <registro>`, com registro de auditores que o candidato nao pode alterar; parecer apenas textual nunca basta;
- `aprovado-internamente-pendente-auditoria-independente`;
- `bloqueado-por-impedimento-real`.

Nunca afirmar independencia apenas por trocar de Skill no mesmo contexto. Para qualquer saida `aprovado-internamente-pendente-auditoria-independente`, exigir CI material terminal verde e fechamento coerente com `audit_transport`: em `certified-handoff`, `artifact_reuse` sem foreign target ativo e `terminal_handoff=READY` com `repository/work_item/PR`, `material_head_sha` e `published_handoff_head_sha`; em `native-github-audit`, contrato canonico confiavel no trusted anchor, `terminal_native_audit_ready=READY`, identidade remota exact-head e nenhuma dependencia de
   `.audit/entregar-issue`. Nao usar CI pendente como estado final voluntario e nao usar o rotulo vago `limite-atingido-com-pendencias`; se a execucao realmente nao puder continuar, descrever o impedimento concreto em `bloqueado-por-impedimento-real` e `Libera auditoria: NAO`. Entregar requisitos fechados/abertos, arquivos, comandos, evidencias, findings agrupados, SHA congelado, estado remoto e proximo gate real.

## Contrato canonico

Os artefatos internos legados do controlador continuam usando o contrato declarado em `contracts/version.json`. Em `native-github-audit`, nenhum certificado/handoff `.audit` e emitido. Em `certified-handoff`, para o certificado/handoff consumido por `auditar-issue`, usar `contract_version=2026-08-20.3` (default de `build_handoff_certificate.py`). Nunca emitir handoff com `contract_version` diferente da exigida pelo auditor.
   Executar `scripts/controller_cli.py validate-contracts` e os testes focados; drift global preexistente deve ser reportado separadamente, nao mascarado por troca de numero.
