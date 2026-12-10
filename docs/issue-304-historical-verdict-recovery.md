# Issue #304 — investigação de recuperação de parecer estruturalmente inválido

**Estado:** ensaio sintético, sem vigência normativa e sem autorização de uso em auditoria real.

## Problema e fronteira

O comparador vigente, em [validate_verdict_header.py](../auditar-issue/scripts/validate_verdict_header.py), valida tanto o parecer atual quanto o anterior antes de comparar a linhagem. Uma estrutura inválida no anterior impede essa comparação. Não se deve substituir o anterior pelo derivado nem publicar outro parecer avulso para passar pelo gate.

A [issue #304](https://github.com/crgasparoto-br/skill/issues/304) é a investigação de formato associada à [Training System #598](https://github.com/crgasparoto-br/training-system/pull/598). A [Training System #600](https://github.com/crgasparoto-br/training-system/pull/600) trata separadamente das fontes históricas de #539. O histórico de #598 ainda não foi autenticado em bytes: o comentário da issue descreve o problema, mas não prova a forma exata do defeito. Nenhuma evidência histórica é reconstruída ou declarada recuperada neste ensaio.

## Hipótese experimental e registro

Segundo [CommonMark 0.31.2, seção 4.2, ATX headings](https://github.com/commonmark/commonmark-spec/blob/0.31.2/spec.txt), a sequência de fechamento de cerquilhas é opcional e não integra o conteúdo do título. No caso sintético, a primeira linha possui exatamente um espaço ASCII e uma cerquilha finais após um veredito canônico; essa forma é rejeitada pelo parser estrito. O único delta admitido no ensaio é remover esses dois bytes imediatamente antes do primeiro LF, sem normalizar as demais linhas, Unicode, espaços ou quebras. A primeira linha sem o sufixo deve satisfazer o padrão atual do veredito.

O helper privado na [suíte existente](../tests/test_audit_verdict_header.py) recebe o original e a proposta separadamente. Compara o vínculo sintético esperado/observado e o SHA-256 esperado do original, preserva os erros originais, exige a identidade sintética explícita e única no final do documento, exige a igualdade byte a byte da proposta com o único delta permitido e executa a validação integral vigente do derivado. O registro carrega a versão experimental, os dois SHA-256, a lista de falhas do original, o offset e os bytes removidos; a reinserção deve reproduzir o original byte a byte. O original não sofre escrita nem substituição.

Não há script operacional, flag, API, importador, mudança de contrato ou alteração no gate: o helper existe exclusivamente no arquivo de testes. A origem e o hash esperado são fornecidos por fixtures; isso simula a comparação, não autentica a origem histórica nem demonstra que a completude do parecer real passou. A validade estrutural do derivado não é parecer, atestação ou autorização de retificação.

## Matriz de controles sintéticos

| Controle | Oráculo |
| --- | --- |
| Apresentação recuperável | Original inválido, derivado estruturalmente válido, dois hashes diferentes, erros preservados, repetição determinística e reconstrução exata do original; a CLI de retificação ainda recusa o original inválido. |
| Semântica | Recusar propostas estruturalmente válidas que alterem IDs, classe, disposição, evidência, alvo, SHA, contagem ou veredito. |
| Campo ausente | Recusar ausência de triagem, evidência ou identidade explícita; não inventar conteúdo. |
| Origem | Recusar outro locador, repositório, PR, HEAD ou digest, mesmo quando os outros campos coincidam. |
| Regra fora do recorte | Recusar original já canônico e marcadores não definidos; nenhuma transformação genérica. |
| Retificação normal | A comparação vigente ainda exige prova individual de reclassificação com original válido e rejeita o inválido. |

## Condições para eventual adoção (fora deste ensaio)

1. Obter os bytes originais por fonte autenticada e independente do candidato, preservar a identificação imutável do objeto, alvo, SHA e hash e registrar a falha original sob a versão confiável efetivamente aplicável.
2. Produzir o derivado separado e um relatório determinístico de diferenças com hashes e reconstrução inversa. Uma segunda conversa independente deve conferir o conteúdo completo, inclusive identidade e linhagem, IDs, classes, disposições, contagens, provas, limitações, recomendações, veredito e gate de completude. A mera igualdade de uma projeção de campos ou o CI verde não substituem essa conferência.
3. Se a origem não puder ser autenticada, houver campo ausente, ambiguidade, perda de evidência, alteração semântica ou vínculo incorreto, manter bloqueado. A regra experimental não é um normalizador universal e não estabelece a causa real do defeito de #598.
4. Qualquer migração requer issue e revisão próprias, uma regra versionada na autoridade confiável e testes de integração do consumidor, com vinculação explícita do original e do derivado, preservação das rejeições e da completude. Não reaplicar automaticamente a documentos históricos nem usar o derivado como se fosse o original.

Não há modificação das PRs #598 ou #600, das fontes históricas de #539, das proteções, dos workflows, do validador ou do procedimento de auditoria vigente.
