# Preflight, retry e reconciliacao

## Quando ler este arquivo

Carregar no preflight unico, antes de qualquer operacao externa de uma etapa (clone, instalacao, leitura remota, escrita de commit/comentario/PR, observacao de CI, execucao de browser ou de testes) e sempre que uma dessas operacoes falhar, expirar ou tiver resultado incerto.

## Indice

- [Preflight de capacidades por etapa](#preflight-de-capacidades-por-etapa)
- [Matriz de capacidades](#matriz-de-capacidades)
- [Classificacao de falhas](#classificacao-de-falhas)
- [Politica de retry](#politica-de-retry)
- [Reconciliacao pos-escrita](#reconciliacao-pos-escrita)
- [Diagnostico por componente](#diagnostico-por-componente)
- [Limites](#limites)

## Preflight de capacidades por etapa

Cada etapa declara as capacidades que precisa antes de executar qualquer acao. O preflight produz, por capacidade, um dos quatro estados:

- `PASS`: capacidade disponivel, com evidencia objetiva (comando, exit code, resposta remota ou artefato lido).
- `FAIL`: capacidade necessaria ausente; a etapa bloqueia com impedimento real, salvo fallback declarado.
- `SKIP`: capacidade opcional (`skippable=true` no config) comprovadamente nao exigida pela etapa corrente; exige `justification` e `evidence` objetiva. `SKIP` sem prova vira `UNKNOWN` (`skip-without-proof`) e `SKIP` de capacidade obrigatoria vira `UNKNOWN` (`skip-not-allowed`), nunca readiness.
- `UNKNOWN`: nao foi possivel observar a capacidade (timeout, resposta ambigua, permissao nao determinavel); tratar como indisponivel ate nova evidencia.

Executar `scripts/preflight_capabilities.py --stage <etapa> --capabilities <config/capabilities.json> --plan <execution-plan.json> --identity <identidade.json> --adapter <local-git|connector-only|artifact-bundle> --evidence <observacoes.json> --out <capability-preflight.json>`. As capacidades exigidas partem do mapa `stages` do config e sao ampliadas pelo plano, pela PR de identidade tipada e pelo adaptador efetivo; o conjunto nunca e reduzido por ausencia de declaracao.

O gate visual ou pedido pos-implementacao de verificacao de interface do plano canonico v2 acrescenta `visual-validation` na etapa de especialidades. Uma hint remota/CI sem PR canonica nao comprova a rota. Em connector-only, registre no preflight somente observacoes obtidas nesta rodada de um conector autenticado, vinculadas ao repositorio, issue e, quando aplicavel, PR/base/HEAD. Ler um check no HEAD comprova `ci-read`, mesmo quando o check falhou; nao comprova CI verde, escrita, execucao de testes ou validacao visual. Sem observacao idonea, use `UNKNOWN` ou o bloqueio definido pelo contrato; nao fabrique evidencias para completar inventario. O relatorio registra etapa, capacidade, estado, evidencia, impacto e fallback aplicado; nao substitui o `runtime_resource_preflight.py`, que continua obrigatorio para confirmar os scripts do repositorio antes de qualquer execucao.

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
| `concurrency-drift` | 409, drift de identidade/contexto, conflito concorrente | nao | reconciliar e reclassificar identidade antes de escrever |
| `evidence-invalid` | evidencia ausente, stale ou invalida | nao | recolher evidencia valida no SHA material |
| `runtime-interrupted` | interrupcao do host ou cancelamento | nao | retomar do checkpoint valido e registrar o ultimo estado observado |
| `unknown` | erro sem classificacao deterministica | nao | bloquear com diagnostico e uma nova hipotese |

Falha de CI de codigo, teste ou lint nao e falha de infraestrutura: pertence ao `ci-remediation-loop` de `corrigir-ci` e nunca vira `transient`.

## Politica de retry

Retry so vale para operacao elegivel (leitura, ou escrita idempotente com chave natural) do owner corrente, dentro do limite de tentativas **por owner** (`--owner`, `--owner-attempt`) e do deadline da etapa. O limite de um owner nunca autoriza outro owner a repetir a mesma operacao.

- limite padrao de 3 tentativas por operacao, nunca por etapa inteira;
- backoff exponencial com jitter completo (base 2 s, teto 30 s), piso de 1 s, respeitando `Retry-After` quando presente;
- deadline explicito por operacao e por etapa; se o Retry-After for invalido ou nao deixar janela positiva para executar a tentativa, bloquear sem antecipar o retry; esgotado o deadline, registrar impedimento real;
- nunca intercalar retry com polling de CI de outro owner;
- nunca repetir escrita material (commit, comentario, PR, force-update) sem reconciliacao previa;
- retry nao reabre etapa ja concluida, nao reinicia discovery e nao apaga evidencia de tentativas anteriores.

## Reconciliacao pos-escrita

Toda escrita material e tratada como possivelmente aplicada quando a resposta for perdida. Antes de repetir, reconciliar:

- commit/push: reler o head remoto e comparar com o SHA material esperado ou com a arvore publicada;
- comentario: procurar o marcador idempotente no comentario e no fingerprint da decisao;
- PR: consultar PR aberta pela branch/head e comparar `headRefOid`, base e numero;
- blobs/shards: reler o manifest publicado na origem remota confiavel, vincular repositorio, HEAD, caminho do manifest, caminho do blob e SHA-256; digest isolado, ausencia ou divergencia sao ambiguos e nao autorizam retry;
- resultado terminal: reler `published_handoff_head_sha` e `current_head_sha` antes de qualquer nova publicacao.

Executar `scripts/reconcile_write.py --operation <commit|comment|pull-request|blob|terminal> --expected <estado.json> --observed <leitura.json>` sobre o estado esperado e a nova leitura remota. Reconciliacao encontrada (`applied`) significa sucesso, nao repeticao. Ausencia em leitura parcial, divergencia ou autor desconhecido nao caracteriza `not-applied` para comentario ou entrega terminal. Para comentario confirme alvo, autor, marcador, hash e ID a partir de listagem confiavel e leitura por ID, rejeitando alteracao e correspondencias ambiguas. Para entrega terminal confirme repo/issue/PR/branch e material publicado `READY` coincidente com o HEAD atual. Nao use o comparador como fonte da identidade nem repita escrita nesses dois casos de incerteza. Em outra operacao elegivel, apenas comprovacao de nao-aplicacao habilita o retry permitido pelo contrato, nunca tempo expirado sozinho. Estado ambiguo apos reconciliacao (`ambiguous`) e `BLOCK`, sem retry.

A confirmacao de commit exige repositorio, referencia remota, SHA do head e SHA da arvore nos dois lados. A de PR exige repositorio base, numero inteiro, referencia e SHA da base, repositorio de origem, referencia e SHA do head. A leitura precisa ser autenticada. Nao preencher expectativa ausente com a leitura. Criacao sem numero conhecido permanece ambigua ate prova autenticada que vincule a operacao ao alvo.

Nestas duas operacoes o comparador nao declara ausencia a partir de divergencia, leitura incompleta ou mudanca concorrente. Qualquer via de nova tentativa exige primeiro prova autorizada de nao aplicacao e validacao de owner, idempotencia, prazo e orcamento; este CLI nao emite essa prova.

## Diagnostico por componente

Registrar no relatorio da etapa uma entrada por componente que falhou, com os campos `identity`, `origin`, `result`, `cause`, `evidence`, `scope`, `missing`, `impact`, `next_action`, `frontier`, `hypothesis`, `control`, `cause_status` e `minimal_correction`, preservando observacao parcial de coleta. `scripts/stage_runtime.py emit-result` preenche a entrada `plan` a partir da validacao de work items. Componentes e evidencias objetivas:

- checkout/git: versao, branch, remoto, profundidade do clone e erro literal;
- dependencias: gerenciador, arquivo de lock, plataforma e mensagem de resolucao;
- leitura remota: endpoint, status HTTP, rate limit restante e resposta;
- escrita remota: operacao, alvo, idempotency key e resposta;
- CI: run id, SHA observado, status dos jobs e passo que falhou;
- browser/visual: URL, viewport, tempo de carga e erro do driver;
- testes: comando, cwd, SHA, duracao, exit code e hash da saida.

Em falha de implementacao, CI, handoff ou certificacao, localizar a primeira fronteira divergente comparando entradas, saidas, configuracao e estado sanitizado; comparar com padrao funcional existente que ja funciona; registrar hipotese isolada (`hypothesis`), controle discriminante (`control`), resultado e correcao minima (`minimal_correction`); validar regressoes. `cause_status` separa `hypothesis` de `proven`; evidencia ausente permanece `unknown` e nao vira causa. Preservar limites, fingerprints, recorrencia, regras de escape, ownership de `corrigir-ci` e recuperacao da #243: nenhuma tentativa repetida sem hipotese/input novo ou bypass.

Diagnostico nunca inclui segredo, token ou credencial; referencias a segredo usam apenas o nome logico.

## Limites

O preflight nao cria servico de longa duracao, fila, worker, retry em background nem segundo controlador. Toda espera acontece dentro da invocacao corrente, com deadline, e termina em execucao, fallback declarado ou impedimento real registrado no resultado da etapa.
