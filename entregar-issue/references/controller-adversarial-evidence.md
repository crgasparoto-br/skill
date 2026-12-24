# Evidencia adversarial discriminante

## Quando ler este arquivo

Ler nas fases em que o SKILL.md exige este procedimento, antes da etapa correspondente.

## Índice

- [Objetivo](#objetivo)
- [Contrato do controle negativo](#contrato-do-controle-negativo)
- [Qualidade minima](#qualidade-minima)
- [Desempenho e instrumentacao](#desempenho-e-instrumentacao)
- [Evidencia que restringe efeito posterior](#evidencia-que-restringe-efeito-posterior)
- [Parsers e adaptadores de entrada](#parsers-e-adaptadores-de-entrada)
- [Mudancas de estado documental](#mudancas-de-estado-documental)
- [Artefato obrigatorio de ataque](#artefato-obrigatorio-de-ataque)
- [Procedimento por fase](#procedimento-por-fase)

## Objetivo

Impedir que um requisito seja aprovado apenas porque existe um teste chamado "negativo". Um controle negativo valido deve distinguir a implementacao correta de uma implementacao plausivel, executavel e incorreta.

## Contrato do controle negativo

Para cada identificador em `negative_controls`, registrar uma entrada correspondente em `negative_control_evidence` com:

- `id`: identificador estavel e unico no requisito;
- `risk_family`: familia de risco atacada;
- `dimension`: aspecto discriminante verificado;
- `failure_mode`: comportamento incorreto que o controle tenta revelar;
- `plausible_wrong_implementation`: implementacao errada que ainda poderia passar pelo caminho feliz;
- `control_type`: `test`, `gate`, `scenario` ou `procedure`;
- `procedure`: comando ou passos reproduziveis;
- `expected`: resultado exigido pelo contrato;
- `observed`: resultado efetivamente obtido no SHA congelado;
- `status`: `passed`, `failed` ou `not-run`;
- `evidence_path` e `evidence_sha256`: evidencia bruta verificavel;
- `head_sha`: SHA em que o controle foi executado;
- `sibling_cases`: variacoes proximas que impedem ajuste excessivo ao caso literal.

Um requisito `Implementado` exige correspondencia exata entre os IDs de `negative_controls` e `negative_control_evidence`, evidencia presente e hasheada, `status=passed` e `head_sha` igual ao SHA congelado.

## Qualidade minima

Rejeitar controles que:

- apenas repetem o caminho feliz com dados invalidos obvios;
- usam nome de teste, checklist ou descricao sem evidencia bruta;
- nao declaram qual implementacao errada seriam capazes de detectar;
- usam valores coincidentes entre fontes cuja precedencia esta em disputa;
- verificam somente que ocorreu erro, sem confirmar codigo, payload, estado ou ausencia de efeito;
- compartilham a mesma suposicao estrutural da implementacao auditada.

## Desempenho e instrumentacao

Quando houver latencia, percentis, `*_ms`, caminho critico ou remocao de trabalho, o controle negativo deve atacar tambem a forma da medicao e a necessidade das operacoes, nao apenas o numero final do benchmark.

- `stage-attribution-completeness`: inventariar operacoes da etapa, incluindo helpers transitivos e ramos paralelos, e provar que a metrica cobre todas elas ou declara metricas separadas. Um timer envolvendo apenas um sub-helper deve falhar.
- `critical-path-necessity`: para ramo em que uma fonte/loader nao e necessaria, provar zero invocacoes por spy/counter/trace; comparar com ramo irmao que exige o dado. Tempo agregado menor nao comprova ausencia de trabalho.

Usar `PERF-STAGE-ATTR-001` e `PERF-CRITICAL-WORK-001` como IDs recomendados. Ver `references/performance-critical-path-gate.md`.

Rejeitar evidencia adversarial tautologica ou generica, inclusive `Run exact-head control`, `Contract holds`, `Observed pass`, `Silent contract break`, `Wrong shortcut keeps happy path` e equivalentes. `procedure` precisa ser reproduzivel; `observed` precisa registrar resultado concreto verificavel.

## Evidencia que restringe efeito posterior

Quando evidencia, revisao, aprovacao, policy snapshot ou decisao determinar quais efeitos/operacoes/recursos podem sofrer mutacao, ativar `authorization:evidence-effect-scope` e usar `AUTH-EFFECT-SCOPE-001`. O controle negativo deve deliberadamente separar a identidade/escopo da fonte da identidade/escopo do efeito solicitado.

Exigir no minimo:

- caso coincidente: fonte autoriza `effect_a` e o sistema aplica apenas `effect_a`;
- caso divergente: a mesma fonte autoriza `effect_a`, a requisicao pede `effect_b` e o sistema rejeita antes de qualquer efeito;
- caso irmao de pedido misto ou fonte alternativa;
- branch emergencial/override/excecao atacado separadamente quando existir, sem assumir que a presenca de evidencia valida autoriza qualquer efeito genericamente permitido;
- ausencia de efeitos colaterais no item fora do escopo.

Se a fonte for persistida antes da operacao definitiva, combinar com `reference-liveness`. Um teste que valida somente `evidence exists`, `review approved`, `security confirmed` ou permissao generica da operacao e insuficiente.

## Parsers e adaptadores de entrada

Quando houver parser, decoder, lexer, tokenizer, desserializador ou adaptador de entrada nao confiavel, ativar a familia `input-parser`. Toda entrada exige as tres dimensoes canonicas `raw-boundary-preservation`, `validation-order-error-precedence` e `syntax-mode-invariant-matrix`. Formatos hierarquicos exigem tambem `scope-membership`, `inactive-content` e `cross-scope-context`. Dimensoes complementares podem usar:

- `boundary-validity`: inicio, fim, tamanho, encoding e limites;
- `malformed-input`: truncamento, ordem invalida e estrutura incompleta;
- `ambiguity`: multiplas interpretacoes plausiveis ou campos concorrentes;
- `scope-membership`: registro fora do container, secao ou envelope canonico;
- `inactive-content`: comentario, bloco escapado, exemplo, CDATA ou conteudo desativado;
- `cross-scope-context`: metadado de uma secao aplicado indevidamente a outra;
- `duplicate-or-reordered-sections`: secoes repetidas, aninhadas ou reordenadas;
- `encoding-or-size`: BOM, caracteres invalidos, expansao e limites de memoria.

Para formatos hierarquicos ou baseados em containers, as seis dimensoes canonicas sao obrigatorias. Cada controle `input-parser` deve possuir pelo menos dois casos irmaos. O parser deve provar que extrai registros do escopo canonico, nao apenas que as tags ou tokens existem em algum ponto do documento. Derivar `consumed_fields` dos leitores reais e cruzar todas as branches — incluindo variante sem declaracao/cabecalho — com cada campo e os posicionamentos `direct`, `generic-container` e `scalar-container`; um campo representativo nao comprova os demais. A fronteira publica deve comprovar que helpers nao executam `trim`, coercao ou normalizacao antes de tamanho, vazio, encoding, hash e identidade, incluindo `limite + 1` e documento valido com padding externo acima do limite.

## Mudancas de estado documental

Quando uma funcionalidade muda de ausente, futura, parcial, experimental ou pendente para operacional, ativar uma verificacao `stale-claim-scan`. Buscar no repositorio inteiro alegacoes antigas e classificar cada ocorrencia como atual, historica, compatibilidade ou contradicao. Atualizar somente fontes canonicas; nao reescrever historico deliberado.


## Artefato obrigatorio de ataque

Quando `input-parser` estiver ativo, produzir `input-parser-attack-matrix.json` antes do freeze com `accepted_modes`, `consumed_fields`, `field_scope_placements`, matriz completa `mode_field_scope_matrix`, `raw_boundary_cases`, `error_precedence_cases`, `control_ids`, evidencias e hashes por celula requerida.

Os controles minimos sao `IP-RAW-001`, `IP-MODE-001`, `IP-SCOPE-001`, `IP-INACTIVE-001` e `IP-EFFECT-001`. Ausencia de uma celula requerida, de um campo consumido ou de evidencia no SHA congelado impede `INTERNALLY_APPROVED`.

## Procedimento por fase

**Readiness e contrato**

8. Se houver latencia, desempenho, percentis, `*_ms`, instrumentacao por etapa, benchmark, caminho critico ou remocao de operacao nao essencial, ativar `references/performance-critical-path-gate.md`; o planner deve inferir `performance` e incluir o gate declarativo `performance-critical-path`. Derivar `stage-attribution-completeness` quando houver metricas por etapa, `critical-path-necessity` quando houver otimizacao/reducao de trabalho e `benchmark-path-fidelity` quando houver benchmark/caminho produtivo ou comparacao com metrica de desempenho. Inicializar e preencher `performance_contract` na matriz com entrypoint produtivo, boundary terminal, inventario exact-head de operacoes, matriz de branches e cobertura/ponte do harness.
    Para percentil, custo, contagem, cardinalidade, media movel, projecao, percentual/ratio ou outra metrica observada, tratar `evidence-provenance.json` exact-material-head como obrigatorio mesmo que a matriz omita `evidence_kind`.

**Implementacao interna**

1. Antes da primeira edicao material de cada work item, converter `plausible_wrong_implementation + risk_surfaces` da `requirement-attack-matrix.json` em controles focados: caminho positivo, controle negativo primario por `risk_family + surface` e regressao. Quando automatizavel, provar que o controle distingue a implementacao errada plausivel antes de considerar a superficie coberta; nao deixar o desenho do ataque para o gate final. Para `evidence-effect-scope`, usar fonte e efeito deliberadamente divergentes e provar rejeicao sem efeitos antes de aceitar o caminho coincidente. Para `semantic-identity-propagation`, usar valores deliberadamente distintos para os campos vizinhos e observar o boundary de mapeamento/persistencia em cada produtor material; mockar o adaptador sob teste nao fecha a superficie.
    Para `relational-semantic-integrity`, executar `REL-SEM-001`: usar valores incompatíveis em registros ligados, atravessar `create`/`update` ou produtor equivalente e provar rejeicao/transformacao explicita antes de observar aggregate/consumer; fixture coerente no consumidor nao fecha a superficie.

**Implementacao interna**

2. Para trabalho de desempenho/latencia, inventariar o caminho produtivo **a partir do entrypoint real usado pela aplicacao**, incluindo wrappers, lookups e resolucoes anteriores ao sub-handler: I/O e operacoes diretas/transitivas/paralelas, etapa semantica, metrica que as cobre e necessidade por ramo. Preencher `performance_contract.operations` e fazer cada `optimized_branch` classificar todas as operacoes before-terminal. Executar `PERF-STAGE-ATTR-001` e/ou `PERF-CRITICAL-WORK-001`; o primeiro deve provar atribuicao completa por etapa e o segundo zero invocacoes no ramo onde o trabalho e desnecessario. Quando houver benchmark, executar tambem `PERF-BENCH-PATH-001`: o harness deve iniciar no mesmo entrypoint produtivo ou declarar cada operacao bridged com evidencia exact-head; `sleep`, fixture ou valor ja resolvido nao contam como equivalencia silenciosa.
    Quando houver comparacao antes/depois, pre-declarar o plano A/A/B em `references/benchmark-aa-b-plan.json` (coorte, ambiente, SHAs, rodadas, metricas, denominador e regra decisoria) e executar `scripts/benchmark_aa_b.py` com `PERF-BENCH-NOISE-001`, `PERF-BENCH-DECISION-001` e `PERF-BENCH-COHORT-001`; fixture, UNKNOWN ou projecao nunca viram ganho.
