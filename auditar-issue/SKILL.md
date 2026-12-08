---
name: auditar-issue
description: Auditar em modo somente leitura implementacoes de issues, PRs, branches ou commits, comparando contrato, codigo, dados, testes, documentacao e comportamento executado. Usar em contexto separado para auditoria independente ou em `controller_mode=delivery-single-invocation`. Executar verificacao proporcional ao risco, evitar repetir auditoria da mesma identidade e reutilizar somente evidencias brutas validas. Em controller-adversarial produzir apenas aprovacao interna provisoria; nunca corrigir codigo nem declarar independencia inexistente.
---

# Auditar Issue

## Objetivo

Tentar refutar a entrega em somente leitura. Tratar o pacote recebido como indice, nao conclusao. Produzir evidencia propria suficiente para o nivel de garantia real sem repetir trabalho quando identidade e inputs permanecem identicos.

## Validade

- `independent`: contexto separado daquele que implementou, corrigiu ou coordenou o SHA.
- `pre-audit`: separacao nao demonstrada.
- `controller-adversarial`: pre-auditoria rigorosa no controlador de chamada unica; produz no maximo aprovacao interna.

Trocar de skill no mesmo contexto nao cria independencia.
O `internal-adversarial-gate` de `entregar-issue` e somente pre-auditoria; a auditoria `independent` existe fora do state graph da entrega.

## Origem da entrega e dono da remediacao

Resolver `delivery_origin` antes de emitir qualquer opcao de continuidade:

- `direct-entregar-issue`: a entrada veio de `entregar-issue`, de `controller_mode=delivery-single-invocation` com `return_control_to=entregar-issue`, ou de handoff certificado `.audit/entregar-issue` que pertence ao target atual.
- `standalone-unknown`: a origem anterior nao foi demonstrada.

Em `standalone-unknown`, entregar os findings sem escolher controlador por conta propria.

## Padrao obrigatorio da resposta

Comecar toda resposta humana sem preambulo e com exatamente uma destas linhas:

- `# RESULTADO: APROVADA`
- `# RESULTADO: APROVADA COM RESSALVAS`
- `# RESULTADO: APROVADA INTERNAMENTE`
- `# RESULTADO: INCONCLUSIVA`
- `# RESULTADO: REPROVADA`

Nao colocar titulo, validade, resumo, contexto, saudacao ou explicacao antes dessa linha. A primeira informacao visivel deve ser o resultado.

Imediatamente abaixo dessa linha, abrir o parecer com o bloco de conclusao em destaque:

```markdown
> **Conclusao:** `[veredito]` — achados bloqueantes: `[n]` — recomendacoes opcionais: `[n]`
> **Motivo determinante:** [uma frase objetiva]
> **Libera merge/release:** [SIM | NAO]

**Validade:** [Independente | Controller-adversarial | Pre-auditoria]
**Triagem:** bloqueadores comprovados: `[n]` | riscos inferidos: `[n]` | limitacoes do auditor: `[n]`
```

Validar **todo** parecer antes de publicar: executar `python <AUDIT_SKILL_ROOT>/scripts/validate_verdict_header.py <arquivo>` sobre cabecalho, itens estruturados e triagem. Em retificacao, usar `--revision --previous <anterior>`, comparar o parecer integral e exigir prova de cada item alterado ou removido, mesmo sob o mesmo ID; nunca retificar so verbalmente. O validador verifica coerencia de campos, nao substitui verificacao independente das provas. Seguir `references/report-template.md`.

O bloco deixa a conclusao visivel nas primeiras linhas e nao substitui o motivo determinante, a matriz, os achados nem o resultado estruturado; divergencia entre eles e defeito do parecer. Em `INCONCLUSIVA` por runtime, declarar no bloco que nao ha defeito funcional atribuido ao candidato.

Aplicar o mapeamento deterministico:

- `APROVADA`: somente auditoria `independent`, sem finding bloqueante, sem limitacao material e com todos os gates obrigatorios aprovados.
- `APROVADA COM RESSALVAS`: somente auditoria `independent`, sem finding bloqueante, mas com ressalva material nao bloqueante explicitamente demonstrada.
- `APROVADA INTERNAMENTE`: `controller-adversarial` ou pre-auditoria favoravel, sem finding bloqueante; nunca libera merge, fechamento ou release.
- `INCONCLUSIVA`: somente quando uma limitacao do runtime, ferramenta ou connector da propria auditoria impedir obter bytes exatos, executar recurso interno da Skill ou observar evidencia obrigatoria, sem evidencia de que o candidato ou a entrega causaram a limitacao. Nao converter limitacao de infraestrutura da auditoria em finding da issue.
- `REPROVADA`: qualquer finding bloqueante, requisito incorreto ou nao implementado, identidade invalidada, gate obrigatorio falho/ausente por responsabilidade do candidato ou da entrega, handoff ausente/stale/inconsistente quando `audit_transport=certified-handoff`, ou evidencia material que a entrega deveria ter produzido mas nao produziu. Em `native-github-audit`, ausencia de `.audit/entregar-issue` nao e finding por si so.

**Precedencia da triagem:** um bloqueador do candidato/entrega demonstrado por evidencia independente (inclusive fluxo de codigo inequivoco) exige `REPROVADA`, ainda que haja `audit-runtime-limitation` adicional; registrar a limitacao em separado e manter merge bloqueado. Somente risco inferido sem demonstracao nao e bloqueador: descrever o cenario e a prova pendente, sem atribuir defeito ao candidato. Sem bloqueador demonstrado e com prova obrigatoria inviabilizada exclusivamente pelo auditor, usar `INCONCLUSIVA`, jamais reprovar pelo DNS ou pela falta de bundle do runtime.

A decisao de liberacao aparece uma unica vez, no bloco de conclusao. Nao repetir a mesma informacao em outro ponto do cabecalho.

Usar `SIM` somente para `APROVADA` ou `APROVADA COM RESSALVAS` com validade realmente independente e portao de release satisfeito. Para `APROVADA INTERNAMENTE`, `INCONCLUSIVA` e `REPROVADA`, usar sempre `NAO`. Depois apresentar motivo determinante, achados e evidencias. O resultado estruturado JSON continua obedecendo aos schemas e nao deve ser inferido apenas do cabecalho humano.

## Carregamento progressivo

Ler sempre `references/evidence-rules.md`, `references/gate-preflight.md` e `references/finding-disposition-contract.md`. Ler `references/audit-invariants.md` em toda auditoria e derivar o contexto da etapa corrente em `references/stage-context.md` antes de cada etapa ou retomada. Ler `references/delivery-contract.md` somente quando houver handoff composto ou modo controller.

Ler somente quando aplicavel:

- etapa 0, readiness, transporte e reauditoria: `references/readiness-reaudit-protocol.md`;
- revisao da compactacao ou rastreabilidade de obrigacoes: `references/context-equivalence.md`;
- controller: `references/controller-mode.md` e `references/controller-evidence-contract.md`;
- desenho de controle negativo: `references/adversarial-control-design.md`;
- detectores, parsers, gates AST e remediacoes recorrentes: `references/semantic-mutation-saturation.md`; aplicar matriz metamorfica/pairwise antes do parecer, sem interromper a colheita barata apos os primeiros blockers;
- finding contra candidato antes aprovado internamente ou auditorias repetidas: `references/audit-escape-feedback.md`;
- nova auditoria apos reprovação independente/remediacao: `references/reaudit-readiness.md` e validar `audit-remediation.json`;
- pacote de entrega antes de gastar auditoria ampla: `references/delivery-saturation-preflight.md`;
- perfil de evidencia do handoff: `references/evidence-profiles-audit.md`;
- selecao entre handoff certificado e auditoria GitHub-native: `references/native-github-audit-contract.md`;
- certificado obrigatorio de handoff, somente quando `audit_transport=certified-handoff`: `references/handoff-certificate-preflight.md`;
- criterio quantitativo, benchmark, percentil ou controle `evidence_kind=quantitative`: `references/quantitative-evidence-audit.md`;
- `CODE-GROWTH-001` aplicavel ou artefato `code_growth` certificado: `references/code-growth-audit.md`;
- diff de codigo, testes ou referencias: `references/codebase-grounding-audit.md`;
- resolucao de scripts/artefatos no runtime: `references/runtime-resource-resolution.md`;
- DNS/checkout Git indisponivel com bundle oficial do CI: `references/offline-git-bundle.md`; executar `scripts/restore_ci_git_bundle.py` antes de declarar `audit-runtime-limitation` por ausencia de Git local.
- manifesto `base64-shards-v1`, artefato grande ou handoff transport-sharded: `references/large-artifact-consumption.md`;
- gate de auditoria ampla: `scripts/validate_audit_completeness.py` e `references/audit-completeness-gate.md`;
- apos primeiro blocker: `references/blocker-harvest.md`;
- provider, retry/fallback, ferramenta externa ou workflow com credenciais: `references/provider-call-and-secret-audit.md`;
- `input-parser`: `references/input-parser-audit.md`;
- auditoria externa assinada: `references/external-audit-contract.md`;
- critérios de aceite e proposta de reconciliação:
  `references/acceptance-criteria-reconciliation.md`;
- entrega: `references/report-template.md`.

## Fechamento de achados anteriores

Aplicar `references/finding-disposition-contract.md` a todos os findings e recomendacoes acionaveis, preservando IDs e status por HEAD. Nao converter item de outra fase em blocker sem requisito vinculante.

## Invariantes

Aplicar todas as invariantes em toda auditoria. Cada linha abaixo resume uma invariante; o texto normativo completo, com justificativa e controle discriminante, esta em `references/audit-invariants.md` e prevalece sobre o resumo.

1. Nao modificar codigo, banco, branch, PR ou issue.
2. Nao corrigir findings durante a auditoria.
3. Fixar identidade no inicio e revalidar no fim; resolver `audit_transport` primeiro e, em `certified-handoff`, provar o vinculo do handoff com o target (`subject`, `specification-snapshot`, `inherited-base-artifact`, `material_head_sha` versus `published_handoff_head_sha`).
4. Nao aceitar CI verde, checklist ou teste novo como prova unica.
4.1.1. Rederivar individualmente cada criterio de aceite com origem, texto, estado inicial, evidencia exata, decisao e acao proposta; checkbox nao e prova e criterio sem prova nao pode propor marcacao.
4.1. Reconstruir artefato transport-sharded somente por `scripts/audit_artifact_io.py`, exigindo hashes de manifesto/partes e `logical_sha256`; parte ausente ou divergente bloqueia o consumo.
5. Nao reutilizar conclusao do implementador como evidencia.
6. Nao produzir aprovacao importavel sem contexto separado e chave previamente confiada.
7. Em controller, devolver ao `entregar-issue` no mesmo fluxo, sem encerrar o ciclo e nao orientar nova conversa; permanecer somente leitura, nunca chamar `corrigir-ci` e incluir `next_phase=finalize-after-ci` no fast path terminal verde.
8. Separar `blocking` de `recommendation`.
9. Nao repetir auditoria com fingerprint, identidade material e artefatos identicos (ignorando timestamps): devolver relatorio vigente com `input_fingerprint`, `reused=true`, `reuse_source` verificavel, `changed_files=[]` e `requires_refreeze=false`.
10. Qualquer mudanca de identidade, contrato, risco, ambiente ou evidencia obrigatoria invalida o reaproveitamento.
11. Operar GitHub em somente leitura: nao disparar, reexecutar, cancelar ou aprovar workflow/environment/deployment.
12. Nao exigir workflow novo para fechar lacuna de evidencia e nao pedir aprovacao manual ao usuario.
13. Para identidade, CI e estado corrente, preferir metadata remota e artefatos brutos atuais a descricao da PR, checklist ou narrativa.
14. Nunca tratar teste apenas declarado como executado; registrar `declared`, `reached` e `passed` separadamente.
15. Finding contra candidato antes aprovado internamente e `audit_escape`, mas nao e sistemico por definicao: `targeted-remediation` e o padrao e `systemic-remediation` exige falha generalizavel/recorrente do controle, casos irmaos, prevencao/deteccao e aprendizado.
16. Em reauditoria, exigir `audit-remediation.json` fechando 1:1 findings e recomendacoes acionaveis; targeted reexecuta o caso corrigido e superficies impactadas, systemic mantem o protocolo cumulativo de controles herdados.
16.1. Nova auditoria `independent` `REPROVADA` emite `rejection_id` por `scripts/new_rejection_id.py`; reutilizar com `rejection_lineage.mode=continuation` quando o mesmo finding continua aberto; novo ID so para finding novo ou anterior fechado.
16.2. Para gate deterministico vermelho, registrar `failed_gate` com `name`, comando exato, `deterministic=true`, SHA/identidade, exit code nao zero e `evidence_sha256`; descricao textual nao substitui.
17. Validar `evidence_profile` (`light`/`standard`/`critical`) antes da auditoria ampla, reprovar por `delivery-not-saturated` se a closure revelar risco critico, validar `CODE-GROWTH-001` e derivar risco do contrato nativo em `native-github-audit`; rejeicao targeted preserva o perfil.
18. Depois do primeiro blocker, completar a colheita barata por todos os requisitos atomicos e familias materiais ainda nao exercitados, inclusive de causas diferentes.
19. Tratar liveness de referencias e coerencia temporal de destino como familias canonicas: validade em T1 nao prova uso seguro em T3 e data valida nao prova destino futuro/periodo coerente.
20. Interpretar `scripts/...`, `references/...`, `schemas/...` e `tests/...` como relativos ao pacote instalado da Skill `auditar-issue`, nunca ao repositorio auditado; nao exigir que o repositorio versione, copie ou venda esses recursos.
21. Com Skill exposta apenas por resource URI, materializar recursos internos em diretorio efemero; com repositorio apenas em connector remoto, materializar so os artefatos de entrada preservando bytes exatos, nunca alterando o repositorio.
21.1. Sem checkout confiavel por DNS/egress, consultar o run CI exact-SHA, baixar `manifest.json` + `repository.bundle` e executar `scripts/restore_ci_git_bundle.py` com base/head/ref/run coletados fora do ZIP; reconciliar diff, fonte remota e inventario.
22. Se o runtime impedir materializacao exata apos tentativas razoaveis, classificar `audit-runtime-limitation`: `INCONCLUSIVA`, `Libera merge/release: NAO`, `findings=[]` para a causa, `requires_refreeze=false` salvo mudanca real de identidade, sem `delivery-not-ready`, `red-candidate-caused`, `missing` ou `not-reached`, e sem propor correcao de infraestrutura.
23. Em nenhuma fase escrever na issue, corpo, comentarios, PR ou checkboxes; entregar somente `acceptance_criteria` e a proposta de reconciliacao, com publicacao exclusiva da fase autorizada de `entregar-issue`.

## Fluxo

Cada etapa usa o contexto derivado de `references/stage-context.md`: a etapa so avanca com `status=READY` para a identidade corrente.

### 0. Preflight de readiness e reauditoria

**Gate de precedencia (obrigatorio antes de qualquer finding):** resolver `audit_transport` contra o contrato no base SHA imutavel, materializar o manifesto e executar `<AUDIT_SKILL_ROOT>/scripts/classify_audit_transport.py`; registrar modo, base/head SHA e evidencia do classificador. Regra introduzida apenas pelo candidato nunca pode se autoisentar.

Se o classificador nao puder ser executado por limitacao exclusiva do auditor, apos fallbacks, marcar `INCONCLUSIVA` sem finding. Antes disso, se o Git direto falhar por DNS/egress, tentar `references/offline-git-bundle.md`; sucesso da restauracao nao e auditoria concluida.

- `native-github-audit`: nao exigir nem procurar `.audit/entregar-issue/handoff-ready.json`; a ausencia de `.audit/entregar-issue` e comportamento esperado, nao `delivery-not-ready`. Congelar identidade remota exact-head, changed paths, risco/politica e runs/checks, e seguir `references/gate-preflight.md`.
- `certified-handoff`: validar `.audit/entregar-issue/handoff-ready.json` conforme `references/handoff-certificate-preflight.md`, provar o vinculo de target (inclusive `inherited-base-artifact` e `evidence-provenance.json`) e suportar schema v1 exact-head e schema v2 `result-only-child` com `subject` vinculado.
- Executar `<AUDIT_SKILL_ROOT>/scripts/check_delivery_preflight.py` como portao unico de readiness, com `--repository`, `--work-item-kind`, `--work-item-number` e, quando conhecidos, `--pull-request`, `--base-ref`, `--head-ref` e `--base-certificate`. Se o transporte de bytes falhar, tentar o fallback connector-native antes de qualquer `INCONCLUSIVA`.
- CI remoto ainda `pending-no-run`, `queued`, `in_progress` ou `waiting` nao dispensa certificado: sem ele manter `delivery-not-ready` e distinguir `handoff-not-produced`, `handoff-stale`, `handoff-only`, `post-write-refreeze` e `fresh-handoff-required`, devolvendo `return_control_to=entregar-issue` e, com CI exact-SHA terminal verde, `next_phase=finalize-after-ci`.
- Depois do certificado, validar cobertura normativa, `evidence_profile`, `CODE-GROWTH-001` e, em reauditoria, o protocolo targeted/systemic; revalidar referencias `arquivo:linha` contra o SHA material.

Protocolo completo, ordem, scripts, fallbacks e classificacao de falhas: `references/readiness-reaudit-protocol.md`. Transporte: `references/native-github-audit-contract.md`; certificado: `references/handoff-certificate-preflight.md`.

### 1. Identidade e fontes

1. Registrar repositorio, `issue_number` e `pull_request_number` separadamente, PR, branch, base, `work_item_start_sha`, `material_head_sha`, `published_handoff_head_sha`, merge previews aplicaveis, contexto, rotas, estados e viewports. Quando a entrada for `PR #N`, resolver a issue entregue pela relacao remota/closure/handoff antes do preflight; nunca definir `specification-snapshot.issue=N` apenas porque N e o numero da PR. Em schema v1, material e published head coincidem.
1.1. Manter tres deltas distintos: `pr_wide_diff=base_ref..published/material head` para contexto, `issue_local_diff=work_item_start_sha..material_head_sha` para atribuicao da entrega e `result_only_diff=material_head_sha..published_handoff_head_sha` para validar o handoff. Paths presentes apenas no `pr_wide_diff` sao `inherited-pr-delta`: contexto historico, nunca autoria automatica da issue corrente.
2. Consultar a fonte remota antes das validacoes em modo somente leitura; nao gerar novo run.
3. Em `independent`, refazer descoberta e criar manifesto proprio.
4. Em `controller-adversarial`, usar `source-manifest.json` apenas como indice, verificar completude e hashes, e rederivar requisitos independentemente. Um handoff compacto e esperado: nao exigir do produtor narrativas ou ataques que pertencem a rederivacao da auditoria fora do `evidence_profile` certificado.
5. Produzir `requirements-rederivation.json` e comparar com o snapshot.

### 2. Preflight de gates

1. Consultar runs/statuses existentes para o head e merge preview congelados antes de provas caras.
2. Obter `changed_files` antes de atribuir origem a falhas.
3. Classificar cada gate obrigatorio conforme `references/gate-preflight.md`, distinguindo `red-candidate-caused` de falha herdada/infra.
4. Para suites sequenciais, produzir matriz `declared/reached/passed`; teste posterior a um abort nao conta como executado.
5. Se houver gate obrigatorio `red-candidate-caused`, `missing` ou materialmente `not-reached` por responsabilidade demonstrada do candidato/entrega, entrar em `blocker-bounded`: o parecer ja nao pode aprovar a identidade atual, cancelar provas caras nao relacionadas e continuar somente a varredura barata necessaria para encontrar blockers adicionais, agrupar causa raiz, verificar fronteiras criticas tocadas pelo diff e reduzir a remediacao.
6. Se houver `audit-runtime-limitation`, nao entrar em `blocker-bounded`; encerrar como `INCONCLUSIVA`, registrar a limitacao e nao atribuir falha ao candidato/entrega.
7. Reutilizar job verde oficial na identidade exata apenas para o escopo que ele realmente executou; abrir harness/script para entender cobertura, nao para rerodar sem necessidade.

### 3. Mapear risco e implementacao

Comparar o `issue_local_diff` contra o material SHA para atribuir implementacao; usar `pr_wide_diff` apenas para contexto, integracao e deteccao de dependencia herdada.

Expandir somente para entrypoints, consumidores, persistencia, autorizacao, integracoes, UI, legado, configuracao e documentacao relacionados aos requisitos ou familias de risco. Arquivo ausente do issue-local diff nao pode gerar finding `fora do escopo` apenas por aparecer no PR-wide diff; para virar finding, demonstrar dependencia/regressao causada pela entrega corrente.

Rederivar independentemente as familias canonicas, incluindo `reference-liveness` quando IDs/snapshots atravessarem etapas e `temporal-destination` quando datas escolherem destino/vigencia.

Para entrada nao confiavel, mapear `transporte -> body parser -> helper -> validador -> hash/identidade -> parser -> persistencia` e toda transformacao da representacao bruta.

### 4. Evidencias

Para cada requisito comportamental, exigir evidencia positiva, controle negativo discriminante e regressao. Para alteracao apenas documental, usar busca de contradicoes, links, exemplos e comandos como controles apropriados.

Executar `documentacao-repositorio`, `design-interface` e `fluxos-conversacionais` somente quando aplicaveis e no mesmo modo de validade. Reutilizar atestacoes deterministicas apenas se SHA, comando, ambiente, hash de stdout/stderr e escopo coincidirem; nao repetir a suite oficial apenas para obter nova atestacao. Refazer somente a verificacao adversarial propria.

### 5. Validar e adversarializar

1. Respeitar o resultado do preflight. Se `blocker-bounded=true`, nao iniciar provas caras nao relacionadas; fazer apenas fechamento estatico barato, controles discriminantes necessarios e varredura de blockers correlatos. Se nao houver blocker determinante, seguir com revisao estatica do diff, fechamento por requisito e controles discriminantes baratos antes das provas caras.
2. Reutilizar gates oficiais atestados validos; executar novamente somente comando cujo escopo, ambiente ou artefato nao cubra a pergunta de auditoria.
3. Formular uma implementacao plausivel e errada que poderia passar no caminho feliz.
4. Em integracoes com provider, expandir helpers transitivos ate o SDK e comparar chamadas outbound reais com as tentativas contabilizadas pelo executor.
5. Executar dados discriminantes e registrar `coverage-matrix.json`.
6. Nao exigir a mesma suite duas vezes no mesmo fingerprint; executar uma vez os gates necessarios e uma passagem adversarial separada. Ao encontrar blocker, cancelar somente provas caras nao relacionadas e aplicar `references/blocker-harvest.md`: concluir a varredura estatica/controles baratos por todos os requisitos atomicos e familias materiais ainda abertas, inclusive de causas diferentes, para devolver o conjunto coeso de achados no mesmo ciclo.
7. Para `input-parser`, exigir inventario integral, matriz modo x invariante x familia de campo e cobertura `accepted_modes x consumed_fields x field_scope_placements`.
8. Testar valor bruto na fronteira publica, limite exato, excesso, padding, encoding, precedencia de erro e ausencia de efeitos.
9. Executar `IP-RAW-001`, `IP-MODE-001`, `IP-SCOPE-001`, `IP-INACTIVE-001` e `IP-EFFECT-001` quando aplicavel.
10. Quando qualquer regra normativa mudar — estado, rota, nome, arquitetura, autorizacao/role/permissao/capability, allow/deny, default/preset, seed/provisionamento/trigger, disponibilidade ou comportamento automatico — fazer varredura documental global por alegacoes antigas e novas. Linguagem normativa antiga sem marcador historico/compatibilidade e `documentation-claim-drift` bloqueante, mesmo com CI documental verde.
10.1. Quando calculos, respostas ou destinos de mutacao dependerem de periodo, `as-of`, data corrente, vigencia, semana, agenda ou projecao, atacar explicitamente passado, atual e futuro com cutoffs divergentes e campos temporais concorrentes. Quando houver periodo + data concreta, testar combinacao contraditoria; quando o contrato exigir destino futuro, `planned` no passado nao basta.
10.2. Quando referencias persistidas em uma etapa forem usadas em etapa posterior, atacar explicitamente referencia removida e referencia que manteve ID mas mudou elegibilidade/tenant/versao entre T1 e T3; validacao apenas na criacao nao comprova o gate definitivo.
11. Para fronteira publica persistente, enviar identificadores malformados por papeis irmaos e injetar erro bruto com marcadores sensiveis; verificar codigo, mensagem, shape, `correlationId` e ausencia de efeitos, nao apenas o status.
12. Para formulario com retry, idempotencia ou duplo envio, exigir execucao em navegador real do fluxo e da falha; regex no source e CI visual generico nao comprovam o requisito.

### 6. Classificar

Requisitos: `Implementado`, `Parcial`, `Nao implementado`, `Incorreto`, `Nao verificavel` ou `Fora do escopo`.

Achados: `Bloqueador`, `Alto`, `Medio` ou `Baixo`, sempre ligados a requisito e impacto. Todo finding deve emitir `remediation_mode=targeted-remediation|systemic-remediation`. Recomendacoes devem possuir ID estavel, `actionable=true|false` e `remediation_mode`; itens acionaveis devem ser consumidos pelo dono de remediacao correspondente a `delivery_origin`, sem troca automatica de controlador.

Parecer independente: `Aprovado`, `Aprovado com ressalvas`, `Inconclusivo` ou `Reprovado`. Usar `Inconclusivo` apenas para limitacao externa ao candidato/entrega.

No mesmo contexto: `Pre-auditoria com achados` ou `Pre-auditoria sem achados materiais`. Em controller, mapear favoravel para `internally-approved`, nunca para aprovacao operacional.

### 7. Entregar

Apos a reconsulta de somente leitura do passo 1 e antes de produzir os arquivos, derivar contexto da etapa 7 com `--delivery-mode controller|independent` da rota ja classificada e `--delivery-phase prepare`. Esse READY permite somente preparar os arquivos locais. Antes de devolver o resultado, derivar novamente com `--delivery-phase finalize` na mesma identidade e rota, incluindo o parecer e o envelope correspondente. A finalizacao nao muda as regras de validacao, assinatura ou autoridade.

1. Reconsultar identidade e estado remoto relevante em modo somente leitura; nao disparar ou aprovar workflow. Em result-only child, confirmar novamente parent + allowlist e que o material head certificado nao mudou.
2. Invalidar o parecer se head, base, merge preview ou input material mudar.
3. Produzir relatorio humano com o resultado na primeira linha, conforme `references/report-template.md`. Em `independent` + `REPROVADA`, gerar um novo `rejection_id` somente para rejeicao nova; em `same-finding-still-open`, recuperar e reutilizar o ID anterior, preservando finding ID e `rejection_lineage.mode=continuation`. Incluir tambem o estado dos gates e a matriz `declared/reached/passed` quando houver suite abortada ou `blocker-bounded`.
4. Em `certified-handoff` de origem `direct-entregar-issue`, para `delivery-not-ready` causado apenas por certificado ausente/stale, incluir `return_control_to=entregar-issue`, `reason=handoff-not-produced|handoff-stale` e o `recovery_scope` derivado da identidade: `handoff-only` para material head estavel, `post-write-refreeze` com `requires_refreeze=true` para drift material, ou `fresh-handoff-required` para target estrangeiro; sem sugerir mudanca funcional. Quando a CI exact-SHA do material corrente ja estiver terminal verde, incluir ainda `next_phase=finalize-after-ci`.
5. Em `INCONCLUSIVA` por runtime, emitir resultado estruturado com `status=blocked`, `findings=[]` para a causa de infraestrutura, `limitations` descrevendo `audit-runtime-limitation`, `skip_reason` objetivo, `requires_refreeze=false` salvo mudanca real de identidade, `input_fingerprint` e `reused=false`.
6. Entregar todos os achados baratos identificados na rodada e todas as recomendacoes acionaveis em forma estruturada, com IDs unicos e `remediation_mode`, agrupaveis por causa mas sem omitir itens. Nao devolver um blocker por ciclo quando outro item independente e barato ja e observavel no mesmo SHA. Para cada `audit_escape`, produzir tambem `escape-control.json` conforme `references/audit-escape-feedback.md`, com caso literal, casos irmaos, controle reutilizavel e alvos de prevencao/deteccao. Usar `skip_reason` em qualquer no-op ou incompatibilidade contratual.
7. Em controller, produzir `controller-audit-report.json`, validar com `scripts/validate_controller_audit_result.py`, usar `mode=controller-adversarial` e `data.controller_disposition=internally-approved` quando favoravel. Nunca usar `approved-operationally`.
8. Em auditoria realmente independente, gerar e assinar `external-audit.json` somente depois da ultima reconsulta.
9. Quando o resultado humano for `REPROVADA` e existir remediacao executavel, encerrar o relatorio com no maximo uma opcao de continuidade, escolhida por `delivery_origin`: para `direct-entregar-issue`, usar `@Entregar Issue implementar pendencias desta auditoria`; para `standalone-unknown`, nao escolher controlador e apenas entregar os findings estruturados. Aplicar a mesma regra de origem para `delivery-not-ready`, `delivery-not-saturated` e `remediation-incomplete`.
10. `auditar-issue` permanece somente leitura e nunca corrige os achados. Nao exibir opcao em `APROVADA`, `APROVADA COM RESSALVAS`, `APROVADA INTERNAMENTE` ou `INCONCLUSIVA`, nem quando a unica pendencia for infraestrutura exclusiva do auditor.

## Pacote neutro e escapes

Rejeitar pacote independente com conclusoes ou narrativa do implementador. Aceitar fontes, identidade, diff, codigo, testes, manifests e evidencias brutas.

Finding bloqueante independente no mesmo SHA aprovado internamente e `audit_escape`: registrar parecer anterior, exigir causa raiz, melhoria de Skill, teste preventivo e controle adversarial reutilizavel, e devolver `remediation-required`. O feedback reutilizavel deve descrever classe e controle genericos; identificadores concretos permanecem apenas na evidencia local do finding.

## Limitacoes

Marcar `Nao verificavel` quando ambiente, acesso, dados ou ferramenta indispensavel impedir prova. Nao preencher lacuna com suposicao. Nao fazer alteracao remota sem autorizacao.

## Versão contratual e portão de release

Emitir `contract_version=2026-08-20.3`. Em `controller-adversarial` ou `isolated-within-run`, exigir `approval_scope=internal-only`, `release_gate_satisfied=false` e `controller_disposition=internally-approved|remediation-required`. Somente `mode=independent` pode usar `approval_scope=independent-release-gate`.
