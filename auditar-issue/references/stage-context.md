# Contexto operacional derivado por etapa do auditor

## Quando ler este arquivo

Carregar na abertura da invocacao, em toda retomada (retorno de connector, retorno de transporte, interrupcao de prova cara, reauditoria ou nova reconsulta de identidade) e antes de emitir o resultado. A matriz abaixo diz, para a etapa corrente, o gatilho, as fontes obrigatorias, os gates, o dono da escrita, a acao permitida e o bloqueio; o formato abaixo diz como resumir esse estado de forma derivada. O `SKILL.md` cita este arquivo antes de cada etapa do fluxo.

## Indice

- [Principios](#principios)
- [Formato do contexto derivado](#formato-do-contexto-derivado)
- [Derivacao](#derivacao)
- [Matriz por etapa](#matriz-por-etapa)
- [Retomada e divergencia](#retomada-e-divergencia)
- [Sem novo ledger nem segundo controlador](#sem-novo-ledger-nem-segundo-controlador)

## Principios

O contexto de etapa do auditor e uma **vista derivada**, nunca uma nova fonte de autoridade e nunca um segundo ledger. Ele resume, para a etapa corrente, o que ja existe no `SKILL.md`, na identidade remota congelada, na classificacao de `audit_transport`, no `evidence_profile`, no checkpoint da invocacao e nos artefatos de evidencia ja produzidos pela auditoria. A vista orienta a proxima acao; nao concede autoridade, nao dispensa fonte obrigatoria e nao substitui os gates.

A derivacao e deterministica e idempotente: os mesmos insumos produzem o mesmo contexto, sem IA, sem julgamento subjetivo e sem chamada externa. Timestamps de observacao, ordem de mensagens e telemetria nao alteram o contexto; apenas identidade, fingerprints de fonte, politica, versao de contrato e checkpoint o fazem.

Se a fonte obrigatoria da etapa nao existir ou nao puder ser lida, o contexto e `UNKNOWN`; se existir e contradizer o plano, a identidade ou a classificacao de transporte, o contexto e `BLOCK`. Em ambos os casos a etapa nao avanca. Se uma divergencia de identidade ou contrato ja estiver estabelecida, ela prevalece sobre uma fonte ausente: bloquear e reclassificar antes de retomar.

O contexto nunca autoriza escrita. `write_owner` no contexto do auditor e sempre a propria auditoria em modo somente leitura; o dono de remediacao continua sendo derivado de `delivery_origin` (`entregar-issue` em `direct-entregar-issue`, ninguem em `standalone-unknown`) e so age depois do parecer.

## Formato do contexto derivado

```json
{
  "stage": "gate-preflight",
  "phase": "audit-stage-2",
  "identity": {
    "repository": "owner/name",
    "work_item_kind": "issue",
    "work_item_number": 246,
    "pull_request_number": 301,
    "base_ref": "develop",
    "base_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "head_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "merge_preview_sha": "cccccccccccccccccccccccccccccccccccccccc",
    "published_handoff_head_sha": "dddddddddddddddddddddddddddddddddddddddd"
  },
  "fingerprints": {"contract": "sha256:...", "certificate": "sha256:...", "diff": "sha256:...", "evidence": "sha256:..."},
  "policy": {"audit_transport": "certified-handoff", "evidence_profile": "standard", "validity": "independent", "blocker_bounded": false},
  "contract_version": "2026-08-20.3",
  "checkpoint": {"last_terminal_stage": "identity-sources", "frozen_head_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "identity_revalidated": false},
  "required_sources": ["runs/checks exact-head", "changed_files", "references/gate-preflight.md"],
  "gates": ["gate-preflight", "declared-reached-passed"],
  "write_owner": "auditar-issue (somente leitura)",
  "action": "classify-each-required-gate",
  "status": "READY",
  "reason": "certificate-and-identity-consistent",
  "next_action": "references/gate-preflight.md"
}
```

Campos obrigatorios: `stage`, `phase`, `identity`, `fingerprints`, `policy`, `contract_version`, `checkpoint`, `required_sources`, `gates`, `write_owner`, `action`, `status`, `reason` e `next_action`.

`status` aceita exatamente `READY`, `BLOCK` ou `UNKNOWN`. `READY` autoriza executar `action`; `BLOCK` exige corrigir ou classificar a divergencia listada em `reason`; `UNKNOWN` exige obter a fonte faltante ou registrar impedimento real. `next_action` nunca pode contradizer `status`.

O contexto nao armazena resultado de gate, findings, veredito, `rejection_id` nem estado de remediacao: esses continuam nos artefatos canonicos do parecer e nos validadores da Skill. Ele tambem nao cria fila, contador, checkpoint persistente ou artefato versionado; e uma vista de leitura, recalculada a cada retomada.

## Derivacao

1. resolver a etapa a partir do `checkpoint.last_terminal_stage`, do evento corrente (abertura, retorno de transporte, reauditoria, reconsulta final) ou da etapa indicada pelo `SKILL.md`;
2. comparar `identity` com a identidade congelada na abertura e com a reconsultada no fim; qualquer divergencia do HEAD material (`head_sha` na CLI), `base_sha`, merge preview ou pacote material e `BLOCK`;
3. comparar `fingerprints` de contrato, certificado, diff e evidencia com os artefatos correntes;
4. conferir `contract_version` contra `contracts/version.json`;
5. listar `required_sources` e `gates` da etapa a partir da matriz abaixo e do modo classificado;
6. emitir `status`, `reason` e `next_action`, sem executar a acao por conta propria.

A derivacao e executavel: `scripts/derive_stage_context.py --stage <numero> --identity <json> --sources <json>` le a matriz abaixo, exige identidade imutavel e fontes obrigatorias (tratando `ou` como alternativa) e emite `READY`, `BLOCK` ou `UNKNOWN` com `write_owner=auditar-issue-read-only`. Identidade congelada divergente, versao de contrato divergente ou fonte ausente reprovam sem escrever outro artefato.

Para retomar a mesma etapa e rota, passar `--resume --resume-checkpoint <checkpoint.json> --resume-checkpoint-sha256 <digest-confiavel>` com o objeto `checkpoint` da ultima derivacao READY, obtido de uma fonte confiavel e preservado antes da interrupcao. Obter o digest de registro confiavel independente do arquivo; nao recalcula-lo da entrada corrente. Nao reconstruir o checkpoint a partir das fontes atuais. Prova ausente retorna UNKNOWN e divergencia material bloqueia. Mesmo com os bytes e fontes identicos, sem leitor confiavel instalado a origem fica UNKNOWN. Nao reaproveitar READY, resultados de gates nem parecer. Preservar o arquivo para diagnostico. Evidencia de implementacao autenticada pelo GitHub nao autentica a sessao de auditoria.

Em nova etapa, incluindo a transicao de prepare para finalize, derivar o novo contexto com as fontes e gates proprios, preservando a identidade congelada aplicavel. Nao usar a entrada de nova etapa para retomar a mesma etapa.

Na etapa 7, informar `--delivery-mode controller|independent` a partir da rota ja classificada pelo contrato. Somente o envelope da rota escolhida e obrigatorio, pelo nome literal do arquivo; modo ausente fica `UNKNOWN`. O argumento nao classifica a rota nem concede autoridade.

A etapa 7 tem duas verificacoes: `--delivery-phase prepare` exige identidade reconsultada e o validador, permite apenas preparar parecer e envelope locais; `--delivery-phase finalize` (padrao) exige tambem parecer e envelope da rota antes de entregar. Nao entregar, publicar ou aprovar workflow com a prontidao de preparacao.

Nenhuma etapa pode ser iniciada sem contexto `READY` para a identidade corrente. Uma mudanca de identidade material (novo commit, nova base, novo certificado ou nova classificacao de transporte) invalida o contexto anterior e exige nova derivacao, mesmo que a etapa seja a mesma.

## Matriz por etapa

| Etapa | Gatilho | Fontes obrigatorias | Gates | Ownership | Acao | Bloqueio |
| --- | --- | --- | --- | --- | --- | --- |
| 0 preflight-readiness | abertura da invocacao ou retorno de transporte | contrato no `base_sha`, manifesto, saida de `classify_audit_transport.py`, identidade remota | `audit-transport`, `readiness` | `auditar-issue` somente leitura | classificar modo, validar certificado, executar preflight agregado e fallback | classificador ausente apos fallbacks, modo ambiguo, certificado estrangeiro nao classificado |
| 1 identity-sources | modo classificado | identidade remota exact-head, `source-manifest.json` ou manifesto proprio, `requirements-rederivation.json` | `identity-freeze`, `transport-binding` | `auditar-issue` somente leitura | congelar tres deltas e rederivar requisitos | identidade sem SHA imutavel, requisito sem origem, handoff sem vinculo de target |
| 2 gate-preflight | identidade congelada | runs/checks exact-head, `changed_files`, `references/gate-preflight.md` | `gate-preflight`, `declared-reached-passed` | `auditar-issue` somente leitura | classificar cada gate e decidir `blocker-bounded` | gate obrigatorio `red-candidate-caused`, `missing` ou `not-reached` por responsabilidade do candidato |
| 3 risk-implementation | preflight sem `blocker-bounded` ou colheita barata | `issue_local_diff`, `pr_wide_diff`, caminhos alterados, familias canonicas | `scope-attribution`, `reference-liveness`, `temporal-destination` | `auditar-issue` somente leitura | mapear risco, implementacao e superficie | path do PR-wide sem dependencia demonstrada, familia canonica nao exercitada |
| 4 evidence | risco e superficie mapeados | evidencias brutas do SHA, controles discriminantes, gates oficiais atestados | `evidence-profile`, `positive-negative-control` | `auditar-issue` somente leitura | executar controles proprios e registrar matriz | evidencia declarada sem execucao, controle sem caso negativo |
| 5 validate-adversarial | evidencia inicial colhida | `coverage-matrix.json`, controles de `input-parser`, provider, fronteira publica, browser, documentacao | `adversarial-coverage`, `blocker-harvest` | `auditar-issue` somente leitura | adversarializar, colher blockers correlatos e fechar cobertura | prova cara iniciada com `blocker-bounded`, familia material ainda aberta |
| 6 classify | validacao concluida ou interrompida por blocker | requisitos, achados, evidencias, limitacoes | `classification`, `rejection-identity` | `auditar-issue` somente leitura | classificar requisitos, achados e parecer | achado sem requisito, `audit_escape` sem `remediation_mode`, rejeicao sem ID |
| 7 deliver | classificacao fechada | identidade reconsultada, parecer, `validate_verdict_header.py`, `controller-audit-report.json` quando controller, `external-audit.json` quando independente | `verdict-header`, `controller-result`, `external-audit`, `reuse` | `auditar-issue` somente leitura | emitir parecer, opcao unica de continuidade e envelope | identidade mudou, validador falhou, opcao de continuidade fora de `REPROVADA` |

## Retomada e divergencia

A retomada so pode usar a etapa indicada em `checkpoint.last_terminal_stage` quando houver origem confiavel. Sem origem verificavel, iniciar outra auditoria pela coleta atual das fontes canonicas, nao por uma etapa posterior sem `--resume`. Divergencia entre contexto derivado e fonte canonica e `BLOCK`: reclassificar identidade, transporte e fingerprints, reconstruir apenas o que for afetado e derivar novamente.

`blocker_bounded=true` nao e etapa propria: e uma politica de custo que reduz as etapas 3 a 5 a colheita estatica barata e controles discriminantes necessarios. A etapa 6 continua obrigatoria e a etapa 7 so emite o parecer com a matriz `declared/reached/passed` quando houver suite abortada.

Em reauditoria, a etapa 0 incorpora o protocolo de `references/readiness-reaudit-protocol.md`; a etapa 1 herda o `rejection_id` anterior somente quando o preflight provar `same-finding-still-open`. A derivacao nao cria nova rejeicao nem novo learning event.

## Sem novo ledger nem segundo controlador

A matriz e a vista sao documentacao operacional. Elas nao criam artefato persistente, estado paralelo, contador, fila ou segundo controlador. As evidencias continuam no parecer, nos schemas e nos validadores ja existentes; a remediacao continua pertencendo ao dono derivado de `delivery_origin`. `auditar-issue` nunca chama `corrigir-ci`, nunca publica em issue, PR ou comentario e nunca altera o repositorio auditado.
