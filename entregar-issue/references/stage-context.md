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

O contexto de etapa e uma **vista derivada**, nunca uma nova fonte de autoridade e nunca um segundo ledger. Ele resume, para a etapa corrente, o que ja existe em `controller-context.json`, `execution-plan.json`, `requirement-closure.json`, `artifact_reuse`, no contrato canonico, no preflight de capacidades e na identidade remota. A vista orienta a proxima acao; nao concede autoridade, nao dispensa fonte obrigatoria e nao substitui os gates.

A derivacao e deterministica e idempotente: os mesmos insumos produzem o mesmo contexto, sem IA, sem julgamento subjetivo e sem chamada externa. Timestamps, telemetria e ordem de mensagens nao alteram o contexto; apenas identidade, fingerprints de fonte, plano, politica, versao de contrato, checkpoints e preflight o fazem.

Se a fonte obrigatoria da etapa nao existir, o contexto e `UNKNOWN`; se existir e contradizer o plano, a identidade ou o fingerprint registrado, o contexto e `BLOCK`. Em ambos os casos a etapa nao avanca. Capacidade obrigatoria sem preflight observado tambem e `UNKNOWN`.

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
  "fingerprints": {"plan": "sha256:...", "closure": "sha256:...", "policy": "sha256:...", "sources": "sha256:..."},
  "policy": {"evidence_profile": "standard", "ci_mode": "delivery-snapshot", "audit_transport": "certified-handoff"},
  "contract_version": "2026-08-20.3",
  "checkpoint": {"last_terminal_stage": "domain-validation", "freeze_sha": null, "material_dirty_since_freeze": false},
  "required_sources": ["execution-plan.json", "requirement-closure.json", "risk-saturation.json"],
  "requirements": {"applicable": [{"id": "R-246-01", "status": "passed"}], "open": 0, "blocked": 0},
  "capabilities": {"status": "READY", "source": "preflight", "required": ["evidence-execution"], "results": [{"capability": "evidence-execution", "state": "PASS", "evidence": "exit 0", "impact": "observed", "fallback": null}]},
  "gates": ["final-gate", "internal-adversarial-gate"],
  "missing_plan_gates": [],
  "write_owner": "entregar-issue",
  "action": "run-final-gate",
  "status": "READY",
  "reason": "plan-identity-and-contract-consistent",
  "next_action": "scripts/run_attested_gate.py"
}
```

Campos obrigatorios: `stage`, `phase`, `identity`, `fingerprints`, `policy`, `contract_version`, `checkpoint`, `required_sources`, `requirements`, `capabilities`, `gates`, `write_owner`, `action`, `status`, `reason` e `next_action`.

`status` aceita exatamente `READY`, `BLOCK` ou `UNKNOWN`. `READY` autoriza executar `action`; `BLOCK` exige corrigir a divergencia listada em `reason`; `UNKNOWN` exige obter a fonte faltante, observar a capacidade ou registrar impedimento real. `next_action` nunca pode contradizer `status`.

O contexto nao armazena resultado de gate, findings, decisoes de auditoria ou estado de remediacao: esses continuam nos artefatos canonicos de `references/composition-contract.md`.

## Derivacao

Executar `scripts/stage_runtime.py derive-context --controller-context <controller-context.json> --plan <execution-plan.json> --capability-preflight <capability-preflight.json> --preflight-adapter <adaptador-classificado> --out <stage-context.json>` com as fontes opcionais da etapa (`--closure`, `--saturation`, `--handoff`). O script:

1. resolve a etapa pelo argumento, pelo `next_stage` do envelope ou pelo `checkpoint.last_terminal_stage`, nunca pela primeira etapa;
2. recusa `schema_version` de entrada fora do conjunto suportado (`controller-context` 1; `execution-plan` 1 e 2) e exige que a fase da etapa conste em `execution_order` quando o plano v2 a declara;
3. compara identidade (`repository`, `issue_number`, `pull_request_number`, `branch`, `base_ref`, `material_head_sha`) entre contexto e plano e exige identidade material presente;
4. recalcula o fingerprint do plano e compara com o `plan_fingerprint` declarado, com os fingerprints de plano, fechamento e fontes registrados no contexto, e com a politica e o `write_owner`;
5. confere `contract_version` contra `contracts/version.json`;
6. lista fontes obrigatorias, requisitos aplicaveis e gates da etapa, somando os `required_gates` do plano em `gates` e registrando em `missing_plan_gates` o que a matriz ainda nao cobre;
7. valida `work_item_details` estruturados (`requirement`, `acceptance`, `owner`, `scope`; `components`, `commands`, `expected` e `exit_condition` nao podem ser vazios quando declarados) e rejeita com `BLOCK` lacuna (`work-item-gap`), dependencia nao resolvida (`dependency-unresolved`) e interface contraditoria (`interface-contradiction`);
8. incorpora o preflight de capacidades e emite `status`, `reason` e `next_action`.

`scripts/controller_cli.py init-context` e `refresh-context` registram `checkpoint` (`last_terminal_stage`, `freeze_sha`, `material_dirty_since_freeze`) no `controller-context.json`, de modo que a retomada use estado autenticavel e nao reconstrucao por memoria.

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
| 8 remoto/handoff | material head congelado e checkpoint terminal `gate-final`/`remediation` | `remote-ci-handoff.md`, identidade remota | `remote-gate`, `terminal-handoff` | `entregar-issue` (+ `corrigir-ci` ate CI terminal) | publicar, observar CI, resolver `audit_transport` | CI nao terminal, barreira pos-escrita falha |

As capacidades exigidas por etapa vem do mapa `stages` de `config/capabilities.json` e sao ampliadas pelo plano (`capabilities` global ou por etapa), pela identidade remota (PR ou CI presente exige `ci-read`) e pelo adaptador efetivo (`local-git`, `connector-only` ou `artifact-bundle`). O preflight nunca reduz o conjunto declarado.

Passe nas duas chamadas o adaptador classificado no preflight unico da invocacao, o mesmo usado para produzir o relatorio. Ele nao vem do relatorio, nem e escolhido por tentativa para obter READY. Sem classificacao, a etapa operacional fica UNKNOWN; o diagnostico nao autoriza escrita. Na retomada com adaptador diferente, reclassifique e produza novo preflight; nao altere identidade ou owner para recuperar um verde.

## Retomada e divergencia

Retomar sempre pela etapa indicada em `checkpoint.last_terminal_stage` mais o evento corrente, nunca pela primeira etapa. Divergencia entre contexto derivado e artefato canonico e `BLOCK`: reclassificar identidade e fingerprints, reconstruir apenas os artefatos afetados e derivar novamente. Persistir avanco apenas depois da pos-condicao verificada; novo material e observacao ou tentativa nao sao equivalentes.

`corrigir-ci` em modo delegado nao cria contexto de etapa proprio: ela consome o envelope e devolve o envelope v2, e a derivacao acontece em `finalize-after-ci`. Skills condicionais recebem o pedido canonicalizado e nao derivam contexto de etapa.

## Emissao do resultado

Antes do resultado terminal, executar `scripts/stage_runtime.py emit-result --controller-context <controller-context.json> --plan <execution-plan.json> --closure <requirement-closure.json> --capability-preflight <capability-preflight.json> --preflight-adapter <adaptador-classificado> --out <delivery-result.json>` para produzir a vista compacta com estado (`aprovado-operacionalmente-sem-ressalvas`, `aprovado-internamente-pendente-auditoria-independente` ou `bloqueado-por-impedimento-real`), identidade, requisitos fechados/abertos, work items aplicaveis, resultado, referencias de evidencia, impedimento, proxima acao autorizada, capacidades, dimensoes, arquivos, gates, evidencias, findings agrupados, SHA congelado, estado remoto e proximo gate real.

O resultado inclui `diagnostics`, uma entrada por componente (identidade, fechamento, plano, handoff e cada capacidade) com `identity`, `origin`, `result`, `cause`, `evidence`, `scope`, `missing`, `impact`, `next_action`, `frontier`, `hypothesis`, `control`, `cause_status` e `minimal_correction`, preservando observacao parcial sem converter ausencia em sucesso nem hipotese em causa comprovada. O bloco `dimensions` separa capacidade, implementacao, CI material, handoff pronto, parecer independente e integracao autorizada; `independent_review` permanece `PENDING` e `authorized_integration` permanece `NOT_AUTHORIZED` ate a autoridade externa correspondente.

`requirement-closure.json` e fonte obrigatoria do resultado: sem ele, ou com `total=0`, o estado e `bloqueado-por-impedimento-real` com `next_gate=requirement-closure`. Closure v3 (`schema_version=3`, `obligations`) e closure v1 (`requirements`) sao aceitas; a emissao remota tambem exige checkpoint terminal, nao apenas material congelado. O resultado derivado e um resumo: `Libera auditoria: NAO` prevalece sempre que `status != READY`, a closure estiver ausente/aberta/bloqueada, a capacidade nao estiver `READY` ou qualquer gate terminal nao estiver favoravel, mesmo que a narrativa indique conclusao.
