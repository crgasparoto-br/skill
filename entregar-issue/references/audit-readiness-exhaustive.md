# Completude da entrega antes de auditoria independente

## Quando ler este arquivo

Ler quando o SKILL.md exige o procedimento, antes da fase correspondente.

## Índice

- [Objetivo](#objetivo)
- [Protocolo de entrega](#protocolo-de-entrega)
- [Resultado esperado](#resultado-esperado)
- [Procedimento por fase](#procedimento-por-fase)
- [Gatilhos e invariantes do control plane](#gatilhos-e-invariantes-do-control-plane)

## Objetivo

Reduzir a repeticao de ciclos em que cada auditoria encontra apenas alguns blockers.
Reconciliar antes do freeze todos os achados anteriores, requisitos canonicos,
riscos derivados e familias materiais, sem fingir que a implementacao e auditora
independente de si propria.

## Protocolo de entrega

1. Congelar issue, requisitos atomicos, changed paths planejados, SHA base e
   lista autenticada de todos os findings e recomendacoes acionaveis de
   comentarios/reviews anteriores (nao apenas da ultima auditoria).
2. Reconciliar requisitos e superficies de requirement-closure.json,
   requirement-attack-matrix.json, risk-saturation.json, diff e consumidores
   efetivos. Recomputar aplicabilidade e buscar superficies omitidas ou nao
   declaradas. Nao reduzir risco por silencio na matriz ou remocao de uma flag.
3. Fechar em ledger 1:1 todos os findings anteriores no material head; executar
   os testes adversariais do caso literal e dos casos irmaos impactados.
   Dar especial atencao a escapes de regra, alteracao de escopo e falsos positivos.
4. Depois de qualquer primeiro blocker, continuar todos os controles baratos
   das outras familias de risco; agrupar por causa raiz sem teto de achados.
   Uma falha nao transforma os demais testes baratos em desnecessarios.
5. Exigir provas brutas (comando, saida/efeito, SHA, hashes, ambiente, resultado),
   e distinguir declarado, executado e aprovado. Nao forjar evidencia
   apenas preenchendo expected/observed/status no JSON do produtor.
6. Executar os validadores preexistentes de fechamento, matriz, saturacao,
   baseline e gates obrigatorios sobre o HEAD; nenhum deles pode ser ignorado
   por CI de outro projeto ou por um teste isolado. Recongelar apos escrita.
7. Entregar ao auditor em contexto separado os paths e SHAs como indice.
   O auditor deve fazer uma descoberta propria e executar o portao de
   completude da Skill auditar-issue, disponibilizado apenas no pacote do
   auditor independente. Nao afirmar independencia do implementador.

## Resultado esperado

Entrega pronta significa que todo requisito e superficie aplicavel conhecido
foi submetido a um controle ou possui razao comprovavel de inaplicabilidade;
todos os findings historicos sao explicitamente fechados ou abertos; e nao
restou teste barato para a auditoria seguinte descobrir pela primeira vez.
Auditoria independente continua necessaria e pode encontrar defeitos novos;
essa expectativa nao substitui sua capacidade de refutar o candidato.

## Procedimento por fase

**Gate final e freeze**

3. Exigir, quando houver impacto visual material, resultado valido de `design-interface` em `internal-verification` para o SHA/diff corrente; guidance pre-implementacao sozinho nao fecha o dominio visual. Executar o estagio `internal-adversarial-gate` proporcional ao risco e controles especializados aplicaveis. Para requisitos estruturais/canonicos, executar `CANON-DIVERGENCE-001` quando houver caminho especializado e canonico e `REL-SEM-001` quando houver dimensao semantica repetida em registros ligados; para qualquer semantica temporal de calculo ou destino, aplicar `references/temporal-consistency-gate.md`; para reporting retido, validar no SHA final o `coverage_contract`, um controle dedicado por tier usado e a igualdade entre borda normalizada de purge, query e payload de cobertura; para referencias entre etapas, aplicar `references/reference-liveness-gate.md`; para evidencia/revisao/aprovacao que restrinja efeitos posteriores,
    aplicar `references/evidence-effect-scope-gate.md` e executar `AUTH-EFFECT-SCOPE-001` inclusive em branches de excecao; para latencia/desempenho, reaplicar sobre o SHA final o `performance_contract` e os controles `PERF-STAGE-ATTR-001`, `PERF-CRITICAL-WORK-001` e, quando houver benchmark, `PERF-BENCH-PATH-001`; quando houver comparacao A/A/B, executar `scripts/benchmark_aa_b.py` e os controles `PERF-BENCH-NOISE-001`, `PERF-BENCH-DECISION-001` e `PERF-BENCH-COHORT-001` sobre o plano pre-declarado; validar que nenhuma operacao before-terminal ficou fora de metrica, branch decision ou cobertura/ponte do harness; para remediacao de `audit_escape`, executar todos os controles herdados e casos irmaos de `references/audit-escape-closure.md`.
4. Executar `validate_specification_coverage.py`, `validate_requirement_attack_matrix.py`, `validate_risk_saturation.py --requirement-closure ... --inherited-controls ...` e `validate_inherited_controls.py --requirement-closure ...` sobre o SHA final. `validate_requirement_attack_matrix.py` deve bloquear requisito agregado sem `obligation_control_map` completo, reutilizacao do mesmo controle primario para obrigacoes distintas, controle incompatível com a familia/superficie rederivada da obrigacao e clausula explicita de cobertura de testes sem `test_coverage_contract` completo. `validate_specification_coverage.py` e `validate_handoff_readiness.py` devem reprovar qualquer fechamento terminal `pending`; `validate_inherited_controls.py` e `validate_audit_escape_lineage.py --head-sha <material>` devem reprovar narrativa que apresente SHA ancestral como atual/exact-head.
    Em remediacao apos rejeicao independente, obter do handoff anterior os snapshots de `inherited-controls.json` e `audit-escape-closure.json`; passar `--previous-inherited-controls` ao validador de controles, executar `validate_audit_escape_lineage.py --previous-closure ... --require-previous` e cruzar obrigatoriamente `learning-closure.json` com o ledger via `validate_independent_rejection_closure.py --learning-closure ... --closure ...`. O gate de saturacao deve rederivar familias da especificacao, nao apenas da matriz, e tratar controles herdados ativos como prova de materialidade ate supersessao/aposentadoria validada. `documentation_consistency.status=passed` tambem torna `documentation` material e exige superficie documental atacada. Quando a especificacao ou um controle for quantitativo/exact-SHA, executar tambem `validate_evidence_freshness.py` e passar `evidence-provenance.json` ao validador da matriz.
    Para controles herdados, exigir `subject_sha` atual, `control_type`, `procedure`, `expected`, `observed`, evidencia hasheada e, quando aplicavel, vinculo ao ataque corrente; `observed` nao pode afirmar SHA ancestral como candidato/material/exact-head atual. CI verde ou ausencia de diff nao substituem reexecucao discriminante. A matriz de risco deve explicitar inclusive familias `not-applicable` e, para cada familia aplicavel, todas as superficies materiais com controles correspondentes.

## Gatilhos e invariantes do control plane

**Gate final e freeze**

0. Quando houver PR, reconsultar base/head e executar novamente `references/pr-conflict-resolution.md`. Se a base avancou e criou conflito, resolver primeiro na mesma PR, considerar o head resultante materialmente novo e somente entao iniciar/reiniciar o gate final. Nenhum freeze e valido sobre uma PR `dirty`.
1. Executar uma unica vez o conjunto final exigido pelo perfil com `scripts/run_attested_gate.py`.
2. Exigir working tree limpa, comandos, cwd, SHA, tempos, exit code e hashes.

**Gate final e freeze**

3. Executar `internal-adversarial-gate` e todos os controles especializados aplicaveis no SHA final conforme `references/audit-readiness-exhaustive.md`. Impacto visual exige `internal-verification`; guidance nao fecha. Reaplicar `CANON-DIVERGENCE-001`, `REL-SEM-001`, gates temporal/liveness, `AUTH-EFFECT-SCOPE-001`, `PERF-STAGE-ATTR-001`, `PERF-CRITICAL-WORK-001`, `PERF-BENCH-PATH-001` e A/A/B com `PERF-BENCH-NOISE-001`, `PERF-BENCH-DECISION-001`, `PERF-BENCH-COHORT-001` quando aplicaveis; audit escape reexecuta controles herdados e casos irmaos.
4. Executar integralmente o protocolo de validadores e saturacao de `references/audit-readiness-exhaustive.md` no SHA final: `validate_specification_coverage.py`, `validate_requirement_attack_matrix.py`, `validate_risk_saturation.py`, `validate_inherited_controls.py`, `validate_handoff_readiness.py`, `validate_audit_escape_lineage.py`, `validate_independent_rejection_closure.py`, `validate_evidence_freshness.py` conforme condicoes ali explicitadas; nenhuma closure terminal `pending`, evidencia ancestral como atual ou superficie material sem controle.
   Preservar `obligation_control_map`, `test_coverage_contract`, `documentation_consistency.status=passed`, `evidence-provenance.json`, histórico herdado e flags exatas.

**Gate final e freeze**

   Antes de liberar o handoff publicado, se o `result-only-child` tocar `inherited-controls.json` ou `audit-escape-closure.json`, comparar os artefatos publicados tambem contra as versoes do **material parent**. A comparacao historica externa nao substitui essa prova local de monotonicidade do filho de resultados.
5. Fazer blocker-harvest final barato: varrer todos os requisitos atômicos e familias canonicas ainda sem ataque, mesmo que um blocker anterior ja torne o candidato reprovavel. Quando houver mudanca normativa, executar `DOC-SEMANTIC-DRIFT-001` no SHA final e bloquear se `documentation_consistency` nao tiver termos antigos/novos, busca fora do diff, inventario completo ou se `documentation:canonical-claims` estiver ausente da matriz/saturacao.
6. Congelar o **material head SHA** somente depois de requisitos, documentacao, especialidades, controles de escape, controles herdados, matriz de ataques, saturacao e gates estarem favoraveis. O commit posterior que contenha somente o pacote de handoff autorizado nao muda essa identidade material.
7. Se houver finding, criar work items agrupados por causa e invalidar apenas descendentes afetados.
8. Antes do freeze, rejeitar toda evidencia `quantitative` cujo `subject_sha` seja diferente do material head final. Nao aceitar equivalencia estrutural do delta como substituto de reexecucao da medicao.

