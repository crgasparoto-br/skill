# Remoto, CI autopilot e handoff

## Quando ler este arquivo

Carregar na etapa `8. Remoto, CI autopilot e handoff`, antes da primeira escrita remota do material head, da observacao inicial de CI e da resolucao de `audit_transport`.

## Indice

- [Objetivo](#objetivo)
- [Publicacao do material](#publicacao-do-material)
- [Observacao de CI](#observacao-de-ci)
- [Envelope para corrigir-ci](#envelope-para-corrigir-ci)
- [Retomada em finalize-after-ci](#retomada-em-finalize-after-ci)
- [Selecao do transporte de auditoria](#selecao-do-transporte-de-auditoria)
- [Barreira pos-escrita](#barreira-pos-escrita)
- [Encaminhamento](#encaminhamento)

## Objetivo

Usar `ci_mode=delivery-snapshot` somente para a primeira observacao do material SHA, transferir automaticamente a propriedade temporaria para `corrigir-ci` quando o run ainda nao estiver terminal verde e, no retorno, retomar obrigatoriamente em `finalize-after-ci`. Antes do fechamento terminal, resolver `audit_transport` conforme `references/native-github-audit-contract.md`; carregar `references/terminal-handoff.md` somente para `certified-handoff`.

## Publicacao do material

Reconsultar o head e a base antes de escrever e executar o gate de conflitos. Se a PR estiver `dirty`, resolver conforme `references/pr-conflict-resolution.md` antes de qualquer snapshot de CI/handoff; a resolucao cria novo material head e exige gate final/freeze no SHA resultante. Depois disso, reconciliar delta externo sem force-push para restaurar SHA material antigo.

Para correcao exclusiva de um `result-only-child` stale, executar `scripts/validate_result_only_pr_recovery.py` e aplicar a excecao estreita de `references/result-only-pr-recovery.md`: force-update apenas do ref da mesma PR, entre filhos irmaos do mesmo material, sem descartar qualquer commit material.

Antes de abrir PR substituta, provar que a PR original nao pode ser preservada com seguranca. Se a substituta for realmente necessaria, aplicar `replacement_pr_budget=1`: criar branch/PR uma unica vez no material head, usar o numero atribuido somente para construir o subject final e **nao escrever resultados no remoto** ate concluir a simulacao local completa do filho `result-only`.

Publicar uma rodada multi-arquivo atomicamente em um unico commit material quando a API permitir. Nao publicar o `result-only-child` terminal antes de conhecer o resultado da CI material, salvo quando um impedimento real de runtime exigir preservar um checkpoint nao auditavel. Antes de criar blobs por connector, aplicar o orcamento de transporte de `references/large-artifact-transport.md`: preferir perfil/artefato compacto e JSON textual; usar `base64-shards-v1` somente quando o transporte nativo falhar ou o limite objetivo do connector exigir.

## Observacao de CI

Fazer uma unica observacao inicial do material SHA sob `delivery-snapshot`. Essa observacao e somente leitura e pode coletar run/jobs/steps/logs ja existentes; nunca fazer polling, `sleep`, rerun ou dispatch enquanto `entregar-issue` ainda for o owner.

Se todos os workflows/checks aplicaveis ja estiverem `completed/success`, registrar a evidencia exact-SHA e seguir para o fechamento de auditoria (`certified-handoff` ou `native-github-audit`). Se o estado for `pending-no-run`, `queued`, `in_progress`, `waiting`, `completed/failure`, `cancelled` ou outro terminal nao verde, **transferir imediatamente a propriedade de CI para `corrigir-ci` na mesma invocacao**, sem responder ao usuario. A transferencia encerra `delivery-snapshot` para esse SHA; os dois modos nunca ficam ativos simultaneamente.

## Envelope para corrigir-ci

Invocar `corrigir-ci` com envelope suficiente para retomar sem redescoberta: repository, PR/branch/base, material head, run/checks ja observados, paths/requisitos da entrega, estado de freeze/handoff existente e `return_control_to=entregar-issue`.

`corrigir-ci` deve observar ate CI **material** terminal, diagnosticar toda falha da rodada, corrigir causas `actionable-delivery`, validar, publicar e continuar observando sem novo prompt. Ela nao edita `.audit/entregar-issue/*` e nao chama `entregar-issue`; encerra sua propriedade retornando o envelope v2 `next_phase=finalize-after-ci`. Falha externa/preexistente comprovada pode retornar bloqueio classificado; CI apenas pendente nao pode retornar como resultado final voluntario.

## Retomada em finalize-after-ci

Ao receber envelope `ci_state=green` e `ci_owner_closed=true`, executar imediatamente `scripts/finalize_after_ci_checkpoint.py` e entrar no fast path `finalize-after-ci`. Reconsultar PR/head e comparar com o material head entregue a `corrigir-ci`:

- mesmo material SHA: preservar gates/freeze ainda validos e continuar;
- novo material SHA: ativar `material_dirty_since_freeze`, consumir `reason=post-ci-refreeze`, invalidar somente descendentes do delta, reexecutar gate final necessario e congelar novamente o SHA verde;
- impedimento real (`blocked-external`, `blocked-handoff-recertification` ou `interrupted-by-runtime` real): encerrar como `bloqueado-por-impedimento-real`, com `Libera auditoria: NAO`.

## Selecao do transporte de auditoria

Somente depois de existir **material head verde em CI**, resolver `audit_transport` usando o contrato canonico no trusted anchor e `scripts/classify_audit_transport.py`.

`native-github-audit`: seguir `references/native-github-audit-contract.md`; **nao** gerar `.audit/entregar-issue`, `handoff-ready.json` ou `result-only-child`. Reconsultar identidade remota, changed paths e checks/runs exact-head e emitir `terminal_native_audit_ready=READY` vinculado ao material head corrente.

`certified-handoff`: gerar o pacote neutro e `handoff-ready.json` usando `evidence_profile=standard` por padrao; promover para `critical` somente pelos sinais objetivos de `references/execution-profiles.md`, e usar `light` somente quando realmente nao houver comportamento material.

Antes do builder, calcular o **issue-local diff** `work_item_start_sha..material_head_sha`, normalizar sua lista de paths e certifica-la em `scope.work_item_start_sha`, `scope.material_head_sha`, `scope.issue_changed_paths` e `scope.issue_delta_sha256`. Certificar tambem `subject.issue_number` e `subject.pull_request_number` separadamente. O diff `base_ref..PR head` e apenas contexto acumulado e nunca substitui o issue-local diff.

O pacote pode usar shards somente depois de o JSON logico ter passado os gates; o sharding e transporte, nao nova evidencia. Se `artifact_reuse.status != current-target`, nenhuma existencia previa de `handoff-ready.json` satisfaz esta etapa; gerar certificado novo a partir das fontes/artefatos correntes.

**Antes da primeira escrita remota do filho de resultados**, construir localmente o commit `result-only-child` exato, com parent material, blobs/manifests/shards finais e changed paths prospectivos; executar `validate_terminal_handoff.py` em modo de simulacao local usando esse SHA local como `published_head_sha=current_head_sha`, mais snapshots historicos/material-parent aplicaveis. Corrigir localmente ate `READY`. Somente entao publicar o pacote completo em filho direto `result-only-child` e validar parent + allowlist.

## Barreira pos-escrita

Em `certified-handoff`, guardar o SHA retornado pela publicacao como `published_handoff_head_sha` e aplicar integralmente a barreira pos-escrita de `references/terminal-handoff.md`.

Em `native-github-audit`, nao existe filho de resultados: depois da ultima escrita material, fazer nova consulta remota e exigir que `current_head_sha == material_head_sha` congelado e que os checks/runs obrigatorios desse SHA continuem verdes; qualquer drift material exige revalidacao/refreeze antes de liberar auditoria.

## Encaminhamento

Encaminhar para `auditar-issue` somente em contexto separado, CI material verde e um fechamento terminal valido para o transporte selecionado: `terminal_handoff=READY` em `certified-handoff` ou `terminal_native_audit_ready=READY` em `native-github-audit`.

Confirmar esse fechamento com `scripts/validate_delivery_completion.py` (passando `terminal-handoff-proof.json` emitido por `validate_terminal_handoff.py` em `certified-handoff`); qualquer `BLOCK` impede a saida apta a auditoria. No modo certificado, manter os requisitos de `standard-evidence`/matriz/saturacao conforme perfil. Qualquer identidade stale, commit material posterior ou impedimento real encerra com `Libera auditoria: NAO`.
