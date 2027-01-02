# Fechamento para auditoria GitHub-native

## Objetivo

Evitar publicar `.audit/entregar-issue/*` em repositorios cujo contrato canonico confiavel define auditoria independente GitHub-native exact-SHA e declara o handoff legado proibido ou nao requerido. O modo padrao continua sendo `certified-handoff`.

## Selecao do transporte

Antes de construir qualquer certificado terminal, ler o contrato no **trusted anchor**: para PR, o `base_sha` imutavel; para branch/commit sem PR, um SHA confiavel da default branch ou anchor equivalente externo ao candidato.

Materializar um manifesto e executar `scripts/classify_audit_transport.py --manifest <arquivo>`. Somente `mode=native-github-audit` autoriza pular a publicacao de `.audit/entregar-issue`. Alteracao introduzida apenas pelo proprio candidato nunca cria a excecao.

O manifesto segue o mesmo contrato da Skill `auditar-issue`: source canonica hasheada, observed_at_sha igual ao trusted anchor, audit mode nativo, legacy handoff `forbidden|not-required`, identidade GitHub remota, exact-SHA, CI remota e revisao independente obrigatorias.

## Fechamento native-github-audit

Quando a norma da base confiável escolher PR → CI integral, abrir PR após revisão de escopo/risco e testes focados disponíveis, sem freeze ou dossiê prematuros. A identidade e os controles oficiais da PR são verificados antes da auditoria técnica; a decisão de merge continua separada. Não criar certificado de sessão como pré-requisito adicional se não exigido por contrato vigente ou regra efetiva.

Com CI material terminal verde:

1. congelar `material_head_sha` como o current head real;
2. reconsultar PR/base/head/mergeability e changed paths;
3. registrar os checks/runs exact-head verdes;
4. registrar risk/classifier/provider/model/worker observaveis exigidos pelo contrato do repositorio;
5. nao criar `.audit/entregar-issue`, `handoff-ready.json` nem `result-only-child`;
6. emitir no resultado do controlador `audit_transport=native-github-audit`, `terminal_native_audit_ready=READY`, `material_head_sha`, `base_sha`, PR/work item e evidencias remotas usadas;
7. encaminhar para `auditar-issue` em contexto separado.

Qualquer escrita material posterior invalida o freeze e exige o mesmo recheck de CI/exact-SHA ja previsto para a entrega. Como nao ha filho de resultados, nao existe recertificacao `handoff-only` nesse modo.

## Nao degradar seguranca

O modo nativo remove somente o artefato legado. Nao permite:

- aprovar sem auditoria independente quando o risco exigir;
- reutilizar aprovacao de outro SHA;
- aceitar CI pendente ou stale;
- inferir provider/model ou reviewer sem evidencia;
- reduzir gates do repositorio;
- usar contrato introduzido pelo proprio candidato para se autoisentar.

Se o classificador nao provar o contrato nativo confiavel, executar o fluxo `certified-handoff` existente sem alteracao.

## Proveniencia executavel da base confiavel

Quando o alvo e uma PR para `develop`, a selecao em ambientes com checkout Git
pode usar `scripts/resolve_trusted_audit_transport.py` com
`--root`, `--repository`, `--base-ref=develop`, `--base-sha` e
`--head-sha` provenientes de identidade remota autenticada.

O resolvedor valida os commits existentes, a ancestralidade comum (sem exigir
fast-forward quando a PR esta atrasada em relacao a `develop`) e o checkout
exato, le exclusivamente os bytes Git de
`docs/audit/github-native-contract.json` **na arvore do base SHA**,
recalcula o SHA do blob Git e o SHA-256 da fonte e chama o classificador
canonico. Ausencia comprovada do arquivo na base seleciona o transporte
legado. Contrato existente malformado, de outro repositorio, symlink ou
identidade inconsistente bloqueia. Um contrato acrescentado apenas no HEAD
candidato nao pode se autoautorizar.

A execucao desse comando somente constitui prova se realizada por codigo do
workflow confiavel com checkout obtido do GitHub. Nao aceitar resultado
fornecido na PR como afirmacao de autoridade. Esta classificacao de
transporte nao equivale a check verde, certificado semantico ou revisao
independente. A rota nativa exige checks GitHub exact-SHA proprios, com
`scripts/validate_native_actions_evidence.py` validando issue, JUnit, merge
preview e identidade do contrato, sem conceder aprovacao independente.
A revalidacao remota e o parecer de sessao autentico continuam obrigatorios. Uma PR de
migracao ainda segue o modo legado enquanto a sua base nao contiver um
contrato previamente integrado e revisado.

A [primeira instalação administrativa estrita](../../auditar-issue/references/github-evidence-readonly.md#primeira-instalação-administrativa-do-contrato-nativo)
pode receber revisão administrativa externa sob a autoridade anterior e
autorização específica. Não seleciona modo nativo, não emite READY de
entrega e não dispensa gate efetivo do consumidor. Se a instalação exigir
certificado, preservar integralmente o fluxo certificado.

## Distincao entre ancestralidade do transporte e proveniencia de sessao

A ancestralidade comum validada por `resolve_trusted_audit_transport.py`
serve **somente** para consultar a politica no SHA autenticado da base e
classificar o transporte. Uma PR atrasada em relacao a `develop` pode,
portanto, ter seu modo classificado sem fast-forward.

Essa classificacao nao constitui prova da implementacao recuperada para
`operator-attested-session-review`. Quando a sessao original nao esta
disponivel, `authenticated_implementation_provenance` exige os commits
materiais em cadeia linear iniciada no fork point registrado no pacote
neutro (`provenance_base_sha`), e nao mais necessariamente no base_sha
atual da PR. O fork point precisa ser um ancestral autenticado da base
atual, verificado pela API de compare do GitHub (`merge_base_commit.sha`
igual ao fork point e status `ahead` ou `identical`); um fork point
divergente, uma cadeia com merge commit ou uma cadeia que nao termine no
HEAD atual continua reprovada. Um avanco de base nao invalida o pacote
enquanto a cadeia material, a arvore do merge preview reconciliado e os
demais campos de identidade permanecerem os mesmos; a revalidacao passa o
`provenance_base_sha` registrado, e o parecer tolera diferenca de
`base_sha` e `merge_preview_sha` somente quando a rota de proveniencia
esta ativa e a reconciliacao do preview certificado nomeia o preview que
o revisor aprovou. A prova registra o fork point em vez da base, de modo
que permanece estavel entre avancos de base com cadeia inalterada. Quando
o rebase preserva a arvore do material sobre a mesma base, o parecer
permanece valido: o parecer vincula-se a `tree_sha`, nao ao HEAD; novo
HEAD exige nova CI e novo handoff, mas nao novo parecer. Mudanca de
conteudo (nova arvore) invalida o parecer. O parecer de sessao continua
exigindo controles independentes, e a simples equivalencia de merge
preview nao altera SHA de HEAD/base nem autoriza merge.

## Evolucao explicita de workflow obrigatorio

Um workflow obrigatorio pode evoluir alem da migracao de pin, mas somente por
PR atomica com diff explicitamente revisado: a PR altera exatamente aquele
workflow e nenhum outro arquivo, e o parecer de sessao inclui o bloco
`workflow_change` com o caminho, o SHA-256 dos bytes novos e o SHA-256 do diff
unificado congelado no pacote. O verificador do parecer e a auditoria
independente conferem os digests contra os bytes autenticados de base e HEAD
antes de aceitar a fonte do workflow; sem o bloco, ou com bloco divergente ou
PR nao atomica, o workflow alterado continua bloqueado. Apos o merge, os
checks sao re-executados a partir da nova base e a mudanca e revertida se
falharem. PRs para `main` mantem a regra estrita, sem excecao de workflow.
