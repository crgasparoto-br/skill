# Protocolo de readiness e reauditoria

## Quando ler este arquivo

Carregar na etapa 0, antes de qualquer finding, de qualquer prova cara ou de qualquer classificacao de `audit_transport`, e novamente na reauditoria de uma entrega ja reprovada. O `SKILL.md` resume a etapa em poucas linhas; este arquivo traz a ordem completa, as condicoes de cada modo, os scripts obrigatorios, os fallbacks e a classificacao de falhas. Sem este protocolo, a etapa 0 fica incompleta mesmo quando o resumo do `SKILL.md` foi lido.

## Indice

- [Ordem do protocolo](#ordem-do-protocolo)
- [Restauracao de checkout no runtime](#restauracao-de-checkout-no-runtime)
- [Gate de precedencia (obrigatorio antes de qualquer finding)](#gate-de-precedencia-obrigatorio-antes-de-qualquer-finding)
- [Modo native-github-audit](#modo-native-github-audit)
- [Modo certified-handoff: certificado e vinculo de target](#modo-certified-handoff-certificado-e-vinculo-de-target)
- [Preflight agregado da Skill](#preflight-agregado-da-skill)
- [Transporte, fallback connector-native e CI pendente](#transporte-fallback-connector-native-e-ci-pendente)
- [Cobertura normativa e perfis de evidencia](#cobertura-normativa-e-perfis-de-evidencia)
- [Preflight de gates e saturacao](#preflight-de-gates-e-saturacao)
- [Reauditoria targeted e systemic](#reauditoria-targeted-e-systemic)
- [Revalidacao de referencias arquivo:linha](#revalidacao-de-referencias-arquivolinha)
- [Falhas do protocolo](#falhas-do-protocolo)

## Ordem do protocolo

A etapa 0 executa sempre nesta ordem, sem pular para descoberta ampla:

1. restaurar checkout quando o Git direto falhar;
2. classificar `audit_transport` contra o contrato no base SHA imutavel e registrar modo, base/head SHA e evidencia do classificador;
3. aplicar o preflight do modo classificado, sem exigir artefatos do outro modo;
4. validar o certificado e o vinculo de target quando o modo for `certified-handoff`;
5. executar o preflight agregado da Skill e o transporte/fallback;
6. validar cobertura normativa e `evidence_profile`;
7. aplicar o protocolo de reauditoria quando houver rejeicao anterior;
8. revalidar referencias `arquivo:linha` antes de aceitar evidencia.

Qualquer atalho que produza parecer antes do passo 2 e defeito do protocolo. Qualquer falha exclusiva do auditor nos passos 1 a 8 termina em `audit-runtime-limitation`, nunca em finding contra o candidato.

## Restauracao de checkout no runtime

**Restauracao de checkout no runtime:** quando o acesso direto ao Git falhar (DNS/egress), usar `references/offline-git-bundle.md` para recuperar objetos de um artefato CI autenticado no SHA exato e passar seu repositorio bare a `validate_audit_completeness.py`. Nao confundir o sucesso dessa restauracao com auditoria concluida, nem marcar `INCONCLUSIVA` por DNS antes dessa tentativa quando o CI disponibilizar bundle completo.

A restauracao prova apenas que os objetos existem e podem ser lidos. Ela nao substitui a identidade remota, o preflight de gates, a cobertura normativa nem a colheita de evidencia; depois dela, o protocolo continua na ordem acima.

## Gate de precedencia (obrigatorio antes de qualquer finding)

**Gate de precedencia (obrigatorio antes de qualquer finding):** executar o classificador de `audit_transport` contra o contrato no base SHA imutavel, registrar no resultado modo, base/head SHA e evidencia do classificador. Com `native-github-audit`, handoffs legados (inclusive stale, herdados ou ligados a outro SHA) nao sao pre-requisitos nem fundamento de `REPROVADA`; nao solicitar `post-write-refreeze` apenas por eles. Com `certified-handoff`, aplicar integralmente o preflight do certificado. Se nao for possivel executar ou observar o classificador por limitacao exclusiva do auditor, apos fallbacks, marcar `INCONCLUSIVA` e nao atribuir finding ao candidato. Revalidar base/head ao final e reclassificar findings historicos quando um contrato confiavel alterar o modo. Ver `references/native-github-audit-contract.md` para a regressao da PR #1316.

Antes de qualquer auditoria ampla de uma entrega preparada por `entregar-issue`, resolver primeiro `audit_transport` conforme `references/native-github-audit-contract.md`. Para PR, o contrato que autoriza `native-github-audit` deve ser lido do `base_sha` imutavel; uma regra introduzida apenas pelo proprio candidato nunca pode se autoisentar. Materializar o manifesto e executar `<AUDIT_SKILL_ROOT>/scripts/classify_audit_transport.py`.

A evidencia do classificador e obrigatoria no resultado estruturado: modo, `base_sha`, head observado e saida do script. Sem ela, o parecer nao pode escolher modo nem declarar `delivery-not-ready`; a ausencia e limitacao do auditor ou defeito do contrato, nunca presuncao de handoff.

## Modo native-github-audit

Se o classificador devolver `native-github-audit`, **nao exigir nem procurar como pre-requisito** `.audit/entregar-issue/handoff-ready.json`. Congelar diretamente a identidade remota atual (`repository`, work item/issue, PR quando houver, `base_ref/base_sha`, `head_ref/current_head_sha`, merge preview quando aplicavel), changed paths, risk/policy observavel e runs/checks exact-head. A ausencia de `.audit/entregar-issue` nesse modo e comportamento esperado, nao `delivery-not-ready`. Continuar com `references/gate-preflight.md` e com a auditoria proporcional ao risco; o contrato nativo remove somente o transporte legado e nao reduz independencia, cobertura ou fail-closed.

Em `native-github-audit`, handoff legado nunca vira blocker, `requires_refreeze` ou pedido de `post-write-refreeze`. A identidade, o estado de CI e as evidencias sao lidos do exact head remoto; o contrato nativo pode definir artefatos proprios fora do root legado, mas nao pode reintroduzir o pacote `.audit` como pre-requisito.

## Modo certified-handoff: certificado e vinculo de target

Se o classificador devolver `certified-handoff`, exigir e validar `.audit/entregar-issue/handoff-ready.json` conforme `references/handoff-certificate-preflight.md`. Resolver primeiro por fonte remota o target atual (`repository`, `work_item_kind`, `work_item_number`, PR quando houver, `base_ref`, `head_ref`) e tratar essa resolucao como autoridade sobre qualquer `.audit` herdado.

Antes de validar um certificado encontrado no head como pertencente ao candidato, consultar o mesmo caminho no SHA imutavel da base e comparar bytes/blob Git. Se o certificado estrangeiro ja existia identico na base, ele e `inherited-base-artifact`, nao handoff produzido pela PR: considerar o handoff do alvo atual ausente, usar `reason=handoff-not-produced` e `recovery_scope=handoff-only` quando nenhuma escrita material posterior exigir refreeze.

Quando a matriz declarar evidencia quantitativa, exigir tambem `evidence-provenance.json` e provar `subject_sha == material_head_sha`; `head_sha` reescrito na matriz nao substitui proveniencia da execucao. Suportar tanto schema v1 exact-head quanto schema v2 `result-only-child`; schema v2 exige `subject` semanticamente vinculado ao target e todo schema exige `specification-snapshot.repository/issue` coerente com o target resolvido. No schema v2, coletar parent e changed paths do head publicado antes do preflight e auditar o `material_head_sha` certificado.

Certificado realmente ausente, stale, produzido pela entrega mas vinculado a target estrangeiro, com parent/path/identidade divergente ou hash inconsistente retorna `REPROVADA` por `delivery-not-ready` sem consumir descoberta ampla ou suites caras. Distinguir a recuperacao: `handoff-only` para handoff nao produzido ou quando falta somente pacote/filho terminal sem drift material; parent divergente/path material/cadeia material posterior exige `post-write-refreeze` e `requires_refreeze=true`; target estrangeiro originado na entrega corrente exige `fresh-handoff-required`.

## Preflight agregado da Skill

No modo `certified-handoff`, resolver primeiro o root do pacote **da Skill `auditar-issue`** e executar `<AUDIT_SKILL_ROOT>/scripts/check_delivery_preflight.py` como portao unico de readiness, passando obrigatoriamente `--repository`, `--work-item-kind` e `--work-item-number` e, quando conhecidos, `--pull-request`, `--base-ref` e `--head-ref`; quando o mesmo caminho existir no SHA imutavel da base, materializar tambem esse `handoff-ready.json` e passar `--base-certificate` para permitir classificacao deterministica de `inherited-base-artifact`. `scripts/...` nunca significa caminho dentro do repositorio auditado. Ler `references/runtime-resource-resolution.md` antes da execucao.

Materializar os artefatos `.audit/entregar-issue/` em workspace efemero quando vierem de connector remoto, preservando bytes exatos, e passar esses caminhos ao script. O agregador deve propagar automaticamente `evidence-provenance.json` certificado para o preflight de saturacao. Em reauditoria, materializar tambem os snapshots imutaveis anteriores de `audit-escape-closure.json` e `inherited-controls.json` e passa-los ao agregador via `--previous-closure` e `--previous-inherited-controls`; o `learning-closure.json` corrente deve ser resolvido do proprio certificado e encaminhado ao validador de reauditoria. Nao substituir esse portao por inspecao manual parcial dos mesmos artefatos.

## Transporte, fallback connector-native e CI pendente

Se a transferencia de bytes exatos entre connector e runtime falhar, **nao retornar `INCONCLUSIVA` antes de tentar o fallback connector-native** definido em `references/runtime-resource-resolution.md`. Quando o connector expuser commit/tree/blob imutaveis no SHA fixo e o objeto completo permanecer pesquisavel semanticamente, gerar `connector-preflight-manifest.json` com `target.repository/work_item_kind/work_item_number/pull_request/base_ref/head_ref` e `specification_snapshot.semantic.repository/issue`, alem das demais provas semanticas, e executar `<AUDIT_SKILL_ROOT>/scripts/check_connector_preflight.py`. Retornar `INCONCLUSIVA` por `audit-runtime-limitation` somente quando nem o preflight por bytes nem o fallback por snapshot Git imutavel puderem obter a evidencia obrigatoria. Isso nao e `delivery-not-ready` e nao gera finding contra a issue.

Em `certified-handoff`, CI remoto ainda `pending-no-run`, `queued`, `in_progress` ou `waiting` nunca e justificativa para ausencia do certificado: o produtor deve publicar o handoff antes de retornar depois do freeze. Com certificado valido e CI pendente, seguir para o preflight de gates e classificar o estado remoto separadamente; sem certificado, manter `delivery-not-ready` e usar `handoff-only` somente quando nenhuma evidencia de material drift existir. Se a CI exact-SHA do `material_head_sha` ja estiver terminal verde e a pendencia for apenas recertificacao/handoff, devolver tambem `next_phase=finalize-after-ci`; nao pedir nova rodada de `corrigir-ci` para o mesmo SHA material. Em `native-github-audit`, classificar CI diretamente pelo exact head remoto e nunca converter a ausencia de certificado em blocker.

## Cobertura normativa e perfis de evidencia

Depois do certificado, antes do preflight proporcional, executar `scripts/check_normative_section_coverage.py` sobre o `specification-snapshot.json` e a `requirement-closure.json` certificados. Esse controle deve rederivar por parser proprio todos os itens de lista em secoes normativas (`Escopo/Scope`, `Requisitos/Requirements`, `Criterios de aceite/Acceptance criteria`, `Invariantes/Invariants`), ignorar secoes explicitamente nao normativas (`Fora de escopo/Out of scope`, `Referencias/References`) e bloquear qualquer item ausente da closure; nao reutilizar o extrator do produtor.

Depois aplicar o preflight proporcional de `references/evidence-profiles-audit.md`. Em `standard`, executar `scripts/check_standard_evidence.py`; em `critical`, aplicar `references/delivery-saturation-preflight.md`; em `light`, nao exigir artefatos pesados ausentes por design. Todos esses artefatos sao indice, nao evidencia conclusiva.

## Preflight de gates e saturacao

Com a readiness resolvida, o preflight de gates segue `references/gate-preflight.md`: consultar runs/statuses exact-head e merge preview antes das provas caras, obter `changed_files` antes de atribuir origem a uma falha e classificar cada gate obrigatorio entre `red-candidate-caused` e falha herdada/infra.

Para suites sequenciais, produzir a matriz `declared/reached/passed`; um teste posterior ao primeiro abort nao conta como executado. Um gate obrigatorio `red-candidate-caused`, `missing` ou materialmente `not-reached` por responsabilidade demonstrada do candidato entra em `blocker-bounded`, que cancela apenas provas caras nao relacionadas e preserva a colheita barata. Uma `audit-runtime-limitation` nunca entra em `blocker-bounded`.

Em perfil `critical`, a saturacao e obrigatoria: `references/delivery-saturation-preflight.md` exige matriz de ataques, casos irmaos, controles herdados e evidencia de que as familias canonicas `reference-liveness` e `temporal-destination` foram exercitadas quando aplicaveis. Perfil menor com risco critico revelado pela closure e `delivery-not-saturated`, classificado antes das provas caras. Reutilizar job verde oficial somente no escopo que ele executou; harness e script servem para entender cobertura, nao para rerodar sem necessidade.

## Reauditoria targeted e systemic

Quando houver auditoria independente anterior reprovada para a mesma issue/PR/familia, aplicar primeiro `references/reaudit-readiness.md`. Para `targeted-remediation`, validar 1:1 o ledger e reexecutar apenas o caso literal/superficies diretamente impactadas; se houver `failed_gate`, exigir exact failed gate replay e, se ausente ou ainda vermelho, retornar imediatamente `REPROVADA` por `remediation-incomplete`/`same-finding-still-open`, reutilizando a rejeicao anterior e sem consumir provas caras. Para `systemic-remediation`, alem disso recuperar snapshots imutaveis anteriores de escape/controles, exigir lineage cumulativa, aprendizado e controles herdados. Nunca exigir a maquinaria sistemica para um finding targeted apenas porque ele escapou de aprovacao interna.

O preflight de reauditoria nao substitui a auditoria independente quando a remediacao estiver pronta: ele apenas impede que a auditoria seja a primeira execucao do ataque que a entrega ja deveria ter exercitado. O detalhe dos validadores e das combinacoes de snapshots fica em `references/reaudit-readiness.md`.

## Revalidacao de referencias arquivo:linha

Antes de aceitar evidencias com referencia `arquivo:linha[-linha]`, rederivar contra arquivos reais do SHA material congelado a existencia do caminho e os limites das linhas. Nao confiar em linha herdada de evidencia anterior nem no validador do produtor como prova independente. Checar tambem referencias basicas ambiguas apos extracao em modulos; uma linha inexistente e achado de rastreabilidade do pacote, nao defeito funcional presumido. Se nao for possivel ler a fonte por limitacao exclusiva do auditor, aplicar `audit-runtime-limitation`/`INCONCLUSIVA`, sem reprovar a entrega por falta de infraestrutura propria. Em `native-github-audit`, verificar somente as referencias efetivamente apresentadas no modelo nativo, sem exigir pacote `.audit` legado.

## Falhas do protocolo

| Falha | Classificacao | Acao |
| --- | --- | --- |
| classificador ausente ou ilegivel apos fallbacks | `audit-runtime-limitation` | `INCONCLUSIVA`, sem finding |
| regra do candidato tentando autorizar o proprio modo | defeito de contrato | usar o contrato do `base_sha` imutavel |
| certificado estrangeiro identico na base | `inherited-base-artifact` | handoff do alvo ausente, `handoff-only` |
| certificado ausente ou stale produzido pela entrega | `delivery-not-ready` | `return_control_to=entregar-issue` |
| parent ou path material divergente | drift material | `post-write-refreeze`, `requires_refreeze=true` |
| target estrangeiro originado na entrega corrente | `delivery-not-ready` | `fresh-handoff-required` |
| item normativo ausente da closure | defeito da entrega | bloquear antes do preflight proporcional |
| perfil menor com risco critico | `delivery-not-saturated` | reprovar antes das provas caras |
| finding anterior ainda aberto | `remediation-incomplete` | reutilizar `rejection_id`, sem provas caras |

Qualquer falha de transporte, DNS, connector ou materializacao que pertenca ao ambiente do auditor segue a invariante 22: `INCONCLUSIVA`, `findings=[]` para a causa, sem pedir correcao de infraestrutura e sem alterar o modo classificado.
