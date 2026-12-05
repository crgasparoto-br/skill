# Invariantes do controlador

## Quando ler este arquivo

Carregar antes de publicar, remediar, recuperar handoff, decidir fast path ou fechar a entrega. A numeracao corresponde exatamente as invariantes condensadas no `SKILL.md`; cada secao traz a regra completa, a evidencia exigida e o bloqueio correspondente.

## Indice

- [1. Autoridade unica e plano calculado uma vez](#1-autoridade-unica-e-plano-calculado-uma-vez)
- [2. write_owner unico e integridade do contrato](#2-write_owner-unico-e-integridade-do-contrato)
- [3. Evidencia por requisito](#3-evidencia-por-requisito)
- [4. Checks focados e suite agregada](#4-checks-focados-e-suite-agregada)
- [5. Delivery snapshot e CI remediation loop](#5-delivery-snapshot-e-ci-remediation-loop)
- [6. Finalize after CI e latch de material sujo](#6-finalize-after-ci-e-latch-de-material-sujo)
- [7. Conflito de PR](#7-conflito-de-pr)
- [8. Verificacao interna](#8-verificacao-interna)
- [9. Escrita material apos o freeze](#9-escrita-material-apos-o-freeze)
- [10. Piso de recuperacao](#10-piso-de-recuperacao)
- [11. Barreira pos-escrita do handoff](#11-barreira-pos-escrita-do-handoff)
- [12. PR original e PR substituta](#12-pr-original-e-pr-substituta)
- [13. Ancoras e evidencia quantitativa](#13-ancoras-e-evidencia-quantitativa)
- [14. Gates especializados](#14-gates-especializados)
- [15. Rejeicao independente](#15-rejeicao-independente)
- [16. Reuso do pacote .audit](#16-reuso-do-pacote-audit)
- [17. Autorizacao explicita](#17-autorizacao-explicita)
- [18. Impacto visual](#18-impacto-visual)
- [19. Preflight, retry e reconciliacao](#19-preflight-retry-e-reconciliacao)

## 1. Autoridade unica e plano calculado uma vez

Possuir com exclusividade identidade, `controller_cycle`, plano, estado, work items, freeze, findings globais e decisao.

Calcular o plano uma vez por conjunto de inputs materiais; o `produced_diff` nao reabre a propria implementacao. Reabrir apenas por novo `work_item_fingerprint` ou mudanca material de fonte, contrato ou identidade.

Evidencia: plano corrente em `execution-plan.json` com fingerprints de fontes, baseline, politica, permissoes e identidade. Bloqueio: qualquer reabertura sem fingerprint novo ou sem mudanca material.

## 2. write_owner unico e integridade do contrato

Definir um unico `write_owner` por caminho. Skills condicionais nao recriam plano/estado nem disputam arquivos com o nucleo.

Nao enfraquecer requisito, risco, gate, severidade ou cobertura para concluir; requisitos estruturais sao de primeira classe.

Evidencia: `write_owner` por caminho no plano e requisitos estruturais (`must_not`, `must_reuse`, `must_be_single_source`, `must_not_depend_on`, `precedence_invariants`, `forbidden_implementation`) fechados como qualquer requisito comportamental.

## 3. Evidencia por requisito

Exigir por requisito comportamental evidencia positiva, controle negativo discriminante e regressao no nivel definido pelo `evidence_profile`. `standard` e o perfil padrao e usa `standard-evidence.json`; `critical` adiciona matriz de ataques, saturacao e controles herdados; `light` preserva somente closure/gates aplicaveis.

Em `obligation_control_map`, permitir reutilizar o mesmo controle primario apenas entre obrigacoes semanticamente equivalentes cuja familia/superficie derivada aceite o mesmo ataque; obrigacoes heterogeneas continuam exigindo controles distintos. Clausula canonica que enumere cenarios de teste exige um `control_type=test` distinto por caso enumerado.

Nenhum gate terminal de `requirement-closure.json` pode permanecer `pending`; `scope_reduction_review` e `pass_c` devem estar `passed`, e os demais fechamentos terminais devem estar `passed|not-applicable`.

## 4. Checks focados e suite agregada

Nao executar suite completa durante ajustes intermediarios; usar checks focados e um gate final agregado no material head. Evidencia: `scripts/run_attested_gate.py` no material head com working tree limpa e exit code zero.

## 5. Delivery snapshot e CI remediation loop

Tratar GitHub Actions em `entregar-issue` como `ci_mode=delivery-snapshot` **somente ate a primeira observacao do material SHA**. Se o run nao estiver terminal verde, encerrar a propriedade `delivery-snapshot` e invocar `corrigir-ci` como **subrotina de CI** com `ci_mode=ci-remediation-loop`; a partir dessa transferencia, somente `corrigir-ci` observa/remedia o SHA material ate estado terminal. O controlador de nivel superior continua sendo `entregar-issue`.

Nunca intercalar polling dos dois owners, nunca rerun/dispatch e nunca devolver CI pendente ao usuario quando a subrotina puder continuar.

`corrigir-ci` **nao pode invocar `entregar-issue` de volta** quando estiver em modo delegado. Ao atingir CI material verde, deve fechar sua propriedade e devolver exatamente um envelope validado com `return_control_to=entregar-issue`, `next_phase=finalize-after-ci`, `ci_owner_closed=true`, `material_head_sha`, `previous_frozen_sha`, `changed_files` e evidencias exact-SHA. O controlador retoma diretamente em `finalize-after-ci`.

## 6. Finalize after CI e latch de material sujo

Em `finalize-after-ci`, se `corrigir-ci` publicou novo material, ativar `material_dirty_since_freeze` e executar `post-write-refreeze`; se o SHA material permaneceu identico, reutilizar gates/freeze ainda validos. Em ambos os casos, resolver `audit_transport` no trusted anchor. Em `certified-handoff`, seguir sem redescoberta para pacote minimo do perfil -> simulacao pre-publicacao -> `result-only-child` -> leitura remota terminal -> `validate_terminal_handoff`. Em `native-github-audit`, nao criar `.audit`; revalidar identidade/CI exact-head e fechar `terminal_native_audit_ready=READY`.

Manter um latch conceitual `material_dirty_since_freeze`: qualquer commit/path material criado ou observado depois do freeze o ativa. O latch so pode ser limpo por gate final + novo freeze no SHA material resultante; publicar um filho `result-only` nao limpa material drift anterior. Nenhuma saida apta a auditoria e permitida enquanto o latch estiver ativo.

## 7. Conflito de PR

Quando houver PR aberta, executar `references/pr-conflict-resolution.md` no preflight e novamente antes do gate final/primeira observacao de CI. `mergeable_state=dirty` ou merge probe Git conflitado exige resolucao na mesma PR antes de prosseguir. `blocked`, `behind` e `unstable` nao sao conflitos por si so.

Toda resolucao publicada e escrita material: revalidar o novo head, refazer gates/freeze invalidados e nunca tratar a resolucao como `result-only-child`.

## 8. Verificacao interna

Nao chamar verificacao do mesmo contexto de independente. O estagio `internal-adversarial-gate` pode produzir no maximo `INTERNALLY_APPROVED`; auditoria independente fica fora do state graph desta Skill.

## 9. Escrita material apos o freeze

Publicar somente candidato material localmente verde. Em `certified-handoff`, qualquer escrita material apos freeze invalida o certificado e exige `post-write-refreeze`; somente o `result-only-child` allowlisted preserva a identidade material. Em `native-github-audit`, qualquer escrita material apos freeze invalida as evidencias exact-head e exige revalidacao equivalente, sem criar artefato `.audit`.

## 10. Piso de recuperacao

Tratar `recovery_scope` e `requires_refreeze` vindos de `auditar-issue` como **piso de recuperacao**, nunca como sugestao. `recovery_scope=post-write-refreeze` ou `requires_refreeze=true` proibe `handoff-only` ate existir novo freeze no head material corrente. O motivo generico `handoff-stale` nunca pode rebaixar esse piso.

Antes de escolher fast path, combinar a orientacao da auditoria com identidade remota fresca via `scripts/classify_handoff_recovery.py`; prevalece sempre o escopo mais conservador.

## 11. Barreira pos-escrita do handoff

Quando `audit_transport=certified-handoff`, nenhum retorno apto a auditoria independente ocorre sem `handoff-ready.json` do material head final e `validate_terminal_handoff.py` favoravel usando **duas identidades distintas**: o `published_handoff_head_sha` produzido e um `current_head_sha` obtido por nova leitura remota depois da ultima escrita no repositorio. Se diferirem, bloquear; path material no head corrente exige `post-write-refreeze`.

Aplicar `references/terminal-handoff.md` como barreira pos-escrita desse transporte e tratar essa etapa como **barreira universal pos-escrita**. Quando `audit_transport=native-github-audit`, substituir essa barreira pelo fechamento GitHub-native exact-SHA de `references/native-github-audit-contract.md`, sem `handoff-ready.json`, `result-only-child` ou `.audit/entregar-issue`.

## 12. PR original e PR substituta

Preservar a PR original em recuperacoes de handoff. Se o head corrente for apenas um `result-only-child` stale do mesmo material, preferir substituir esse filho na mesma branch conforme `references/result-only-pr-recovery.md`.

Permitir force-update **somente** do ref entre filhos `result-only` irmaos do mesmo material, depois de prevalidacao local completa e releitura remota exata; nunca usar force para reescrever material. Abrir PR substituta apenas como ultimo recurso e aplicar `replacement_pr_budget=1` por invocacao; nunca abrir uma segunda substituta automaticamente por falha de pacote.

## 13. Ancoras e evidencia quantitativa

Se o perfil exigir localizacoes `arquivo:linha[-linha]`, antes do freeze e do handoff `certified-handoff`, executar `scripts/validate_evidence_source_locations.py` sobre JSONs de evidencia aplicaveis, com `--repository-root` no SHA material. Zero ancoras obrigatorias, caminho ausente, linha invalida ou basename ambiguo bloqueiam; sem referencias aplicaveis, registrar `not-applicable` justificado, sem criar citacoes ficticias.

Em `connector-only`, conferir SHA dos arquivos materializados; se a arvore for parcial, usar `--require-qualified-paths` para impedir busca de basename em indice incompleto. Reexecutar apos movimentar codigo, atualizar evidencias e recertificar; CI verde ou texto narrativo nunca substituem este gate.

Evidencia quantitativa fecha requisito apenas com `subject_sha == material_head_sha` e `freshness_policy=exact-material-head`; mudanca material posterior torna a medicao stale. Controles ativos e escapes revalidados nao podem afirmar em `observed`/`literal_case.observed` que um SHA ancestral e o candidato/material head atual; narrativa contraditoria invalida o fechamento mesmo quando os campos estruturados apontam para o SHA correto.

## 14. Gates especializados

Gates especializados permanecem nas referencias/registry: input parser, performance critical path, evidence-effect-scope, reference-liveness, temporal consistency, structural invariants e documentation semantic drift. Nao duplicar suas regras detalhadas no control plane; o controle discriminante e a entrada correspondente em `contracts/gate-registry.json` executada pelo gate, nao a citacao textual.

### 14.1 Novo invariant global

Antes de adicionar novo invariant global, tentar representa-lo em risk family/gate existente conforme `references/gate-registry.md`; criar invariant novo apenas quando a familia existente nao expressar a obrigacao, registrando o motivo e o controle negativo no mesmo change set.

## 15. Rejeicao independente

Toda rejeicao independente deve possuir `rejection_id` estavel, aparecer explicitamente em `audit-escape-closure.json` e produzir `learning-closure.json`; `implementation-only` dispensa apenas promocao global, nunca o fechamento do escape. Nunca criar regra permanente acoplada a repositorio, produto, issue, PR, branch, SHA ou path concreto.

## 16. Reuso do pacote .audit

Antes de reutilizar qualquer `.audit/entregar-issue`, provar o vinculo semantico com o alvo atual. Quando houver `base_sha`, comparar os artefatos de identidade do head contra os mesmos paths no commit base exato; igualdade byte-a-byte + subject estrangeiro deve produzir `inherited-base-artifact`. Em connector-only, materializar os mesmos paths do base SHA e comparar bytes.

`inherited-base-artifact`, `foreign-target`, `partial-current-target` ou `unbound-or-invalid` implicam `reuse_allowed=false`, reconstrucao dos artefatos correntes e novo handoff; certificado herdado de outro alvo nunca ativa `handoff-only`. Artefato estrangeiro alterado no head continua `foreign-target`. Reclassificar `artifact_reuse` sempre que `base_ref`, branch ou PR forem atualizados e novamente depois de reconstruir/publicar o pacote, para que a decisao final nunca dependa de uma classificacao feita antes da identidade terminal existir.

## 17. Autorizacao explicita

Nao fazer merge, fechar issue, alterar producao, dados, segredos ou credenciais sem autorizacao explicita.

Depois de parecer independente validado e autenticado, registrar as decisoes por criterio em comentario append-only da issue, idempotente por fingerprint, vinculado ao parecer, ao SHA e ao digest do contrato. Confirmar a publicacao por nova leitura autenticada. Preservar o corpo; checkbox so pode ser espelhado quando houver CAS atomico comprovado. Nenhum comentario ou marcacao concede aprovacao, merge, fechamento ou release.

## 18. Impacto visual

Tratar criacao de nova tela, pagina, rota navegavel, dashboard ou composicao visual operada pelo usuario como impacto visual material por definicao. Para esse recorte, `design-interface` nao e opcional: executar `guidance` antes da primeira edicao visual e `internal-verification` depois da implementacao, antes do gate final. Ausencia de requisito estetico explicito nao torna design `not-applicable`.

## 19. Preflight, retry e reconciliacao

Toda operacao externa (clone, instalacao, leitura remota, escrita de commit/comentario/PR, observacao de CI) passa pelo preflight de capacidade da etapa corrente e, em falha, pela classificacao de `references/preflight-recovery.md`. Nao existe segundo controlador, ledger paralelo, servico de longa duracao ou chamada de IA externa para compensar indisponibilidade: a capacidade e registrada como PASS, FAIL, SKIP ou UNKNOWN com evidencia, e a etapa bloqueia, degrada ou usa fallback declarado.
