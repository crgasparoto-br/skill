# Protocolo do loop

## Quando ler este arquivo

Ler quando o SKILL.md exige o procedimento, antes da fase correspondente.

## Índice

- [Inspecao local de etapa](#inspecao-local-de-etapa)

- [Unidade de ciclo](#unidade-de-ciclo)
- [Estados](#estados)
- [Contagem](#contagem)
- [Identidade](#identidade)
- [Baseline e regressao](#baseline-e-regressao)
- [Estagnacao](#estagnacao)
- [Recomendacoes opcionais](#recomendacoes-opcionais)
- [Idempotencia](#idempotencia)
- [Persistencia](#persistencia)
- [Aprovacao interna e portao independente](#aprovacao-interna-e-portao-independente)
- [Escapes de auditoria](#escapes-de-auditoria)
- [Autoridade única do ciclo](#autoridade-única-do-ciclo)
- [Gatilhos e invariantes do control plane](#gatilhos-e-invariantes-do-control-plane)

## Unidade de ciclo

Um ciclo completo contem contrato vigente, implementacao ou correcao, validacoes internas, freeze, auditoria e decisao persistida. Nova implementacao seguida de nova auditoria consome ciclo. Analise de causa sem mudanca e sem novo freeze nao consome ciclo.

## Estados

- `preflight`
- `implementing`
- `internally-verified`
- `frozen`
- `auditing`
- `root-cause-analysis`
- `systemic-remediation`
- `remediating`
- `approved-without-reservations`
- `limit-reached`
- `blocked`

`internally-approved-awaiting-independent-audit` e terminal apenas para a invocacao atual e nao libera a entrega. Nao representa espera operacional nem aprovacao final.

## Contagem

- Iniciar em `cycle=1`.
- Incrementar depois de auditoria que exija nova implementacao.
- Nunca iniciar `cycle=11`.
- No ciclo 10, executar implementacao e auditoria completas; sem aprovacao valida, terminar em `limit-reached`.

## Identidade

Manter tres snapshots completos:

- `frozen_identity`: candidato congelado;
- `audit.identity`: objeto realmente auditado;
- `current_identity`: estado reconsultado no fim.

Qualquer divergencia gera `IDENTITY_INVALIDATED`.

## Baseline e regressao

Antes da primeira edicao, registrar comandos oficiais, falhas preexistentes, comportamentos criticos, contratos publicos, schemas, rotas e evidencias protetoras. Representar cada regressao como item com status e evidencia. Booleano agregado nao substitui o ledger.

## Estagnacao

Usar `fingerprint` estavel. Contar ocorrencias do mesmo achado:

1. primeira: `REMEDIATE`;
2. segunda: `ROOT_CAUSE_ANALYSIS`;
3. terceira ou posterior: `SYSTEMIC_REMEDIATION`.

Registrar hipotese nova, input alterado e evidencia esperada antes de repetir uma acao.

## Recomendacoes opcionais

Registrar separadamente por `disposition=recommendation`. Nao bloquear aprovacao quando nao houver vinculo necessario com requisito, regressao, seguranca, documentacao obrigatoria ou gate aplicavel.

## Idempotencia

Antes de repetir etapa, registrar hipotese, input alterado, artefato invalidado e validacao a reexecutar. Sem mudanca relevante, nao repetir comandos caros nem recriar documentacao vigente.

## Persistencia

No Linux, preservar o checkpoint anterior em falhas antes da substituicao: gravar o JSON completo em staging privado no mesmo filesystem e substituir somente se o destino e o staging forem verificaveis sem metadados estendidos. Se a verificacao falhar ou detectar xattrs/ACL, interromper sem fallback. Nas demais plataformas, manter a gravacao direta preexistente, sem garantia de preservacao apos interrupcao. A substituicao local nao fornece controle de concorrencia nem garantia de durabilidade apos perda de energia.

Persistir o ciclo somente em `controller-context.json`, criado por `scripts/controller_cli.py init-context`, atualizado por `refresh-context` e avancado exclusivamente por `advance-cycle`. Derivar a recorrencia dos fingerprints registrados nos artefatos versionados do ciclo; nao aceitar contagem de ocorrencias declarada sem correspondencia historica.

Todo ciclo deve manter manifesto de artefatos vinculado ao SHA. Arquivo ausente, hash divergente ou `head_sha` diferente invalida a aprovacao.

## Aprovacao interna e portao independente

Adicionar o estado `internally-approved-awaiting-independent-audit`. Esse estado encerra a invocacao sem liberar a entrega. Somente `approved-without-reservations` com validade `independent` e terminal operacional.

## Escapes de auditoria

No primeiro escape independente, ignorar a regra comum de recorrencia 1/2/3 e transicionar imediatamente para `root-cause-analysis` e depois `systemic-remediation`. O fingerprint do escape deve alimentar um controle adversarial reutilizavel, executado em issues futuras quando a familia de risco for aplicavel.

## Autoridade única do ciclo

Somente `entregar-issue` incrementa `controller_cycle`. Estados internos do Entregar Issue espelham esse valor e não o avançam em mudanças de SHA. Uma auditoria que exige nova implementação é o único evento comum de avanço; mudanças de identidade apenas invalidam dependências dentro do ciclo vigente.

## Gatilhos e invariantes do control plane

**Autoridade e invariantes**

9. No fluxo PR → CI integral previsto na base confiável, publicação precede freeze; nos demais, publicar somente candidato material localmente verde. Em `certified-handoff`, qualquer escrita material apos freeze invalida o certificado e exige `post-write-refreeze`; somente o `result-only-child` allowlisted preserva a identidade material. Em `native-github-audit`, qualquer escrita material apos freeze invalida as evidencias exact-head e exige revalidacao equivalente, sem criar artefato `.audit`.
9.1. Tratar `recovery_scope` e `requires_refreeze` vindos de `auditar-issue` como **piso de recuperacao**, nunca como sugestao. `recovery_scope=post-write-refreeze` ou `requires_refreeze=true` proibe `handoff-only` ate existir novo freeze no head material corrente. O motivo generico `handoff-stale` nunca pode rebaixar esse piso. Antes de escolher fast path, combinar a orientacao da auditoria com identidade remota fresca via `scripts/classify_handoff_recovery.py`; prevalece sempre o escopo mais conservador.
9.2. Manter um latch conceitual `material_dirty_since_freeze`: qualquer commit/path material criado ou observado depois do freeze o ativa. O latch so pode ser limpo por gate final + novo freeze no SHA material resultante; publicar um filho `result-only` nao limpa material drift anterior. Nenhuma saida apta a auditoria e permitida enquanto o latch estiver ativo.

**Remediacao**

2. Quando a entrada vier de auditoria estruturada imediatamente anterior, validar a identidade uma vez e converter findings com ID, severidade, causa e remediacao em work items sem redescobrir requisitos nao afetados. Preservar tambem `reason`, `recovery_scope`, `requires_refreeze`, `material_head_sha`/`certified_material_head_sha` e `current_head_sha` informados pela auditoria.
   Antes de qualquer fast path de handoff, executar `scripts/classify_handoff_recovery.py` com leitura remota fresca; `post-write-refreeze`/`requires_refreeze=true` e um piso que nao pode ser rebaixado por `handoff-stale` ou pela ausencia de finding funcional.
3. Executar todos os checks baratos que possam revelar erros irmaos antes de iniciar nova edicao.
4. Nao repetir comando ou mudanca sem nova hipotese, input alterado ou evidencia adicional.
5. Incrementar ciclo somente depois de verificacao que exija nova implementacao.
6. Se o mesmo fingerprint reaparecer, parar tentativa cega e executar causa raiz.

**Fast paths**

- `finalize-after-ci`: validar checkpoint e aplicar `references/finalize-after-ci.md`, sem repetir discovery/readiness/plano/suite material; refreeze somente se material mudou, rota nativa sem `.audit`.
- `post-ci-refreeze`, `recovery_scope=post-write-refreeze`, `requires_refreeze=true` ou qualquer pos-escrita material: invalidar apenas descendentes do delta e refazer gate final/freeze no head material corrente. Em `certified-handoff`, usar `post-write-refreeze` de `references/terminal-handoff.md` e publicar novo `result-only-child` conforme seus gates. Em `native-github-audit`, revalidar identidade/CI exact-head e refreeze pela rota nativa, sem `.audit` ou `result-only-child`. O envelope v2 de `corrigir-ci` seleciona este recorte por `next_phase=finalize-after-ci`; nao existe callback da subskill para o controlador.
- correcao exclusiva de `result-only-child` em PR aberta: aplicar `references/result-only-pr-recovery.md` e `scripts/validate_result_only_pr_recovery.py` antes de branch/PR nova.
- `handoff-not-produced|handoff-stale`: executar `scripts/classify_handoff_recovery.py` com certificado, identidade remota e piso de auditoria frescos. `handoff-only` exige retorno explicito do classificador, mesmo target e nenhum refreeze pendente; `foreign-target` exige reconstrucao, e material drift exige `post-write-refreeze`.
- findings estruturados de auditoria imediatamente anterior: usar os findings como work items prontos; nao repetir discovery, readiness ou decomposicao integral da issue.
- ambiente sem checkout executavel: selecionar uma vez `connector-only` ou `artifact-bundle`; nao repetir clone/instalacao sem evidencia material nova.
- PR `dirty`/conflitada: aplicar `references/pr-conflict-resolution.md` antes gate final/CI, mesma branch/PR; resolucao material invalida freeze/CI descendentes.
- CI nao terminal no material head: aplicar `references/remote-gate.md`, delegar automaticamente a `corrigir-ci`, retomar em `finalize-after-ci`; nunca novo acionamento, discovery ou ping-pong.
- documentacao/assets isolados: perfil `light`; config/schema, testes ou gerados preservam apenas os gates aplicaveis.
- finding novo nos mesmos arquivos: novo `work_item_fingerprint`; igualdade de paths nao autoriza reuso.

Nunca encerrar com o rotulo vago `limite-atingido-com-pendencias`; se existir impedimento real, usar a classificacao de `references/controller-result-template.md` com evidencias por obrigacao pendente.

## Inspecao local de etapa

Com contexto e plano canonicos ja existentes, `scripts/controller_cli.py inspect-stage --context <controller.json> --plan <plan.json> --stage <stage>` imprime somente uma vista JSON das declaracoes daquela etapa; nao grava estado/resultado no repositorio, altera entradas, executa gate, atualiza checkpoint ou seleciona nova etapa.

A vista recusa divergencias verificaveis de identidade de contexto, revisao/ciclo, fingerprints materiais, ordem/dependencias/gates e entradas de etapa reconstruiveis. O registry informa quais gates invalidam a etapa, nao onde sao executados. A lista de skills aplicaveis e os work_items descrevem o plano inteiro; planned_internal_work e planned_skill_work sao recortes da etapa solicitada. reused e invalidated_by sao declaracoes do plano, nao comprovam checkpoint. Planos historicos sem a classificacao atual continuam suportados pelo planner; esta inspecao exige replanejamento pelo fluxo existente.

O plano v2 nao guarda a especificacao estruturada integral nem comprova sua origem, disponibilidade de fonte/capacidade, checkpoint ou estado remoto. Os fingerprints atuais de identidade e preflight vinculam a declaracao local de `work_item_start_sha` valido, indicado por `work_item_start_sha_binding=LOCAL_DECLARED`, sem autenticar captura, origem ou cronologia. Ausente/null permanece UNKNOWN sem inferir HEAD; plano historico com SHA conhecido mas nao vinculado exige replanejamento. Mesmo com fingerprint consistente, estes fatos, `contract_inputs`, `required_sources`, `capability_evidence`, `checkpoint`, `remote_identity`, `next_action` e `plan_provenance` permanecem UNKNOWN. `authorization` e sempre false. `reuse-candidate`, permissoes declaradas e publication.allowed nao concedem execucao, escrita ou aprovacao. O resultado nao substitui leitura normativa, reconsulta remota, preflight ou auditoria independente.
