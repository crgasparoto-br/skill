# Equivalencia entre o control plane anterior e o derivado

## Quando ler este arquivo

Carregar ao revisar a compactacao do control plane, ao validar que nenhuma obrigacao foi perdida e ao auditar uma alteracao que mova conteudo entre `SKILL.md` e referencias. Serve como matriz de rastreabilidade, nao como fonte normativa: a regra vive no destino indicado.

## Indice

- [Regra de equivalencia](#regra-de-equivalencia)
- [Matriz 1 para 1](#matriz-1-para-1)
- [Como usar a matriz](#como-usar-a-matriz)
- [Inventario de testes](#inventario-de-testes)
- [Falha de instrucao](#falha-de-instrucao)
- [Sem novo ledger](#sem-novo-ledger)

## Regra de equivalencia

Toda obrigacao do control plane anterior tem exatamente um destino no control plane derivado. Nenhuma obrigacao pode existir apenas na memoria da conversa, ser descartada por compactacao ou ser duplicada com texto divergente em dois lugares.

Cada linha da matriz declara a fonte anterior, o destino novo, o gatilho que faz o destino ser lido e o controle discriminante que prova que a obrigacao continua efetiva. Quando o destino e o proprio `SKILL.md`, o controle discriminante e um teste do repositorio; quando o destino e uma referencia, o controle e a leitura condicional declarada em `Carregamento progressivo` mais o gate correspondente.

## Matriz 1 para 1

| Fonte anterior | Destino novo | Gatilho | Controle discriminante |
| --- | --- | --- | --- |
| Objetivo e fechamento integral de pendencias | `SKILL.md` Objetivo e Fechamento integral | sempre | `references/finding-completion-gate.md` antes da primeira edicao e do resultado |
| Modelo arquitetural e lista de delegacoes | `SKILL.md` Modelo arquitetural | sempre | `entregar-issue/tests/test_internal_delegation_ownership.py` |
| Carregamento progressivo | `SKILL.md` Carregamento progressivo | sempre | `validate_reachability.py` para cada referencia nomeada |
| Autoridade, plano calculado uma vez, `write_owner` | `SKILL.md` invariantes 1-2 e `references/controller-invariants.md` 1-2 | sempre | `plan_execution.py` e teste de `write_owner` unico |
| Evidencia positiva, controle negativo, `obligation_control_map` | `SKILL.md` invariante 3 e `controller-invariants.md` 3 | sempre | `validate_requirement_attack_matrix.py` |
| Checks focados e suite agregada | `SKILL.md` invariante 4 e `controller-invariants.md` 4 | gate final | `run_attested_gate.py` com exit code zero |
| `delivery-snapshot`, `ci-remediation-loop`, envelope v2 | `SKILL.md` invariante 5 e `controller-invariants.md` 5 | publicacao e CI | `contracts/ci-ownership.json` e teste de envelope |
| `finalize-after-ci` e latch de material sujo | `SKILL.md` invariante 6 e `controller-invariants.md` 6 | retorno de `corrigir-ci` | `finalize_after_ci_checkpoint.py` |
| Conflito de PR | `SKILL.md` invariante 7 e `controller-invariants.md` 7 | preflight e antes do freeze | `references/pr-conflict-resolution.md` |
| Verificacao interna | `SKILL.md` invariante 8 e `controller-invariants.md` 8 | gate adversarial | `controller-adversarial-evidence.md` |
| Escrita material apos freeze | `SKILL.md` invariante 9 e `controller-invariants.md` 9 | qualquer escrita remota | `validate_terminal_handoff.py` |
| Piso de recuperacao | `SKILL.md` invariante 10 e `controller-invariants.md` 10 | retorno de auditoria | `classify_handoff_recovery.py` |
| Barreira pos-escrita | `SKILL.md` invariante 11 e `controller-invariants.md` 11 | handoff terminal | `published_handoff_head_sha` contra `current_head_sha` |
| PR original e substituta | `SKILL.md` invariante 12 e `controller-invariants.md` 12 | recuperacao de filho | `validate_result_only_pr_recovery.py` |
| Ancoras e evidencia quantitativa | `SKILL.md` invariante 13 e `controller-invariants.md` 13 | freeze e handoff | `validate_evidence_source_locations.py` |
| Gates especializados nao duplicados | `SKILL.md` invariante 14 e `controller-invariants.md` 14 | novo gate | entrada em `contracts/gate-registry.json` executada pelo gate |
| Novo invariant global em risk family/gate existente | `SKILL.md` invariante 14 e `controller-invariants.md` 14.1 | novo invariant | `test_context_equivalence_matrix` |
| Rejeicao independente | `SKILL.md` invariante 15 e `controller-invariants.md` 15 | nova rejeicao | `validate_independent_rejection_closure.py` |
| Reuso do pacote `.audit` | `SKILL.md` invariante 16 e `controller-invariants.md` 16 | `init-context` e `refresh-context` | `delivery_target_binding.py` |
| Autorizacao explicita | `SKILL.md` invariante 17 e `controller-invariants.md` 17 | merge, fechamento, dados | `acceptance-criteria-publication.md` |
| Impacto visual | `SKILL.md` invariante 18 e `controller-invariants.md` 18 | tela, rota, dashboard | `visual-gate.md` |
| Preflight, retry e reconciliacao | `SKILL.md` invariante 19 e `references/preflight-recovery.md` | toda operacao externa | `preflight_capabilities.py` e `classify_failure.py` |
| Fechamento obrigatorio por obrigacao | `SKILL.md` secao "Fechamento obrigatorio" e `references/delivery-obligation-completion-gate.md` | antes do resultado terminal | `validate_delivery_completion.py` |
| Etapa 0 preflight | `SKILL.md` etapa 0 e `references/delivery-target-binding.md` | abertura | `runtime_resource_preflight.py` |
| Etapa 1 readiness | `SKILL.md` etapa 1, `references/specification-snapshot.md` e `references/activation-triggers.md` | contrato sem closure | `validate_specification_coverage.py` |
| Etapa 2 plano | `SKILL.md` etapa 2 e `references/stage-context.md` | mudanca material | `plan_execution.py` e `stage_runtime.py` |
| Etapa 3 implementacao | `SKILL.md` etapa 3 e `references/implementation-workflow.md` | work item executavel | `validate_requirement_attack_matrix.py` |
| Etapa 4 higiene | `SKILL.md` etapa 4 e `references/hygiene.md` | implementacao pronta | `validate_codebase_grounding.py` |
| Etapa 5 especialidades | `SKILL.md` etapa 5 e `references/domain-delegation.md` | impacto visual, conversacional ou documental | fingerprints de `design-interface` |
| Etapa 6 gate final e freeze | `SKILL.md` etapa 6 e `references/requirement-closure-gate.md` | implementacao e higiene prontas | `validate_risk_saturation.py` |
| Etapa 7 remediacao | `SKILL.md` etapa 7 e `references/remediation-loop.md` | finding, CI vermelha, escape | `validate_inherited_controls.py` |
| Etapa 8 remoto e handoff | `SKILL.md` etapa 8 e `references/remote-ci-handoff.md` | material congelado | `validate_delivery_completion.py` |
| Estado e contratos | `SKILL.md` Estado e contratos e `references/composition-contract.md` Artefatos de estado | sempre | `controller_cli.py validate-contracts` e `test_context_equivalence.py::test_state_artifact_inventory_is_complete` |
| Fast paths | `SKILL.md` Fast paths e `references/stage-context.md` | retomada | `stage_runtime.py derive-context` |
| Saida | `SKILL.md` Saida e `references/controller-result-template.md` | resultado terminal | `validate_external_audit_report.py` |
| Contrato canonico | `SKILL.md` Contrato canonico e `contracts/version.json` | handoff certificado | `build_handoff_certificate.py` |

## Como usar a matriz

Para cada linha, confirmar tres coisas: o destino existe e e alcancavel a partir do `SKILL.md`; o gatilho da linha realmente seleciona o destino na etapa; e o controle discriminante falha quando a obrigacao e removida.

O controle discriminante deve ser positivo e negativo: um caso que passa quando a obrigacao esta presente e outro que falha quando ela e removida ou invertida. Comparacao textual entre versoes nao substitui o controle, porque texto presente nao prova comportamento.

## Inventario de testes

Cada area normativa tem controle existente antes desta entrega; as regressões novas cobrem somente lacunas comprovadas nas linhas marcadas. Nenhuma area e declarada coberta por documentacao: o controle precisa falhar quando a regra some.

| Area | Controle existente | Lacuna comprovada e regressao nova |
| --- | --- | --- |
| Context budget | `tests/test_context_budget.py` | Excecoes removidas; `test_recorded_compaction_measurements_match_subject_sha` amarra a medicao ao SHA sujeito |
| Referencia e alcance | `validate_reachability.py`, `validate_reference_indexes.py` | Nenhuma; `context-measurements.json` passa a ser citado no `SKILL.md` |
| Genericidade | `validate_repository.py`, `tests/test_controller_context.py` | Nenhuma; nenhuma fase ou Skill nova foi criada |
| Plano | `entregar-issue/tests/test_deterministic_planning.py`, `tests/test_stage_runtime.py` | `work_item_details` e `test_plan_execution_blocks_context_over_cycle_limit` |
| Gate registry | `validate_catalog.py`, `contracts/gate-registry.json` | Nenhuma; gates preservados sem entrada duplicada |
| Checkpoints | `entregar-issue/tests/test_controller_context.py`, `entregar-issue/tests/test_stage_runtime.py` | `test_checkpoint_freeze_divergence_blocks`, `test_material_dirty_since_freeze_withholds_audit_release`, `test_remote_after_non_terminal_checkpoint_blocks` e `test_empty_closure_does_not_release_audit` |
| Evals | `run_evals.py`, `validate_evals.py` | Nenhuma; matriz de avaliacao preservada |
| Contratos normativos | `validate_docs.py`, `sync_contracts.py --check` | Schemas v1 compativeis e closure v3 (`obligations`) aceita; `test_capabilities_schema_keeps_v1_records_without_stages_valid` e `test_canonical_closure_v3_obligations_are_accepted` |

## Falha de instrucao

Quando uma obrigacao nao e cumprida, classificar a falha antes de remediar:

- `formato`: a instrucao existe, mas o destino nao e selecionado no momento certo (gatilho ausente, referencia nao carregada, contexto derivado `UNKNOWN`). Remediacao: corrigir o gatilho, o carregamento progressivo ou a derivacao do contexto.
- `disciplina`: a instrucao e lida e mesmo assim o passo nao e executado (gate pulado, evidencia nao coletada, fast path escolhido indevidamente). Remediacao: reforcar o gate, o validador ou o controle adversarial que falha.
- `seguranca`: a instrucao protege um efeito externo (merge, fechamento, producao, dados, segredos) e foi contornada. Remediacao: bloqueio imediato, fechamento do escape e promocao sistemica.

Classificar como `formato` o que e `disciplina` produz handoff verde com comportamento ausente; classificar como `disciplina` o que e `seguranca` deixa efeito externo sem autorizacao. A classificacao vai para `audit-escape-closure.json` junto com o `escape_class` correspondente.

## Sem novo ledger

A matriz e documentacao de rastreabilidade. Ela nao cria artefato, estado paralelo, contador, fila ou segundo controlador. As evidencias continuam nos artefatos canonicos de `references/composition-contract.md`, e a validacao continua nos validadores ja existentes.
