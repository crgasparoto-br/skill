# Fechamento obrigatorio de audit escape

## Quando ler este arquivo

Ler ao fechar uma rejeicao independente ou ao diagnosticar o envelope de uma rejeicao antes do bootstrap da primeira ausencia.

## Índice


- [Procedimento por fase](#procedimento-por-fase)
- [Objetivo](#objetivo)
- [Aplicabilidade](#aplicabilidade)
- [Fechamento da classe, nao do sintoma](#fechamento-da-classe-nao-do-sintoma)
- [Artefato obrigatorio](#artefato-obrigatorio)
- [Regra de reenvio](#regra-de-reenvio)

## Objetivo

Impedir ciclos `auditar -> corrigir caso literal -> auditar novamente` quando uma auditoria independente encontra defeito material em candidato antes aprovado internamente. Um `audit_escape` demonstra lacuna dupla: prevencao deixou o defeito entrar e deteccao interna nao o distinguiu.

## Aplicabilidade

Ativar para toda rejeicao independente que bloqueie release, nova auditoria ou invalide identidade/handoff anteriormente considerado apto, inclusive falhas de produto, delivery-state, evidence freshness, freeze/refreeze e certificate drift. A classificacao `implementation-only` dispensa promocao de regra global, mas nao dispensa o fechamento explicito da rejeicao no ledger. Consumir o finding estruturado sem redescobrir requisitos nao afetados.

## Fechamento da classe, nao do sintoma

Antes de editar, registrar:

- `escape_id` e finding de origem;
- `source_audit.rejection_id` estavel, igual ao `source_event.rejection_id` de `learning-closure.json`; quando a rejeicao listar `finding_ids`, vincular cada finding a pelo menos uma entrada do ledger;
- `escape_class` generalizavel;
- implementacao plausivel errada que passou no gate interno;
- fronteira exata em que o controle deveria ter falhado;
- caso literal reproduzivel;
- no minimo dois `sibling_cases` baratos que variem uma dimensao relevante;
- `required_attack_dimensions`: conjunto minimo de ataques que a proxima entrega deve provar, cada um com `risk_family`, `surface` e `dimension`;
- `prevention_change` e `detection_change`;
- teste preventivo que falharia antes da correcao;
- controle adversarial reutilizavel com ID estavel;
- `trigger_terms`/sinais para reconhecer a classe em issues futuras;
- `required_risk_families` que devem ser saturadas quando o padrao reaparecer.

Nao considerar fechado quando somente o fixture ou branch literal do finding foi corrigido. Para classes que podem atravessar mais de um canal, `required_attack_dimensions` deve cobrir superficies distintas quando a arquitetura as expuser. Dois casos `environment` nao fecham uma classe que tambem pode ocorrer em `filesystem`, credential store persistente, artifact ou identidade de processo.

## Artefato obrigatorio

Produzir `.audit/entregar-issue/audit-escape-closure.json` como ledger cumulativo do work item, com uma entrada por escape. Antes de novo freeze, carregar o fechamento do handoff anterior e preservar todos os `escape_id` anteriores; novos escapes sao anexados, nunca substituem entradas antigas. Para a rejeicao independente mais recente, exigir correspondencia deterministica entre `learning-closure.json/source_event.rejection_id` e ao menos uma entrada `source_audit.rejection_id`; se `finding_ids` forem declarados, todos devem estar representados. Executar `scripts/validate_audit_escape_lineage.py --closure ... --previous-closure ... --require-previous` e `scripts/validate_independent_rejection_closure.py --learning-closure ... --closure ...` em reauditorias.

### Bootstrap da primeira rejeicao com historico ausente

Nao presumir snapshot anterior quando a primeira rejeicao de um alvo ainda nao tinha
ledger. O modo `certified-handoff` admite `--first-escape-audited-sha` no builder
*somente* com rejeicao independente, relatorio da auditoria vinculado ao mesmo
repositorio/issue/PR e checkout ou bundle Git autenticado do consumidor em
`--source-repository-root`. O validador `verify_first_audit_escape.py` compara
o commit auditado com o material atual, exige ancestralidade e examina os
caminhos canonicos do ledger tanto no commit anterior quanto no atual e percorre
o historico alcancavel do material, incluindo alteracoes dos shards. A exclusao
de um ledger antes ou depois da rejeicao nao constitui primeira ausencia.

Um ledger global compartilhado de **outra** issue nao e o historico da issue
atual: a Skill valida o subject exato e todos os shards fisicos antes de
classifica-lo como `foreign-target`. Um ledger da mesma issue (mesmo com outra
PR), um ledger sem subject verificavel, a falta do Git/autenticidade, SHA
invalido ou parentesco desconhecido **bloqueiam** o bootstrap. Com ledger
anterior do mesmo alvo, manter `--previous-audit-escape-closure` e a regra
monotonica anterior, nunca alternar para o bootstrap. No produtor de Actions,
os bytes logicos do snapshot devem corresponder a um ledger Git historico
ancestral da rejeicao (ou do filho result-only autenticado e declarado no
parecer original). Todos os IDs observados na historia do mesmo alvo devem
estar no snapshot; um ledger fabricado apos a rejeicao nao e fonte historica.
Os modos sao mutuamente exclusivos; nenhuma ausencia pode ser inferida de JSON
fornecido pelo produtor.

#### Ledger global legado sem subject

A ausencia de `subject` nao prova outro alvo. A recuperacao e permitida apenas
quando o caller fornece o SHA da base PR autenticada, anterior ao commit
auditado, e o Git completo demonstra uma publicacao historica inequívoca no
alcance dessa base: filho direto result-only do SHA material registrado no
ledger, certificado final com digest fisico/logico e tamanho exatos do ledger,
snapshot da especificacao autenticado no mesmo filho e identidade
repositorio/issue/PR consistente. Exigir base historica Git existente e
ancestral do material, merge preview existente com pais ordenados base/material
e arvore igual ao material, inicio de escopo ancestral, paths/digest do delta
exatos; tipos de identidade e politica result-only validados. Campo de fase
presente deve ser final; autoridade presente deve ser boolean true literal,
nunca inteiro ou null. A falta de objeto historico (inclusive preview) bloqueia,
mesmo com historia atual completa. O leitor registra SHA de publicacao,
base/preview historicos, digests e base confiavel em `legacy_foreign_proofs`;
nao reescreve ledger nem converte certificado historico em parecer independente.

Metadados introduzidos apenas pelo candidato, prova ausente/ambigua, sujeito
inconsistente, mesma issue/PR, conflitos ou Git incompleto continuam bloqueando.
A busca percorre a historia da base e do material, inclusive ledgers apagados.
Ledgers legados particionados sem prova completa de todos os shards continuam
bloqueados; a rota de subject explicito preexistente nao muda. A base deve vir
do alvo remoto autenticado, nunca do certificado que se pretende aprovar.


### Rota canonica autenticada e representacao derivada

O envelope legado continua aceito como antes. A rota canonica autenticada usa o
parecer externo assinado (schema 3) como reprovacao: `canonical_rejection.py` em
`auditar-issue` verifica a assinatura Ed25519 contra o registro de auditores
confiaveis, classifica a primeira fronteira divergente e deriva uma visao
`derived-rejection-v1` com o digest dos bytes originais, o digest do payload
assinado, o vinculo da assinatura, a identidade normalizada, o `rejection_id` e o
digest dos achados. Repositorio, issue e commit vem assinados; o numero da PR vem
do transporte autenticado que levou o parecer. A visao e produzida por
`derive_canonical_rejection.py`; nenhum campo e inferido e nenhum byte e
reescrito.

O leitor `verify_first_audit_escape.py` recebe a visao em
`prove_first_audit_escape(..., derived_rejection=..., trusted_auditors=...)` e
prova a origem no proprio contexto de entrega: `signature_proof` confere a
assinatura Ed25519 do parecer contra o registro confiavel (chave habilitada,
autorizada para o repositorio e com o fingerprint declarado), exige que o digest
do payload assinado seja o dos bytes recebidos e so entao compara a visao com
esses bytes. Sem registro, com chave desabilitada ou ausente, com bytes alterados
depois da assinatura, com repositorio/issue/PR/commit divergente ou com achado
acionavel omitido, o resultado e bloqueio com `frontier=<codigo>` e sem ecoar
valores do documento. O parecer assinado precisa ser uma reprovacao: parecer
aprovado, mesmo assinado, e recusado com `frontier=format-incompatible` e nunca
vira "primeira rejeicao". A visao precisa cobrir os quatro campos do alvo
esperado; o numero da PR vem do transporte e nao esta na assinatura, por isso
conta como vinculo declarado, nao como fato assinado; PR sem vinculo bloqueia. Registro com `key_id` repetido e tratado
como indisponivel, porque uma chave ambigua nao prova origem, e uma assinatura com
outro algoritmo nunca sai como verificada.

Cinco pontos recebem a visao e o registro por `--derived-rejection` e
`--trusted-auditors`: `build_handoff_certificate`, `validate_handoff_certificate`,
`validate_handoff_readiness`, `check_reaudit_readiness` e
`validate_audit_escape_lineage`. O builder registra os dois arquivos como
artefatos do certificado (`derived_rejection` e `trusted_auditors`), e toda
barreira pos-escrita os recupera dali: `validate_terminal_handoff` os repassa a
linhagem e ao readiness, e `check_delivery_preflight`, `check_connector_preflight`
e o historico revisado do produtor Actions provam a mesma origem em processo. Sem
a visao declarada, o envelope legado segue exatamente o caminho anterior: nenhum
check, permissao ou criterio de independencia muda.

A verificacao nao depende do ambiente de auditoria instalado: `ed25519_verify`
implementa somente a verificacao da RFC 8032, sem chave privada e sem rede, e os
testes a comparam com a implementacao de referencia nos vetores da RFC e em
chaves geradas. Um registro ausente ou ilegivel na CLI de derivacao ou na CLI de
linhagem devolve UNKNOWN (saida 3), nunca uma reprovacao nova.

`evidence_present` distingue `true` (fornecido), `false` (ausente) e `unknown`
(indisponivel). Somente `true` mantem a fronteira em `ok`: coleta parcial preserva
a reprovacao e os achados ja comprovados, nomeia o componente indisponivel e
mantem o gate bloqueado. Ausencia nunca vira aprovacao, e falha transitoria de
leitura permanece UNKNOWN, nunca uma nova reprovacao do codigo.

O diagnostico registra em `trace` a primeira fronteira divergente: formato
esperado e observado, identidade, origem, digest dos bytes e do payload,
hipotese, controle discriminante, impacto e causa (`schema-incompatibility`,
`invalid-origin-or-bytes`, `target-divergence`, `mandatory-evidence-unavailable`
ou UNKNOWN). Causa nao demonstrada fica UNKNOWN; o envelope existente e
reutilizado, e a propria auditoria nunca e diagnosticada como defeito do
candidato.

Num caso consumidor ja diagnosticado com envelope `legacy-verdict`, o achado
A-002 e o alvo auditado continuam reaproveitaveis como achado comprovado. Falta
a nova emissao canonica assinada em contexto separado, vinculada a repositorio,
issue, PR e commit, e os fechamentos de remediacao, aprendizado e escape. O
publicador permanece desligado, nenhum dado ou credencial do consumidor e usado e
a PR do consumidor nao e mesclada por este fechamento.

Diagnostico do envelope de rejeicao: `diagnose_audit_source()` em
`verify_first_audit_escape.py` classifica o relatorio sem reescreve-lo e sem
inferir campos ausentes. Formatos reconhecidos: `legacy-canonical` (envelope
com `status: rejected`, `head_sha` no nivel superior e `identity` completa),
`legacy-verdict` (emissor que registra `verdict: REPROVADA` sem `status`),
`external-audit-v3` (relatorio do emissor externo, assinado ou nao) e
`controller-audit-v5` (parecer de controlador com `verdict: Reprovado`). A
primeira fronteira divergente e uma de `ok`, `format-incompatible`,
`origin-unproven`, `bytes-mismatch`, `partial-collection` ou `target-mismatch`
(com a hipotese, o controle discriminante e o impacto em `trace`): envelope
incompativel com o contrato canonico bloqueia o leitor; emissao assinada sem
verificacao contra o registry de auditores confiaveis tem origem nao comprovada
e tambem bloqueia; envelope ok sem a evidencia obrigatoria de certificacao
(`audit-remediation`, `learning-closure`, `audit-escape-closure`) e coleta
parcial e continua bloqueado; divergencia de alvo bloqueia. Um `verdict` de
reprovacao mapeia para rejeicao somente no diagnostico, nunca reescreve o
arquivo original, e a ausencia de prova nunca vira aprovacao. A proxima acao
para fronteira de formato ou origem e reemitir a auditoria canonica em contexto
separado; para coleta parcial, fornecer a evidencia obrigatoria faltante. O
diagnostico ok no envelope nao e certificacao: a prova de primeira ausencia no
Git continua obrigatoria.

O builder inclui `first_escape_bootstrap` no certificado, com SHA de referencia
e caminhos examinados. O validador do certificado e o guard terminal refazem
as consultas ao Git por SHA, conferem relatorio da rejeicao e subject e recusam
qualquer divergencia. Na publicacao de um novo result-only child, o ledger
anterior do material parent continua exigindo snapshot exato por bytes; quando
o Git prova que pertence a outro alvo, seus IDs nao sao exigidos no novo ledger.
O modo `native-github-audit` nao publica nem usa este protocolo `.audit/`.

O objeto raiz deve declarar `subject.repository`, `subject.issue_number`, `subject.pull_request_number` (ou `null` em entregas sem PR) e `subject.material_head_sha`, sempre vinculados ao alvo atual. Todos os campos devem existir e ter o tipo exato: strings para repositorio/SHA, inteiros (nunca booleanos ou strings numericas) para issue/PR, e `null` explicito sem PR. Um `source_audit` historico ou a localizacao do arquivo nao provam pertencimento.

Formato de cada entrada:

```json
{
  "subject": {"repository": "example/consumer", "issue_number": 123, "pull_request_number": 124, "material_head_sha": "<SHA material atual>"},
  "escape_id": "A-001",
  "escape_class": "role-secret-boundary-leak",
  "source_audit": {"head_sha": "...", "rejection_id": "audit-rejection:synthetic-001", "finding_id": "A-001"},
  "plausible_wrong_implementation": "Filter environment variables but leave another cross-role secret channel readable.",
  "literal_case": {"procedure": "...", "status": "passed", "evidence": "..."},
  "sibling_cases": [
    {"id": "env-reciprocal", "surface": "environment", "dimension": "reciprocal-role", "status": "passed", "evidence": "..."},
    {"id": "fs-cross-read", "surface": "filesystem", "dimension": "cross-role-file-readability", "status": "passed", "evidence": "..."}
  ],
  "required_attack_dimensions": [
    {"risk_family": "authorization", "surface": "environment", "dimension": "env-secret-filtering"},
    {"risk_family": "authorization", "surface": "filesystem", "dimension": "cross-role-file-readability"}
  ],
  "prevention_change": {"skill_or_code": "...", "evidence": "..."},
  "detection_change": {"skill_or_gate": "...", "control_id": "...", "evidence": "..."},
  "trigger_terms": ["..."],
  "required_risk_families": ["authorization"],
  "status": "passed"
}
```

Exigir evidencia no SHA final para caso literal e casos irmaos. `status=passed` somente quando prevencao e deteccao foram fortalecidas, todas as `required_attack_dimensions` foram incorporadas a `requirement-attack-matrix.json` e todos os controles obrigatorios passaram. Depois, executar `scripts/merge_audit_escape_patterns.py` para incorporar a classe, as dimensoes obrigatorias e os sinais ao catalogo e registrar os controles em `inherited-controls.json`.

## Regra de reenvio

Nao congelar nem encaminhar para nova auditoria independente enquanto qualquer escape estiver `open`, `failed`, `not-run`, sem `required_attack_dimensions` suficientes ou com uma dimensao obrigatoria nao coberta no novo SHA. Depois do fechamento, executar novamente o gate adversarial interno completo afetado. A auditoria independente seguinte deve confirmar a defesa, nao ser a primeira a executar uma nova superficie da mesma classe.

## Procedimento por fase

**Remediacao eficiente**

9. Produzir `audit-escape-closure.json` cumulativo para cada escape e exigir `status=passed` mais `required_attack_dimensions` cobertas no novo SHA; preservar todos os `escape_id` do fechamento anterior e bloquear qualquer remocao silenciosa; incorporar cada `escape_class`, suas superficies/dimensoes obrigatorias em `audit-escape-pattern-catalog.json` e seus controles em `inherited-controls.json` antes de novo freeze/handoff.
