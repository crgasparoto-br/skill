# Equivalencia entre o control plane anterior e o derivado

## Quando ler este arquivo

Carregar ao revisar a compactacao do `auditar-issue/SKILL.md`, ao validar que nenhuma obrigacao foi perdida e ao auditar uma alteracao que mova conteudo entre o control plane e as referencias. Serve como matriz de rastreabilidade, nao como fonte normativa: a regra vive no destino indicado.

## Indice

- [Regra de equivalencia](#regra-de-equivalencia)
- [Controle executavel](#controle-executavel)
- [Matriz 1 para 1 da etapa 0](#matriz-1-para-1-da-etapa-0)
- [Matriz 1 para 1 das invariantes](#matriz-1-para-1-das-invariantes)
- [Matriz 1 para 1 das demais secoes](#matriz-1-para-1-das-demais-secoes)
- [Como usar a matriz](#como-usar-a-matriz)
- [Falha de instrucao](#falha-de-instrucao)
- [Sem novo ledger](#sem-novo-ledger)

## Regra de equivalencia

Toda obrigacao do control plane anterior tem exatamente um destino no control plane derivado. Nenhuma obrigacao pode existir apenas na memoria da conversa, ser descartada por compactacao ou ser duplicada com texto divergente em dois lugares.

Cada linha declara a fonte anterior, o destino novo, o gatilho que faz o destino ser lido e o controle discriminante que prova que a obrigacao continua efetiva. Quando o destino e o proprio `SKILL.md`, o controle discriminante e um teste do repositorio; quando o destino e uma referencia, o controle e a leitura condicional declarada em `Carregamento progressivo` mais o gate correspondente.

## Controle executavel

`tests/test_context_equivalence.py` le esta matriz e falha quando uma linha fica sem destino ancorado, cita arquivo ou teste inexistente ou usa controle placeholder. A regressao negativa remove um destino e troca um controle por `TBD`.

## Matriz 1 para 1 da etapa 0

| Fonte anterior | Destino novo | Gatilho | Controle discriminante |
| --- | --- | --- | --- |
| Restauracao de checkout por bundle CI | `SKILL.md` etapa 0 (linha de restauracao) e `references/readiness-reaudit-protocol.md` Restauracao de checkout no runtime | DNS/egress falhou | `references/offline-git-bundle.md` e `scripts/restore_ci_git_bundle.py` |
| Gate de precedencia do classificador | `SKILL.md` etapa 0 (primeiro paragrafo) e protocolo Gate de precedencia | abertura, antes de qualquer finding | `test_audit_transport_native_contract.py::test_native_precedence_is_explicit_in_skill_and_reference` |
| Contrato lido do `base_sha` imutavel | protocolo Gate de precedencia | PR auditada | `scripts/classify_audit_transport.py` com contrato do base |
| Modo `native-github-audit` | `SKILL.md` etapa 0 (bullet) e protocolo Modo native-github-audit | classificador devolve modo nativo | `test_audit_transport_native_contract.py::test_skill_contract_does_not_require_legacy_handoff_in_native_mode` |
| Certificado, vinculo de target e `inherited-base-artifact` | `SKILL.md` etapa 0 (bullet `certified-handoff`) e protocolo Modo certified-handoff | classificador devolve handoff certificado | `references/handoff-certificate-preflight.md` e `scripts/validate_handoff_certificate.py` |
| Evidencia quantitativa e `subject_sha` | protocolo Modo certified-handoff | matriz declara evidencia quantitativa | `references/quantitative-evidence-audit.md` e `evidence-provenance.json` |
| Schema v1 e schema v2 `result-only-child` | `SKILL.md` etapa 0 (bullet) e protocolo Modo certified-handoff | certificado consumido | `test_result_only_handoff_contract.py::test_auditor_understands_material_and_published_heads` |
| Recuperacao `handoff-only`, `post-write-refreeze`, `fresh-handoff-required` | `SKILL.md` etapa 0 (bullet) e protocolo Modo certified-handoff | certificado ausente, stale ou estrangeiro | `test_result_only_handoff_contract.py::test_delivery_not_ready_distinguishes_handoff_only_from_material_refreeze` |
| Preflight agregado `check_delivery_preflight.py` | `SKILL.md` etapa 0 (bullet) e protocolo Preflight agregado da Skill | modo `certified-handoff` | `test_runtime_resource_resolution_contract.py` e `scripts/check_delivery_preflight.py` |
| Snapshots de reauditoria passados ao agregador | protocolo Preflight agregado da Skill | reauditoria | `scripts/check_reaudit_readiness.py` |
| Fallback connector-native | `SKILL.md` etapa 0 (bullet) e protocolo Transporte, fallback connector-native e CI pendente | transporte de bytes falhou | `test_runtime_resource_resolution_contract.py` e `scripts/check_connector_preflight.py` |
| CI pendente nao dispensa certificado | `SKILL.md` etapa 0 (bullet) e protocolo Transporte, fallback connector-native e CI pendente | CI `pending-no-run`, `queued`, `in_progress` ou `waiting` | `test_result_only_handoff_contract.py::test_pending_ci_does_not_excuse_missing_handoff` |
| Cobertura de secoes normativas | protocolo Cobertura normativa e perfis de evidencia | certificado valido | `scripts/check_normative_section_coverage.py` |
| Preflight por `evidence_profile` | protocolo Cobertura normativa e perfis de evidencia | certificado valido | `references/evidence-profiles-audit.md` e `scripts/check_standard_evidence.py` |
| Reauditoria targeted e systemic | `SKILL.md` etapa 0 (bullet) e protocolo Reauditoria targeted e systemic | rejeicao anterior | `references/reaudit-readiness.md` e `scripts/check_reaudit_readiness.py` |
| Revalidacao de referencias `arquivo:linha` | protocolo Revalidacao de referencias arquivo:linha | evidencia com linha | `scripts/validate_evidence_source_locations.py` |
| Classificacao de falhas da etapa 0 | protocolo Falhas do protocolo | qualquer falha do preflight | tabela de falhas e invariante 22 |

## Matriz 1 para 1 das invariantes

| Fonte anterior | Destino novo | Gatilho | Controle discriminante |
| --- | --- | --- | --- |
| Invariante 1, somente leitura | `SKILL.md` invariante 1 e `references/audit-invariants.md` 1 | sempre | nenhuma escrita em codigo, banco, branch, PR ou issue |
| Invariante 2, nao corrigir | `SKILL.md` invariante 2 e `references/audit-invariants.md` 2 | finding identificado | parecer sem patch |
| Invariante 3, identidade e vinculo | `SKILL.md` invariante 3 e `references/audit-invariants.md` 3 | abertura e fechamento | identidade inicial igual a final e certificado vinculado |
| Invariante 4, prova unica | `SKILL.md` invariante 4 e `references/audit-invariants.md` 4 | qualquer gate verde | controle negativo do requisito |
| Invariante 4.1.1, criterios de aceite | `SKILL.md` invariante 4.1.1 e `references/audit-invariants.md` 4.1.1 | rederivacao | matriz individual de criterios |
| Invariante 4.1, shards | `SKILL.md` invariante 4.1 e `references/audit-invariants.md` 4.1 | artefato transport-sharded | `scripts/audit_artifact_io.py` com `logical_sha256` |
| Invariante 5, conclusao do implementador | `SKILL.md` invariante 5 e `references/audit-invariants.md` 5 | qualquer evidencia recebida | evidencia bruta propria |
| Invariante 6, aprovacao importavel | `SKILL.md` invariante 6 e `references/audit-invariants.md` 6 | `external-audit.json` | chave previamente confiada |
| Invariante 7, controller | `SKILL.md` invariante 7 e `references/audit-invariants.md` 7 | `controller-adversarial` | `test_controller_mode_contract.py::test_skill_returns_to_controller` |
| Invariante 8, `blocking` e `recommendation` | `SKILL.md` invariante 8 e `references/audit-invariants.md` 8 | classificacao | parecer com categorias separadas |
| Invariante 9, reuso | `SKILL.md` invariante 9 e `references/audit-invariants.md` 9 | mesma identidade | `input_fingerprint`, `reused=true`, `reuse_source` |
| Invariante 10, invalidacao | `SKILL.md` invariante 10 e `references/audit-invariants.md` 10 | mudanca de identidade, contrato, risco ou ambiente | novo contexto e nova auditoria |
| Invariante 11, GitHub somente leitura | `SKILL.md` invariante 11 e `references/audit-invariants.md` 11 | qualquer chamada GitHub | nenhum disparo, rerun, cancelamento ou aprovacao |
| Invariante 12, sem workflow novo | `SKILL.md` invariante 12 e `references/audit-invariants.md` 12 | lacuna de evidencia | `Nao verificavel` ou `audit-runtime-limitation` |
| Invariante 13, metadata remota | `SKILL.md` invariante 13 e `references/audit-invariants.md` 13 | identidade e CI | `test_gate_preflight_contract.py` para `preferir metadata remota` |
| Invariante 14, `declared/reached/passed` | `SKILL.md` invariante 14 e `references/audit-invariants.md` 14 | suite executada | `test_gate_preflight_contract.py` para `declared/reached/passed` |
| Invariante 15, `audit_escape` | `SKILL.md` invariante 15 e `references/audit-invariants.md` 15 | finding contra aprovacao interna | `remediation_mode` por finding |
| Invariante 16, `audit-remediation.json` | `SKILL.md` invariante 16 e `references/audit-invariants.md` 16 | reauditoria | ledger 1:1 |
| Invariante 16.1, `rejection_id` | `SKILL.md` invariante 16.1 e `references/audit-invariants.md` 16.1 | nova `REPROVADA` independente | `scripts/new_rejection_id.py` |
| Invariante 16.2, `failed_gate` | `SKILL.md` invariante 16.2 e `references/audit-invariants.md` 16.2 | gate deterministico vermelho | comando, exit code e `evidence_sha256` |
| Invariante 17, `evidence_profile` | `SKILL.md` invariante 17 e `references/audit-invariants.md` 17 | auditoria ampla | `test_evidence_profile_preflight.py` |
| Invariante 18, colheita apos blocker | `SKILL.md` invariante 18 e `references/audit-invariants.md` 18 | primeiro blocker | `references/blocker-harvest.md` |
| Invariante 19, familias canonicas | `SKILL.md` invariante 19 e `references/audit-invariants.md` 19 | referencias persistidas e datas | controles `reference-liveness` e `temporal-destination` |
| Invariante 20, recursos da Skill | `SKILL.md` invariante 20 e `references/audit-invariants.md` 20 | qualquer `scripts/...` | `test_runtime_resource_resolution_contract.py` |
| Invariante 21, resource URI | `SKILL.md` invariante 21 e `references/audit-invariants.md` 21 | Skill exposta por URI | materializacao em diretorio efemero |
| Invariante 21.1, bundle CI | `SKILL.md` invariante 21.1 e `references/audit-invariants.md` 21.1 | DNS/egress indisponivel | `scripts/restore_ci_git_bundle.py` |
| Invariante 22, limitacao de runtime | `SKILL.md` invariante 22 e `references/audit-invariants.md` 22 | recurso interno indisponivel | `INCONCLUSIVA` com `findings=[]` |
| Invariante 23, sem escrita remota | `SKILL.md` invariante 23 e `references/audit-invariants.md` 23 | qualquer parecer | ausencia de escrita em issue, PR ou comentario |

## Matriz 1 para 1 das demais secoes

| Fonte anterior | Destino novo | Gatilho | Controle discriminante |
| --- | --- | --- | --- |
| Objetivo, Validade e Origem da entrega | `SKILL.md` | sempre | testes de contrato do repositorio |
| Padrao obrigatorio da resposta | `SKILL.md` | emissao do parecer | `test_report_order_contract.py` |
| Carregamento progressivo | `SKILL.md` com as quatro referencias novas | abertura | validador de alcance do repositorio de skills |
| Fechamento de achados anteriores | `SKILL.md` | findings anteriores | `references/finding-disposition-contract.md` |
| Etapas 1 a 7 do fluxo | `SKILL.md` e `references/stage-context.md` matriz por etapa | cada etapa | validador de alcance do repositorio e testes de contrato |
| Pacote neutro e escapes | `SKILL.md` | pacote independente ou escape | `references/audit-escape-feedback.md` |
| Limitacoes | `SKILL.md` | prova impossivel | invariante 22 |
| Versao contratual e portao de release | `SKILL.md` | resultado final | `contracts/version.json` |
| Contexto derivado por etapa | `references/stage-context.md` | retomada | `status` `READY`, `BLOCK` ou `UNKNOWN` |

## Como usar a matriz

Para cada linha, confirmar tres coisas: o destino existe e e alcancavel a partir do `SKILL.md`; o gatilho da linha realmente seleciona o destino na etapa; e o controle discriminante falha quando a obrigacao e removida.

O controle discriminante deve ser positivo e negativo: um caso que passa quando a obrigacao esta presente e outro que falha quando ela e removida ou invertida. Comparacao textual entre versoes nao substitui o controle, porque texto presente nao prova comportamento.

## Falha de instrucao

Quando uma obrigacao nao e cumprida, classificar a falha antes de remediar:

- `formato`: a instrucao existe, mas o destino nao e selecionado no momento certo (gatilho ausente, referencia nao carregada, contexto derivado `UNKNOWN`, resumo sem ponteiro para o protocolo). Remediacao: corrigir o gatilho, o carregamento progressivo ou a derivacao do contexto.
- `disciplina`: a instrucao e lida e mesmo assim o passo nao e executado (preflight pulado, evidencia nao coletada, `blocker-bounded` ignorado, colheita encerrada no primeiro blocker). Remediacao: reforcar o gate, o validador ou o controle adversarial que falha.
- `seguranca`: a instrucao protege um efeito externo (merge, fechamento, publicacao, dados, segredos, escrita em issue ou PR) e foi contornada. Remediacao: bloqueio imediato, fechamento do escape e promocao sistemica.

| Falha observada | Classe | Motivo |
| --- | --- | --- |
| parecer emitido sem classificar `audit_transport` | `disciplina` | o gate de precedencia foi lido e pulado |
| referencia movida e nunca carregada na etapa | `formato` | o gatilho ou o ponteiro do resumo falhou |
| resumo da etapa 0 sem o protocolo completo | `formato` | o destino existe, mas nao e selecionado |
| `INCONCLUSIVA` por DNS sem tentar bundle CI | `disciplina` | a ordem do protocolo foi ignorada |
| escrita em issue, PR ou comentario | `seguranca` | efeito externo sem autorizacao |
| aprovacao operacional em `controller-adversarial` | `seguranca` | independencia inexistente declarada |

Classificar como `formato` o que e `disciplina` produz handoff verde com comportamento ausente; classificar como `disciplina` o que e `seguranca` deixa efeito externo sem autorizacao. A classificacao vai para `audit-escape-closure.json` junto com o `escape_class` correspondente.

## Sem novo ledger

A matriz e documentacao de rastreabilidade. Ela nao cria artefato, estado paralelo, contador, fila ou segundo controlador. As evidencias continuam nos artefatos canonicos do parecer, e a validacao continua nos validadores ja existentes.
