# Gate de ancoragem no codigo

## Quando ler este arquivo

Consultar sempre que codigo, testes ou configuracao de descoberta forem alterados, inclusive diffs apenas de testes. Aplicar a validacao no SHA exato, sem presumir equivalencia semantica dos oraculos.

## Índice

- [Objetivo](#objetivo)
- [Quando aplicar](#quando-aplicar)
- [Controles](#controles)
- [Validacao deterministica](#validacao-deterministica)
- [Limites conhecidos](#limites-conhecidos)

## Objetivo

Impedir que a entrega crie o que ja existe, use o que nao existe ou deixe para tras o que substituiu. Toda afirmacao sobre o repositorio deve apontar para bytes do `material_head_sha`; memoria do modelo, nome plausivel e documentacao externa nao sao evidencia.

## Quando aplicar

O planner ativa `codebase-grounding` por `contracts/gate-registry.json` quando `code_touched=true` ou `tests_touched=true`, inclusive diff somente de testes segundo convencoes detectaveis. Registrar em `codebase-grounding.json` (`schemas/codebase-grounding.schema.json`). Arquivo descoberto exclusivamente por runner dinamico exige declaracao de limite UNKNOWN se a arvore/runner nao forem acessiveis; heuristica de nome nao prova completude.

## Controles

### GROUND-REUSE-001 — buscar antes de criar

Antes de criar arquivo de codigo, funcao/classe/componente publico, endpoint, tabela, chave de configuracao ou dependencia:

1. buscar no repositorio por nome, sinonimos e comportamento (texto, simbolos e consumidores), registrando as consultas realmente executadas e o escopo;
2. listar os candidatos encontrados;
3. decidir `reuse`, `extend` ou `create`. `create` com candidato equivalente exige o motivo objetivo de nao reutilizar cada candidato.

Arquivo de codigo adicionado sem registro de busca bloqueia. Arquivo gerado fica isento; teste afetado segue o controle GROUND-TEST-001 especifico abaixo, inclusive quando nenhuma producao foi modificada.

### GROUND-TEST-001 — ciclo de vida dos testes

Antes de adicionar, editar, renomear ou excluir testes e configuracoes de descoberta do runner, inventariar casos, fixtures, parametrizacoes, helpers e niveis no escopo do requisito/risco, incluindo consumidores diretos. Para cada cenario registrar requirement, oracle discriminante, consultas reais, candidatos com comparacao de oraculos, runner e decisao covered-by-existing, extend-existing, new-test-required ou not-testable/blocked. A disposicao e keep, refactor/consolidate, remove-candidate ou needs-investigation. Preferir reaproveitar/estender, salvo necessidade objetiva de setup, nivel, independencia, isolamento ou novo oraculo. Controles historicos positivos, negativos, limites, ataques e gates permanecem.

Registrar uma entrada test_decisions por arquivo de teste alterado (e por cenario quando necessario) no mesmo codebase-grounding.json. Diffs apenas de testes acionam o gate; renomeacoes incluem prior_path. Excluir exige mapa coverage_before/coverage_after, verificacao executada e autorizacao/aviso de operacao destrutiva do repositorio; sinal de duplicacao/obsolescencia nao e prova. Sem runner/checkout, registrar status unknown/blocked e escopo nao verificado; nao declarar READY. A deteccao considera convencoes/runner, incluindo suites dinamicas quando conhecidas e arquivos Cypress `.cy.*` ou E2E `.e2e.*` fora de pastas convencionais; extensoes e nomes sao apenas indicios.

O formato v2 do relatorio exige test_decisions e o validador o confronta com o git diff --name-status -M -z do base/head. Caminhos UTF-8 sao comparados literalmente, incluindo origem e destino de renomeacao. Saida Git incompleta, bytes nao UTF-8, caracteres de controle (por exemplo TAB/CR/LF) ou barra invertida literal bloqueiam: a prova de caminhos e marcadores de execucao nao deve inferir identidade para nomes fora desse formato. Formato v1 segue aceito apenas se nao houver diff de testes; para diff de testes legado, migrar explicitamente para v2 (rejeicao explicita, nunca compatibilidade silenciosa). O validador confere campos, paths/candidatos, operacoes e verificacao declarada no SHA exato; em exclusoes exige IDs de controles antes/depois sem perda, teste substituto presente no HEAD e evidencia bruta hasheada que identifique o teste alcançado e SHA do HEAD.
Uma decisao `covered-by-existing` em teste **modificado** exige candidato existente identificado na revisao base. O reconhecimento deve ocorrer com a configuracao de descoberta no SHA-base: uma mudanca de runner introduzida apenas no HEAD nao comprova cobertura preexistente. Se o candidato nao for reconhecido pelo runner da base, devolver `UNKNOWN` e exigir prova de execucao historica/dinamica; a mera existencia de um arquivo de producao nao autoriza afirmar cobertura.

Um arquivo de teste **adicionado** nao pode usar essa decisao para justificar sua propria criacao: deve registrar `new-test-required` com justificativa discriminante, ou reaproveitar/estender de fato o teste existente em vez de adicionar arquivo. Em renomeacao, o `prior_path` validado identifica o teste preservado; em exclusao, os controles separados de `replacement_tests` e `coverage_before/coverage_after` comprovam a substituicao declarada. O gate rejeita contradicoes formais observaveis e nao infere equivalencia de oraculos por nomes ou contagens.

Todo `verification.status=passed` em teste alterado exige `subject_sha=material_head_sha`, `reached_tests`,
comando, exit code zero e arquivo de evidencia com SHA-256, incluindo linhas `HEAD:`, `COMMAND:`, `EXIT_CODE:` e
`REACHED:` coerentes com o relatorio. Essas linhas validam apenas a forma/identidade declarada;
nao certificam autenticidade do runner nem qualidade semantica do oraculo, que exigem refutacao independente.
A auditoria deve autenticar a origem dos logs e refutar a equivalencia;
registros autoafirmados nao constituem prova semantica, de descoberta dinamica completa ou de autorizacao de exclusao.

Manifestos de runners (`package.json`, `pyproject.toml`) ativam preflight conservador no planner.
O validador compara as secoes de teste entre base e HEAD: mudancas apenas de versao/metadata informativa nao exigem `test_decisions` em manifesto existente. Em package.json, alteracoes de packageManager, engines/devEngines, campos de tipos TypeScript, dependencias de TypeScript/runners ou comandos/configuracao de testes sao materiais de toolchain; semantica explicita de modulo exige decisao propria. A mesma projecao material determina os aspectos exigidos, sem transformar versao informativa em controle adicional.
Para pytest, conferir `python_files` em `pytest.ini`, `pyproject.toml`, `tox.ini` e `setup.cfg`
da raiz e dos ancestrais do caminho modificado, em ambos os SHAs.
Casos correspondentes somente ao padrao configurado exigem GROUND-TEST-001, sem tratar como codigo de producao novo.
Configuracao invalida retorna `UNKNOWN`.
Inspecao estatica nao comprova plugins de descoberta dinamica: exigir evidencia do runner ou `UNKNOWN` fundamentado.
Essas provas pertencem a inspecao independente.

### GROUND-EXIST-001 — provar antes de usar

Para cada simbolo, API, comando, caminho, chave de configuracao ou dependencia que o codigo ou a documentacao nova passou a referenciar:

- `local`: apontar `path:line` da definicao no head;
- `dependency`: apontar o manifesto ou lockfile versionado que declara o pacote;
- em ambos, registrar o arquivo consumidor e o comando executado (import, typecheck, build ou teste) que exercitou a referencia com `exit_code=0`.

Nao deduzir assinatura, parametro ou versao por analogia. Se a prova nao puder ser obtida, o estado e `UNKNOWN` e bloqueia; nunca substituir por suposicao.

### GROUND-DEAD-001 — nao deixar sobra

Para cada caminho ou simbolo substituido pela entrega, declarar `removed` ou `kept`. `kept` exige consumidor real no head; para localizar importadores e chamadores reversos, usar `scripts/map_runtime_consumers.py --repo <checkout> --changed <path>` e tratar `coverage.complete=false` como `UNKNOWN`, nunca como ausencia de consumidor. Dois caminhos para o mesmo comportamento, simbolo novo sem consumidor e codigo antigo mantido "por seguranca" bloqueiam. Complementa `references/hygiene.md`.

### Vinculacao de execucao no GitHub Actions

Para `GROUND-TEST-001`, uma decisao semanticamente revisada pode aguardar
apenas execucao com `verification: {"status": "unknown",
"reason": "awaiting-exact-SHA-JUnit"}`. Nesse caso, o manifesto inclui
`grounding_test_bindings`, indexado pelo `path` de cada decisao pendente,
com entradas explicitas `{"case": "tests/test_example.py::test_case",
"test_case_id": "tests.test_example::test_case"}`. Exclusoes precisam
atingir cada `replacement_tests`; renomeacoes apontam para o caminho novo.
Esse mapa e revisado junto ao dossie; nao se deriva cobertura de nomes.

Para package.json novo ou materialmente alterado (operacao added/modified),
o manifesto nao e um testcase executavel. A decisao inclui
`manifest_test_controls`, com as chaves `toolchain` e/ou `module-semantics`
conforme os campos alterados, cada uma com os papeis `positive`, `negative`,
`regression`, cada papel contendo o par canonico `case`/`test_case_id`.
As identidades sao distintas, registradas no binding revisado da obrigacao
exata, e todos os casos constam no grounding_test_bindings do manifesto.
Um teste de pins, dependencias ou metadados nao prova semantica do modulo.
O publicador reconstitui o binding pelo dossie do PR exato e fontes
originais, pelo helper [manifest_grounding_publication.py](../scripts/manifest_grounding_publication.py), sem executar codigo candidato. A revisao independente
avalia o merito dos oraculos. Nao se permite
usar aliases do manifesto, nem extrapolar esta regra a pyproject.toml ou a
outros arquivos de teste.

O helper [bind_grounding_execution.py](../scripts/bind_grounding_execution.py)
confere o HEAD, exit code, hashes do log/JUnit e o resultado `PASSED` do
mesmo caso nos dois formatos. Somente a identidade padrao do pytest e
suportada automaticamente; caso ausente, ignorado, falho, ambiguo ou
customizado permanece bloqueante. O produtor preenche apenas `verification`,
preservando cenarios, oraculos, buscas, decisoes, disposicoes e o dossie
versionado. Provas ja atestadas e outros motivos `unknown` nao sao reescritos.

A prova factual e criada apos os testes sob
`.audit/entregar-issue/execution/`, no checkout e no artefato, com o HEAD,
comando, exit code, casos alcancados e hashes das fontes. O certificado
autoriza individualmente apenas caminhos seguros cujas copias tenham o
mesmo digest, pela opcao existente `--allow-result-path`; nenhum prefixo
inteiro ganha permissao. Assim a prova acompanha o filho de resultados sem
exigir que o dossie contenha uma prova autorreferente do proprio commit.
Os validadores oficiais continuam obrigatorios e o binding nao emite
certificado nem aprovacao semantica.

O publicador confiavel autentica primeiro o certificado, o relatorio de
grounding e cada prova de execucao autorizada. Confere caminhos canonicos,
ausencia de symlinks, hashes, identidade e marcadores da execucao, com limites
de tamanho; entao materializa somente essas provas no checkout material,
antes de reexecutar o validador oficial de grounding. Nenhum codigo do
candidato e executado nessa etapa. Conflitos com arquivos existentes ou
provas ausentes, alteradas ou fora da allowlist bloqueiam a publicacao.

## Validacao deterministica

Executar no gate final, sobre o SHA congelado:

```bash
python scripts/validate_codebase_grounding.py \
  --repo <checkout> --report <codebase-grounding.json> \
  --base-sha <work_item_start_sha> --head-sha <material_head_sha>
```

O validador confere contra o Git: SHA exato, registro de busca para todo arquivo de codigo adicionado, diff de testes (A/M/R/D), decisoes e evidencia formal de preservacao, existencia dos candidatos citados, presenca de simbolos/dependencias e disposicao de cada substituicao. Similaridade nominal nunca basta para bloquear novo teste legitimo. Sem checkout executavel o resultado e `UNKNOWN`, nao aprovacao.

Em `certified-handoff`, passar o relatorio ao builder com `--codebase-grounding`. Quando o escopo local da issue toca codigo, o builder bloqueia sem o relatorio ou com `subject_sha` stale, e `validate_handoff_certificate.py` (entrega e auditoria) recalcula a aplicabilidade a partir do escopo certificado.

## Limites conhecidos

O certificado prova que o relatorio existe e pertence ao SHA; executar o validador em `READY` antes do builder continua sendo obrigacao do controlador. O validador prova que o declarado e verdadeiro; nao prova que a lista de referencias esta completa. Completude e refutada pela auditoria independente (`auditar-issue/references/codebase-grounding-audit.md`).


O modulo `scripts/test_path_discovery.py` centraliza a deteccao de arquivos e runners usada no planejamento e no grounding; a interface legada e preservada. Para `CODE-GROWTH-001`, `--comparison-base-sha` compara o delta contra a base atual da PR, mas a politica permanece ancorada no inicio da issue. Exigir ancestralidade comprovada e justificativas por arquivo acima do limite brando, sem flexibilizar o limite rigido.

#### Captura e vinculacao Node 24 e Vitest 2.1.9 (ativacao confiavel pendente)

O [reporter auxiliar Node 24](../scripts/node_test_execution_reporter.mjs)
registra JSONL dos resultados emitidos pelo runner nativo. Use-o como
segundo reporter no mesmo processo `node --test` que escreve o JUnit
nativo. Cada registro inclui status, classe, nome, arquivo da origem
e arquivo de entrada. Casos ignorados e TODO permanecem `skipped`.

O [comparador Node](../scripts/node_grounding_execution.py) exige que
os dois relatórios tenham o mesmo inventário de arquivo, classe, nome
e status. Nomes iguais em arquivos distintos continuam distinguíveis;
se o mesmo arquivo repetir classe e nome no JUnit ou no JSONL, o comparador rejeita a captura inteira, sem aproveitar os demais casos.

Para Vitest, o [comparador JSON/JUnit](../scripts/vitest_execution_reports.py)
confere o arquivo, a ordem e o resultado de cada caso por shard. Emitir
ambos pelo runner nativo na mesma invocação, mantendo os originais:

```sh
vitest run --reporter=default --reporter=junit --reporter=json \
  --outputFile.junit="$XML" --outputFile.json="$RUNNER_JSON"
```

A raiz do checkout é fornecida pelo controlador, não inferida das
saídas. Nomes repetidos no mesmo arquivo são preservados, mas não
servem como prova individual sem identidade inequívoca.

Esta captura e insumo tecnico. Nao substitui o JUnit original, o log
autenticado do processo, o codigo de saida nem a vinculacao ao SHA do
material. O caminho legado pytest permanece inalterado. O vinculo
Node/Vitest exige contexto externo autenticado: identidade de
repositorio/PR/run/tentativa/SHA material/pin do tooling, inventario
esperado de shards e digest do recibo. O manifesto revisado nunca
fornece essa autoridade. A coleta e a publicacao operacionais so podem
ser habilitadas depois de comprovar essa origem confiavel.

O [reconciliador de recibos](../scripts/runner_grounding_execution.py)
verifica o inventario integral de shards contra o plano e a identidade
fornecidos pelo chamador confiavel, com os digests do JUnit original,
relatorio auxiliar e log. Verifica cada arquivo no objeto Git material.
A identidade factual preserva runner, arquivo, suite, nome e ocorrencia
original, e rejeita reapresentacao do mesmo caso em shards distintos.
Ocorrencias indistinguiveis permanecem no inventario com
`binding_eligible=false`; nao podem formar controles distintos.
O vinculo usa `test_case_id` igual ao ID canonico do inventario original
e `case` igual a `<path>::<test_case_id>`. Nao usar o nome reescrito
por um mesclador nem aceitar aliases.
O binder verifica o recibo e os originais antes de gravar `execution/`.
O publicador recusa prova de runner sem contexto externo e revalida
cada identidade e os marcadores de fonte contra os originais.
O recibo nao se autentica sozinho. O [coletor isolado](../scripts/collect_runner_grounding_execution.py)
usa o plano instalado na base protegida e materializa os bytes do Git
exato, conferindo arquivos e modos. O processo de teste nao recebe token,
rede ou socket Docker. JUnit, log e relatorio auxiliar sao retidos por
shard; a instalacao de dependencias usa o runtime e lock autorizados.
O [verificador de proveniencia](../scripts/runner_grounding_provenance.py)
confere a politica `.github/runner-grounding-policy.json`, o caller
imutavel e a origem Actions. O publicador compara os bytes do ZIP com
o digest autenticado antes de reconstruir o indice.

O [indice factual](../scripts/build_test_candidate_index.py) v2 preserva
os IDs originais, a elegibilidade e os casos nao aprovados; o indice v1
continua reservado ao caminho legado. O plano protegido declara o pin
oficial, caminho e SHA-256 do caller, inventario de shards, imagem OCI
por digest, gerenciador/versao, ambiente e seletores/particoes. Ausencia
de pytest deve ser explicita; nao se inventa um caso pytest. A ativacao
em consumidor exige validacao do gate de certificacao e sessao, auditoria
independente e homologacao real. A revisao de sessao no transporte nativo de `develop` so admite indice misto
quando o plano e o caller estao instalados na base protegida, sem divergencia
no HEAD. O leitor autentica o run, a tentativa e o job selecionado e confere
os bytes do ZIP antes de reconstruir o indice pelos relatorios originais e
pelos [objetos Git materiais](../scripts/authenticated_runner_git_snapshot.py).
Ids inelegiveis nao sao controles de revisao.
Sem esta cadeia, nenhuma evidência mista e admitida; `main` e a certificacao
legada continuam recusando esse formato. O codigo nao instala politica,
homologa consumidor nem substitui a revisao independente.

