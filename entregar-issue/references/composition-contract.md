# Contrato de composicao

## Propriedade

`entregar-issue` possui identidade, ciclo, plano, estado, work items, implementacao, higiene, gates, freeze, publicacao e decisao. Nenhuma Skill composta pode recriar esses artefatos ou encerrar a entrega.

## Artefatos de estado

Em `certified-handoff`, o controlador mantem em `.audit/entregar-issue/` os artefatos abaixo. `risk-profile.json` e `applicability-ledger.json` foram aposentados como arquivos separados: o perfil de risco vive em `risk-saturation.json` (familias `applicable`) e `requirement-attack-matrix.json` (`risk_families` por requisito); a aplicabilidade por obrigacao continua em `requirement-closure.json` (`applicability_reason` nas secoes terminais). Essa e a unica mudanca de localizacao registrada nesta matriz. `evidence-provenance.json` e `learning-closure.json` so existem quando ha evidencia quantitativa ou rejeicao independente.

| Artefato | Conteudo e autoridade | Quando |
| --- | --- | --- |
| `controller-context.json` | identidade, fontes, plano, politica e checkpoint | abertura e retomada |
| `source-manifest.json` | fontes lidas, digests e fingerprints | abertura e refresh |
| `specification-snapshot.json` | requisitos, premissas e decisoes | etapa 1 |
| `requirement-closure.json` | fechamento por obrigacao e justificativas de aplicabilidade | etapas 2 a 8 |
| `execution-plan.json` | work items, gates e dependencias | etapa 2 |
| `documentation-impact.json` | impacto documental e cobertura | etapa 5 |
| `requirement-attack-matrix.json` | ataque adversarial por requisito | etapa 3 |
| `evidence-provenance.json` | prova quantitativa exact-SHA | quando aplicavel |
| `risk-saturation.json` | familias de risco e saturacao | etapa 6 |
| `inherited-controls.json` | controles herdados e justificativa | etapa 6 |
| `audit-escape-pattern-catalog.json` | catalogo de escapes e classes | etapa 7 |
| `learning-closure.json` | aprendizado de rejeicao independente | quando aplicavel |
| `handoff-ready.json` | freeze, certificado e destino do handoff | etapa 8 |

Atestacoes, freeze, historico e handoff seguem os contratos canonicos e o transporte `plain-json` ou `base64-shards-v1`. Em `native-github-audit`, o estado equivalente fica no runtime/workspace efemero e nas evidencias GitHub-native; nenhum desses arquivos e publicado no repositorio.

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

Para `reuse-candidate`, conferir fonte, hash, fingerprint, identidade, schema e artefato. Falha em qualquer verificacao converte a acao em `run`.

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
