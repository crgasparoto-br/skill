# Generalizacao de aprendizado operacional

## Quando ler este arquivo

Ler ao classificar uma rejeicao, fechar learning event ou provar replay deterministico.

## Índice

- [Objetivo](#objetivo)
- [Separacao obrigatoria](#separacao-obrigatoria)
- [Learning event em toda rejeicao](#learning-event-em-toda-rejeicao)
- [Continuidade da mesma rejeicao](#continuidade-da-mesma-rejeicao)
- [Promocao de aprendizado sistemico](#promocao-de-aprendizado-sistemico)
- [Genericidade obrigatoria](#genericidade-obrigatoria)
- [Fechamento](#fechamento)
- [Procedimento por fase](#procedimento-por-fase)
- [Gatilhos e invariantes do control plane](#gatilhos-e-invariantes-do-control-plane)
- [Replay deterministico vinculado ao checkout](#replay-deterministico-vinculado-ao-checkout)

## Objetivo

Transformar uma rejeicao concreta em defesa reutilizavel sem acoplar a Skill a repositorio, produto, issue, PR, branch, SHA, framework ou caminho especifico.

## Separacao obrigatoria

Manter dois niveis distintos:

1. Evidencia local da entrega: pode conter repositorio, issue, PR, SHA, arquivos, caso literal e logs. Persistir em `.audit/entregar-issue/`.
2. Regra promovida da Skill: deve conter somente a classe generalizada da falha, sinais estruturais, familias de risco, prevencao, deteccao e controles transferiveis.

Nunca copiar identificadores concretos do nivel 1 para regras, referencias ou testes permanentes da Skill.

## Learning event em toda rejeicao

Toda rejeicao independente deve produzir `learning-closure.json`, mesmo quando nao houver alteracao permanente de Skill. Consumir a identidade emitida pela auditoria: em `source_event`, registrar obrigatoriamente `kind=independent-rejection`, o mesmo `rejection_id` estavel fornecido pelo auditor, `finding_ids` quando existirem e, quando houver relatorio persistido, `audit_report_sha256`. Nao inventar nem rederivar `rejection_id` de SHA, numero de finding ou timestamp; se a auditoria nao fornecer essa identidade, tratar a entrada como `contract-mismatch` e nao publicar novo handoff. O mesmo `rejection_id` deve aparecer em `audit-escape-closure.json/source_audit`; nenhuma classificacao dispensa esse vinculo.

Classificar o evento como:

- `implementation-only`: defeito local sem lacuna sistemica no processo. Exigir regressao no repositorio e justificar por que nenhuma regra global e necessaria.
- `systemic-escape`: finding que escapou de parecer interno favoravel, handoff incorreto, gate ausente, regra ambigua ou falha de composicao. Exigir promocao de aprendizado generico.

## Continuidade da mesma rejeicao

Quando uma reauditoria provar `same-finding-still-open` e reutilizar explicitamente o mesmo `rejection_id`/finding ID, nao criar um segundo `learning-closure` conceitual para o mesmo evento. Atualizar a evidencia de remediacao do evento existente e manter a rejeicao aberta ate o exact replay/controle exigido passar. Um novo learning event exige finding materialmente novo ou rejeicao nova apos fechamento real da anterior.

## Promocao de aprendizado sistemico

Para `systemic-escape`, exigir:

- `escape_class` sem referencia a dominio concreto;
- `generalized_failure_pattern`;
- `plausible_wrong_implementation`;
- sinais/termos estruturais de ativacao;
- familias de risco aplicaveis;
- um controle reutilizavel com ID estavel;
- uma regra de prevencao e uma de deteccao;
- ao menos dois `transfer_cases` em superficies distintas e sinteticas;
- mudanca de Skill de prevencao e de deteccao quando o mesmo candidato havia sido aprovado internamente;
- testes genericos que falhariam antes da mudanca.

Se a regra so puder ser descrita citando a issue original, ela ainda nao foi generalizada e nao pode ser promovida.

## Genericidade obrigatoria

Em campos promovidos e testes permanentes, proibir:

- numero de issue/PR real como chave do teste;
- slug de repositorio real;
- SHA de candidato;
- branch real;
- caminho de arquivo do sistema que originou o finding como requisito da regra;
- nome de produto, entidade de negocio ou frase literal que seja necessaria apenas para reproduzir o caso de origem.

Fixtures permanentes devem usar nomes sinteticos como `canonical_adapter`, `specialized_adapter`, `public_entrypoint`, `tenant_a`, `historical_period` e equivalentes.

## Fechamento

Executar `scripts/validate_learning_closure.py` para validar o evento. Quando houver promocao de Skill, executar tambem `scripts/validate_skill_genericity.py --skill-root .` e a suite da Skill/ecossistema antes de novo handoff.

O validador aplica cinco regras bloqueantes sobre asset permanente: teste numerado por issue, regra historica derivada de issue, caminho absoluto de host, identificador concreto em prosa Markdown e host externo concreto. Identificador dentro de trecho ou bloco de codigo e exemplo delimitado e nao bloqueia; dominio reservado de exemplo e o mecanismo correto para host ilustrativo. A regra de caminho cobre raiz POSIX de home/mount e raiz de usuario Windows, e nao uma letra de unidade solta, que nao pode ser distinguida de sequencia de escape em texto arbitrario.

## Procedimento por fase

**Remediacao eficiente**

11. Para toda **nova** rejeicao independente, consumir o `rejection_id` emitido pela auditoria e produzir `learning-closure.json` com `source_event.kind=independent-rejection` e o mesmo `source_event.rejection_id`; anexar a rejeicao ao fechamento aplicavel. Quando uma reauditoria declarar `same-finding-still-open` e reutilizar explicitamente o `rejection_id` anterior, tratar como continuacao do mesmo evento: atualizar a remediacao existente sem criar novo learning event, novo escape ou controle herdado duplicado. Nunca inventar ou rederivar identificador para fazer o handoff passar. Classificar `implementation-only` ou `systemic-escape`; somente o sistemico exige promocao generica com casos de transferencia e mudancas permanentes de prevencao/deteccao.
12. Quando houver alteracao permanente de Skill, executar `scripts/validate_skill_genericity.py --skill-root .`; teste numerado por issue, regra historica derivada de issue, caminho absoluto de host, identificador concreto em prosa ou host externo concreto bloqueiam o ciclo. Identificador dentro de trecho ou bloco de codigo e exemplo delimitado, nao prosa normativa, e dominio reservado de exemplo e o mecanismo correto para host ilustrativo.

## Gatilhos e invariantes do control plane

**Autoridade e invariantes**

13. Toda rejeicao independente deve possuir `rejection_id` estavel, aparecer explicitamente em `audit-escape-closure.json` e produzir `learning-closure.json`; `implementation-only` dispensa apenas promocao global, nunca o fechamento do escape. Nunca criar regra permanente acoplada a repositorio, produto, issue, PR, branch, SHA ou path concreto.
14. Antes de adicionar novo invariant global, tentar representa-lo em risk family/gate existente conforme `references/gate-registry.md`.

**Remediacao**

8. Se uma auditoria independente encontrou finding bloqueante em candidato antes aprovado internamente, classificar primeiro `targeted-remediation|systemic-remediation`. Para targeted, fechar exatamente o caso literal e superficies diretamente impactadas; para systemic, fechar a **classe do escape** com casos irmaos, teste preventivo, controle adversarial reutilizavel e fortalecimento de prevencao + deteccao. Nao promover um defeito local a sistemico apenas porque houve audit escape.


## Replay deterministico vinculado ao checkout

Para um gate cujo comando literal vincula o HEAD rejeitado ao checkout, a
variante `subject-bound-command-replay` e reconhecida para diagnostico,
**nao habilitada para fechamento** no contrato vigente. O parecer adverso
original precisa declarar `failed_gate.identity_binding` com
`kind=environment-assignment`, `role=checkout-head`, a variavel
`*_HEAD_SHA` e um mapa nao vazio `immutable_inputs` (paths Git de oraculos,
fixtures ou contrato imutavel e seus SHA-256). O comando original e seus bytes
de log adverso permanecem intocados. O executor reexecuta o mesmo comando,
substituindo exclusivamente o unico valor SHA da atribuicao inicial declarada;
nao ha suporte a shell composto, escapes, argumentos alternativos ou
substituicao global de SHA. O validador exige historia Git completa, base
autenticada, ancestralidade rejeitado→material, e os mesmos blobs dos inputs.

Registrar `execution_receipt` em `revalidation` com os SHA-256 dos comandos
original e reexecutado, digest do parecer, rejection/finding, repositorio,
issue/PR, base, HEAD auditado e executado, mapa de inputs, exit 0 e log bruto
com digest calculado, incluindo cabecalho factual CHECKOUT_HEAD_SHA e COMMAND_SHA256
seguido da saida capturada. Um log stale, de outro alvo ou alterado nao fecha o gate.
A igualdade estrutural do recibo nao prova que o comando foi executado, nem
que o exit ou o log foram produzidos pelo checkout. O validador recusa sempre
esse fechamento sem uma rota de execucao autenticada estabelecida no contrato
confiavel. Um teste sintetico verde, uma chave gerada pelo candidato, um
registro anexado ao recibo, ou assinatura verificavel apenas contra esse
registro nao constituem tal rota. A Skill nao executa comandos arbitrarios do
parecer, nao cria assinatura, nao usa uma flag de registro como nova autoridade
e nao transforma diagnostico consistente em READY.

O replay deterministico legado tambem exige procedencia de execucao:
identidade do material, comando original e novo, exit code e saida devem
provir de mecanismo autenticado, nao de seu proprio ledger. Comando simples,
hash, tag, branch, flag, variavel ou helper opaco podem testar outra revisao.
Por isso nenhuma heuristica lexical concede fechamento; inclusive igualdade
literal, recibo autocertificado, prova sintetica ou replay manual verde ficam
BLOCK no validador standalone. Os bytes brutos do comando permanecem preservados.
O unico caminho de replay atualmente autenticado e a pos-condicao canonica
ja prevista: preparacao bloqueada, fonte Git ancestral da base confiavel,
allowlist e reexecucao independente do gate, seguida da verificacao integral
do ledger no certificado final. A preparacao ou transicao pura de registros
nao e autoridade. Nao aceitar keys de prova informadas pelo candidato.
Uma remediacao genuinamente comportamental sem failed_gate deterministico
mantem seus controles existentes, sem reivindicar replay.

A classificacao depende dos bytes originais sem ambiguidade. Rejeitar chaves
JSON duplicadas em qualquer objeto, inclusive ocorrencias anuladas por null,
aliases escapados, manifestos e payloads de artefatos em shards; digest
recalculado nao remove ambiguidade. Nao reescrever o parecer, ate mesmo para
normalizacao. Fonte, ledger, manifesto ou historico de rejeicao observavel
exigem recertificacao; omitir a flag booleana nao autoriza ignora-los.
Ausencia de evidencia externa completa nao se converte em prova de inexistencia.
A declaracao legada `verified-no-rejection` nao e um inventario externo
autenticado; a ausencia de sinal contrario permite apenas os controles
legados de primeira entrega, nunca a certificacao de replay. Material Git
apresentado para verificacao de historico precisa ser completo e consultavel
no SHA exato, com base autenticada; root nao-Git, historia rasa ou origem
ambigua bloqueiam.

Para habilitar futuramente a variante, especificar e aprovar separadamente um
executor confiavel: allowlist/adapter definido na base protegida; planejar
comando e argv exatos, ambiente fechado sem secrets/egress, stdin fechado,
runtime/dependencias e blobs imutaveis, B/H/preview/checkout, oraculo, saida e
exit reais. O atestado tem de vir do runner/autoridade autenticada pelo contrato,
nao do produtor, e ser verificado contra o Git exato e o parecer original.
A rota existente de postconditions e limitada a seus gates confiaveis e o
coletor nativo prova a suite definida, nao um replay arbitrario. Sem extensao
normativa independente e implementacao testada do executor, manter o finding
aberto, inclusive quando a reexecucao manual foi verde. A auditoria independente
continua obrigatoria e nao e implicada por atestado tecnico.
