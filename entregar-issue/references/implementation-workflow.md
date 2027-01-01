# Implementacao interna

## Quando ler este arquivo

Ler sempre: define preparar, implementar, validar durante a edição e fechar por requisito.

## Índice



- [Gatilhos e invariantes do control plane](#gatilhos-e-invariantes-do-control-plane)
- [Procedimento por fase](#procedimento-por-fase)
- [Principio](#principio)
- [Preparar](#preparar)
- [Preflight de testes](#preflight-de-testes)
- [Implementar](#implementar)
- [Controles criticos preservados](#controles-criticos-preservados)
- [Reconciliar risco pelo diff](#reconciliar-risco-pelo-diff)
- [Remediar gate deterministico reprovado](#remediar-gate-deterministico-reprovado)
- [Validar durante a edicao](#validar-durante-a-edicao)
- [Fechamento por requisito](#fechamento-por-requisito)

## Principio

Executar implementacao como uma etapa interna do mesmo controlador. Consumir snapshot, fechamento, risco, caminhos, work items e write ownership sem reatomizar a issue.

## Preparar

1. Mapear cada requisito somente para as camadas necessarias.
2. Ler referencias especializadas apenas quando os sinais de risco existirem.
3. Para cada `risk_surface` ja conhecida, definir antes da primeira edicao o controle positivo, o controle negativo primario e a regressao focada que fecharao a superficie. Quando o controle for automatizavel, preferir um teste/procedimento que demonstre a falha da `plausible_wrong_implementation`, nao apenas um teste nominal do caminho feliz.
4. Registrar `input_fingerprint`, `implementation_scope`, `work_item_fingerprint` e `write_owner`.
5. Nao usar arquivos produzidos nesta rodada como novo input para reabrir a propria rodada; o diff pode apenas revelar superficies adicionais para reconciliacao pos-diff.

## Preflight de testes

Antes de editar qualquer teste, comparar requisito e plausible_wrong_implementation com casos, parametrizacoes, fixtures e helpers ja existentes, no nivel adequado (unitario, integracao, contrato, E2E). Iniciar pelo recorte afetado e ampliar so quando houver consumidor/risk surface adicional. A decision tree, os registros no codebase-grounding.json e a validacao GROUND-TEST-001 pertencem a references/codebase-grounding-gate.md. Registrar casos cobertos, extensoes ou necessidade objetiva de novo teste; dois nomes iguais nao provam oraculo igual e nomes diferentes nao exigem novo teste. Em ajuste pos-CI ou pos-auditoria, repetir o preflight apenas para riscos e testes invalidados. Inspecionar no diff skips, remoção de asserções e redundancia; manter testes cujo runner/consumidor nao possa ser demonstrado como obsoleto. Nunca corrigir CI reduzindo cobertura.

## Implementar

- Alterar o menor conjunto coeso de arquivos.
- Preservar arquitetura e contratos publicos, salvo mudanca explicitamente requerida.
- Implementar comportamento ponta a ponta, nao apenas o caminho feliz.
- Atualizar testes e documentacao no mesmo recorte, depois de avaliar reuse/extend/create/keep/remove-candidate dos cenarios afetados.
- Evitar TODO permanente, mock definitivo, seed incompleto ou fallback que esconda obrigacao.
- Para persistencia, autorizacao, entrada nao confiavel, provider, retry, concorrencia ou proveniencia, aplicar as referencias especializadas.

## Controles criticos preservados

- Validar identificadores estruturados recebidos do cliente antes do primeiro adapter ou comando SQL; nao depender do cast do banco como validacao publica.
- Tratar erro inesperado de persistencia como 5xx fail-closed: resposta publica generica, `correlationId` preservado e detalhes brutos somente em log interno redigido.
- Para entrada nao confiavel, preservar a representacao bruta ate concluir validacoes de bytes, vazio, encoding, limite, hash e identidade; nao normalizar antecipadamente.
- Inventariar modos, branches e todos os campos consumidos. Construir a matriz modo x invariante x familia de campo e aplicar `accepted_modes x consumed_fields x field_scope_placements`; um campo representativo nao comprova os demais. Cobrir limite + 1, padding externo e fronteira publica com os controles `IP-RAW-001`, `IP-MODE-001`, `IP-SCOPE-001`, `IP-INACTIVE-001` e `IP-EFFECT-001`.
- Para estados com proveniencia (`confirmedBy`, `confirmedAt`, snapshot, origem ou justificativa), tratar reenvio semanticamente identico como no-op. Executar `PROV-NOOP-001`: ator A confirma, ator B reenvia o mesmo estado ao alterar outro campo e um caso irmao em que B muda realmente a decisao. Preservar a proveniencia de A no no-op e transferi-la somente na mudanca efetiva. Validar persistencia apos releitura e tambem harness de schema reduzido/legado quando houver migration, trigger ou constraint.
- Quando calculo/agregado depende de uma dimensao semanticamente repetida entre registros ligados, aplicar `REL-SEM-001` antes de validar apenas o consumidor: inventariar todos os produtores que podem criar/alterar a relacao, usar valores deliberadamente incompatíveis, atravessar o entrypoint canonico de escrita e exigir rejeicao fail-closed ou transformacao/conversao explicita. Cobrir pelo menos criacao versus atualizacao ou outro par de lifecycle/produtor. Releitura/aggregate downstream deve provar que o estado incompatível nao sobreviveu nem foi apenas relabelado.
- Quando evidencia, revisao, aprovacao ou decisao definir o escopo de uma mutacao posterior, aplicar `evidence-effect-scope-gate.md`: derivar o conjunto autorizado da fonte canonica no ponto do efeito e provar por fixture divergente que `effect_b` e rejeitado quando a fonte autoriza apenas `effect_a`. Repetir o ataque em branch emergencial, override, excecao, bypass ou fallback quando existir. Validar ausencia de linha, evento, timestamp, outbound ou estado parcial para o efeito fora do escopo.
- Garantir que uma tentativa do executor produza no maximo uma chamada outbound ao provider. Helpers transitivos nao podem executar probe, diagnostico ou recuperacao oculta.
- Para latencia/desempenho, aplicar `performance-critical-path-gate.md`: inventariar I/O/operacoes diretas, transitivas e paralelas do entrypoint produtivo, classificar a etapa semantica e confrontar cada operacao com a fronteira de `db_ms`/`context_ms`/`llm_ms`/`persist_ms`/delivery ou metrica equivalente. Uma metrica parcial nao fecha observabilidade so porque `total_ms` esta correto.
- Para otimizacao de caminho critico, mapear saidas realmente consumidas por cada ramo. Helper/context builder que executa query, serializacao ou calculo para campos descartados pelo consumidor permanece trabalho nao essencial. Provar ausencia por zero invocacoes no ramo otimizado e presenca/correcao no ramo irmao que realmente necessita do dado.
- Para alerta, incidente, pendencia ou notificacao persistente que possa ser reaberta por mudanca material de estado, nao limitar a decisao de abertura ao instante de criacao da entidade/janela. Executar `ALERT-REOPEN-001`: partir de estado + alerta ja persistidos, provocar uma escalada material de severidade/faixa e separadamente um vencimento sem resolucao, exigir exatamente um novo/reaberto evento por transicao e zero duplicatas em retries. Quando um novo horizonte temporal for criado por extensao/renovacao, seu vencimento deve possuir identidade propria e poder gerar nova reabertura sem reutilizar silenciosamente o evento do horizonte anterior.
- Quando retry, idempotencia, duplo envio, mobile ou teclado forem requisitos, executar o fluxo em navegador real; busca textual no source nao substitui a prova.

## Reconciliar risco pelo diff

Depois que o recorte funcional estabilizar e antes de encerrar a implementacao, executar uma unica reconciliacao incremental usando `produced_diff`, entrypoints e consumidores diretos:

1. procurar somente superficies materiais novas que nao eram derivaveis antes da edicao, como novo endpoint, store, processo, fallback, canal de credencial, serializer, fronteira publica ou dependencia transitiva;
2. cruzar cada superficie nova com `risk_family`, `plausible_wrong_implementation` e controles ja registrados em `requirement-attack-matrix.json`;
3. para superficie sem controle primario, manter o mesmo `work_item_fingerprint`, criar o controle focado e executa-lo antes de sair da etapa;
4. nao recalcular readiness, plano ou requisitos ja estaveis por causa do proprio diff;
5. registrar como falha de shift-left qualquer ataque barato derivavel do contrato ou do diff que apareca pela primeira vez apenas no gate final.

A reconciliacao pos-diff existe para antecipar o que a auditoria tentaria refutar, nao para executar uma segunda auditoria completa.

## Remediar gate deterministico reprovado

Quando o work item vier de auditoria/CI com um comando deterministico que falhou, tratar esse comando como parte do contrato da remediacao. Reproduzi-lo antes da edicao quando possivel e reexecuta-lo no novo material head depois da correcao. Comando de sintaxe, teste parcial ou ferramenta diferente nao fecha o finding. Persistir comando original, exit code anterior, comando reexecutado, `subject_sha`, exit code zero e hash do log em `audit-remediation.json`.

Se o workflow for sequencial e um passo anterior abortou a cadeia, marcar os passos seguintes como `not-reached`; nao declarar lint/typecheck/test/build aprovados sem execucao observada.

## Validar durante a edicao

Executar somente checks focados:

- teste unitario ou integracao diretamente relacionado;
- lint, type-check ou build parcial aplicavel;
- migration, schema ou contrato publico afetado;
- links, exemplos e comandos documentais alterados;
- navegador real apenas quando a prova exigir interacao, retry, idempotencia, teclado, responsividade ou continuidade.

Nao executar a suite completa a cada ajuste.

## Fechamento por requisito

Antes de encerrar a implementacao, registrar para cada requisito:

- comportamento implementado;
- arquivos e entrypoints;
- evidencia positiva;
- todas as `risk_surfaces` materiais conhecidas;
- controle negativo discriminante primario para cada `risk_family + surface`;
- casos irmaos que variem `surface + dimension` quando exigidos pela familia;
- regressao;
- limitacao ou pendencia real.

Antes de declarar o requisito fechado, carregar somente o checklist aplicavel:

- contrato publico, catalogo/planilha, verbos, fidelidade de testes ou fechamento campo a campo: `implementation-fechamento-contrato.md`;
- fronteira publica, mutacao condicionada, concorrencia, vigencia, permissoes, transicao terminal ou formulario com retry: `implementation-fechamento-alto-risco.md`;
- adapter, provider, politica de runtime, traducao de request ou compatibilidade legada: `implementation-fechamento-infraestrutura-runtime.md`;
- leitura/projecao publica, fonte canonica em multiplas superficies ou documentacao concorrente: `implementation-fechamento-leitura-consistencia.md`.

Nenhum requisito segue ao gate final com superficie material conhecida sem controle focado executado. Executar uma leitura final do diff e procurar erros irmaos da mesma causa. Nao devolver a rodada com apenas o primeiro erro barato descoberto.

## Procedimento por fase

**Implementacao interna**

6. Quando `produced_diff` estabilizar, executar uma unica reconciliacao pos-diff das superficies materiais reveladas por entrypoints, consumidores, runtime graph (`scripts/map_runtime_consumers.py`; `coverage.complete=false` mantem a superficie `UNKNOWN`), persistencia, fronteiras e dependencias tocadas. Cruzar somente o delta de superficies com a matriz existente; superficie nova reabre o mesmo work item e recebe controle focado antes de sair da implementacao, sem recalcular o plano inteiro.

**Remediacao eficiente**

7. Antes de parecer interno favoravel, repetir o gate final completo no SHA final. Para `failed_gate.deterministic=true`, executar o **mesmo comando** de `failed_gate.command`, sem substituir por teste ou lint parcial. Registrar replay, SHA, exit code zero e evidencia real em `audit-remediation.json`; seu validador deve passar antes do handoff. Se o gate consumir a propria certificacao, aplicar `references/certificate-postconditions.md`: preparacao nao publicavel, replay factual e fechamento final estrito; nos demais casos, replay antes do freeze.
7.1. Quando checkout local executavel estiver disponivel, alinhar o gate final deterministico com a sequencia dos checks obrigatorios do workflow corrente para os arquivos/superficies afetados (por exemplo formatacao -> lint -> typecheck -> testes -> build quando declarados). Um passo anterior vermelho significa que passos posteriores estao `not-reached`, nunca verdes por inferencia. Em `connector-only`, nao inventar paridade local: exigir evidencia remota existente para o gate especifico antes de marcar o finding como fixed.

## Gatilhos e invariantes do control plane

**Implementacao**

0. `design-interface` em `pre-implementation`: executar `mode=guidance` antes da primeira edicao visual, com requisitos, caminhos, cenarios, design system e fingerprint conforme `references/domain-delegation.md`; preservar `write_owner`.
1. Antes da primeira edicao material de cada work item, aplicar integralmente `references/controller-adversarial-evidence.md`: converter `plausible_wrong_implementation + risk_surfaces` em testes positivos, controle negativo primario por `risk_family + surface` (discriminante) e regressao; provar que distinguem a implementacao errada quando automatizavel. Especialmente `evidence-effect-scope`, `semantic-identity-propagation`, `relational-semantic-integrity` (`REL-SEM-001`), nunca substituir boundary real por mock ou fixture.
2. Desempenho/latencia: aplicar `references/performance-critical-path-gate.md` e procedimento de `references/controller-adversarial-evidence.md` no entrypoint produtivo, preencher `performance_contract.operations`, `optimized_branch`; executar `PERF-STAGE-ATTR-001`/`PERF-CRITICAL-WORK-001` e `PERF-BENCH-PATH-001` se benchmark. A/A/B pre-declarado em `references/benchmark-aa-b-plan.json`, `scripts/benchmark_aa_b.py`, `PERF-BENCH-NOISE-001`, `PERF-BENCH-DECISION-001`, `PERF-BENCH-COHORT-001`; UNKNOWN nunca ganho.
3. Alterar o menor conjunto coeso que entregue o comportamento ponta a ponta e executar validacoes focadas durante a edicao.
4. Fechar por requisito e por obrigacao com prova positiva, negativa por `risk_surfaces`, casos irmaos e regressao em `requirement-attack-matrix.json`, conforme `references/requirement-closure-gate.md`. `obligation_control_map` e `test_coverage_contract` completos; para requisito estrutural executar `references/structural-invariant-gate.md`, efeito correto nao substitui forma exigida.
5. Referencia posterior: `REF-LIVE-001`; destino temporal: `TEMP-PERIOD-001`/`TEMP-DEST-001` conforme aplicabilidade. Reporting retido: `coverage_contract.retained_tiers`, controle proprio por tier no entrypoint real e probe de borda/timezone, conforme `references/temporal-consistency-gate.md`.
6. Quando `produced_diff` estabilizar, executar uma reconciliacao pos-diff das superficies conforme `references/implementation-workflow.md`, incluindo `scripts/map_runtime_consumers.py`, `coverage.complete=false` implica `UNKNOWN`. Nova superficie reabre o mesmo work item sem recalcular o plano inteiro.

### Proposta RED–GREEN (politica v1 prospectiva, nao vigente)

Preparo do GROUND-TEST-001, sem novo gate ou autoridade. Schemas v1/v2,
validadores, publicador, criterios e historico permanecem inalterados.
Um campo, versao ou comentario do candidato nao ativa a proposta.
Ativacao futura exige contrato versionado na base confiavel, independente
do HEAD, compatibilidade e revisao dos pontos existentes de preparo,
binder, certificacao, publicacao e auditoria. Sem isso vale o contrato
anterior; campos/versoes desconhecidos continuam recusados.

Para comportamento novo/corrigido ou controle normativo materialmente
alterado que exija discriminacao reproduzivel, inventariar e reutilizar
ou estender oraculos existentes. Registrar por controle requisito/risco,
cenario, nivel, entrypoint, oraculo e disposicao fundamentada. Edicao
sem impacto nao exige novo teste. Distinguir falha de instrucao,
contrato, comportamento e operacao real; fixture nao prova operacao real.

Prova futura: baseline anterior ou mutante incorreto plausivel isolado,
candidato e fonte identificados por SHA/digest, ambiente e entradas
comparaveis; mesmo caso, comando e oraculo discriminante. Registrar
origem, RED esperado/observado e razao causal. Setup, sintaxe, dependencia,
caso nao coletado, troca/enfraquecimento de oraculo ou ambiente
incompativel nao provam RED. Nunca publicar mutante em branch protegida.

GREEN aponta a prova original autenticada do material exato exigida
pelo binder, sem duplicar JUnit, IDs ou aliases; preservar papeis
distintos, ancoras, regressao e controles historicos. Revalidar no
material final apos refatoracao relevante, sem transferir prova stale.
RED inviavel: registrar motivo, risco e alternativa verificavel
(mutacao isolada, adversarial ou estatica conclusiva se pertinente).
Nao aplicavel exige fonte/justificativa; prova material ausente e
UNKNOWN/blocked, nunca aprovada. Alternativa nao dispensa GREEN aplicavel.

Controles recusariam identidade/oraculo divergente, RED por setup,
GREEN ausente/skip/falha/stale, alternativa sem prova ou disposicao
aplicavel ausente. Juizo semantico continua independente. Piloto e
extensao da pre-validacao existente sao posteriores; sem retrocertificar
snapshots ou condicionar a politica ao fechamento do piloto.
