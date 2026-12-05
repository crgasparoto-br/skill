# Preflight, retry e reconciliacao

## Quando ler este arquivo

Carregar no preflight unico, antes de qualquer operacao externa de uma etapa (clone, instalacao, leitura remota, escrita de commit/comentario/PR, observacao de CI, execucao de browser ou de testes) e sempre que uma dessas operacoes falhar, expirar ou tiver resultado incerto.

## Preflight de capacidades por etapa

Cada etapa declara as capacidades que precisa antes de executar qualquer acao. O preflight produz, por capacidade, um dos quatro estados:

- `PASS`: capacidade disponivel, com evidencia objetiva (comando, exit code, resposta remota ou artefato lido).
- `FAIL`: capacidade necessaria ausente; a etapa bloqueia com impedimento real, salvo fallback declarado.
- `SKIP`: capacidade nao necessaria para a etapa corrente, com motivo explicito.
- `UNKNOWN`: nao foi possivel observar a capacidade (timeout, resposta ambigua, permissao nao determinavel); tratar como indisponivel ate nova evidencia.

Executar `scripts/preflight_capabilities.py --stage <etapa> --capabilities <config/capabilities.json> --out <capability-preflight.json>`. O relatorio registra etapa, capacidade, estado, evidencia, impacto e fallback aplicado; nao substitui o `runtime_resource_preflight.py`, que continua obrigatorio para confirmar os scripts do repositorio antes de qualquer execucao.

## Matriz de capacidades

| Capacidade | Operacoes | Evidencia de PASS | Fallback declarado |
| --- | --- | --- | --- |
| `repository-read` | ler issue, docs, codigo, git log | leitura bem-sucedida de arquivo/pagina canonica | `artifact-bundle` a partir do pacote fornecido |
| `repository-write` | commit, push, comentario, PR | resposta remota com SHA/ID confirmado | `connector-only` por `references/github-connector-write-fallback.md` |
| `immutable-identity` | congelar e conferir SHA material | SHA remoto reconferido apos escrita | bloqueio: nao existe identidade imutavel |
| `evidence-execution` | rodar validadores e gates | exit code zero com hash de evidencia | `return-unknown` quando a capacidade declarar `BLOCK` |
| `ci-read` | observar workflows/checks | run/job/step lidos com SHA exato | `return-unknown` para CI |
| `visual-validation` | validar interface em browser real | captura/asserção do browser | `UNKNOWN` explicito, sem declarar visual aprovado |
| `test-execution` | rodar testes locais | suite/check com exit code e hash | `return-unknown` ou evidencia remota equivalente |
| `issue-read` | ler issue e comentarios | corpo e comentarios lidos com data | bloqueio de readiness |

Os estados de indisponibilidade permitidos (`missing_state`) e o comportamento correspondente (`fallback`) sao os declarados em `config/capabilities.json`; nenhuma etapa pode inventar estado mais permissivo que o contrato.

## Classificacao de falhas

Executar `scripts/classify_failure.py --failure <falha.json> --attempt <n> --deadline <segundos> --out <failure-classification.json>` e usar a classificacao para decidir entre retry, fallback, reconciliacao ou bloqueio.

| Classe | Sinais tipicos | Retry | Acao do controlador |
| --- | --- | --- | --- |
| `transient` | 5xx, reset de conexao, timeout sem escrita iniciada, lock temporario | sim, limitado | repetir com backoff ate o limite |
| `rate-limited` | 429, `Retry-After`, quota momentanea | sim, respeitando `Retry-After` | aguardar e repetir |
| `permanent-config` | comando inexistente, dependencia faltante, schema invalido | nao | corrigir configuracao ou bloquear |
| `permission` | 401/403, token sem escopo, protegido por branch | nao | bloqueio com causa externa declarada |
| `external-outage` | status page, indisponibilidade confirmada do provedor | sim, com prazo | fallback ou impedimento real |
| `uncertain-write` | timeout durante escrita, resposta perdida | nao sem reconciliar | reconciliar antes de qualquer repeticao |
| `unknown` | erro sem classificacao deterministica | nao | bloquear com diagnostico e uma nova hipotese |

Falha de CI de codigo, teste ou lint nao e falha de infraestrutura: pertence ao `ci-remediation-loop` de `corrigir-ci` e nunca vira `transient`.

## Politica de retry

Retry so vale para operacao elegivel (leitura, ou escrita idempotente com chave natural) do owner corrente, dentro do limite de tentativas e do deadline da etapa.

- limite padrao de 3 tentativas por operacao, nunca por etapa inteira;
- backoff exponencial com jitter completo (base 2 s, teto 30 s), respeitando `Retry-After` quando presente;
- deadline explicito por operacao e por etapa; esgotado o deadline, a etapa registra impedimento real e nao continua tentando;
- nunca intercalar retry com polling de CI de outro owner;
- nunca repetir escrita material (commit, comentario, PR, force-update) sem reconciliacao previa;
- retry nao reabre etapa ja concluida, nao reinicia discovery e nao apaga evidencia de tentativas anteriores.

## Reconciliacao pos-escrita

Toda escrita material e tratada como possivelmente aplicada quando a resposta for perdida. Antes de repetir, reconciliar:

- commit/push: reler o head remoto e comparar com o SHA material esperado ou com a arvore publicada;
- comentario: procurar o marcador idempotente no comentario e no fingerprint da decisao;
- PR: consultar PR aberta pela branch/head e comparar `headRefOid`, base e numero;
- blobs/shards: reler o manifest publicado e comparar digests;
- resultado terminal: reler `published_handoff_head_sha` e `current_head_sha` antes de qualquer nova publicacao.

Reconciliacao encontrada significa sucesso, nao repeticao. Reconciliacao ausente depois do deadline significa escrita nao aplicada e permite uma nova tentativa elegivel. Estado ambiguo apos reconciliacao e `BLOCK`.

## Diagnostico por componente

Registrar no relatorio da etapa o componente que falhou e a evidencia objetiva:

- checkout/git: versao, branch, remoto, profundidade do clone e erro literal;
- dependencias: gerenciador, arquivo de lock, plataforma e mensagem de resolucao;
- leitura remota: endpoint, status HTTP, rate limit restante e resposta;
- escrita remota: operacao, alvo, idempotency key e resposta;
- CI: run id, SHA observado, status dos jobs e passo que falhou;
- browser/visual: URL, viewport, tempo de carga e erro do driver;
- testes: comando, cwd, SHA, duracao, exit code e hash da saida.

Diagnostico nunca inclui segredo, token ou credencial; referencias a segredo usam apenas o nome logico.

## Limites

O preflight nao cria servico de longa duracao, fila, worker, retry em background nem segundo controlador. Toda espera acontece dentro da invocacao corrente, com deadline, e termina em execucao, fallback declarado ou impedimento real registrado no resultado da etapa.
