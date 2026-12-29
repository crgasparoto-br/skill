# Finalize after CI

## Objetivo

Fechar a entrega depois que `corrigir-ci` devolve CI material terminal, sem redescoberta e sem composicao circular. `entregar-issue` e o unico controlador terminal.

## Entrada obrigatoria

A pré-validação excepcional anterior a freeze/PR não é este fast path: aplicar `references/github-connector-write-fallback.md` e nunca preencher `previous_frozen_sha` fictício. O envelope abaixo continua obrigatório e inalterado para o fluxo pós-freeze.

Consumir um envelope v2 validado contendo `return_control_to=entregar-issue`, `next_phase=finalize-after-ci`, `ci_owner_closed=true`, `ci_state=green`, `previous_frozen_sha`, `material_head_sha`, `recovery_hint.changed_files` e `recovery_hint.resume_from`.

Executar `scripts/finalize_after_ci_checkpoint.py --input <envelope>` antes de qualquer outro trabalho terminal.

A checagem de consistencia exige SHAs materiais declarados iguais em `material_change=false`; `handoff-only` exige esse estado. SHA publicado do result-only nao e SHA material. Igualdade textual nao autentica o remoto; a reconsulta do passo 1 permanece obrigatoria.

## Fast path fechado

Depois de aceitar o checkpoint:

1. reconsultar somente identidade remota corrente (PR/head/base/merge preview);
2. se `material_head_sha` mudou desde o freeze, executar `post-write-refreeze` apenas nos descendentes invalidados pelo delta;
3. se o SHA material nao mudou, reutilizar gate final, freeze, closure, matriz/saturacao e evidencias exact-SHA ainda validas;
4. atualizar apenas os artefatos de entrega exigidos pelo perfil/remediacao e pelo `audit_transport` resolvido no trusted anchor que dependem do novo SHA/finding, sem `.audit` em `native-github-audit`.

Somente em `certified-handoff`, continuar:

5. construir localmente o `result-only-child` prospectivo e executar a simulacao terminal;
6. publicar um unico filho direto do material head contendo somente paths allowlisted;
7. fazer nova leitura remota depois da ultima escrita e executar `validate_terminal_handoff.py`;
8. se workflows forem disparados exclusivamente pelo filho result-only, observar somente esses workflows em modo observe-only; uma falha que nao toca material retorna ao pacote de handoff, nunca a discovery/implementacao.

Em `native-github-audit`, nao construir ou publicar `result-only-child` nem executar `validate_terminal_handoff.py`; reconsultar identidade/CI exact-head segundo o contrato nativo e fechar `terminal_native_audit_ready=READY` somente quando satisfeitos os gates aplicaveis.

## Proibicoes

Enquanto repository/PR/base/material_head/finding permanecerem iguais:

- nao reler integralmente issue, docs ou diff;
- nao recalcular readiness, plano, requisito closure ou risk profile;
- nao executar novamente a suite material ja verde;
- nao chamar `corrigir-ci` para recertificar o mesmo material;
- nao usar `blocked-handoff-recertification` por budget, comprimento da conversa ou simples troca de ownership;
- nao devolver o controle ao usuario entre CI verde e handoff terminal quando o runtime ainda permite executar os passos.

## Retomada

Se a invocacao for interrompida depois de CI material verde, persistir/consumir o checkpoint e retomar em `finalize-after-ci`. A palavra do usuario `Finalizar` deve selecionar este fast path quando a identidade material continuar igual; ela nunca reinicia implementacao ou CI material.

Regra anti-ping-pong: depois de aceitar o checkpoint, a sequencia `entregar -> corrigir -> entregar -> corrigir` e proibida para o mesmo material SHA.

## Procedimento por fase

**Retomada apos CI material verde**

6. Ao receber envelope `ci_state=green` e `ci_owner_closed=true`, executar imediatamente `scripts/finalize_after_ci_checkpoint.py` e entrar no fast path `finalize-after-ci`. Reconsultar PR/head e comparar com o material head entregue a `corrigir-ci`:
   - mesmo material SHA: preservar gates/freeze ainda validos e continuar;
   - novo material SHA: ativar `material_dirty_since_freeze`, consumir `reason=post-ci-refreeze`, invalidar somente descendentes do delta, reexecutar gate final necessario e congelar novamente o SHA verde;
   - impedimento real (`blocked-external`, `blocked-handoff-recertification` ou `interrupted-by-runtime` real): encerrar como `bloqueado-por-impedimento-real`, com `Libera auditoria: NAO`.

**Envelope e retomada do controlador**

7.1. `corrigir-ci` **nao pode invocar `entregar-issue` de volta** quando estiver em modo delegado. Ao atingir CI material verde, deve fechar sua propriedade e devolver exatamente um envelope validado com `return_control_to=entregar-issue`, `next_phase=finalize-after-ci`, `ci_owner_closed=true`, `material_head_sha`, `previous_frozen_sha`, `changed_files` e evidencias exact-SHA. O controlador retoma diretamente em `finalize-after-ci`.
7.2. Em `finalize-after-ci`, se `corrigir-ci` publicou novo material, ativar `material_dirty_since_freeze` e executar `post-write-refreeze`; se o SHA material permaneceu identico, reutilizar gates/freeze ainda validos. Em ambos os casos, resolver `audit_transport` no trusted anchor. Em `certified-handoff`, seguir sem redescoberta para pacote minimo do perfil -> simulacao pre-publicacao -> `result-only-child` -> leitura remota terminal -> `validate_terminal_handoff`. Em `native-github-audit`, nao criar `.audit`; revalidar identidade/CI exact-head e fechar `terminal_native_audit_ready=READY`.

**Fast path de retomada**

- `finalize-after-ci`: fast path obrigatorio apos retorno de `corrigir-ci`; validar o checkpoint, proibir discovery/readiness/planejamento/suite material repetidos, executar `post-write-refreeze` somente se o material SHA mudou, resolver `audit_transport` e fechar `result-only-child` + handoff terminal apenas em `certified-handoff`; em `native-github-audit`, fechar diretamente `terminal_native_audit_ready=READY` sem `.audit`.
