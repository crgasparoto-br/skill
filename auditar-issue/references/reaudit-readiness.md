# Preflight de remediacao antes de nova auditoria independente

## Objetivo

Evitar gastar uma auditoria independente ampla apenas para descobrir que a remediacao do finding anterior ainda nao fechou a classe do escape ou deixou controles antigos sem execucao.


## Fast path: finding anterior ainda aberto

Antes de qualquer preflight pesado, verificar se a tentativa corrente realmente fechou o finding anterior. Quando o finding anterior for uma falha de gate deterministico, comparar `audit-remediation.json` com `failed_gate.command` do resultado anterior e exigir `closure_kind=deterministic-gate-replay`, o mesmo comando, `subject_sha` do novo material head, `exit_code=0` e evidencia hasheada. O formato
`subject-bound-command-replay` permite apenas diagnosticar a declaracao
de identidade de checkout, comandos, Git/base, blobs e recibo. O contrato
vigente nao fornece executor/atestado autenticado desse gate: o fechamento
fica BLOCK mesmo se o recibo ou replay manual forem verdes. Nao aceitar
chave/registro do candidato nem executar comando arbitrario de JSON.
Todo failed_gate deterministico, inclusive legado, exige execucao autenticada
no material exato. Igualdade de texto, comando aparentemente simples, tag,
branch, helper opaco ou recibo autodeclarado nao estabelecem procedencia.
O validador standalone recusa fechamento de replay; somente a pos-condicao
canonica existente pode chegar a verificacao final apos reexecucao Git-backed
independente do gate reconhecido. Sem essa prova, nao declarar READY.
Rejeitar chaves JSON duplicadas antes de classificar fonte/ledger, inclusive
em manifestos e shards autenticados por hash. Ausencia da flag de rejeicao
nao elimina fonte, ledger, manifesto ou historico Git positivo; a contradicao
bloqueia. Ausencia de ledger Git nao prova que nunca houve parecer externo.
Ver
[fluxo de implementacao](../../entregar-issue/references/learning-generalization.md#replay-deterministico-vinculado-ao-checkout).


Se essa prova estiver ausente, divergente ou o mesmo gate oficial continuar vermelho, encerrar em `blocker-bounded` como `remediation-incomplete`/`same-finding-still-open` sem consumir matriz de ataques, saturacao, browser ou suites caras nao relacionadas. Reutilizar o `rejection_id` e o finding ID anteriores; uma continuacao do mesmo finding nao cria uma nova rejeicao nem um novo evento de aprendizado. Gerar novo `rejection_id` somente quando houver finding materialmente novo ou quando a causa/fingerprint anterior tiver sido realmente fechada antes do novo finding.

Quando o comando original consumir a propria certificacao, exigir a cadeia final
de `CERTIFICATE-POSTCONDITION-001`: preparacao imutavel sem autoridade terminal,
replay literal real e fechamento posterior vinculado aos mesmos inputs. Uma
preparacao isolada, mesmo que o verificador historico reconheca seus campos de
compatibilidade, nao e certificado final nem fechamento do finding. O consumidor
normal deve rejeita-la, conferir a fonte confiavel do gate e validar que somente
os campos derivados do replay mudaram antes da certificacao final. Essa verificacao
nao substitui a auditoria independente do contrato alterado.

## Aplicabilidade

Aplicar quando houver evidencia de auditoria independente anterior `REPROVADA` para a mesma issue, PR, branch ou familia de candidato e houver nova tentativa de auditoria apos remediacao.

Antes da descoberta ampla:

1. localizar o resultado estruturado anterior e `audit-remediation.json`; exigir fechamento 1:1 de todos os findings e recomendacoes acionaveis, nao apenas do ultimo blocker;
2. para `targeted-remediation`, nao exigir learning/audit-escape closure; para `systemic-remediation`, exigir `learning-closure.json` e `audit-escape-closure.json`, vinculados ao mesmo `rejection_id`;
3. para `targeted-remediation`, reexecutar apenas o caso literal e superficies diretamente impactadas; quando a origem for gate deterministico, aplicar o exact failed gate replay antes de qualquer prova ampla;
4. somente para `systemic-remediation`, verificar `escape_class`, implementacao errada plausivel, caso literal, no minimo dois casos irmaos, `prevention_change`, `detection_change` e `status=passed`;
5. somente para `systemic-remediation`, obter snapshots imutaveis anteriores de `audit-escape-closure.json` e `inherited-controls.json`, preservar lineage cumulativa e exigir controles ativos executados no novo SHA. Para a primeira rejeicao, a unica alternativa ao snapshot de escape e `first_escape_bootstrap` com prova Git refeita pelo validador (ver `handoff-certificate-preflight.md`); o snapshot de controles herdados continua obrigatorio;
6. se qualquer prova obrigatoria da classe corrente estiver ausente, incompleta, `failed` ou `not-run`, interromper a auditoria ampla e devolver `remediation-incomplete`, listando exatamente os campos faltantes.

Esse preflight nao substitui a auditoria independente quando a remediacao estiver pronta. Ele impede que a auditoria seja usada como primeira execucao do ataque que a entrega ja deveria ter exercitado e impede regressao silenciosa de findings mais antigos.

Na auditoria normal, executar esse contrato pelo agregador `scripts/check_delivery_preflight.py`, passando os snapshots historicos via `--previous-closure ... --previous-inherited-controls ...`; o agregador resolve `audit-escape-closure.json` e `learning-closure.json` do certificado corrente e os encaminha ao validador. Para teste focado do subvalidador, usar `scripts/check_reaudit_readiness.py --closure ... --learning-closure ... --inherited-controls ... --head-sha ... --previous-closure ... --previous-inherited-controls ...`. Os snapshots anteriores devem vir de commit/handoff imutavel anterior, nunca ser reconstruidos a partir do pacote atual.

Quando houver visao canonica da primeira rejeicao, o preflight de reauditoria precisa da prova de ausencia autenticada e do registro do operador (`--first-escape-audited-sha ... --derived-rejection ... --trusted-auditors <registro do operador>`). Nessa combinacao o subvalidador tambem cruza a visao com o ledger (`verify_ledger_coverage`): `rejection_id`, achados e origem assinados precisam ser exatamente os que o `audit-escape-closure.json` corrente fecha. Visao ou registro declarados sem a prova de primeira escapada sao recusados (`derived rejection requires the authenticated first-escape proof`), nunca descartados.


## Ordem obrigatoria e alcance da reauditoria

Quando houver auditoria independente anterior reprovada para a mesma issue/PR/familia, aplicar primeiro `references/reaudit-readiness.md`. Para `targeted-remediation`, validar 1:1 o ledger e reexecutar apenas o caso literal/superficies diretamente impactadas; se houver `failed_gate`, exigir exact failed gate replay e, se ausente ou ainda vermelho, retornar imediatamente `REPROVADA` por `remediation-incomplete`/`same-finding-still-open`, reutilizando a rejeicao anterior e sem consumir provas caras. Para `systemic-remediation`, alem disso recuperar snapshots imutaveis anteriores de escape/controles, exigir lineage cumulativa, aprendizado e controles herdados. Nunca exigir a maquinaria sistemica para um finding targeted apenas porque ele escapou de aprovacao interna.
