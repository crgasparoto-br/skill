# Preflight de certificado de handoff

> **Escopo:** este preflight e obrigatorio somente quando `audit_transport=certified-handoff`. Antes dele, resolver o transporte por `references/native-github-audit-contract.md`. Em `native-github-audit`, ausencia de `.audit/entregar-issue` nao e blocker.

## Quando ler este arquivo

Consultar antes de validar ou remediar um handoff `certified-handoff`, inclusive quando o certificado declara a primeira rejeicao canonica assinada.

## Objetivo

Evitar gastar auditoria independente em pacote sem readiness e validar corretamente o `result-only-child`.

## Índice

- [Quando ler este arquivo](#quando-ler-este-arquivo)
- [Objetivo](#objetivo)
- [Regra](#regra)
- [Pos-condicao de certificacao](#pos-condicao-de-certificacao)
- [Artefato herdado da base](#artefato-herdado-da-base)
- [Result-only child](#result-only-child)
- [Falha e recuperacao](#falha-e-recuperacao)
- [Runtime e CI](#runtime-e-ci)
- [Artefatos transport-sharded](#artefatos-transport-sharded)
- [Issue-local scope](#issue-local-scope)
- [Auditor registry anchor](#auditor-registry-anchor)
- [Procedimento obrigatorio](#procedimento-obrigatorio)

## Regra

Antes de descoberta ampla, resolver `.audit/entregar-issue/handoff-ready.json` no head e no SHA imutavel da base. Se ambos existirem, comparar bytes/blob Git antes de atribuir o arquivo ao candidato. Depois validar o pacote corrente com `<AUDIT_SKILL_ROOT>/scripts/check_delivery_preflight.py`; no fluxo por bytes, passar `--base-certificate` quando o caminho existir na base.
O agregador deve resolver o validador de certificado pelo root instalado da Skill em `<AUDIT_SKILL_ROOT>/scripts/validate_handoff_certificate.py`; nunca procurar esse script no repositorio auditado.

Validar sempre:

- versao contratual e proveniencia da Skill produtora;
- `evidence_profile=light|standard|critical` (ausente em certificado legado => `critical`);
- hashes dos artefatos exigidos pelo perfil;
- identidade material, target semantico e politica de publicacao;
- `CODE-GROWTH-001` quando certificado como aplicavel.

Artefatos por perfil:

- `light`: `specification_snapshot` + `requirement_closure` e controles especializados explicitamente certificados;
- `standard`: acima + `standard_evidence` exact-material-head;
- `critical`: acima + `requirement_attack_matrix`, `risk_saturation`, `inherited_controls` e artefatos especializados aplicaveis;
- qualquer perfil cujo `scope.issue_changed_paths` toque codigo: `codebase_grounding` exact-material-head; a aplicabilidade e recalculada do escopo certificado e nao pode ser rebaixada pelo certificado;
- rejeicao independente anterior: sempre exigir `audit_remediation` + `audit_source_result`; usar perfil de risco real. Exigir `critical` + `audit_escape_closure` + `learning_closure` + historico somente quando `remediation_mode=systemic-remediation|mixed-remediation`.

## Pos-condicao de certificacao

Preparacao nao e certificado final: rejeitar `phase=preparation` e o inventario
`prepared_artifacts`, inclusive quando os campos de compatibilidade historica
contenham `schema_version=2` e `status=ready`. Essa vista existe somente para
executar o gate historico dependente; nao libera auditoria nem publicacao.

Quando houver `postcondition_proof`, conferir a cadeia de
`CERTIFICATE-POSTCONDITION-001` com os bytes materializados e a fonte Git confiavel.
Passar `--source-repository-root` ao agregador de preflight. Conferir o comando
original, a execucao factual, os hashes e a transformacao restrita entre a
preparacao imutavel e o fechamento final. A mesma opcao tambem permite recalcular
as referencias de codigo no checkout material.

No fallback por connector, booleanos de um manifesto semantico nao substituem a
prova de replay. Fornecer tambem `--artifacts-dir` e `--source-repository-root` a
`check_connector_preflight.py`. Se o runtime nao puder materializar esses inputs,
registrar a limitacao e usar os fallbacks de runtime; nao converter a falta de
prova em sucesso. Uma prova materializada inconsistente continua bloqueando.

## Artefato herdado da base

Um `handoff-ready.json` presente no head nao e automaticamente handoff da entrega corrente. Quando o mesmo caminho ja existir no SHA imutavel da base:

1. comparar o objeto do head com o objeto da base por bytes exatos ou `git_blob_sha`;
2. se forem identicos e o `subject` pertencer a outro target, classificar `inherited-base-artifact`;
3. nao executar o preflight semantico desse pacote como se tivesse sido produzido pela PR atual;
4. considerar que o handoff do target atual **nao foi produzido**: `delivery-not-ready`, `reason=handoff-not-produced`;
5. usar `recovery_scope=handoff-only` quando o material head atual permanece estavel e nao ha escrita material posterior que exija novo freeze;
6. reservar `fresh-handoff-required` para certificado estrangeiro efetivamente introduzido/alterado pela entrega corrente ou para target estrangeiro que nao seja simples estado herdado da base.

A igualdade deve ser estabelecida contra SHA imutavel da base, nunca contra branch mutavel. Nome/caminho iguais sem igualdade de bytes/blob nao comprovam heranca.

## Result-only child

Para schema v2, o modelo canonico e `base -> material M -> handoff H`. O certificado em `H` certifica `M`.

1. Ler `identity.material_head_sha=M`.
2. Obter remotamente parent e changed paths de `H`.
3. Exigir `parent(H) == M` e somente paths de `certificate_commit_policy.allowed_paths`.
4. Usar `M` como SHA das evidencias materiais e `H` como `published_handoff_head_sha`.
5. Path material, parent divergente ou target estrangeiro invalida o certificado.

A igualdade `parent(H) == M` e a `allowed_paths` sao invariantes do handoff terminal. Nao aceitar equivalencia narrativa, hash de arquivo isolado ou descricao da PR como substituto da relacao Git observada remotamente.

## Falha e recuperacao

- handoff do target atual nao produzido, inclusive quando o unico arquivo encontrado e um `inherited-base-artifact`, com material head ainda corrente: `handoff-only`;
- material head ainda corrente e falta somente pacote/filho terminal: `handoff-only`;
- houve escrita material posterior: `post-write-refreeze`, `requires_refreeze=true`;
- subject/target pertence a outra entrega: `fresh-handoff-required`.

Quando o resultado for `delivery-not-ready` por ausencia ou staleness do certificado em `delivery_origin=direct-entregar-issue`, devolver `return_control_to=entregar-issue` e distinguir o motivo: `reason=handoff-not-produced` quando o pacote nao foi publicado e `reason=handoff-stale` quando o pacote existe mas nao cobre mais a identidade corrente. Nunca usar `handoff-only` quando houver drift material; nesse caso exigir `post-write-refreeze`. Se a CI exact-SHA do `material_head_sha` corrente ja estiver terminal verde, incluir `next_phase=finalize-after-ci`; isso permite que `entregar-issue` retome diretamente o fechamento terminal, preservando o `recovery_scope` como piso de recuperacao. Para `delivery_origin=delivery-v2`, nao emitir `return_control_to=entregar-issue`; preservar ownership do controller V2. `auditar-issue` nunca deve chamar `corrigir-ci` para recertificar o mesmo material SHA.

Nao iniciar suite cara quando o certificado falhar. O certificado e indice de readiness, nao conclusao da auditoria.

## Runtime e CI

Incapacidade exclusiva do runtime de materializar/rodar o validador e `audit-runtime-limitation` (`INCONCLUSIVA`), nao finding da issue.

CI pendente nao substitui certificado: o handoff deve existir antes do retorno da entrega. Com certificado valido e CI ainda pendente, seguir normalmente para o preflight de gates e classificar o estado remoto de forma separada; sem certificado, manter `delivery-not-ready`.

## Artefatos transport-sharded

Quando uma entrada certificada declarar `artifact_transport.format=base64-shards-v1`, validar o manifesto e todas as partes via `scripts/audit_artifact_io.py`, comparar `sha256` fisico e `logical_sha256`, e somente entao executar os gates semanticos. Parte ausente/adulterada e `delivery-not-ready`; incapacidade exclusiva do runtime de obter a parte e `audit-runtime-limitation`.

## Issue-local scope

Quando o certificado declarar `scope`, obter por fonte remota o compare `scope.work_item_start_sha..identity.material_head_sha` e exigir igualdade exata com `scope.issue_changed_paths` e com `scope.issue_delta_sha256`. Separar esse conjunto do diff amplo da PR. `subject.issue_number` deve corresponder ao snapshot; `subject.pull_request_number` deve corresponder a PR auditada. PR e issue sao identidades diferentes mesmo quando a invocacao original foi feita pelo numero da PR.

## Auditor registry anchor

Quando o certificado declarar a visao `derived_rejection`, executar o agregador com `--trusted-auditors <registro do operador>` e o fallback connector-native com a mesma flag. As duas copias viajam como artefato do candidato e so servem de conveniencia: sem o registro do operador a barreira recusa (`auditor must supply the trusted registry; the candidate cannot anchor its own origin`) e, com ele, a copia declarada precisa ser byte-identica, senao recusa (`certificate trusted registry differs from the operator registry`). Um pacote montado pelo proprio produtor com auditor, relatorio e visao proprios nao fecha sem esse registro externo. Certificado que declara visao sem `first_escape_bootstrap` tambem e recusado, em vez de ignorar a visao em silencio.


## Procedimento obrigatorio

**Vinculo de identidade antes de consumir o pacote.**

Somente quando `audit_transport=certified-handoff`, antes de consumir qualquer pacote `.audit/entregar-issue`, provar o vinculo semantico com o alvo resolvido: em schema v2, `subject.repository/work_item_kind/work_item_number/pull_request/base_ref/head_ref` deve corresponder ao target; em todo schema, `specification-snapshot.repository/issue` deve confirmar o trabalho corrente. Antes de atribuir uma divergencia de target ao candidato, comparar `handoff-ready.json` do head com o mesmo caminho no SHA imutavel da base. Se o objeto for identico e o subject pertencer a outra entrega, classificar como `inherited-base-artifact`: o handoff corrente nao foi produzido (`reason=handoff-not-produced`, `recovery_scope=handoff-only` quando nao houver drift material). Somente divergencia de target que tenha origem na entrega corrente usa `fresh-handoff-required`. Para certificado schema v2, distinguir `material_head_sha` do
`published_handoff_head_sha` result-only; para schema v1, ambos coincidem.

**Sequencia obrigatoria do preflight.**

Se o classificador devolver `certified-handoff`, exigir e validar `.audit/entregar-issue/handoff-ready.json` conforme `references/handoff-certificate-preflight.md`. Resolver primeiro por fonte remota o target atual (`repository`, `work_item_kind`, `work_item_number`, PR quando houver, `base_ref`, `head_ref`) e tratar essa resolucao como autoridade sobre qualquer `.audit` herdado. Antes de validar um certificado encontrado no head como pertencente ao candidato, consultar o mesmo caminho no SHA imutavel da base e comparar bytes/blob Git. Se o certificado estrangeiro ja existia identico na base, ele e `inherited-base-artifact`, nao handoff produzido pela PR: considerar o handoff do alvo atual ausente, usar `reason=handoff-not-produced` e `recovery_scope=handoff-only` quando nenhuma escrita material posterior exigir refreeze. Quando a matriz declarar evidencia quantitativa, exigir tambem `evidence-provenance.json` e provar
`subject_sha == material_head_sha`; `head_sha` reescrito na matriz nao substitui proveniencia da execucao. Suportar tanto schema v1 exact-head quanto schema v2 `result-only-child`; schema v2 exige `subject` semanticamente vinculado ao target e todo schema exige `specification-snapshot.repository/issue` coerente com o target resolvido. No schema v2, coletar parent e changed paths do head publicado antes do preflight e auditar o `material_head_sha` certificado. Certificado realmente ausente, stale, produzido pela entrega mas vinculado a target estrangeiro, com parent/path/identidade divergente ou hash inconsistente retorna `REPROVADA` por `delivery-not-ready` sem consumir descoberta ampla ou suites caras. Distinguir a recuperacao: `handoff-only` para handoff nao produzido ou quando falta somente pacote/filho terminal sem drift material; parent divergente/path material/cadeia material posterior exige `post-write-refreeze` e `requires_refreeze=true`;
target estrangeiro originado na entrega corrente exige `fresh-handoff-required`.

No modo `certified-handoff`, resolver primeiro o root do pacote **da Skill `auditar-issue`** e executar `<AUDIT_SKILL_ROOT>/scripts/check_delivery_preflight.py` como portao unico de readiness, passando obrigatoriamente `--repository`, `--work-item-kind` e `--work-item-number` e, quando conhecidos, `--pull-request`, `--base-ref` e `--head-ref`; quando o mesmo caminho existir no SHA imutavel da base, materializar tambem esse `handoff-ready.json` e passar `--base-certificate` para permitir classificacao deterministica de `inherited-base-artifact`. `scripts/...` nunca significa caminho dentro do repositorio auditado. Ler `references/runtime-resource-resolution.md` antes da execucao. Materializar os artefatos `.audit/entregar-issue/` em workspace efemero quando vierem de connector remoto, preservando bytes exatos, e passar esses caminhos ao script. O agregador deve propagar automaticamente `evidence-provenance.json` certificado para o
preflight de saturacao. Em reauditoria, materializar tambem os snapshots imutaveis anteriores de `audit-escape-closure.json` e `inherited-controls.json` e passa-los ao agregador via `--previous-closure` e `--previous-inherited-controls`; o `learning-closure.json` corrente deve ser resolvido do proprio certificado e encaminhado ao validador de reauditoria. Nao substituir esse portao por inspecao manual parcial dos mesmos artefatos.

Se a transferencia de bytes exatos falhar, carregar obrigatoriamente a secao [fallback connector-native](references/runtime-resource-resolution.md#fallback-connector-native-por-snapshot-git-imutavel), seguir a sequencia do snapshot Git imutavel e executar seu preflight. Retornar `INCONCLUSIVA` por `audit-runtime-limitation` somente quando ambas as rotas falharem em obter a evidencia obrigatoria. Isso nao e `delivery-not-ready` e nao gera finding contra a issue.

Em `certified-handoff`, CI remoto ainda `pending-no-run`, `queued`, `in_progress` ou `waiting` nunca e justificativa para ausencia do certificado: o produtor deve publicar o handoff antes de retornar depois do freeze. Com certificado valido e CI pendente, seguir para o preflight de gates e classificar o estado remoto separadamente; sem certificado, manter `delivery-not-ready` e usar `handoff-only` somente quando nenhuma evidencia de material drift existir. Se a CI exact-SHA do `material_head_sha` ja estiver terminal verde e a pendencia for apenas recertificacao/handoff, devolver tambem `next_phase=finalize-after-ci`; nao pedir nova rodada de `corrigir-ci` para o mesmo SHA material.

Depois do certificado, antes do preflight proporcional, executar `scripts/check_normative_section_coverage.py` sobre o `specification-snapshot.json` e a `requirement-closure.json` certificados. Esse controle deve rederivar por parser proprio todos os itens de lista em secoes normativas (`Escopo/Scope`, `Requisitos/Requirements`, `Criterios de aceite/Acceptance criteria`, `Invariantes/Invariants`), ignorar secoes explicitamente nao normativas (`Fora de escopo/Out of scope`, `Referencias/References`) e bloquear qualquer item ausente da closure; nao reutilizar o extrator do produtor. Depois aplicar o preflight proporcional de `references/evidence-profiles-audit.md`. Em `standard`, executar `scripts/check_standard_evidence.py`; em `critical`, aplicar `references/delivery-saturation-preflight.md`; em `light`, nao exigir artefatos pesados ausentes por design. Todos esses artefatos sao indice, nao evidencia conclusiva.

**Perfil certificado antes da auditoria ampla.**

Antes de uma auditoria ampla em `certified-handoff`, validar o `evidence_profile` certificado: `light` usa closure + gates aplicaveis; `standard` exige `standard-evidence.json`; `critical` exige matriz de ataques, saturacao e controles herdados. Se a closure/rederivacao revelar risco critico incompatível com perfil menor, reprovar por `delivery-not-saturated` antes de provas caras. Validar tambem `CODE-GROWTH-001` quando certificado.

**Resultado de readiness na entrega.**

Em `certified-handoff` de origem `direct-entregar-issue`, para `delivery-not-ready` causado apenas por certificado ausente/stale, incluir `return_control_to=entregar-issue`, `reason=handoff-not-produced|handoff-stale` e o `recovery_scope` derivado da identidade: `handoff-only` para material head estavel, `post-write-refreeze` com `requires_refreeze=true` para drift material, ou `fresh-handoff-required` para target estrangeiro; sem sugerir mudanca funcional. Quando a CI exact-SHA do material corrente ja estiver terminal verde, incluir ainda `next_phase=finalize-after-ci`.
