# Contexto operacional derivado por etapa

## Quando ler este arquivo

Carregar em toda retomada, antes de decidir a proxima acao: abertura da invocacao, retorno de `corrigir-ci`, retorno de auditoria, retomada apos interrupcao ou qualquer mudanca de identidade, plano ou politica. Tambem na emissao do resultado final.

## Indice

- [Principios](#principios)
- [Formato do contexto derivado](#formato-do-contexto-derivado)
- [Derivacao](#derivacao)
- [Matriz por etapa](#matriz-por-etapa)
- [Retomada e divergencia](#retomada-e-divergencia)
- [Emissao do resultado](#emissao-do-resultado)

## Principios

O contexto de etapa e uma **vista derivada**, nunca uma nova fonte de autoridade e nunca um segundo ledger. Ele resume, para a etapa corrente, o que ja existe em `controller-context.json`, `execution-plan.json`, `requirement-closure.json`, `artifact_reuse`, no contrato canonico e na identidade remota. A vista orienta a proxima acao; nao concede autoridade, nao dispensa fonte obrigatoria e nao substitui os gates.

A derivacao e deterministica e idempotente: os mesmos insumos produzem o mesmo contexto, sem IA, sem julgamento subjetivo e sem chamada externa. Timestamps, telemetria e ordem de mensagens nao alteram o contexto; apenas identidade, fingerprints de fonte, plano, politica, versao de contrato e checkpoints o fazem.

Se a fonte obrigatoria da etapa nao existir, o contexto e `UNKNOWN`; se existir e contradizer o plano ou a identidade, o contexto e `BLOCK`. Em ambos os casos a etapa nao avanca.

## Formato do contexto derivado

```json
{
  "stage": "gate-final",
  "phase": "final-gate",
  "controller_cycle": 3,
  "identity": {
    "repository": "owner/name",
    "issue_number": 246,
    "pull_request_number": 301,
    "branch": "feat/246-compact-control-planes",
    "base_ref": "develop",
    "material_head_sha": "0000000",
    "work_item_start_sha": "1111111"
  },
  "fingerprints": {"plan": "sha256:...", "closure": "sha256:...", "policy": "sha256:..."},
  "policy": {"evidence_profile": "standard", "ci_mode": "delivery-snapshot", "audit_transport": "certified-handoff"},
  "contract_version": "2026-08-20.3",
  "checkpoint": {"last_terminal_stage": "domain-validation", "freeze_sha": null, "material_dirty_since_freeze": false},
  "required_sources": ["execution-plan.json", "requirement-closure.json", "risk-saturation.json"],
  "gates": ["final-gate", "internal-adversarial-gate"],
  "write_owner": "entregar-issue",
  "action": "run-final-gate",
  "status": "READY",
  "reason": "plan-and-identity-consistent",
  "next_action": "scripts/run_attested_gate.py"
}
```

Campos obrigatorios: `stage`, `phase`, `identity`, `fingerprints`, `policy`, `contract_version`, `checkpoint`, `required_sources`, `gates`, `write_owner`, `action`, `status`, `reason` e `next_action`.

`status` aceita exatamente `READY`, `BLOCK` ou `UNKNOWN`. `READY` autoriza executar `action`; `BLOCK` exige corrigir a divergencia listada em `reason`; `UNKNOWN` exige obter a fonte faltante ou registrar impedimento real. `next_action` nunca pode contradizer `status`.

O contexto nao armazena resultado de gate, findings, decisoes de auditoria ou estado de remediacao: esses continuam nos artefatos canonicos de `references/composition-contract.md`.

## Derivacao

Executar `scripts/stage_runtime.py derive-context --controller-context <controller-context.json> --plan <execution-plan.json> --out <stage-context.json>` com as fontes opcionais da etapa (`--closure`, `--saturation`, `--handoff`). O script:

1. resolve a etapa a partir do checkpoint, do `next_phase` do envelope recebido ou do evento declarado;
2. compara identidade (`repository`, `issue_number`, `pull_request_number`, `branch`, `base_ref`, `material_head_sha`) com a registrada no contexto do controlador;
3. compara fingerprints de plano, fechamento e politica com os artefatos correntes;
4. confere `contract_version` contra `contracts/version.json`;
5. lista as fontes obrigatorias e os gates da etapa a partir da matriz abaixo;
6. emite `status`, `reason` e `next_action`.

Nenhuma etapa pode ser iniciada sem contexto `READY` para a identidade corrente. Uma mudanca de identidade material (novo commit, nova PR, novo base) invalida o contexto anterior e exige nova derivacao, mesmo que a etapa seja a mesma.

## Matriz por etapa

| Etapa | Gatilho | Fontes obrigatorias | Gates | Ownership | Acao | Bloqueio |
| --- | --- | --- | --- | --- | --- | --- |
| 0 preflight | abertura da invocacao | identidade resolvida, `runtime_resource_preflight.py`, `artifact_reuse` | `runtime-resource-preflight` | `entregar-issue` | classificar capacidade e preflight por etapa | script ausente, alvo ambiguo, `reuse_allowed=false` sem reconstrucao |
| 1 readiness | contrato ainda sem closure | issue, docs, `specification-snapshot.json` | `requirement-closure`, `attack-matrix` | `entregar-issue` (+ `revisar-issue` se decisao material faltar) | derivar requisitos, gatilhos e matriz | candidato canonico omitido, decisao material aberta |
| 2 plano | closure/materialidade mudou | contexto, closure, caminhos, plano anterior | `plan-fingerprint` | `entregar-issue` | calcular plano uma vez e derivar contexto | fingerprint divergente, `write_owner` duplicado |
| 3 implementacao | work item executavel | plano, matriz, `implementation-workflow.md` | `design-interface:guidance` | `entregar-issue` (+ `design-interface`) | editar o menor conjunto coeso e fechar controles | requisito sem controle discriminante |
| 4 higiene | implementacao funcional pronta | plano, diff, `hygiene.md` | `codebase-grounding`, `code-growth` | `entregar-issue` | safe-fix limitado ao diff | gate diferente de `READY` |
| 5 especialidades | impacto visual, conversacional ou documental | plano, fingerprints de pedido | `design-interface:internal-verification` | skill condicional convocada | executar e canonicalizar pedido | pedido nao canonicalizado ou fingerprint divergente |
| 6 gate final | implementacao e higiene concluidas | closure, matriz, saturacao, controles herdados | `final-gate`, `internal-adversarial-gate` | `entregar-issue` | gate agregado, validadores e freeze | gate falho, evidencia stale, PR `dirty` |
| 7 remediacao | finding, CI vermelha ou audit escape | `remediation-loop.md`, closures anteriores | `audit-escape-closure`, `inherited-controls` | `entregar-issue` | fechar a classe do escape e refazer o gate | classe aberta, `rejection_id` sem learning closure |
| 8 remoto/handoff | material head congelado | `remote-ci-handoff.md`, identidade remota | `remote-gate`, `terminal-handoff` | `entregar-issue` (+ `corrigir-ci` ate CI terminal) | publicar, observar CI, resolver `audit_transport` | CI nao terminal, barreira pos-escrita falha |

## Retomada e divergencia

Retomar sempre pela etapa indicada em `checkpoint.last_terminal_stage` mais o evento corrente, nunca pela primeira etapa. Divergencia entre contexto derivado e artefato canonico e `BLOCK`: reclassificar identidade e fingerprints, reconstruir apenas os artefatos afetados e derivar novamente.

`corrigir-ci` em modo delegado nao cria contexto de etapa proprio: ela consome o envelope e devolve o envelope v2, e a derivacao acontece em `finalize-after-ci`. Skills condicionais recebem o pedido canonicalizado e nao derivam contexto de etapa.

## Emissao do resultado

Antes do resultado terminal, executar `scripts/stage_runtime.py emit-result --controller-context <controller-context.json> --plan <execution-plan.json> --out <delivery-result.json>` para produzir a vista compacta com estado (`aprovado-operacionalmente-sem-ressalvas`, `aprovado-internamente-pendente-auditoria-independente` ou `bloqueado-por-impedimento-real`), requisitos fechados/abertos, arquivos, comandos, evidencias, findings agrupados, SHA congelado, estado remoto e proximo gate real.

O resultado derivado e um resumo: `Libera auditoria: NAO` prevalece sempre que `status != READY` ou qualquer gate terminal nao estiver favoravel, mesmo que a narrativa indique conclusao.
