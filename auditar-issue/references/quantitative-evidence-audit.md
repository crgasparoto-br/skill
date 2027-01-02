# Auditoria de evidencia quantitativa exact-SHA

## Objetivo

Detectar evidencia quantitativa stale mesmo quando o pacote de entrega reancora controles ao SHA candidato. O auditor deve verificar o SHA realmente medido, nao apenas o `head_sha` declarado pela matriz.

## Aplicabilidade

Aplicar quando qualquer controle da matriz usar `evidence_kind=quantitative` ou quando um criterio de aceite depender de percentil, latencia, throughput, cardinalidade, custo, duracao, contagem ou outra metrica executada.

## Preflight

Exigir `.audit/entregar-issue/evidence-provenance.json` no handoff. Para cada controle quantitativo:

- `evidence_id` deve existir no manifesto;
- `kind` deve ser `quantitative`;
- `status` deve ser `passed`;
- `freshness_policy` deve ser `exact-material-head`;
- `subject_sha` deve ser exatamente o `material_head_sha` auditado;
- caminho e SHA-256 da evidencia devem coincidir com o controle e com o artefato certificado.

Se qualquer item falhar, classificar `REPROVADA` por evidencia quantitativa stale/inconsistente antes de consumir suites caras.

## Regra de independencia

Nao aceitar como substituto uma justificativa estrutural de que commits posteriores nao adicionaram `await`, I/O, chamadas externas ou mudancas de caminho critico. Isso pode orientar impacto, mas nao converte uma medicao de SHA ancestral em observacao do candidato final.

Um `result-only-child` valido nao altera o material head: a medicao permanece valida se `subject_sha` for o material head certificado.

## Benchmark A/A/B

Quando o criterio envolver comparacao antes/depois, A/A/B ou ganho de suite, workflow, contexto, entrega ou promocao, exigir o plano pre-declarado `entregar-issue/references/benchmark-aa-b-plan.json` e o relatorio produzido pelo produtor no material head. Rederivar mediana, MAD, ruido A/A e classificacao a partir das amostras brutas, sem aceitar apenas o veredito do produtor. Verificar:

- o plano declara coorte, workload, entrypoint, ambiente, comando, SHAs, aquecimento, rodadas, metrica, denominador, direcao, proveniencia, limitacoes e regra decisoria antes das amostras;
- cada metrica traz amostras brutas A/A/B, resumo robusto e dispersao, e a sequencia e intercalada/rotacionada;
- o limiar material considera ruido A/A, dispersao MAD escalada dos bracos A/A, baseline e candidato, e relevancia pre-declarada, nao um numero escolhido depois do resultado;
- baseline e candidato compartilham coorte, ambiente, cache, paralelismo, entrypoint, operacoes cobertas e parametros de workload, sem mistura de denominador, e o baseline declarado e o mesmo braco A/A usado no ruido;
- `subject_sha` e `values_sha256` obrigatorios provam que a amostra e do material auditado e nao replay stale; digest ausente reprova tanto quanto digest adulterado;
- ganho aceito exige proveniencia observada igual nos dois bracos e na metrica, controles preservados, oraculo inalterado, cobertura equivalente, ausencia de regressao funcional, evidencia semantica e JUnit com arquivo e digest conferidos pelo CLI, mapa de controles e controles adversariais executados;
- fixture nao e contabilizado como execucao real, a meta tem percentual derivado do alvo pre-declarado e status separado do parecer tecnico;
- intervencoes sobrepostas aparecem como efeito combinado, sem soma, e referenciam checkpoint existente com a mesma coorte; checkpoints pendentes e G0 permanecem UNKNOWN/read-only; promocao exige declaracao de cadeia autenticada, branches develop/main protegidas, ausencia de conteudo inedito e `main_reexecution` igual a `none`, conferida na auditoria independente; nenhuma metrica recusada, primaria ou secundaria, sustenta veredito `approved`.

Classificar `REPROVADA` se o relatorio omitir amostras, A/A, dispersao, regra decisoria, denominador, digest, qualidade ou identidade exata; se promover UNKNOWN ou projecao a ganho; se aceitar ambiente/cache/runner/coorte/workload incomparavel; se somar ganhos sobrepostos; ou se aceitar ganho com regressao (inclusive secundaria), fixture promovido, cobertura reduzida, orcamento abandonado, evidencia sem digest ou promocao sem cadeia autenticada ou com reexecucao redundante na main.

Para a rota prospectiva V2 direct-main (#248 v8, #327/PR #337), verificar independentemente a vigencia da rota e a evidencia referenciada por digest, repositorio, versoes/configuracao, mesmos controles e denominadores da rota. Apenas G5/promocao pura recebem N/A sem amostra, delta ou ganho; nao exigir cadeia de promocao inexistente, nem dispensar qualidade/CI/protecao/auditoria. Nao transferir amostras V1/G0, nao somar entrega/end-to-end; falta de amostra aplicavel UNKNOWN. N/A nao aprova #245.
