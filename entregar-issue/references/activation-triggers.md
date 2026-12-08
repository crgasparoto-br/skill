# Gatilhos de ativacao na readiness

## Quando ler este arquivo

Carregar na etapa `1. Readiness e contrato`, antes de inicializar `requirement-attack-matrix.json`, para decidir quais gates, familias de ataque e contratos de evidencia a especificacao corrente ativa. Cada gatilho e deterministico: deriva de termos, estruturas e caminhos presentes nas fontes canonicas, nunca da preferencia do agente.

## Derivação do contrato

Derivar requisitos testaveis, criterios, caminhos e riscos. Separar explicitamente comportamento de invariantes estruturais: `must_not`, `must_reuse`, `must_be_single_source`, `must_not_depend_on`, `precedence_invariants` e `forbidden_implementation` quando presentes.

Invocar `revisar-issue` somente quando faltar decisao material capaz de produzir implementacoes divergentes; premissas comprovadas nas fontes nao reabrem readiness.

Construir snapshot e fechamento uma vez, com `scripts/build_specification_snapshot.py` conforme `references/specification-snapshot.md` e `scripts/init_requirement_closure.py` conforme `references/requirement-closure-gate.md`. Recalcular somente por mudanca material.

## Fechamento de requisitos

Produzir `requirement-closure.json` com prova esperada para cada requisito antes de editar e validar que nenhum candidato extraido das fontes canonicas desapareceu do fechamento. Preservar em cada obrigacao `source_id`, `source_sha256`, `source_line`, `source_text` e `flags` exatamente como no snapshot; chave/candidate count sem o texto canonico nao e fechamento valido.

Tratar todo item de lista Markdown sob secoes normativas como `Escopo/Scope`, `Requisitos/Requirements`, `Criterios de aceite/Acceptance criteria` e `Invariantes/Invariants` como candidato obrigatorio mesmo quando o verbo inicial nao estiver no vocabulario heuristico; excluir explicitamente secoes `Fora de escopo/Out of scope` e `Referencias/References`. O controle deve possuir teste transferivel que prove captura de verbos antes desconhecidos e falha de cobertura quando um item normativo for removido da closure.

## Matriz de ataque

Para cada requisito material, formular antes da implementacao uma `plausible_wrong_implementation` que passaria no caminho feliz e derivar a familia de ataque e todas as `risk_surfaces` tecnicamente acessiveis correspondentes. Se varias obrigacoes forem ligadas ao mesmo requisito, manter a atomizacao de verificacao por obrigacao; nao usar a agregacao do requisito para reduzir numero de ataques.

Inicializar `requirement-attack-matrix.json`; consultar `audit-escape-pattern-catalog.json` e ativar padroes anteriores cujos sinais aparecam no contrato atual, carregando `required_attack_dimensions` como piso de cobertura e ampliando-o quando a arquitetura atual expuser novas superficies.

Nao aceitar a matriz como autoridade sobre a propria aplicabilidade.

Rederivar familias/superficies de `source_texts`, inclusive `idempotency:duplicate-processing` para retry/callback/replay/reprocessamento, `authorization:session-target-binding` quando o alvo vem da sessao autenticada, `public-boundary:request-target-override` quando body/request nao pode escolher o alvo, `tenant-isolation:tenant-scope-isolation` quando tenant/perfil/organizacao/workspace deve permanecer isolado, segregado ou sem vazamento, `structural-contract:canonical-source-consistency` para catalogo/definicao canonica compartilhada, `structural-contract:specified-test-matrix` quando a fonte enumera casos que os testes devem cobrir, `structural-contract:semantic-identity-propagation` quando o contrato contiver dois ou mais campos de identidade vizinhos e `structural-contract:relational-semantic-integrity` quando houver fonte unica/canonica, proibicao de mistura/conversao implicita ou uma dimensao material repetida em registros ligados.

`authorization` nao satisfaz nem substitui `tenant-isolation`: quando ambas forem exigidas pela mesma clausula, manter as duas familias e controles discriminantes separados. Inferir `concurrency-atomicity` apenas de sinais concretos de concorrencia/serializacao/lock; a flag ampla `atomicity` ou a palavra `canônico` nao bastam. Nao inferir reporting temporal de palavras soltas como `complete/completa`: exigir contexto de cobertura, disponibilidade, janela, retencao ou relatorio.

## Gates temporais e de liveness

Se o contrato contiver `continua valido/acessivel`, `revalidar`, `apos aprovacao`, `no momento de release/execucao` ou equivalente, ativar `reference-liveness`. Se contiver `futuro`, `passado`, `semana`, `periodo`, `vigencia` ou data de destino, ativar o gate temporal mesmo sem calculo.

Se uma consulta/relatorio declarar cobertura, qualidade, `availableFrom/availableTo`, `complete|partial`, janela disponivel ou retencao, ativar `temporal-consistency:reporting-availability-window` e exigir `TEMP-COVERAGE-001`; teste de purge/retencao isolado nao comprova o rotulo de cobertura.

Quando a especificacao definir tiers retidos em granularidades distintas, gerar `coverage_contract` a partir de **todas** as obrigacoes canonicas, inclusive quando retencao e reporting estiverem em requisitos diferentes; classificar cada tier `used|not-used`, exigir controle dedicado por tier usado e probe de borda nao alinhada para impedir que um teste mensal sature cobertura diaria ou vice-versa.

## Performance

Se houver latencia, desempenho, percentis, `*_ms`, instrumentacao por etapa, benchmark, caminho critico ou remocao de operacao nao essencial, ativar `references/performance-critical-path-gate.md`; o planner deve inferir `performance` e incluir o gate declarativo `performance-critical-path`.

Derivar `stage-attribution-completeness` quando houver metricas por etapa, `critical-path-necessity` quando houver otimizacao/reducao de trabalho e `benchmark-path-fidelity` quando houver benchmark/baseline/candidato ou alegacao de mesmo caminho produtivo. Inicializar e preencher `performance_contract` na matriz com entrypoint produtivo, boundary terminal, inventario exact-head de operacoes, matriz de branches e cobertura/ponte do harness.

Para percentil, custo, contagem, cardinalidade, media movel, projecao, percentual/ratio ou outra metrica observada, tratar `evidence-provenance.json` exact-material-head como obrigatorio mesmo que a matriz omita `evidence_kind`.

## Escopo por evidencia e deriva documental

Se o contrato disser que uma operacao, restricao, recurso ou mutacao deve estar relacionada a evidencia, escopo revisado/aprovado ou decisao anterior, ativar `references/evidence-effect-scope-gate.md`, declarar `authorization:evidence-effect-scope` e incluir explicitamente branches emergenciais/override/excecao entre os casos discriminantes quando existirem.

Se o contrato ou a implementacao pretendida alterar regra normativa de autorizacao, permissao, default, provisionamento, disponibilidade, rota, estado ou comportamento automatico, ativar `references/documentation-semantic-drift-gate.md`; registrar desde o readiness os termos/claims antigos e novos que deverao ser reconciliados no SHA final.
