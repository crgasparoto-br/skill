# Contrato de composicao

## Propriedade

`entregar-issue` possui identidade, ciclo, plano, estado, work items, implementacao, higiene, gates, freeze, publicacao e decisao. Nenhuma Skill composta pode recriar esses artefatos ou encerrar a entrega.

## Skills externas permitidas

- `revisar-issue`: somente para lacuna material de readiness;
- `documentacao-repositorio`: somente para impacto documental amplo;
- `design-interface`: somente para recorte visual material;
- `fluxos-conversacionais`: somente para continuidade assincrona material;
- `auditar-issue`: verificacao somente leitura; independente apenas em contexto separado.
- `corrigir-ci`: owner temporario **somente da CI material** durante a fase remota do ciclo principal. `entregar-issue` permanece o controlador de nivel superior, faz no maximo o snapshot inicial e delega observacao/remediacao quando o run nao estiver terminal verde. Em modo delegado, `corrigir-ci` nunca invoca `entregar-issue`, nunca edita `.audit/entregar-issue/*` e nunca decide handoff; ao fechar CI material devolve um unico envelope `next_phase=finalize-after-ci` ao controlador ja existente.

## Envelope

Toda delegacao recebe contrato, requisitos, caminhos, identidade, `input_fingerprint`, write ownership, `mode` e `phase`. Toda resposta inclui `contract_version`, `input_fingerprint`, `reused`, findings, validacoes, artefatos e caminhos alterados. Para `design-interface` no fluxo padrao, usar `guidance/pre-implementation` e `internal-verification/post-implementation`; nunca condensar as duas fases em uma validacao tardia. Para `corrigir-ci`, usar `mode=ci-remediation-loop`, transferir explicitamente a propriedade antes da primeira reobservacao e nao manter `delivery-snapshot` ativo em paralelo. O retorno fecha a propriedade de CI (`ci_owner_closed=true`) e devolve o fluxo ao mesmo controlador; composicao recursiva e proibida.

## Escrita

Definir um unico `write_owner` por caminho antes da chamada. Skills externas nao podem editar caminhos pertencentes ao nucleo e vice-versa. Quando a especialidade apenas verifica, usar modo somente leitura.

## Reuso

Para `reuse-candidate`, conferir fonte, hash, fingerprint, identidade, schema e artefato. Antes de herdar o recorte de um plano anterior, o runtime recalcula o `plan_fingerprint` sobre todo o payload estável (exclui apenas o próprio fingerprint e `generated_at`); divergência recusa o plano local, sem provar autenticidade ou execução. Falha na verificação de estágio converte a ação em `run`. O contrato e a prontidão vinculam o JSON canônico dos requisitos estruturados aceitos, sem mudar IDs; ordem dos registros e duplicação literal não alteram esse vínculo. Alterar conteúdo reabre o contrato e descendentes, mesmo com IDs e demais fontes iguais. Referências string mantêm a semântica anterior.

## Compatibilidade

Skills legadas nao participam do fluxo. O modo antigo e aceito apenas como alias de entrada; novos artefatos usam `delivery-single-invocation` e `return_control_to=entregar-issue`.


## Drift de identidade apos freeze

Qualquer Skill externa que publique um novo commit apos o freeze invalida as evidencias exact-head. Em `certified-handoff`, a unica excecao e o `result-only-child` produzido pelo proprio `entregar-issue`, filho direto do material head e restrito a `certificate_commit_policy.allowed_paths`. Em `native-github-audit`, nao existe filho de resultados; qualquer novo commit exige revalidacao do material head. O retorno ao controlador deve ocorrer antes de nova auditoria independente.

Para `corrigir-ci`, o envelope minimo de retorno e:

```json
{
  "schema_version": 2,
  "contract_version": "2026-08-20.3",
  "return_control_to": "entregar-issue",
  "next_phase": "finalize-after-ci",
  "ci_owner_closed": true,
  "reason": "post-ci-refreeze",
  "previous_frozen_sha": "<sha anterior>",
  "material_head_sha": "<sha verde atual>",
  "ci_state": "green",
  "recovery_hint": {"changed_files": [], "resume_from": "hygiene"}
}
```

`entregar-issue` valida esse envelope com `scripts/finalize_after_ci_checkpoint.py`, compara o delta, invalida somente gates e evidencias dependentes, revalida o novo material head, refaz o freeze quando necessario e resolve `audit_transport`. Em `certified-handoff`, gera novo `handoff-ready.json` e publica novo result-only child; em `native-github-audit`, nao publica `.audit` e fecha por evidencia remota exact-head. A mudanca ser apenas formatacao ou arquivo colateral fora da allowlist de resultados nao permite reutilizar certificado do material head anterior.

## Gatilhos e invariantes do control plane

**Autoridade e invariantes**

1. Possuir com exclusividade identidade, `controller_cycle`, plano, estado, work items, freeze, findings globais e decisao.
2. Calcular o plano uma vez por conjunto de inputs materiais; o `produced_diff` nao reabre a propria implementacao. Reabrir apenas por novo `work_item_fingerprint` ou mudanca material de fonte, contrato ou identidade.
3. Definir um unico `write_owner` por caminho. Skills condicionais nao recriam plano/estado nem disputam arquivos com o nucleo.
4. Nao enfraquecer requisito, risco, gate, severidade ou cobertura para concluir; requisitos estruturais sao de primeira classe.

**Plano unico**

Executar `scripts/plan_execution.py` uma vez com contexto, requisitos, caminhos, plano anterior e work items; o formato do plano e `schemas/execution-plan.schema.json`.

O plano deve:

- separar fingerprints de fontes, baseline, workflows, politica, permissoes e identidade;
- detectar impacto visual a partir do contrato **e** dos caminhos planejados, sem depender do diff ja produzido; qualquer nova pagina/tela/rota navegavel ou arquivo de UI planejado cria duas chamadas de `design-interface`: `guidance` em `pre-implementation` e `internal-verification` em `post-implementation`;
- manter `implementation_scope` separado de `produced_diff`;
- atribuir `write_owner` unico por caminho;
- produzir `run`, `reuse-candidate`, `not-applicable` ou `conditional` para especialidades;
- incluir `work_item_fingerprint` em toda remediacao;
- ignorar timestamps e telemetria para invalidacao.

O diff da propria implementacao atualiza evidencia e gates descendentes, mas nao transforma automaticamente a implementacao em `run` novamente.
