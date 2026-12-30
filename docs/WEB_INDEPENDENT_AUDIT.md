# Revisao web para operador unico, sem API de IA

## Decisao de garantia

Uma conta GitHub nao comprova que duas pessoas diferentes revisaram o codigo. Um hash, uma chave gerada pelo implementador ou uma URL de conversa tambem nao comprovam essa separacao. O modo novo chama-se **operator-attested-session-review**, nunca auditoria criptograficamente independente.

A revisao e feita no ChatGPT web, em contexto separado. O operador declara essa separacao e responde por ela. O GitHub autentica a conta que depositou o parecer, verifica os vinculos das evidencias e registra um recibo no SHA exato. Nao ha API de IA, VPS, runner self-hosted, chave de API ou chave privada nesse modo.

Esta e uma alternativa **optativa de governanca**, nao um contorno do gate existente. A politica [.github/session-review-policy.json](../.github/session-review-policy.json) nasce desativada. O fluxo de review humano independente e a via Ed25519 de auditor terceiro existentes permanecem intactos. Nenhum check de nome "independent audit" recebe sucesso com uma declaracao de operador unico.

## Atestação Ed25519 de operador único — contrato separado

A implementação M1 da issue #175 define outro check, `Verify solo audit attestation (exact SHA)`, que não é esta revisão web e não substitui `Verify session review (exact SHA)`. Também não é a via Ed25519 de auditor terceiro nem o check GitHub-native `Verify independent audit (exact SHA)`. O relatório v3 desse modo usa `assurance_mode=single-operator-separate-context`, `independent=false` e identifica operador, PR, issue, hash do corpo atual da issue e SHAs exatos. O check publica somente `solo-context audit accepted — no third-party human approval claimed`.

A conta do mesmo proprietário pode assinar e publicar o JSON como comentário público, mas o resultado atesta apenas contexto separado declarado e custódia da chave, não separação de pessoas. O workflow é executado a partir de `github.workflow_sha`, não executa código candidato, consulta fontes GitHub autenticadas, valida os checks técnicos/certificação exigidos e escreve somente Checks. O modo exige opt-in e registro Ed25519 de escopo exato em Actions Variables confiáveis. O conteúdo não pode conter chave privada, segredo, transcrição ou PII desnecessária.

Alteração de Actions Variables não gera automaticamente evento GitHub Actions. A revogação operacional exige apagar o comentário ativo para disparar reavaliação/bloqueio e, para novo parecer, publicar um comentário novo após revalidar a configuração. Um check verde antigo não se torna vermelho por alteração silenciosa de variável; M2 precisa provar read-back e mecanismo de reavaliação próximo ao merge, ou manter o modo desativado. A PR M1 não muda rulesets, approval count, required checks remotos, merge nem release; até bootstrap confiável/read-back de M2, continuam valendo as proteções atuais.

O GitHub associa Check Runs ao commit, não exclusivamente a uma PR. O runner inicia o preflight no SHA autenticado do evento e passa o mesmo ID do check à avaliação; não trata a identidade do check como identidade per-PR. Antes de avaliar e novamente imediatamente antes de publicar sucesso, exige que exista exatamente uma PR aberta com aquele HEAD. A colisão bloqueia mesmo quando a outra PR é draft ou aponta para base fora do escopo. Antes de escrever o preflight de `pull_request_target`, valida também que o repositório do HEAD da PR é o repositório de destino. Leituras REST não são transacionais e não eliminam toda a janela de concorrência; o check continua commit-scoped. M2 precisa exigir a execução confiável em cada PR (ou mecanismo equivalente com escopo demonstrável), comprovar a proteção/read-back de `develop` e `main` e testar duas PRs no mesmo HEAD. Se a plataforma não garantir esse vínculo, a revisão humana/native gate permanece obrigatória e o solo não pode substituí-la.

## Componentes

- [session_review.py](../scripts/session_review.py): contrato estrito, identidade, autoria, cobertura, provas e revogacao.
- [verify_session_review.py](../scripts/verify_session_review.py): coleta autenticada no GitHub, reuso dos validadores oficiais, JUnit real, fontes completas e publicacao do check `Verify session review (exact SHA)`.
- [session-review.yml](../.github/workflows/session-review.yml): execucao deterministica com permissao de leitura e escrita exclusivamente em Checks; nao executa codigo do candidato.
- [prepare-neutral-audit-packet.yml](../.github/workflows/prepare-neutral-audit-packet.yml): pacote neutro com issue canonica, obrigacoes, fontes de base/HEAD, diff recomposto dos blobs e testes efetivamente aprovados.

A coleta nao inclui a narrativa da PR ou comentarios do implementador. O diff e recomposto a partir dos blobs completos, em vez de aceitar patches truncados da API. Fontes removidas aparecem sob `base/`, fontes correntes sob `head/`.

## Fluxo sem dependencia circular

`Implementacao -> testes e dossie semantico -> certificado -> conversa revisora -> comentario de parecer -> verificador deterministico`.

O certificado nao depende do comentario de aprovacao. O comentario nao cria commit. O verificador nao chama IA, nao corrige codigo, nao dispara testes e nao pede outra auditoria para aprovar a primeira. Um recibo com o mesmo fingerprint pode ser reutilizado depois de revalidar as fontes mutaveis.

O executor e o coletor de pacote nao oferecem `workflow_dispatch`: uma branch selecionada no despacho nao pode escolher o codigo executado pelo publicador. Os eventos `issue_comment` e `workflow_run` carregam o workflow da branch default protegida; `pull_request_target` usa a base protegida e `push` se restringe a `develop`/`main`. Instalar a mesma versao revisada nas bases e na default continua sendo precondicao administrativa, anterior ao uso.

Depois de um run bem-sucedido de `Collect and certify exact-SHA handoff`, o workflow `Prepare neutral independent audit packet` gera o pacote. Para solicita-lo novamente pela interface web, publicar na PR um comentario contendo somente `/solverit-audit-packet`. Abrir o run correspondente em Actions e, quando disponivel, encaminhar apenas o link do resumo `Advisory audit packet preflight` a conversa revisora. A revisao recupera os dois artifacts oficiais pela conexao GitHub de leitura, sem reupload pelo operador, e confere repositorio, PR, issue e SHAs. O comentario solicita coleta, nao constitui parecer nem aprovacao. Falha de identidade, certificado ou politica impede produzir pacote apto.


### Pre-validacao consultiva do pacote e da matriz

Quando a versao estiver instalada na default protegida, o resumo do run identifica
o ZIP tecnico com JUnit e o ZIP neutro por run, artifact e digest, vinculados ao
repositorio, PR, issue/digest, HEAD, base e previa certificados. A SHA do
produtor neutro e conferida separadamente da SHA material. A tentativa e o job
sao exibidos quando o inventario do GitHub permite atribui-los sem ambiguidade;
nao escolher o artifact mais novo nem apagar tentativas antigas. Se o ZIP
estiver ausente, expirado ou ambiguo, consultar o coletor do SHA exato. Quando
somente um check necessario estiver pendente, aguardar o check do mesmo alvo
ficar verde antes de repetir apenas o preparo do pacote. O resumo nao dispara
retries e nao substitui o status do job original.

Se a coleta ja terminou e o readback recusar um dos ZIPs, o resumo identifica o
artifact consultado e distingue identidade divergente de indisponibilidade. Em
divergencia, compare o par exato com os runs protegidos antes de regenerar a
evidencia; em indisponibilidade, confira primeiro acesso ou expiracao no GitHub.
Nao solicite reupload de ZIP oficial acessivel, nem publique mensagens brutas
da API como diagnostico.

A conversa revisora recupera os dois ZIPs diretamente do GitHub e confere os
digests; usa os bytes oficiais sem anexar copias quando eles estiverem acessiveis.
Se nao houver acesso de leitura, informar qual artifact falta. Se a identidade
ou o digest da issue mudou, regenerar a evidencia oficial; nao reaproveitar a
matriz antiga so porque o HEAD e igual. A fonte confiavel do CLI e a versao da
base protegida que contem este piloto, nunca scripts do candidato:

```bash
python -B scripts/review_packet_preflight.py \
  --repository OWNER/REPO --pr NUMERO --issue NUMERO \
  --packet pr-NUMERO/review-packet.json --matrix matriz-proposta.json
```

Quando a preparacao ja tiver proposto a matriz sem anexos manuais, seu responsavel
pode aplicar o preflight acima ou registrar a proposta na PR com marcador
`SOLVERIT_PROPOSED_REVIEW_MATRIX_V1` na primeira linha, seguido do JSON. O
resumo do empacotador protegido valida a matriz da identidade exata apos reler
o comentario e distingue pronta, ausente, ambigua ou incompleta. Se a matriz
so ficar disponivel depois do primeiro run, use `/solverit-audit-packet` para
atualizar apenas o pacote. O marcador proposto nao e uma atestacao e nem inicia
a revisao protegida; nao incluir segredos ou dados pessoais.

A matriz propoe `identity` e `requirements` no formato das linhas do parecer,
com justificativa por requisito, ancoras e tres IDs distintos de controle
(positivo, recusa e regressao). O CLI recompoe o inventario e confere as fontes
e os testes oficialmente aprovados. O campo opcional `historical_pending`
mapeia somente chaves de obrigacoes normativas que realmente dependem de
evidencia historica ausente, com a justificativa correspondente. A nota
permanece consultiva e nao cria bloqueio por si mesma. Matriz incompleta
ou controle sem prova continua bloqueado; o auditor confere se a fonte
normativa exige a evidência historica indicada. A saida distingue pareamento pendente, matriz ausente,
identidade divergente, controles/ancoras faltantes e evidencia historica
indisponivel, com diagnosticos por obrigacao e sem aprovar merito.
`ready-for-independent-review` significa somente completude estrutural;
a conversa separada confere se os testes discriminam o requisito.

Neste piloto, a separacao fica `not-automatically-proven`: nao foi identificado
emissor autenticado, autorizado e distinto da implementacao que vincule os
contextos ao mesmo alvo e evidencia. A rota informativa compara apenas
projecoes de origens autenticadas por um leitor distinto e autorizado, que
nao esta instalado. Os controles sinteticos demonstram recusas para origem
ausente, origem nao confiavel, contexto repetido, identidade divergente e
reuso de outro commit; nao simulam uma atestacao real. Dois links, jobs ou digests nao provam
a separacao. Manter a declaracao explicita prevista na politica, sem exigir
segundo operador nem mudar protecoes. O fluxo so esta em operacao depois
da instalacao confiavel e de um ensaio real: contar transferencias manuais e
registrar separadamente tempo entre CI verde e merge. Nos informes, registrar
o avanco verificavel desde o ultimo retorno, ou a causa real da pausa.

O certificado de handoff emitido por GitHub Actions associa o merge preview
ao HEAD e a base materiais. O valor do evento pode estar atrasado durante a recomputacao do merge
ou ser explicitamente `null` no evento `pull_request.opened`.
Somente o modo de leitura confiavel, autenticado e com pais verificados
pode resolver esse `null`; campo ausente, valor nao nulo malformado
ou replay offline sem preview valido continuam bloqueando. Antes dos
testes do candidato, o produtor confiavel
ativa `SOLVERIT_REQUIRE_LIVE_MERGE_PREVIEW=1` com `GITHUB_TOKEN` somente
leitura, valida pela API autenticada a PR e o objeto Git de merge, e confirma
os pais ordenados (base, HEAD). Grava um evento minimo normalizado nas
evidencias, usado na certificacao material posterior sem repassar o token ao
passo que roda depois dos testes. O job confiavel separado de certificacao
exige novamente a consulta autenticada, a mesma identidade e o mesmo preview,
rejeitando adulteracao do evento normalizado pelo candidato, incluindo
titulo, corpo, numero, issue implicita, base e HEAD originais. As consultas
admitem ate quatro tentativas; ausencia, mudanca de alvo ou objeto antigo
bloqueiam. Replays historicos literais rodam com ambiente sanitizado e nao
reivindicam autoridade para publicar checks.
Se a base ou HEAD mudar, produzir novo certificado e parecer para a
identidade atual; nenhum preview antigo e prova transferivel.

O leitor confiavel recompõe o evento consultando a PR e os objetos Git autenticados.
O preview original do artifact continua sendo validado pelo certificador oficial.
No job de certificacao independente, o snapshot pre-testes conserva o preview
inicial; se o preview utilizado no certificado ou o preview atual diferirem,
o gate confiavel autentica os tres commits Git, os pais ordenados [base, HEAD]
e a tree identica, sem modificar o artifact bruto nem liberar CI incompleta.
Se o certificado tiver sido construido com um terceiro SHA de preview, o leitor
verifica tambem esse objeto Git contra base, HEAD e tree autenticados, sem
alterar o evento original do artifact: usa apenas uma copia temporaria para
o validador legado e registra as tres identidades no recibo.
Se o GitHub recriar o merge sintetico, a reconciliacao e admitida SOMENTE quando
os dois commits Git autenticados possuirem os mesmos dois pais ordenados
(base, HEAD) e exatamente a mesma tree. O SHA original permanece na
identidade do parecer; o pacote registra SHA original, SHA atual, tree,
pais ordenados, digest do evento original e digest ZIP do artifact. Outros
campos do evento normalizado devem coincidir sem substituicao. Base, HEAD,
issue, autor, certificado e testes permanecem exact-SHA, e o leitor reconsulta
o preview imediatamente antes de emitir sucesso. Um commit Git nao encontrado,
parentes invertidos, tree alterada ou base/HEAD movidos bloqueiam. A mudanca
exclusiva de timestamp do commit sintetico nao provoca recertificacao circular.

Somente uma alteracao material ou uma evidencia realmente diferente exige nova revisao. Findings sao consolidados na mesma rodada. Credencial, dossie ou permissao ausente gera BLOCK com causa concreta, nao um ciclo automatico de tentativa.

## Bootstrap seguro de atualizacoes de actions em workflow obrigatorio

O verificador da base confiavel compara o Git blob de cada workflow que produz um
check requerido. Mesmo quando os dois blobs declaram a mesma SHA Git, o verificador exige
bytes base64 presentes e validos e recalcula o Git blob SHA de **ambas** as
respostas antes de aceitar sua identidade. Igualdade de metadados, isoladamente,
nao autoriza o workflow; bytes adulterados ou ausentes bloqueiam. Para mudanca de versao, o unico caso permitido e um **pin-only
migration** preautorizado em
[config/trusted-workflow-pin-migrations.json](../config/trusted-workflow-pin-migrations.json).
A politica deve estar instalada por PR revisada na `develop` e, para a coleta
por `workflow_run`, por release autorizado tambem na `main`, **antes** de
executar a PR que altera o workflow.

O leitor autenticado exige que os bytes da politica no checkout confiavel
coincidam com os bytes e SHA Git obtidos do `base_sha` da PR. Recupera os bytes
base e HEAD de cada workflow requerido e confirma seus Git blob SHAs. Apenas uma
substituicao de linha `uses: actions/setup-python@<40-hex> # vX.Y.Z` descrita
literalmente no manifesto e aceita; todo o resto do arquivo deve permanecer
**byte a byte** igual. Mudancas em eventos, permissao, `run`, comentario,
indentacao, tag movel, outras actions ou ausencia/adulteracao da politica
continuam bloqueadas. A politica do HEAD candidato nao autoriza nada.

O mecanismo e compartilhado por `Verify independent audit (exact SHA)` e pelo
coletor de pacote neutro / verificador de revisao por sessao. Esta excecao
**nao** cria aprovacao, nao muda rulesets, nao elimina testes e nao substitui
certificacao. O bootstrap usa PR propria sem alterar workflows requeridos,
passa por revisao independente e so depois pode ser promovido por release
autorizado para a branch default; enquanto uma dessas etapas faltar, o
comportamento correto e fail-closed. Depois da promocao, a PR de upgrade deve
ser recertificada para a nova base e aprovada em contexto independente.

## Evolucao explicita de workflow obrigatorio

Um workflow obrigatorio pode evoluir alem da migracao de pin, mas somente por
PR atomica com diff explicitamente revisado. As tres condicoes sao cumulativas:

1. **Atomicidade.** A PR altera exatamente um workflow obrigatorio e nenhum
   outro arquivo. Qualquer outro arquivo alterado junto — codigo, teste, doc
   ou segundo workflow — mantem o bloqueio.
2. **Parecer explicito.** O parecer de sessao inclui o bloco opcional
   `workflow_change` com `path`, `head_sha256` (SHA-256 dos bytes novos do
   workflow) e `diff_sha256` (SHA-256 do diff unificado base para HEAD, como
   congelado no pacote). O verificador do parecer confere os dois digests
   contra o pacote autenticado e exige a atomicidade; bloco ausente,
   divergente ou nao atomico invalida o parecer. A auditoria independente
   rele o parecer mais recente do operador autorizado, confere a politica de
   sessao da base confiavel e exige o mesmo bloco antes de aceitar a fonte do
   workflow.
3. **Revalidacao pos-merge.** A mudanca so passa a executar depois do merge.
   Apos o merge em `develop`, os checks devem ser re-executados a partir da
   nova base (proxima PR ou run manual dos workflows afetados) e conferidos
   verdes; se falharem, a mudanca e revertida. O merge nao dispensa essa
   verificacao: o workflow novo so e confiavel depois de provado na base nova.

Na coleta do pacote, ainda nao existe parecer, por isso a diferenca e tolerada
somente pela atomicidade: o pacote congela o diff para o operador revisar, mas
o pacote sozinho nao certifica nada. A certificacao exige o bloco no parecer
(verificador de sessao) e na auditoria independente. PRs para `main` mantem a
regra estrita — nenhuma excecao de workflow, nem pin nem explicita — e a
evolucao chega a `main` somente por release autorizado a partir de `develop`.
O transporte solo (`solo audit attestation`) nao concede a excecao: uma PR de
workflow continua bloqueada nesse transporte. A excecao nao cria aprovacao,
nao muda rulesets e nao substitui certificacao nem auditoria independente.

## Contrato do parecer

Depositar um comentario na PR cujo corpo comece com `SOLVERIT_SESSION_REVIEW_V1`, seguido de quebra de linha e um unico objeto JSON. Nao publicar esse marcador como parte de narrativas ou exemplos operacionais na propria PR.

O JSON usa `schema_version=1`, `identity`, `assurance`, `acknowledgement`, `sessions`, `conclusion`, `blocking_findings`, `limitations` e `requirements`.

O campo opcional `workflow_change` (`path`, `head_sha256`, `diff_sha256`) e
obrigatorio somente quando a PR altera um workflow obrigatorio: ele declara
que o operador revisou explicitamente aquele diff, com os digests conferidos
contra o pacote. Em qualquer outro caso o campo deve estar ausente; bloco
espurio invalida o parecer.

Copiar `identity` do pacote autenticado: repositorio, PR, issue, base ref/SHA, HEAD, arvore do material (`tree_sha`), merge preview e digests de issue/politica. O parecer vincula-se a arvore do material, nao ao commit HEAD: um rebase que preserve a arvore sobre a mesma base nao invalida o parecer; apenas a CI tecnica e re-executada no novo HEAD, com novo handoff. Qualquer mudanca de conteudo (nova `tree_sha`) ou de base invalida o parecer e exige nova auditoria e novo parecer. `assurance` e `operator-attested-session-review`; `acknowledgement` e `separate-context-declared-not-cryptographically-proven`.

No contrato v1 original, `sessions.implementation` e `sessions.audit` sao
referencias reais de conversas fornecidas pelo operador, diferentes entre si,
com `separate_context_attested=true`. O programa **nao autentica sessoes
ChatGPT**; sao declaracoes de processo. Nao inventar IDs de conversas.

### Recuperacao honesta da implementacao quando a conversa foi perdida

A alternativa opcional **nao recria a conversa original**. A politica
`.github/session-review-policy.json`, identica na default `main` e na base
confiavel da PR, precisa declarar explicitamente
`"implementation_provenance":{"mode":"enabled","type":"github-implementation-provenance"}`.
Campo ausente, `disabled` ou forma invalida recusam o novo tipo. A politica
editada na propria branch da PR nao autoriza sua revisao. O contrato de duas
referencias reais v1 permanece aceito, mesmo com a alternativa ativada.

Na revisao da PR cujo material original ainda esteja certificado, obter
`implementation_provenance` do **pacote neutro autenticado**, nao de um
comentario do implementador, e informar em `sessions`:

```json
{
  "implementation": {
    "type": "github-implementation-provenance",
    "original_session_unavailable": true,
    "github": "<copiar o objeto implementation_provenance do pacote neutro>"
  },
  "audit": "https://example.com/REFERENCIA-REAL-DA-CONVERSA-AUDITORA",
  "separate_context_attested": true
}
```

O valor de `github` no exemplo e um marcador documental, nao um objeto valido;
na publicacao deve ser substituido pelo objeto JSON completo autenticado.
O operador afirma honestamente que o chat original nao esta disponivel e
indica uma conversa auditora real, efetivamente separada, com referencia
fornecida por ele. A implementacao jamais emite a propria aprovacao.

O leitor reconsulta a PR/issue, a lista integral de commits materiais e cada
objeto Git de commit do fork point registrado ao HEAD, exigindo cadeia linear ordenada,
sem lacunas ou pais divergentes, mais o artifact de handoff autenticado,
digest ZIP, certificados e checks tecnicos no SHA material. O fork point
precisa ser um ancestral autenticado da base atual, verificado pela API de
compare do GitHub; um avanco de base nao invalida a cadeia enquanto o fork
point permanecer ancestral da nova base e a cadeia material nao mudar.
Merge commits ou historico nao linear nao sao automaticamente aceitos por essa via restrita;
exigem uma evolucao explicitamente revisada da regra, nao inferencia.
A prova de proveniencia registra tambem a `tree_sha` do HEAD: a declaracao
do operador pode referir-se a cadeia anterior quando a arvore for a mesma e
a base for a mesma, com a cadeia atual re-verificada como linear e os checks
tecnicos re-executados no novo HEAD. Uma arvore diferente ou uma base
diferente invalida a declaracao.
Compara todos os campos do registro recuperado ao fato autenticado e repete
a leitura antes de emitir sucesso. Nao confundir a identidade GitHub do autor
com identidade de outro auditor, nem deduzir a existencia de sessao ChatGPT.
A garantia permanece `separate-context-declared-not-cryptographically-proven`.

A auditoria continua cobrindo **cada** obrigacao canonica com analise propria,
fontes `path/start_line/end_line/sha256` no HEAD/base e tres casos JUnit
distintos, aprovados no SHA material: positivo, negativo e regressao.
Ausencia de referencia auditora, falsa atestacao, comentário alterado/excluido,
issue/PR/HEAD incorretos ou handoff sem comprovacao deixam o check bloqueado.

Cada item de `requirements` deve ter o `candidate_key` canonico, uma `analysis` propria, `sources` e `controls`. Cada fonte aponta `path`, `start_line`, `end_line` e SHA-256 do trecho unido por `\n` sem quebra final. Cada controle informa `kind`, `test_case_id` e `rationale`. Exigem-se tres casos distintos: `positive`, `negative` e `regression`, presentes como passed no JUnit do SHA material. Isso verifica vinculos, nao substitui a avaliacao semantica do revisor.

O resultado aprovado exige `conclusion=approved`, `blocking_findings=[]` e `limitations=[]`. Parecer incompleto, anterior ao certificado, editado, de conta nao autorizada ou vinculado a outro alvo nao aprova. A edicao/exclusao revoga o parecer; publicar novo comentario em vez de alterar um aprovado. Um parecer rejeitado mais recente impede voltar a uma aprovacao antiga. Os eventos usam fila explicita `queue: max`, evitando a substituicao silenciosa do evento pendente pela politica padrao de concorrencia do GitHub. A fila da plataforma tem limite de 100 pendencias; cancelamento administrativo ou falha de entrega de eventos exige revalidacao operacional, nao uma alegacao de independencia criptografica.

Esse limite de eventos pendentes nao limita o historico de pareceres no mesmo SHA a 100 registros. O verificador pagina o historico e preserva a ordem das revisoes ao revalidar e reutilizar o check. O orcamento existente de coleta e de 25 paginas, com ate 2.500 registros; inventario maior, truncado ou alterado durante a leitura e recusado explicitamente, sem deixar um novo check pendente nem aceitar historico parcial. A identidade capturada no inicio, o pacote preparado, a leitura final e o SHA de publicacao devem coincidir; qualquer mudanca interrompe a aprovacao.

O comentario da PR e comparado por um snapshot semantico explicito entre a listagem e a consulta individual: ID, corpo integral, autor (ID, login, tipo), URLs REST canonicas de comentario e `issue_url` vinculado a PR autenticada, e timestamps de criacao/atualizacao. Os campos de apresentacao `pin`, `user.avatar_url` e detalhes de `performed_via_github_app` nao alteram a autoridade do parecer e podem diferir entre endpoints. O mesmo snapshot e conferido novamente depois da revalidacao de identidade, permissao, evidencias e ordem dos pareceres, imediatamente antes da publicacao do check. Alteracao material, edicao, exclusao, perda de permissao ou parecer posterior invalido mantem o bloqueio.

Nas varreduras em background de `push` e `workflow_run`, somente PRs
abertas com `draft=false` autenticado no GitHub entram na avaliacao da sessao:
PR draft nao pode ser promovida e nao deve causar falha em um push sem entrega
pendente. Campo `draft` ausente nao equivale a PR pronta. Eventos explicitamente
vinculados a PR ou issue continuam incluindo PR draft para permitir bloqueio e
revogacao; um draft jamais recebe aprovacao positiva por esta excecao.

## Prova da publicação do check (V2)

A URL `/runs/<check-id>` do GitHub não identifica a execução do workflow.
O emissor protegido continua solicitando o URL canônico
`/actions/runs/<run-id>` e mantém a revisão de sessão em seu escopo original.
Depois de criar ou atualizar um check verde, o emissor relê o check exato:
app, ID, SHA, conclusão, fingerprint e recibo integral devem coincidir.

O recibo inclui o localizador de execução e tentativa, protegido pelo seu
fingerprint. Ele não é prova por si só. A execução protegida publica
`session-review-origin-v2-attempt-<n>`, um artefato imutável da tentativa.
Cada arquivo `<check-id>.json` relaciona o ID, o suite e o SHA-256 do recibo
completo ao run/tentativa, sem duplicar o comentário nem seus dados.

Esta etapa independente não ativa um reconciliador, não altera a política
de atestação nem recria artefatos para checks antigos. Um consumidor só
pode aceitar essa rota após autenticar a execução protegida, a origem e
integridade do artefato, o check exato e o comentário/recibo vigentes.

## Marcos de entrega e responsabilidades

| Marco | Evidencia de conclusao | Responsavel e limite |
| --- | --- | --- |
| M1 — implementacao certificada | Codigo, documentacao, testes positivos/negativos/regressoes, gates tecnicos e certificado semantico do SHA material | O implementador produz e valida a entrega. O certificado nao e parecer de uma conversa separada nem prova de instalacao. |
| M2 — adocao operacional | Revisao do SHA certificado em conversa separada; instalacao protegida; caso positivo e negativos reais; leitura das regras efetivas de `develop` e `main` | O operador declara a separacao da revisao; o proprietario autoriza a instalacao inicial e a mudanca administrativa das regras. |

A decisao de fase da issue autoriza adiar os requisitos de revisao operacional, instalacao e migracao de rulesets para depois do handoff M1. O dossie de M1 deve registra-los como `deferred`, citar a decisao e manter `parent_issue_must_remain_open=true` com o alvo da issue. Nao marcar essas obrigacoes como cumpridas por testes locais ou CI. A issue so pode ser encerrada depois das provas de M2.

## Politica e ativacao administrativa

A conta autorizada e definida por **ID numerico e login** na allowlist `operators`. A permissao e verificada novamente no momento da publicacao. O proprietario individual e reconhecido pelos metadados autenticados do repositorio, sem exigir outro usuario ou um segredo administrativo adicional.

Ativar requer alterar `mode` para `enabled` e cadastrar a conta **na base confiavel**, mantendo a declaracao explicita do limite de garantia. O candidato nao pode ativar sua propria politica; os bytes do executor/politica devem coincidir com os da base. As branches default e destino precisam conter as mesmas versoes desses arquivos.

O novo check nao substitui sozinho a regra nativa `required_approving_review_count=1`. A migracao administrativa, depois de aceitar este modelo de garantia, consiste em manter PR obrigatoria, remover a exigencia de outra conta (contagem 0), trocar o check de identidade independente pelo check de sessao e preservar os checks tecnicos, certificacao, atualizacao estrita, bloqueio de force-push e exclusao. Os rulesets #24821474 e #24821457 ja declaravam contagem 0 e o check de sessao em 08/11/2026, mas estavam desativados. O workflow humano legado continuava disparando por `pull_request`; sua execucao automatica foi retirada na issue #186, preservando o evento de review de terceiro, sem apagar seu verificador nem converter resultado de sessao em auditoria independente. O utilitario `scripts/configurar_ruleset.py` agora recusa, antes de qualquer PUT, a reintroducao da revisao de outro usuario quando a base confiavel tiver a politica de sessao habilitada. Isso altera o modelo de confianca; nao e equivalente a uma aprovacao de terceiro.

O bootstrap e uma decisao administrativa unica: a politica antiga, que exige outra conta, nao pode aprovar sua propria substituicao por uma unica conta. Registrar essa decisao, o SHA revisado e as evidencias; nao fabricar check verde nem desativar indiscriminadamente todas as protecoes. A automacao nao altera rulesets e nao faz merge. Enquanto nao houver autorizacao e instalacao protegida, permanece o gate antigo.

### Instalacao sequencial da recuperacao de proveniencia (issue #171)

1. Validar a PR de correcao sobre `develop` com suite focada, suite canonica,
   testes adversariais, handoff e auditoria **realmente separada**. Congelar o
   SHA revisado. Se o gate antigo nao puder validar sua propria substituicao,
   a unica via e bootstrap administrativo **explicito e registrado** pelo
   proprietario com inventario anterior de rulesets, checks e SHAs; jamais
   um check artificial, bypass silencioso ou merge automatico.
2. Instalar os bytes revisados de `scripts/session_review.py`,
   `scripts/session_review_github.py`, `scripts/verify_session_review.py`
   e politica na base confiavel
   `develop`, preservando workflows/required checks/branch protection;
   conferir os SHAs e o comportamento negativo enquanto `main` ainda
   nao estiver sincronizada. Nessa janela, o leitor deve permanecer bloqueado.
3. Promover os mesmos bytes para `main` por release autorizada e
   conferir igualdade byte a byte entre runner/default/base; ler de volta
   regras efetivas em ambas as branches. O opt-in nao entra em vigor por
   existir somente numa branch candidata.
4. Depois da promocao para `develop`, a PR #170 **pode reutilizar** o HEAD
   `cddadea4...` e a cadeia que comecava no parent `2ee50f7...` quando a
   antiga base for um ancestral autenticado da nova base de `develop` e a
   cadeia material nao tiver mudado: o pacote neutro registra o fork point
   (`provenance_base_sha`) e a revalidacao autentica a ancestralidade pela
   API de compare e a equivalencia da arvore do merge preview reconciliado.
   A equivalencia de merge preview nunca autoriza equivalencia de base/HEAD
   ou reutilizacao de certificados por si so. Se a antiga base nao for
   ancestral da nova base (historico divergente), conferir a nova base de
   `develop` e atualizar a branch da PR #170 por **rebase linear sobre essa
   base** (com anuencia explicita para reescrever a branch material),
   preservando o diff e as regras de negocio. Se houver conflitos,
   resolve-los sem bypass; nao usar merge commit nao linear, force-push
   silencioso ou commit vazio. Publicar o novo HEAD apenas pelo
   procedimento autorizado, com CAS/lease e comprovacao dos novos pais Git.
5. Com a cadeia reutilizada, revalidar o pacote neutro contra a nova base
   (ancestralidade do fork point e reconciliacao do preview) e reconfirmar
   que o parecer aprovado continua vinculado a mesma cadeia material; se a
   arvore do merge preview reconciliado divergir, a prova e invalida e o
   caminho completo de recertificacao se aplica: novo HEAD por rebase
   linear, novos testes, **novo** handoff semantico e pacote neutro
   vinculados ao novo base/HEAD, invalidando os digests, evidencias e
   referencias exact-SHA anteriores. Em uma **nova conversa auditora
   separada**, confrontar as 20 obrigacoes canonicas, commits reescritos e
   controles reais; somente parecer completo do operador pode autorizar o
   check. Executar controles positivos e negativos reais de preview refeito,
   adulteracao/revogacao, issue/PR/HEAD, politica, historico Git e permissao
   antes de aceitar M2. Quando `develop` avancar novamente, revalidar o
   pacote contra a nova base em vez de reutilizar a validacao anterior.
   Nao fazer merge automatico da #170 nem fechar a #169 apenas por CI verde.

**Rollback:** conservar snapshot de codigo, politica, rulesets e certificados.
Se a recuperacao falhar, desabilitar o opt-in **nas duas bases** ou reinstalar
os bytes confiaveis anteriores por procedimento autorizado, mantendo os
checks obrigatorios atuais; nao desligar o check de sessao antes de restabelecer
a via anterior. Ler de volta `develop` e `main`, confirmar que a ausencia de
auditoria continua bloqueante e registrar os testes, SHAs e a autorizacao.
Uma reversao ainda bloqueada por falta de parecer e mais segura que aprovar
um resultado sem prova.

Antes da migracao M2, guardar o inventario anterior e o plano de retorno: JSON de rulesets e branch protection aplicaveis, regras efetivas, bypasses, nomes e apps dos required checks, contagem de reviews, revisoes de workflows e bytes/hash da politica em cada base. Registrar tambem o proprietario responsavel e os links da decisao, do certificado e dos runs. Esse snapshot e a referencia do rollback; exemplos de checks neste guia nao substituem as regras reais do repositorio.

### Preparacao da ativacao e observabilidade

Antes de exigir o check de sessao nos rulesets, publicar e revisar a mesma
politica `enabled` com operador explicito nas branches confiaveis `develop`
e `main` (default). Uma politica apenas na branch candidata nao concede
autoridade, e a instalacao inicial exige a decisao administrativa registrada
na issue vinculada e a preservacao dos checks tecnicos existentes.

O workflow de `push` avalia PRs abertas e pode registrar falhas de sessao
para PRs antigas sem o vinculo canonico ou com base ainda anterior a
instalacao. O vinculo deve ser uma linha isolada `Refs #<numero>`,
`Fixes #<numero>` ou `Closes #<numero>`; uma referencia solta no texto,
um ponto final ou varias issues ambiguas nao autorizam a revisao.
A falha deve continuar negando aprovacao, nunca virar `success` por
ausencia de prova. Diagnosticos do GitHub CLI mostram metodo, recurso sem
query e status HTTP quando presente; o corpo de erro e o token permanecem
ocultos.

O check `Verify session review (exact SHA)` so deve ser exigido depois
de prova positiva e negativa real em PR aberta e de read-back das regras
ativas em ambas as branches. Ate la, `mode=enabled` no codigo e apenas
preparacao tecnica: a adocao operacional M2 permanece pendente.

## Rollback do modo de sessao

O proprietario aciona o retorno quando a garantia atestada deixar de ser aceita, houver defeito no verificador ou as provas operacionais falharem. O retorno preserva PR obrigatoria, checks tecnicos, certificacao, atualizacao estrita e bloqueios de force-push/exclusao durante toda a transicao.

1. Suspender novas integracoes e registrar a causa, as PRs/SHAs afetados, os runs e os recibos existentes. Capturar novamente regras efetivas e politica de ambas as bases; conservar o historico de pareceres e certificados.
2. Conferir o snapshot anterior a M2. Se faltar origem verificavel para politica, workflows ou regras anteriores, manter o bloqueio e reconstruir essa evidencia com o proprietario; nao improvisar uma configuracao permissiva.
3. Reinstalar nas bases protegidas a versao revisada dos emissores legados quando necessario, pelo procedimento administrativo autorizado. Restaurar a exigencia de aprovacao humana independente e seus checks, com os mesmos apps/origens do snapshot, **antes de retirar** o required check de sessao. Manter o check de sessao exigido durante essa sobreposicao. Se a via antiga ainda nao puder produzir evidencia valida, a integracao permanece bloqueada.
4. Ler de volta os rulesets, branch protection e regras efetivas de `develop` e `main`. Provar que uma PR sem review humano ou sem check legado valido continua impedida de integrar. A via Ed25519 conserva seu registro, custodia e validacao proprios; o rollback nao a converte em atestacao do operador.
5. Somente depois da protecao anterior estar efetiva, retirar `Verify session review (exact SHA)` dos required checks e desabilitar a politica de sessao nas bases confiaveis/default. Publicar essas alteracoes de forma rastreavel e verificar a igualdade de versoes exigida pelo executor. Recibos antigos continuam historicos e nao concedem aprovacao sob a politica restaurada.
6. Encerrar a transicao apenas com leitura final das duas bases: PR obrigatoria, contagem de reviews restaurada, checks tecnicos e de auditoria/certificacao, atualizacao estrita, bloqueios de exclusao/force-push e bypasses conforme snapshot. Remover qualquer excecao temporaria usada na instalacao e registrar seu read-back. Anexar os resultados dos controles e a comparacao antes/depois a issue operacional.

Um rollback que mantem PRs bloqueadas por falta de revisor ou evidencia e um retorno seguro ainda pendente de operacao. Nao reduzir reviews, desligar rulesets globais, fabricar sucesso nem autorizar merge para tornar o retorno verde. Para readotar o modo de sessao, repetir M2 sobre o SHA certificado corrente; o recibo de uma instalacao anterior nao basta.

## Fluxo técnico da main

Para novas PRs da própria Skill em `main`, a regra de entrega é a da issue #327: issue, implementação e testes focados, PR, CI integral pelo GitHub Actions, auditoria técnica independente em contexto separado e decisão exclusiva do proprietário. Aplicar o perfil [github-evidence-readonly-v1](../auditar-issue/references/github-evidence-readonly.md) com o contrato nativo da main lido na base confiável.

O auditor verifica todos os critérios, identidade e origem dos checks obrigatórios, cobertura e risco; exige controles positivos, negativos ou de regressão pertinentes, sem tripla contagem nominal indiscriminada. Segurança, autenticação, autorização, credenciais, dados e governança exigem controles adversariais proporcionais, não apenas validação documental. CI verde não substitui parecer. Falhas, controles obrigatórios não executados, adulteração, drift ou prova material insuficiente bloqueiam integração. Aproveitar evidências e findings históricos apenas quando pertinentes e vinculados à identidade; após alteração material, revisão complementar do delta e nova CI aplicável, sem transferir veredito.

A auditoria técnica não requer o certificado por sessão, pacote neutro, prova de transporte legado ou check de sessão adicional quando não exigidos pela regra efetiva ou por contrato vigente específico. Não reclassificar um check obrigatório falho ou skipped como success. A escolha da rota e de sua autoridade parte da base confiável; o candidato não pode se aprovar. Não alterar workflows, rulesets ou pins para aplicar esta regra. A manutenção de consumidores fixados a versões anteriores e do legado de sessão não muda por inferência.

## develop, main e provas reais no modelo histórico de sessão

O modo de sessao exige evidencia tecnica autenticada e testes no HEAD de cada
PR, sem aceitar outro PR, issue, base ou SHA. Na `develop`, a selecao e o
workflow de entrega permanecem inalterados: contrato GitHub-native, ou
certificado legado se a base confiavel ainda o exigir. Na `main`, a rota
exige o [contrato nativo proprio](audit/github-native-main-contract.json) na
base protegida; ausencia, outro alvo ou politica antiga bloqueiam sem fallback.

A `main` usa [seu coletor dedicado](../.github/workflows/main-native-evidence.yml)
somente em PRs originadas no mesmo repositorio. O primeiro job coleta
evidencias e testa o HEAD exato em runtime isolado. Somente wheels dos
lockfiles protegidos entram no container sem rede, sem credenciais ou
socket Docker, com usuario sem privilegio, montagens de entrada somente
leitura e ambiente sem comandos do runner. O host registra exit code,
log limitado e XML delimitado. A unica montagem gravavel fora do
container e um tmpfs de resultado do host, com limites de bytes/inodes,
nosuid/nodev/noexec e limpeza ao fim. O segundo job, em runner fresco, nao
executa codigo candidato e valida o ZIP da mesma execucao junto ao
recibo de isolamento. XML e log continuam resultados do candidato,
nao prova independente da verdade dos testes. O atestador autentica GitHub App, run, job, PR, base, HEAD e
fonte exata do workflow, mais digest e unicidade do artefato, preview (pais
ordenados e arvore para equivalencia), issue atual e JUnit sem skips. Nem
este check tecnico nem o pacote neutro declaram aprovacao.

A lista fechada de testes isolados em
[`run_main_evidence_tests.py`](../scripts/run_main_evidence_tests.py)
cobre o recorte de manutencao do fluxo de auditoria/atestacao e os controles
de versionamento. Nao e a suite completa. Os jobs existentes `Structure and
tests` (com a suite completa) e `Offline authorization tests` continuam
obrigatorios no SHA no modelo de certificação por sessão. Nesse modelo, cada requisito precisa de tres controles distintos efetivamente aprovados no ZIP isolado. Essa exigência não se transfere ao fluxo técnico simplificado da main acima. Se um criterio depender
de Docker ou de outra capacidade nao oferecida no isolamento, ele fica
bloqueado, sem substituir testes por skips ou invocar Docker privilegiado.
Uma nova lane exige revisao da politica protegida, prova de isolamento e
controles executados antes de integrar novos alvos; a PR nao amplia sua
propria lista.

A mesma conta GitHub autorizada pode operar as duas conversas, mas a revisao
deve acontecer em um contexto real e distinto. A referencia real da
implementacao continua sendo a via normal. Se a politica protegida habilitar
a recuperacao da referencia perdida, a alternativa depende de cadeia Git
material, linear, autenticada deste mesmo base/HEAD e do mesmo artefato.
Em `main`, a ausencia dessa prova opcional nao impede o pacote neutro;
a atestacao que a escolher, contudo, continua bloqueada sem a prova. Uma
promocao com historico nao linear deve usar as referencias reais, sem
inventar links. A declaracao nao alega segundo humano nem prova
criptografica de independencia.
Somente o atestador protegido continua publicando
`Verify session review (exact SHA)`. O contrato de release, os gates de
versao, a autoridade de merge e a promocao `develop` → `main` permanecem
separados e inalterados. Uma declaracao de sessao nao arrasta certificacao de
outra PR nem substitui os requisitos proprios de release.

**Instalacao inicial:** a base antiga nao possui o novo produtor e nao pode
atestar a propria PR de instalacao por meio de codigo candidato. Registre
issue e verifique fora do candidato o diff, HEAD, base, preview e suite
tecnica. Se nenhuma instalacao ordinaria puder cumprir o check antigo, a
decisao administrativa precisa ser previamente autorizada, restrita a um
unico alvo exato e auditada; nao desligar rulesets globais nem usar excecao
de outro PR. Nao tratar instalacao como prova de funcionamento pelo GitHub.

Reconciliar as fontes compartilhadas nas duas bases protegidas e na
default com os mesmos bytes auditados; conferir seus hashes e regras
efetivas antes e depois. A ponte temporaria da #198 so pode usar a
`main` protegida ainda no merge corretivo imediato da #223: PR merged
unica associada ao commit, `Refs #223`, branch local de instalacao
`fix/223-protected-parity-enrollment`, pais ordenados `a9e0ffe4…` (#221) e
HEAD autenticado do instalador; a arvore do merge deve ser a do HEAD.
Antes de qualquer uso da ponte, o proprietario registra diretamente na
issue #198, apos essa instalacao, um unico comentario nao editado. A
primeira linha e `SOLVERIT_PARITY_ENROLLMENT_V1`; as linhas seguintes
contem um objeto JSON estrito com estes campos:

- `schema_version`: inteiro `1`;
- `repository`: `crgasparoto-br/skill`; `issue`: inteiro `198`;
- `pull_request`: numero da PR aberta de paridade;
- `base_sha`, `head_sha`, `merge_preview_sha`, `tree_sha` e
  `installed_main_sha`: SHAs completos lidos no GitHub para aquele alvo.

O dispatcher le o inventario paginado da issue fixa, rele o comentario por
ID, confere o proprietario numerico e o mesmo corpo no no GraphQL, que deve
confirmar ausencia de edicao. Sinal ausente, comentario editado, removido
ou mais de um registro bloqueiam a ponte. O inventario autenticado de PRs
deve mostrar uma unica PR aberta para a branch local
`chore/198-sync-corrected-main-session-parity`; o evento apenas desperta esta PR ja
registrada. O HEAD tem pai unico igual a `develop` protegida fixada. O
preview tem pais ordenados base/HEAD; preview e HEAD tem a mesma arvore
da instalacao. Outra identidade ou regeneracao de preview impede reutilizar
o registro, ainda que a arvore seja igual. A copia pristina do verificador
fixado roda em processo separado, nunca carrega codigo candidato e rele
estado e hash do registro antes de executar e antes de cada escrita de
check. Isto e autorizacao de roteamento, nao parecer ou aprovacao.

GitHub nao torna leitura do comentario, publicacao de check e merge uma
transacao. Se retirar a autorizacao, nao mesclar; confirme nova avaliacao
do check protegido no alvo e releia registro/identidade imediatamente
antes do merge. Um check anteriormente verde nao substitui essa leitura.
A transicao nao pede suspensao de regras de `develop`. Depois da
paridade, a ponte deixa de qualificar, deve ser retirada por revisao
protegida, e a igualdade volta a ser a unica via de rotina. Nao usar
checks da janela como prova final. Com ambos os lados instalados,
exigir uma PR ordinaria para `main` com os checks de release aplicaveis
e o recibo exato emitido pelo App, mais controles de falta/edicao do
parecer, drift, ausencia de policy e workflow/artifact estrangeiro.
Confirmar tambem a rota `develop` por um alvo distinto. Alteracao futura
do proprio workflow produtor nao estabelece sua propria autoridade pelo
mesmo run; requer instalacao protegida antes do uso da versao nova.

Antes de ativar o required check, comprovar em execucao real o caso positivo e os negativos de adulteracao, exclusao de parecer, mudanca de issue, base/HEAD e permissao. Os testes automatizados exercitam a implementacao, mas **nao sao evidencia de que um auditor real revisou esta PR**.

A issue permanece aberta ate completar a certificacao da entrega e a adocao operacional. O implementador desta migracao nao publica o proprio parecer como revisao separada. A PR nao e declarada aprovada por CI verde, pacote neutro ou recibo de pre-auditoria.

### Publicador confiavel com duas branches

O publicador do workflow `Publish certified handoff (trusted)` executa
exclusivamente codigo da `main` e, quando nenhum `--base-ref` explicito
e fornecido, seleciona `develop` ou `main` por meio do registro
**autenticado** da PR no GitHub, nao por campos manipulaveis do evento.
Depois, `target_from_event` revalida estado, SHA, origem, path do
workflow e a base selecionada; eventos antigos ou alterados bloqueiam.
Bases diferentes sao permitidas apenas na interface de configuracao
explicita para repositorios consumidores, nunca pela autodeteccao.

Esse ajuste e condicao de M2 para que PRs de release contra `main`
nao sejam interpretadas como PRs contra `develop`.


### Recuperacao de checks e staging de resultados

No reprocessamento de comentarios, uma tentativa de reabrir um check que
o GitHub ja registrou como `completed` pode conservar o estado terminal.
O emissor exige identidade exata do check antigo e, somente nessa condicao,
publica novo check `in_progress` para impedir que o resultado anterior
permaneça indevidamente como o mais recente. Mudanca de identidade bloqueia
sem fallback. O novo check depende de revisao real e evidencias: nunca e
marcado como `success` pela ausencia de review.

Em `pull_request_target`, o preflight valida `pull_request.head.repo.full_name`
antes de criar qualquer Check Run; PRs de fork não iniciam esse gate. Em
`workflow_run` de PR, valida o repositório do evento, `head_repository` e o
`head_sha`, depois inicia o preflight antes da descoberta live. A resolução une
as PRs do evento às associações autenticadas de `/commits/{sha}/pulls` e só
mantém uma PR cuja cabeça atual ainda seja exatamente o SHA do evento. Se o
HEAD avançou, a descoberta falhou ou não há alvo elegível, o check antigo do
evento termina em `failure`; ele não permanece `in_progress` nem autoriza o
novo HEAD. O mesmo ID preflight é passado à avaliação, incluindo a consulta
inicial da PR; falhas inesperadas após a descoberta também finalizam esse check
em `failure`. A única exceção deliberada é a espera por checks técnicos ainda
pendentes, que conserva o estado `in_progress` para retomada por `workflow_run`.
`neutral` não é usado para evitar que a ausência de um alvo seja interpretada
como aprovação por uma regra de required status check.

O publicador da `main` usa `git add -f --` exclusivamente nos caminhos
autorizados pelo certificado, porque `.audit/` esta corretamente no
`.gitignore` do repositorio. Nao se modifica o ignore global nem se
aceitam caminhos de codigo fora da allowlist. A CI de `main` isola
`GITHUB_REF_NAME` e `GITHUB_ACTIONS` nos testes de versionamento com
repositorio sintetico; o gate de release sobre o checkout real continua ativo.


### Estados retornados pela Checks API no bootstrap M2

O executor confere a identidade do check em `head_sha` e `id` autenticados,
mas o GitHub pode devolver `completed/failure` imediatamente apos uma
escrita de inicio. Esse resultado e **bloqueante**, nao uma aprovacao:
a verificacao prossegue e publica conclusao final somente apos as fontes
e o parecer atestado serem revalidados. `queued` e `in_progress` sao
permitidos apenas sem conclusao. Estados `completed/success`,
`completed/neutral`, `completed/skipped`, conclusoes antecipadas e
identidades divergentes sao sempre recusados. O diagnóstico expõe apenas
a classe do estado, nao corpo de API, token ou entrada do operador.


### Read-back pos-push do publicador confiavel

O GitHub pode devolver temporariamente o HEAD anterior da PR depois de um
`git push` concluido, enquanto os metadados de commit ja estao visiveis.
O publicador repete a leitura por um numero limitado de tentativas com
espera curta. O resultado so e aceito se a PR estiver aberta, na mesma base,
com o filho `result-only` exato, parent material exato e **todos** os arquivos
exatamente na allowlist. Um terceiro SHA, base alterada ou timeout bloqueiam
a publicacao. O guard terminal de pos-publicacao continua sendo executado
apos a leitura confirmada; a espera nao concede nenhuma aprovacao.


### Isolamento entre handoff legado e auditoria por sessao

Quando a politica `.github/session-review-policy.json` estiver `enabled` na
branch default **e com os mesmos bytes na base autenticada da PR**, o
publicador de `workflow_run` nao cria um novo commit `result-only`.
O workflow de certificacao continua obrigatorio e o auditor de sessao
consome diretamente o artefato e os checks do **HEAD material imutavel**.
Isso evita a corrida entre o coletor neutro e um novo commit que mudaria
o alvo enquanto o revisor ainda le os arquivos e faria falhar o exact-SHA.

A selecao da modalidade consulta a politica pela API autenticada no SHA da
base e exige coincidencia byte a byte com a politica do codigo confiavel da
default branch; nunca deriva de marcador ou conteudo da PR. Politica
invalida, identidade divergente, arquivo ausente apenas de um lado ou
erro de acesso bloqueiam em vez de degradar silenciosamente. Somente
repositorios sem politica nos dois lados ou com politica explicitamente
`disabled` preservam a publicacao do filho de resultados como antes.
O sucesso da etapa de roteamento nao emite parecer, certificado artificial
ou check aprovado. O fluxo de sessao permanece obrigado a verificar todo
o pacote real e a revisao em conversa separada.

## Ensaio de aceitacao M2 com HEAD estavel

Este ensaio de revisao web so e valido com a politica de sessao autenticada e
instalada com os mesmos bytes na default `main` e na base `develop`.
A certificacao semanticamente vinculada ao SHA material deve ficar verde
antes da coleta do pacote neutro. O pacote confirma os 16 candidatos e
controles reais, mas nao constitui o parecer de outra conversa.

O operador revisa o pacote em uma conversa ChatGPT realmente separada da
implementacao, declara a separacao com referencias reais e registra o
parecer `SOLVERIT_SESSION_REVIEW_V1` no GitHub. O emissor verifica fontes,
controles, conta GitHub e SHA; sucesso sem comentario autorizado continua
bloqueado. Depois do caso positivo, os ensaios reais de adulteracao,
revogacao e mudanca de alvo devem retirar a aprovacao. Revalidar todas
as regras antes da ativacao dos rulesets; nenhum ensaio desta secao
substitui o parecer independente.

