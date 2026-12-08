# Invariantes da auditoria

## Quando ler este arquivo

Carregar na abertura da auditoria, na retomada de qualquer etapa e antes de emitir o parecer. O `SKILL.md` mantem uma linha por invariante como lembrete operacional; este arquivo traz o texto normativo completo, a justificativa e o controle que torna cada invariante verificavel. Nenhuma linha condensada do `SKILL.md` reduz o alcance do texto abaixo.

## Indice

- [Regra de leitura](#regra-de-leitura)
- [Somente leitura, identidade e transporte (1-3)](#somente-leitura-identidade-e-transporte-1-3)
- [Evidencia e prova (4-6)](#evidencia-e-prova-4-6)
- [Continuidade, controller e reuso (7-10)](#continuidade-controller-e-reuso-7-10)
- [Ambiente, plataforma e colheita (11-14)](#ambiente-plataforma-e-colheita-11-14)
- [Escapes e reauditoria (15-17)](#escapes-e-reauditoria-15-17)
- [Familias canonicas e recursos da Skill (18-21.1)](#familias-canonicas-e-recursos-da-skill-18-211)
- [Limitacao de runtime e escrita remota (22-23)](#limitacao-de-runtime-e-escrita-remota-22-23)
- [Mapa invariante para controle](#mapa-invariante-para-controle)

## Regra de leitura

As invariantes valem para toda auditoria, independentemente de `audit_transport`, `evidence_profile` ou `delivery_origin`. Uma invariante nao pode ser dispensada por conveniencia, por compactacao de contexto ou por ausencia de ferramenta: quando a execucao for impossivel, a resposta correta e `audit-runtime-limitation` com `INCONCLUSIVA`, nunca a omissao silenciosa da invariante. A numeracao abaixo e a mesma do `SKILL.md`; subitens preservam o identificador original (`4.1.1`, `4.1`, `16.1`, `16.2`, `21.1`).

## Somente leitura, identidade e transporte (1-3)

1. Nao modificar codigo, banco, branch, PR ou issue.

2. Nao corrigir findings durante auditoria.

3. Fixar identidade no inicio e revalidar no fim. Resolver primeiro `audit_transport` conforme `references/native-github-audit-contract.md`. Somente quando `audit_transport=certified-handoff`, antes de consumir qualquer pacote `.audit/entregar-issue`, provar o vinculo semantico com o alvo resolvido: em schema v2, `subject.repository/work_item_kind/work_item_number/pull_request/base_ref/head_ref` deve corresponder ao target; em todo schema, `specification-snapshot.repository/issue` deve confirmar o trabalho corrente.

Antes de atribuir uma divergencia de target ao candidato, comparar `handoff-ready.json` do head com o mesmo caminho no SHA imutavel da base. Se o objeto for identico e o subject pertencer a outra entrega, classificar como `inherited-base-artifact`: o handoff corrente nao foi produzido (`reason=handoff-not-produced`, `recovery_scope=handoff-only` quando nao houver drift material). Somente divergencia de target que tenha origem na entrega corrente usa `fresh-handoff-required`. Para certificado schema v2, distinguir `material_head_sha` do `published_handoff_head_sha` result-only; para schema v1, ambos coincidem.

O controle da invariante 3 e duplo: a identidade congelada no inicio deve coincidir com a reconsultada no fim, e o certificado consumido deve provar o target por campos semanticos, nunca por nome de arquivo ou por narrativa. Reclassificar findings historicos quando um contrato confiavel alterar o modo.

## Evidencia e prova (4-6)

4. Nao aceitar CI verde, checklist ou teste novo como prova unica.

4.1.1. Rederivar individualmente cada criterio de aceite, com origem, texto, estado inicial, evidencia exata, decisao e acao proposta. Checkbox nao constitui prova; criterio sem prova nao pode propor marcacao.

4.1. Para artefato transport-sharded, reconstruir bytes logicos somente por `scripts/audit_artifact_io.py` e exigir hashes de manifesto/partes + `logical_sha256`; parte ausente ou divergente bloqueia o consumo. O suporte a shards e estritamente somente leitura.

5. Nao reutilizar conclusao do implementador como evidencia.

6. Nao produzir aprovacao importavel sem contexto separado e chave previamente confiada.

O controle da invariante 4 e um controle negativo: um teste verde que nao exercita o requisito nao pode produzir `Implementado`. A invariante 4.1.1 e o que impede o auditor de herdar a leitura do produtor sobre checkboxes; cada criterio e rederivado do contrato e confrontado com evidencia propria. A invariante 4.1 impede que a reconstrucao de shards introduza escrita no pacote: o script reconstroi em workspace efemero e o hash logico fecha a cadeia.

## Continuidade, controller e reuso (7-10)

7. Em modo controller, devolver o resultado ao `entregar-issue` no mesmo fluxo, sem encerrar o ciclo e nao orientar nova conversa. `auditar-issue` permanece somente leitura e nunca chama `corrigir-ci`. Quando a recuperacao for exclusivamente terminal e a CI do `material_head_sha` exato ja estiver comprovadamente verde, incluir `next_phase=finalize-after-ci` para que o controlador retome no fast path terminal sem redescoberta, reimplementacao ou novo ciclo de CI material.

8. Separar `blocking` de `recommendation`.

9. Nao repetir auditoria quando fingerprint, identidade material e artefatos auditados forem identicos; ignorar apenas timestamps de observacao. Devolver o relatorio vigente com `input_fingerprint`, `reused=true`, `reuse_source` verificavel, `changed_files=[]` e `requires_refreeze=false`.

10. Qualquer mudanca de identidade, contrato, risco, ambiente ou evidencia obrigatoria invalida o reaproveitamento.

O controle da invariante 7 e o mesmo fluxo de controlador: o resultado e um envelope devolvido na invocacao corrente, nao uma nova conversa. A invariante 9 exige que `reuse_source` aponte para um artefato verificavel no SHA material; `reused=true` sem fonte e defeito do parecer. A invariante 10 fecha o reuso: identidade, contrato, risco, ambiente ou evidencia obrigatoria alterados obrigam nova auditoria.

## Ambiente, plataforma e colheita (11-14)

11. Operar GitHub em somente leitura: nao disparar, reexecutar, cancelar ou aprovar workflow/environment/deployment.

12. Nao exigir criacao de workflow para fechar lacuna de evidencia e nao pedir ao usuario aprovacao manual.

13. Para identidade, CI e estado operacional corrente, preferir metadata remota e artefatos brutos atuais a descricao da PR, checklist ou narrativa da implementacao.

14. Nunca tratar teste apenas declarado no codigo como teste executado; registrar separadamente `declared`, `reached` e `passed`.

A invariante 11 inclui `workflow_dispatch`, rerun, cancelamento e aprovacao de environment. A invariante 12 impede que a ausencia de evidencia vire pedido de automacao nova; a saida correta e `Nao verificavel` ou `audit-runtime-limitation`, conforme a causa. A invariante 14 sustenta a matriz `declared/reached/passed`: um teste posterior ao primeiro abort nao conta como executado.

## Escapes e reauditoria (15-17)

15. Finding contra candidato antes aprovado internamente continua sendo `audit_escape`, mas **nao e sistemico por definicao**. Classificar cada item como `targeted-remediation` (padrao) ou `systemic-remediation`. Usar `systemic-remediation` somente com evidencia de falha generalizavel/recorrente do controle; apenas nesse modo exigir casos irmaos, prevencao/deteccao reutilizavel e promocao de aprendizado.

16. Em reauditoria, exigir `audit-remediation.json` fechando 1:1 todos os findings e recomendacoes acionaveis da rodada anterior. Para itens targeted, reexecutar o caso corrigido e superficies diretamente impactadas sem exigir controles herdados. Para itens systemic, manter o protocolo cumulativo de controles herdados.

16.1. Toda **nova** auditoria `independent` com resultado `REPROVADA` deve emitir um `rejection_id` estavel no formato `audit-rejection:<id>`, gerado por `scripts/new_rejection_id.py`; nunca compor o identificador manualmente. Em reauditoria, se o preflight provar que o mesmo finding anterior continua aberto com fingerprint equivalente (mesmo finding ID, requisito/gate/classe e, quando houver, mesmo `failed_gate.command`), reutilizar o `rejection_id` anterior e marcar `rejection_lineage.mode=continuation`; nao criar nova rejeicao nem novo learning event. Gerar novo ID somente para finding materialmente novo ou depois de o anterior ter sido efetivamente fechado. Usar `scripts/classify_rejection_continuity.py` quando houver resultado estruturado anterior e corrente.

16.2. Para finding causado por gate deterministico executado e vermelho, registrar `failed_gate` com `name`, comando exato, `deterministic=true`, SHA/identidade observada, exit code nao zero e `evidence_sha256`. Isso permite que `entregar-issue` prove a remediacao pelo mesmo comando; nao aceitar descricao textual como substituto desse contrato.

17. Antes de uma auditoria ampla em `certified-handoff`, validar o `evidence_profile` certificado: `light` usa closure + gates aplicaveis; `standard` exige `standard-evidence.json`; `critical` exige matriz de ataques, saturacao e controles herdados. Se a closure/rederivacao revelar risco critico incompativel com perfil menor, reprovar por `delivery-not-saturated` antes de provas caras. Validar tambem `CODE-GROWTH-001` quando certificado. Em `native-github-audit`, derivar risco/perfil e gates obrigatorios do contrato canonico confiavel e das evidencias remotas exact-SHA do repositorio; nao exigir `standard-evidence.json`, matriz ou outros artefatos `.audit` salvo se o proprio contrato nativo os definir fora do root legado. Rejeicao independente anterior `targeted-remediation` preserva o perfil de risco corrente; somente `systemic-remediation|mixed-remediation` exige `critical`.

A invariante 15 impede a inflacao sistemica: um escape pontual em superficie especifica continua targeted. A invariante 16.1 preserva a linhagem: o mesmo finding nao ganha segundo identificador so porque foi reauditado. A invariante 16.2 torna a remediacao verificavel pelo mesmo comando deterministico, com exit code e hash da evidencia. A invariante 17 aplica o perfil antes da prova cara, para que a auditoria nao descubra saturacao ausente depois de gastar a matriz completa.

## Familias canonicas e recursos da Skill (18-21.1)

18. Depois do primeiro blocker, completar a colheita barata por todos os requisitos atomicos e familias materiais ainda nao exercitados; nao devolver um blocker por auditoria quando outros independentes sao observaveis no mesmo SHA.

19. Tratar liveness de referencias e coerencia temporal de destino como familias canonicas: validade em T1 nao prova uso seguro em T3, e data sintaticamente valida nao prova destino futuro/periodo coerente.

20. Interpretar caminhos `scripts/...`, `references/...`, `schemas/...` e `tests/...` como relativos ao pacote instalado da Skill `auditar-issue`, nunca ao repositorio auditado. Nao exigir que o repositorio versione, copie ou venda esses recursos internos.

21. Quando a Skill estiver exposta apenas por resource URI, materializar seus recursos internos necessarios em diretorio efemero antes de executar; quando o repositorio estiver apenas em connector remoto, materializar somente os artefatos de entrada necessarios preservando os bytes exatos. Nunca alterar o repositorio para viabilizar a auditoria.

21.1. Para `validate_audit_completeness.py`, se nao houver checkout confiavel por DNS/egress, consultar o run CI exact-SHA autenticado via GitHub, baixar artefato `manifest.json` + `repository.bundle` ja existente e executar `scripts/restore_ci_git_bundle.py` com base/head/ref/run coletados **fora** do ZIP. Reconciliar diff Git restaurado, fonte remota e inventario independente. Ausencia de bundle ou falha de transporte do auditor nao altera modo, nao dispensa gate e nao reprova candidato.

A invariante 18 e a regra de colheita: o parecer devolve o conjunto coeso de blockers do mesmo SHA, nao um por ciclo. A invariante 19 impede que um teste de criacao seja aceito como prova de consumo posterior. A invariante 20 e a base da resolucao de recursos: o `cwd` do repositorio auditado nunca resolve scripts internos. A invariante 21.1 fecha o caminho offline sem converter falha de transporte em finding.

## Limitacao de runtime e escrita remota (22-23)

22. Se o runtime/connector impedir a materializacao exata ou a execucao de recurso interno da Skill apos tentativas razoaveis, classificar `audit-runtime-limitation`: resultado humano `INCONCLUSIVA`, `Libera merge/release: NAO`, `findings=[]` para essa causa, `requires_refreeze=false` salvo mudanca real de identidade. Nao usar `delivery-not-ready`, `red-candidate-caused`, `missing` ou `not-reached` para uma incapacidade exclusiva do ambiente do auditor. Nao propor commit, issue corretiva, workflow ou mudanca no produto para corrigir infraestrutura da auditoria.

23. Em nenhuma fase escrever na issue, no corpo, em comentarios, na PR ou em seus checkboxes. Entregar somente `acceptance_criteria` e a proposta de reconciliacao; publicacao posterior e exclusiva da fase autorizada de `entregar-issue`.

A invariante 22 distingue limitacao do auditor de defeito do candidato: a primeira nao gera finding, a segunda gera. A invariante 23 fecha a escrita remota: o parecer propoe, mas nunca publica.

## Mapa invariante para controle

| Invariante | Controle discriminante |
| --- | --- |
| 1-2 | diff de estado remoto/local vazio ao fim da auditoria |
| 3 | identidade inicial igual a final e certificado vinculado ao target |
| 4, 4.1.1, 4.1 | `validate_verdict_header.py`, matriz de criterios e hashes de shard |
| 5-6 | ausencia de conclusao do produtor na evidencia e assinatura confiavel |
| 7 | envelope devolvido no mesmo fluxo e `next_phase=finalize-after-ci` quando terminal verde |
| 8 | classificacao `blocking` separada de `recommendation` |
| 9-10 | `input_fingerprint`, `reused=true`, `reuse_source` e invalidacao por mudanca |
| 11-12 | nenhuma chamada de escrita ao GitHub e nenhum pedido de workflow novo |
| 13 | metadata remota exact-SHA na identidade e no estado de CI |
| 14 | matriz `declared/reached/passed` |
| 15-17 | `remediation_mode`, `rejection_id`, `failed_gate` e `evidence_profile` |
| 18 | colheita barata completa apos o primeiro blocker |
| 19 | controles de `reference-liveness` e `temporal-destination` |
| 20-21.1 | resolucao pelo root da Skill e bundle CI offline |
| 22 | `INCONCLUSIVA` com `findings=[]` para a causa de infraestrutura |
| 23 | nenhuma escrita em issue, PR ou comentario |
