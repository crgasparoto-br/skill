# Gate remoto por SHA

## Quando ler este arquivo

Ler quando o SKILL.md exige o procedimento, antes da fase correspondente.

## Índice

- [Snapshot inicial e transferencia de ownership](#snapshot-inicial-e-transferencia-de-ownership)
- [Falha remota concluida](#falha-remota-concluida)
- [Base e merge preview](#base-e-merge-preview)
- [Workflows](#workflows)
- [Ordem entre CI e handoff terminal](#ordem-entre-ci-e-handoff-terminal)
- [Procedimento por fase](#procedimento-por-fase)
- [Gatilhos e invariantes do control plane](#gatilhos-e-invariantes-do-control-plane)

Observacao remota somente leitura do material SHA: snapshot inicial sob `delivery-snapshot`, transferencia para `corrigir-ci` e criterios de aplicabilidade de workflows. Politica de acoes permitidas: `contracts/github-actions-policy.md`.

## Snapshot inicial e transferencia de ownership

A pré-validação excepcional de runtime indisponível descrita em `references/github-connector-write-fallback.md` ocorre antes de freeze/PR: o mesmo controlador observa exclusivamente o run de push exato, sem usar o envelope de retorno que exige freeze anterior. Não satisfaz o gate remoto de PR descrito abaixo; não emitir READY nem criar PR enquanto o gate final estiver incompleto.

A coleta de `entregar-issue` e snapshot, nao monitoramento. Para cada SHA candidato, executar no maximo uma coleta inicial depois da publicacao/freeze. Ler jobs, steps, logs e artefatos pertencentes ao run retornado faz parte desse snapshot e nao e polling. Se workflow aplicavel ainda nao possuir run elegivel, registrar `pending-no-run`; se o run existir mas estiver `queued`, `in_progress`, `waiting` ou equivalente, registrar o estado observado.

Nesses casos **nao responder com pendencia remota**. Encerrar a propriedade `delivery-snapshot` e transferir imediatamente para `corrigir-ci` com `ci_mode=ci-remediation-loop` dentro da mesma invocacao de nivel superior. `entregar-issue` nao faz polling, `sleep`, backoff, rerun ou dispatch; `corrigir-ci`, agora owner exclusivo, continua observando com espera moderada ate terminal.

A transferencia tambem se aplica a `completed/failure`: o diagnostico/remediacao de CI passa para `corrigir-ci`, que agrupa causas e tenta deixar o SHA corrente ou seu sucessor material verde sem pedir novo prompt. Uma correcao material cria novo SHA candidato; ao retornar verde, `entregar-issue` executa `post-write-refreeze` antes do handoff final.

## Falha remota concluida

`completed/failure` nao e pendencia temporal. Quando um workflow aplicavel do SHA candidato terminar com falha:

1. consultar jobs do run observado;
2. identificar jobs e steps falhos;
3. ler somente os logs existentes necessarios para causa raiz;
4. agrupar erros irmaos e classificar cada causa como `actionable-delivery`, `external-infrastructure` ou `unrelated-preexisting`;
5. para `actionable-delivery`, produzir finding com workflow/run/job/step, mensagem discriminante, paths/requisitos afetados e `work_item_fingerprint`, transferir o diagnostico/remediacao para `corrigir-ci` na mesma invocacao e invalidar somente evidencias descendentes se houver novo material, sem pedir novo prompt;
6. para `external-infrastructure`, registrar `remote_gate=blocked-external` e nao alterar codigo por tentativa;
7. para `unrelated-preexisting`, vincular a baseline comprovada e nao ampliar o escopo;
8. nunca fazer rerun ou dispatch para testar a hipotese; validar a correcao localmente, executar gate final afetado e publicar novo SHA somente quando houver mudanca material.

## Base e merge preview

Exigir:

- `head_sha_before == head_sha_after == SHA congelado`;
- `base_sha_before == base_sha_after == base_sha` congelado;
- `merge_preview_sha_before == merge_preview_sha_after` e nao vazio;
- base ref igual a da PR;
- mergeabilidade resolvida e ausencia de conflito real. Tratar `mergeable_state=dirty` como conflito; `blocked`, `behind` e `unstable` nao sao conflito por si so e devem ser classificados pelo motivo real (policy/check/base desatualizada).

Mudanca da base ou do merge preview invalida o ciclo mesmo quando o head permanece igual.

## Workflows

Inventariar todos os arquivos `.github/workflows/*.yml|yaml` ja existentes. YAML malformado reprova; nunca equivale a workflow nao aplicavel. Nao criar ou alterar workflow para satisfazer este gate, gerar artefato ou obter novo run.

Interpretar somente filtros no escopo de `on.pull_request` e `on.pull_request_target`:

- `branches` e `branches-ignore` contra a branch-base da PR;
- `paths` e `paths-ignore` contra o diff congelado;
- padroes negativos na ordem do GitHub Actions.

Uma chave `paths` dentro de jobs, strategy ou matrix nao e filtro de PR.

Para cada workflow de PR:

- determinar aplicabilidade ao diff e a branch-base;
- workflow aplicavel exige o ultimo run elegivel no SHA com evento `pull_request` ou `pull_request_target`;
- exigir `completed/success`, ao menos um job, steps nao vazios e conclusoes aceitaveis;
- `workflow_dispatch` nunca substitui o run obrigatorio de PR e nao deve ser disparado pela Skill;
- workflow nao aplicavel exige justificativa e evidencia;
- se nenhum workflow for aplicavel, registrar `no_applicable_pr_workflows=true` com evidencia, sem run ficticio e sem criar workflow;
- se um run existente estiver aguardando aprovacao manual, registrar `manual-approval-pending`, nao solicitar aprovacao e nao criar substituto.

## Ordem entre CI e handoff terminal

O pacote de readiness certifica um material head que ja passou por todos os gates finais (locais ou provas remotas exactas admissíveis segundo a exceção estreita de runtime) **e pela CI material terminal verde da PR**. `pending-no-run`, `queued`, `in_progress` e `waiting` nao justificam ausencia permanente de handoff; justificam somente transferir ownership para `corrigir-ci` e continuar a mesma invocacao. Publicar o `result-only-child` terminal apenas depois de CI verde evita certificar um material que ainda pode ser alterado pela propria remediacao de CI.

## Procedimento por fase

**Primeira observacao e transferencia**

3. Fazer uma unica observacao inicial do material SHA sob `delivery-snapshot`. Essa observacao e somente leitura e pode coletar run/jobs/steps/logs ja existentes; nunca fazer polling, `sleep`, rerun ou dispatch enquanto `entregar-issue` ainda for o owner.
4. Se todos os workflows/checks aplicaveis ja estiverem `completed/success`, registrar a evidencia exact-SHA e seguir para o fechamento de auditoria (`certified-handoff` ou `native-github-audit`). Se o estado for `pending-no-run`, `queued`, `in_progress`, `waiting`, `completed/failure`, `cancelled` ou outro terminal nao verde, **transferir imediatamente a propriedade de CI para `corrigir-ci` na mesma invocacao**, sem responder ao usuario. A transferencia encerra `delivery-snapshot` para esse SHA; os dois modos nunca ficam ativos simultaneamente.
5. Invocar `corrigir-ci` com envelope suficiente para retomar sem redescoberta: repository, PR/branch/base, material head, run/checks ja observados, paths/requisitos da entrega, estado de freeze/handoff existente e `return_control_to=entregar-issue`. `corrigir-ci` deve observar ate CI **material** terminal, diagnosticar toda falha da rodada, corrigir causas `actionable-delivery`, validar, publicar e continuar observando sem novo prompt. Ela nao edita `.audit/entregar-issue/*` e nao chama `entregar-issue`; encerra sua propriedade retornando o envelope v2 `next_phase=finalize-after-ci`. Falha externa/preexistente comprovada pode retornar bloqueio classificado; CI apenas pendente nao pode retornar como resultado final voluntario.

**Invariante de ownership**

7. Tratar GitHub Actions em `entregar-issue` como `ci_mode=delivery-snapshot` **somente ate a primeira observacao do material SHA**. Se o run nao estiver terminal verde, encerrar a propriedade `delivery-snapshot` e invocar `corrigir-ci` como **subrotina de CI** com `ci_mode=ci-remediation-loop`; a partir dessa transferencia, somente `corrigir-ci` observa/remedia o SHA material ate estado terminal. O controlador de nivel superior continua sendo `entregar-issue`. Nunca intercalar polling dos dois owners, nunca rerun/dispatch e nunca devolver CI pendente ao usuario quando a subrotina puder continuar.

**Fast path de CI**

- CI nao terminal no material head: transferir automaticamente para `corrigir-ci` como subrotina e retomar no mesmo controlador somente quando houver terminal verde ou impedimento real. O retorno verde deve cair diretamente em `finalize-after-ci`; nunca exigir novo acionamento do usuario, nunca reiniciar discovery e nunca entrar em ping-pong `entregar -> corrigir -> entregar -> corrigir`.

## Gatilhos e invariantes do control plane

**Autoridade e invariantes**

7. Aplicar `references/remote-gate.md`: `ci_mode=delivery-snapshot` somente ate primeira observacao material; CI nao terminal verde transfere ownership exclusivamente para `corrigir-ci` em `ci-remediation-loop`. Nunca intercalar polling, rerun/dispatch ou devolver CI pendente se a subrotina puder continuar.
7.1. `corrigir-ci` **nao pode invocar `entregar-issue` de volta** em modo delegado. Ao atingir CI verde, devolver exatamente um envelope validado `return_control_to=entregar-issue`, `next_phase=finalize-after-ci`, `ci_owner_closed=true`, identidade material e evidencias exact-SHA conforme `references/finalize-after-ci.md`.
7.2. Retomar diretamente em `finalize-after-ci`: aplicar refreeze se material mudou, preservar gates validos se nao mudou; resolver transporte no trusted anchor e fechar somente pela rota aplicavel, sem `.audit` em `native-github-audit`.
7.3. PR aberta: executar `references/pr-conflict-resolution.md` no preflight e antes gate final/primeira observacao de CI. `dirty` ou merge Git conflitado exige resolucao na mesma PR; `blocked`, `behind`, `unstable` nao sao conflitos por si so. Resolucao e escrita material, nunca `result-only-child`.

**Remoto e handoff**

Usar `ci_mode=delivery-snapshot` somente para a primeira observacao do material SHA, transferir automaticamente a propriedade temporaria para `corrigir-ci` quando o run ainda nao estiver terminal verde e, no retorno, retomar obrigatoriamente em `finalize-after-ci`. Antes do fechamento terminal, resolver `audit_transport` conforme `references/native-github-audit-contract.md`; carregar `references/terminal-handoff.md` somente para `certified-handoff`.

1. Reconsultar head/base e executar `references/pr-conflict-resolution.md`; PR `dirty` exige resolucao material na mesma PR e novo gate/freeze. Reconciliar delta externo sem force-push para restaurar SHA material antigo. Para correcao exclusiva de `result-only-child` stale, aplicar a excecao estreita de `references/result-only-pr-recovery.md` e `scripts/validate_result_only_pr_recovery.py`; nunca force material.
1.1. PR substituta somente se preservacao segura impossivel, `replacement_pr_budget=1`; aplicar `references/result-only-pr-recovery.md` antes de criar branch/PR, e simular antes de publicar resultados.
2. Publicar rodada multi-arquivo atomicamente em um commit material quando API permitir. Filho `result-only` terminal somente apos resultado CI material (salvo checkpoint nao auditavel por impedimento real de runtime). Antes de blobs por connector, aplicar `references/large-artifact-transport.md`.
3. Fazer uma unica observacao inicial somente leitura sob `delivery-snapshot`; aplicar integralmente a transferencia de ownership de `references/remote-gate.md`.
4. CI nao verde (`pending-no-run`, `queued`, `in_progress`, `waiting`, `completed/failure`, `cancelled` ou outro terminal nao verde): transferir imediatamente para `corrigir-ci` em `ci_mode=ci-remediation-loop` na mesma invocacao, sem novo prompt.
5. Passar o envelope completo de `references/remote-gate.md`; `actionable-delivery` e remediado pela subrotina, que nao chama `entregar-issue` de volta.
6. Recebido `ci_state=green` e `ci_owner_closed=true`, executar imediatamente `scripts/finalize_after_ci_checkpoint.py` e aplicar `references/finalize-after-ci.md`: reconsultar PR/head, preservar gates validos se material identico; caso contrario `material_dirty_since_freeze` e `reason=post-ci-refreeze`. Impedimento real implica `bloqueado-por-impedimento-real`, `Libera auditoria: NAO`.
