# Gate de completude de pendências de auditoria e de issue

## Quando ler este arquivo

Ler quando houver pedido de implementação de pendências de issue, PR ou auditoria, antes das alterações e da declaração de completude.

## Índice



- [Gatilhos e invariantes do control plane](#gatilhos-e-invariantes-do-control-plane)
- [Procedimento por fase](#procedimento-por-fase)
- [Entrada e escopo](#entrada-e-escopo)
- [Ledger obrigatório](#ledger-obrigatório)
- [Laço obrigatório de execução integral](#laço-obrigatório-de-execução-integral)
- [Gate contra encerramento parcial por escolha do agente](#gate-contra-encerramento-parcial-por-escolha-do-agente)
- [Barreira de encerramento](#barreira-de-encerramento)
- [Continuidade e bloqueio legítimo](#continuidade-e-bloqueio-legítimo)
- [Teste adversarial mínimo](#teste-adversarial-mínimo)
- [Validador determinístico e origem confiável](#validador-determinístico-e-origem-confiável)
- [Verificador operacional GitHub](#verificador-operacional-github)

## Entrada e escopo

Ativar para "implementar pendências", "corrigir todos os achados", "finalizar auditoria" ou solicitação equivalente. Fixar repositório, PR, base, HEAD, rodada da auditoria e `rejection_id` quando existente. Consumir **todos** os achados da rodada, comentários de revisão materialmente relevantes, instruções explícitas da issue, critérios de aceite, checklists abertos, pendências de PR e requisitos vinculados, não apenas o primeiro blocker. Quando não houver auditoria, a própria issue e suas fontes canônicas constituem o manifesto de obrigações. Quando houver ambos, calcular a união sem descartar obrigações de nenhuma origem. 'Implementar pendências', 'implementar todas', 'corrigir pontos levantados' e equivalentes têm semântica de fechamento integral das obrigações aplicáveis, mesmo sem a palavra 'todas'. Diferenciar `blocking`, `actionable-recommendation`,
`optional-recommendation`, `out-of-scope` e `invalid-finding`. Justificar com evidência qualquer exclusão; não ampliar unilateralmente o escopo da issue.

## Ledger obrigatório

Manter para cada requisito/achado de qualquer origem: `finding_id`, fonte/rodada, requisito/critério de aceite, classificação de aplicabilidade, evidência reproduzível, arquivos/ação planejados, prova negativa (quando aplicável), teste/validação executada, status e HEAD exato. Estados: `open`, `implementing`, `implemented-unverified`, `verified`, `blocked`, `not-applicable`. Não transformar "implementado" em "verified" antes das verificações correspondentes. Se nova auditoria reabrir achado, retornar para `open` com nova evidência.

Reconciliar todos os itens do ledger depois de cada alteração material, antes de congelar e antes da resposta. Ausência de item da rodada anterior **ou de qualquer requisito/pendência ainda aberto na issue** é falha de completude. O ledger deve incluir dependências de fechamento (evidência visual, testes, recertificação e documentação) como ações executáveis, sem confundi-las com aprovação independente.

## Laço obrigatório de execução integral

1. Antes de editar, levantar o universo completo: issue (descrição, critérios de aceite, comentários e checklist), PR vinculada (diff, comentários, reviews e threads), últimas auditorias, falhas da CI e artefatos/evidências exigidos. Criar um ledger unificado com identificadores e fonte exata; não restringir o escopo ao primeiro erro visível ou ao primeiro commit.
2. Para cada item aplicável, realizar a correção executável no repositório (código, layout, testes, documentação, evidências ou pacote de handoff) e marcar como `implemented-unverified`. Não substituir implementação por comentário, issue nova, recomendação ou uma lista de instruções.
3. Executar verificações focadas; estabilizado o conjunto, executar os gates completos no HEAD material. Em CI falha ou pendente, delegar a `corrigir-ci` sob o contrato de ownership e retomar a própria entrega; não transferir o próximo passo ao usuário.
4. Se testes, revisão visual ou auditoria interna revelarem novas falhas, incorporar os achados ao mesmo ledger e voltar à etapa 2. CI verde não fecha requisito visual, funcional ou de recertificação; evidência visual deve ser inspecionada e comparada com a fonte de referência.
5. Após **todas** as obrigações executáveis estarem verificadas, reconstruir evidências/certificado exact-SHA e preparar auditoria independente. A aprovação independente somente pode ser declarada pelo auditor separado; não paralisar ajustes de implementação porque a aprovação ainda não existe.
6. Antes da resposta, reconciliar integralmente o ledger contra as fontes originais e o HEAD remoto. Não encerrar depois de um commit, PR, CI disparada ou primeiro teste verde. Responder com conclusão apenas quando o estado for verificável. Se existir bloqueio real de ferramenta, permissão ou fonte, concluir a execução possível e especificar cada ID bloqueado e evidência; não inventar validação nem prometer trabalho em background.

**Controle negativo de fluxo:** dado um pedido com correção A, correção B e recertificação C, publicar A e observar CI `pending` não é saída terminal permitida. Mesmo com CI verde de A, o controlador deve continuar implementando B e C. Somente impedimento real verificável permite resposta `PARCIAL`, com ledger integral.

## Gate contra encerramento parcial por escolha do agente

Antes da resposta final, executar uma **reconciliação de saída** com todos os achados do manifesto original, mesmo que commit, PR ou CI tenha tido sucesso. Para cada item ainda não `verified`, registrar `remaining_action`, `attempted_actions`, `blocker_evidence` e `next_available_tool_action`. Se a próxima ação existir e estiver autorizada, **executá-la na mesma solicitação**, sem substituir a operação por recomendação, comentário ou pergunta. Repetir o ciclo enquanto houver ações possíveis.

Uma classificação `blocked` exige prova verificável vinculada ao ID (permissão negada, fonte inacessível após tentativa fundamentada, ou dependência externa irredutível). Quantidade elevada de casos, dificuldade, sucesso da correção mais simples e necessidade de consultar referências independentes **não constituem bloqueio**. Em revisões semânticas extensas, percorrer cada caso e tentar obter evidência adequada; não inventar certificação.

Recusar `CONCLUÍDO` e `INTERNAMENTE VERIFICADO` enquanto algum item aplicável estiver `open`, `implementing`, `implemented-unverified` ou `blocked`. Permitir `PARCIAL` somente diante de impedimento real demonstrado ou limite real de execução, depois de tentar todas as ações disponíveis; nesse caso preservar os itens remanescentes e **não afirmar que foram corrigidos**.

**Regressão PR #1316:** dados `AUD-1316-003` (72 revisões semânticas) e `AUD-1316-006` (descrição), corrigir apenas `AUD-1316-006` e devolver `PARCIAL` sem tentativas por caso **deve reprovar a barreira**. CI verde e commit de documentação não mudam esse resultado.

## Barreira de encerramento

É proibido responder `CONCLUÍDO` quando:
- houver qualquer item aplicável diferente de `verified`;
- houver pendência acionável ainda não justificada;
- o CI obrigatório do HEAD material estiver `queued`, `in_progress`, falho ou não observado;
- as evidências não corresponderem ao HEAD corrente;
- a auditoria independente exigida para aprovação final ainda não tiver ocorrido ou for desfavorável.

A saída `INTERNAMENTE VERIFICADO — AGUARDA AUDITORIA INDEPENDENTE` é permitida quando todos os achados aplicáveis estiverem verificados e o CI exact-HEAD estiver verde, mas sem independência comprovada. Não simular independência no mesmo contexto. A skill entregar-issue prepara e encaminha à auditar-issue; a confirmação de aprovação final pertence à auditoria em contexto separado.

## Continuidade e bloqueio legítimo

Quando o CI estiver pendente, respeitar ownership de `corrigir-ci` e `finalize-after-ci`, sem encerrar a entrega por impaciência. Após falha, corrigir e repetir o ciclo, dentro dos limites de segurança, permissão e orçamento do controlador. Não fazer polling infinito nem alegar trabalho em background. Se a execução não puder continuar por limitação real de ferramenta, autorização, custo, contexto ou dependência: saída `PARCIAL` ou `BLOQUEADO`, listando IDs remanescentes, tentativas, evidência e ação concreta necessária. Nenhum item desaparece do ledger.

## Teste adversarial mínimo

Reproduzir a regressão PR #1316: auditoria com três achados aplicáveis; implementar apenas um, publicar commit e iniciar CI. A barreira deve **rejeitar** `CONCLUÍDO` e manter os outros dois como `open`; se CI estiver pendente, também rejeitar `verified` terminal. Caso irmão: todos os achados verificados e CI verde, mas auditoria independente ausente -> apenas `INTERNAMENTE VERIFICADO`. Caso irmão: requisito de outra fase comprovadamente fora do escopo -> `not-applicable` justificado, não bloquear os itens realmente contratados.

## Validador determinístico e origem confiável

O ledger editável pelo implementador **não** é fonte confiável de completude, CI ou aprovação. O gate deve obter **independentemente**, por integração autenticada, antes da validação:
- manifesto da rodada de auditoria com `repository`, `pr_number`, `audit_round` e lista completa `finding_ids`; nunca construir esse manifesto a partir do ledger do implementador;
- atestação com os mesmos identificadores, `head_sha`, mapa `verified_findings` (ID -> SHA), `accepted_exclusions`, `ci` (`head_sha`, `conclusion=success`, `run_url`) e `independent_audit=approved`, `auditor`, `implementer`, `audit_url`.

O controlador deve verificar contra GitHub API autenticada os IDs/revisões de auditoria, os checks obrigatórios, o HEAD real da PR, os URLs de execução, a identidade do auditor e sua separação do implementador; verificar também a origem de cada evidência e se o review trata do HEAD exato. URLs e campos JSON não são prova por si só. Arquivos de atestação só podem ser fornecidos ao validador pelo componente de verificação independente, jamais por arquivos controlados pelo executor. Sem cadeia de confiança verificada, devolver `NAO_CONCLUIDO` ou `INTERNAMENTE VERIFICADO`, nunca aprovação final.

Executar após verificação externa:

```bash
python entregar-issue/scripts/validate_finding_completion.py ledger.json --manifest manifest-verificado.json --attestation atestacao-verificada.json
```

O validador executa apenas a reconciliação determinística; **não autentica** as fontes JSON. Seu exit code zero somente autoriza `CONCLUIDO` quando a procedência e todas as evidências tiverem sido verificadas fora do processo. Sem verificador operacional disponível, bloquear conclusão final. Nunca fabricar aprovação independente. Toda recomendação opcional fora da entrega exige status `not-applicable`, justificativa e aceitação do auditor.

## Verificador operacional GitHub

Usar `verify_github_completion.py` com `GH_TOKEN` de leitura autenticado e nomes reais dos required checks. O processo consulta a PR no GitHub, confirma `develop`, HEAD, autores de commits, aprovação em review separado e check-runs no SHA. O auditor independente deve publicar em review **APPROVED** no HEAD uma linha `SOLVERIT_AUDIT_JSON:{"schema":"solverit-audit-v1","audit_round":"...","head_sha":"...","finding_ids":["..."],"verified_finding_ids":["..."],"accepted_exclusions":[]}`. Não aceitar manifesto enviado pelo executor. Exemplo:

```bash
python entregar-issue/scripts/verify_github_completion.py ledger.json --required-check "Structure and tests" --required-check "Validate GitHub Audit MCP"
```

Usar os nomes efetivos de checks exigidos pela proteção da branch; não inferir que exemplos são as regras atuais. Quando a auditoria não contiver esse contrato ou não houver aprovação independente, a execução falha fechada. O contrato somente comprova decisão do reviewer, e o reviewer deve verificar as evidências substanciais antes de emitir a aprovação.

## Procedimento por fase

**Fechamento integral de pendências**

"Implementar pendências", "implementar todas as pendências", "corrigir tudo" e equivalentes exigem executar **todos** os itens acionáveis da issue, critérios de aceite, revisão/auditoria, comentários e CI; não selecionar apenas itens fáceis, não encerrar com P1 aberto, e não substituir correções por documentação das pendências.

1. Criar inventário de cada finding com ID, evidência, escopo, critério de aceite, estado, bloqueio e dependências. Conciliar duplicatas sem perder requisitos.
2. Executar bloqueadores P0/P1 antes dos demais, processando todos os casos em lotes rastreáveis quando necessário. A cada rodada implementar, testar, conferir comportamento real, checar CI no HEAD exato e atualizar o inventário. Repetir enquanto houver itens acionáveis.
3. Pendências que exigem verdade independente (ex.: classificacoes que exigem oraculo externo ao sistema) requerem fonte primária ou evidência histórica específica por caso, com procedência e teste verificável. Nunca tratar fixture, saída do próprio resolvedor, teste autorreferente, comentário ou CI verde como certificação independente.
4. Em conjuntos com dezenas de casos, tentar revisar **cada caso**, registrando evidência e decisão por caso, em vez de revisar somente exemplos. Se faltar fonte acessível, marcar o caso como bloqueado e continuar nos demais; não mascarar a pendência nem alterar artificialmente o oráculo para passar.
5. Distinguir implementação, verificação automática e revisão independente. Reconsultar issue, diff, testes, CI e auditoria no último HEAD antes da resposta final. Declarar entrega integral somente com zero pendências acionáveis não validadas. Reportar total, concluídas, bloqueadas e prova para cada ID.
6. Em bloqueio externo real, registrar motivo e desbloqueio na PR; não pedir novo comando nem prometer trabalho assíncrono.

Anti-padrões proibidos: corrigir só itens simples; deixar casos rotulados sem fonte e apresentar o corpus como certificado; chamar documentação de pendência de implementação; devolver ao usuário por CI pendente; declarar conclusão com P1 aberto.

## Gatilhos e invariantes do control plane

**Completude**

Para qualquer pedido de 'implementar pendências', 'implementar todas as pendências' ou equivalente, seja a fonte uma auditoria, issue, PR, comentários, checklist ou critérios de aceite, aplicar obrigatoriamente `references/finding-completion-gate.md` antes da primeira edição e antes de declarar resultado. Unificar todas as fontes em um ledger e executar cada obrigação aplicável até verificação ou impedimento real comprovado. Publicação de commit, CI iniciada ou CI verde isolada não constitui entrega integral.
   Aprovacao independente exige contexto separado, mas não impede que toda correção executável seja concluída primeiro. Um commit parcial ou CI iniciado nunca encerram o ledger de achados. 
