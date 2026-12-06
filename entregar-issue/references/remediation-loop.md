# Loop de remediacao

## Quando ler este arquivo

Carregar na etapa `7. Remediacao eficiente`, sempre que houver finding de auditoria, CI vermelha, gate deterministico falho, audit escape ou retorno de `corrigir-ci`. Define como consumir findings, fechar a classe do escape e provar que o novo material pode ser reenviado.

## Consumo de findings

Agrupar findings relacionados pela mesma causa raiz.

Quando a entrada vier de auditoria estruturada imediatamente anterior, validar a identidade uma vez e converter findings com ID, severidade, causa e remediacao em work items sem redescobrir requisitos nao afetados. Preservar tambem `reason`, `recovery_scope`, `requires_refreeze`, `material_head_sha`/`certified_material_head_sha` e `current_head_sha` informados pela auditoria.

Antes de qualquer fast path de handoff, executar `scripts/classify_handoff_recovery.py` com leitura remota fresca; `post-write-refreeze`/`requires_refreeze=true` e um piso que nao pode ser rebaixado por `handoff-stale` ou pela ausencia de finding funcional.

## Disciplina de ciclo

- executar todos os checks baratos que possam revelar erros irmaos antes de iniciar nova edicao;
- nao repetir comando ou mudanca sem nova hipotese, input alterado ou evidencia adicional;
- incrementar ciclo somente depois de verificacao que exija nova implementacao;
- se o mesmo fingerprint reaparecer, parar tentativa cega e executar causa raiz.

## Gate final deterministico

Antes de parecer interno favoravel, repetir o gate final completo no SHA final. Para `failed_gate.deterministic=true`, executar o **mesmo comando** de `failed_gate.command`, sem substituir por teste ou lint parcial. Registrar replay, SHA, exit code zero e evidencia real em `audit-remediation.json`; seu validador deve passar antes do handoff.

Se o gate consumir a propria certificacao, aplicar `references/certificate-postconditions.md`: preparacao nao publicavel, replay factual e fechamento final estrito; nos demais casos, replay antes do freeze.

Quando checkout local executavel estiver disponivel, alinhar o gate final deterministico com a sequencia dos checks obrigatorios do workflow corrente para os arquivos/superficies afetados (por exemplo formatacao -> lint -> typecheck -> testes -> build quando declarados). Um passo anterior vermelho significa que passos posteriores estao `not-reached`, nunca verdes por inferencia. Em `connector-only`, nao inventar paridade local: exigir evidencia remota existente para o gate especifico antes de marcar o finding como fixed.

## Audit escape

Se uma auditoria independente encontrou finding bloqueante em candidato antes aprovado internamente, classificar primeiro `targeted-remediation|systemic-remediation`.

- `targeted-remediation`: fechar exatamente o caso literal e superficies diretamente impactadas.
- `systemic-remediation`: fechar a **classe do escape** com casos irmaos, teste preventivo, controle adversarial reutilizavel e fortalecimento de prevencao + deteccao.

Nao promover um defeito local a sistemico apenas porque houve audit escape.

Produzir `audit-escape-closure.json` cumulativo para cada escape e exigir `status=passed` mais `required_attack_dimensions` cobertas no novo SHA; preservar todos os `escape_id` do fechamento anterior e bloquear qualquer remocao silenciosa; incorporar cada `escape_class`, suas superficies/dimensoes obrigatorias em `audit-escape-pattern-catalog.json` e seus controles em `inherited-controls.json` antes de novo freeze/handoff. O procedimento detalhado esta em `references/audit-escape-closure.md`.

## Controles herdados

Reexecutar cumulativamente no novo SHA todos os controles herdados ainda aplicaveis de auditorias anteriores, nao apenas os findings da ultima auditoria. Um controle nao pode ser aposentado como `not-applicable` enquanto a `requirement-closure` canonica ainda exigir sua `risk_family`/superficie; nesse caso somente `superseded` por controle ativo equivalente pode remover o ID anterior.

Comparar obrigatoriamente com o `inherited-controls.json` do handoff anterior: cada ID anterior deve continuar ativo ou receber em `retired_controls` uma disposicao explicita `superseded|not-applicable` com evidencia exact-head; `superseded` exige substituto ativo. Preservar tambem todos os `source_audits`. Registrar `subject_sha`, procedimento, esperado, observado e hash da evidencia; nao promover controle por inferencia de CI/diff. Ver `references/cumulative-audit-controls.md`.

## Learning closure

Para toda **nova** rejeicao independente, consumir o `rejection_id` emitido pela auditoria e produzir `learning-closure.json` com `source_event.kind=independent-rejection` e o mesmo `source_event.rejection_id`; anexar a rejeicao ao fechamento aplicavel.

Quando uma reauditoria declarar `same-finding-still-open` e reutilizar explicitamente o `rejection_id` anterior, tratar como continuacao do mesmo evento: atualizar a remediacao existente sem criar novo learning event, novo escape ou controle herdado duplicado. Nunca inventar ou rederivar identificador para fazer o handoff passar.

Classificar `implementation-only` ou `systemic-escape`; somente o sistemico exige promocao generica com casos de transferencia e mudancas permanentes de prevencao/deteccao, conforme `references/learning-generalization.md`.

## Genericidade da Skill

Quando houver alteracao permanente de Skill, executar `scripts/validate_skill_genericity.py --skill-root .`; teste numerado por issue, regra historica derivada de issue, caminho absoluto de host, identificador concreto em prosa ou host externo concreto bloqueiam o ciclo. Identificador dentro de trecho ou bloco de codigo e exemplo delimitado, nao prosa normativa, e dominio reservado de exemplo e o mecanismo correto para host ilustrativo.

## Reenvio e medicao

Depois da remediacao, repetir a saturacao completa das familias afetadas e a colheita barata de blockers antes de consumir outra auditoria independente; **nao reenviar para nova auditoria** enquanto a classe de escape ou qualquer blocker aplicavel permanecer aberto.

Para escape `documentation-claim-drift`, a classe so fecha depois de `DOC-SEMANTIC-DRIFT-001` encontrar e reconciliar alegacoes antigas em pelo menos duas superficies documentais sinteticas/transferiveis, sem depender do caso original. Fingerprints iguais sem nova evidencia exigem causa raiz, nao nova tentativa cega.

Se a remediacao criar novo material head depois de uma medicao quantitativa, marcar a medicao stale e reexecutar o protocolo no novo SHA antes do refreeze; nao reancorar o resultado antigo apenas alterando `head_sha` na matriz.
