# Evidência técnica GitHub em leitura, sem execução no auditor

Aplicável somente a `native-github-audit` com opt-in no contrato lido no SHA
imutável da base, ou à transição estrita e vigente de primeira adoção descrita
no contrato nativo. Outra sessão de IA, separada da implementação, confirma por
conta própria a origem. Não precisa de máquina dedicada, ZIP, nova Action,
dados reais, credenciais do produto nem execução do candidato na sessão.

1. Resolva issue, PR, contrato e requisitos de forma independente. Congele
   repositório, número da PR, base, HEAD, merge preview e árvore, confirmando
   os pais da prévia. Releia a identidade ao final. Se mudar, invalide a prova.
2. Reconcilie todos os caminhos (inclusive renomeados, com origem e destino)
   da lista paginada de arquivos da PR com uma segunda fonte de diff/árvore
   na mesma identidade e com a contagem oficial. Verifique limites de API e
   paginação de ambos os lados. Se faltar arquivo, conteúdo necessário,
   identificação de merge-base ou prova de completude, não conclua aprovação.
   Examine os blobs pelos SHAs e os requisitos por origem, não pelo resumo do
   implementador nem por um manifesto produzido pelo candidato.
3. Para cada teste/check obrigatório, determine primeiro o emissor, procedimento
   confiável, evento, workflow, run, tentativa, job e a revisão realmente testada
   (HEAD ou prévia conforme o gate). Confira origem, vínculo e resultado
   explícito `success` no GitHub; confronte as etapas pertinentes e os testes
   reais. `skipped`, `neutral`, cancelado, tentativa anterior, resultado de outro
   commit ou resumo sem evidência não contam. Leia alterações de workflow,
   filtros, testes ou ferramentas que possam mudar o que o resultado prova.
   Se a origem confiável ou a cobertura material não estiverem demonstradas,
   não aceite o check como prova suficiente.
4. Entregue a mesma identidade, triagem, achados, limitações e matriz de
   cobertura do parecer: critério da issue → referência no código → teste e
   caso negativo relevante → resultado oficial no SHA exato. A sessão deve
   tentar refutar a implementação e justificar a suficiência da prova por
   critério. Não declare replay, validação local nem isolamento que não foram
   usados. A estrutura é obrigatória; a revisão em leitura substitui somente
   a execução local dos validadores de transporte, completude e cabeçalho. O
   relatório deve ser conferido contra o modelo e a origem antes de publicar.
   Em retificação, compare o parecer anterior integral e prove cada item
   alterado ou removido; a rota não dispensa essa comparação.
5. Aplique a triagem da Skill e de `gate-preflight.md`:
   - Defeito comprovado, ou prova/gate obrigatório ausente ou falho por
     responsabilidade comprovada da entrega: `REPROVADA`. Preserve o achado.
   - Prova insuficiente sem atribuição comprovada ou replay material
     indispensável que o auditor não pôde observar: `INCONCLUSIVA`, se não
     houver bloqueador comprovado. Não atribua falha por limitação da sessão.
   CI verde sozinho não aprova. Não alterar Ready nem merge por esta modalidade.

`scripts/check_github_readonly_evidence.py` verifica consistência de snapshots
normalizados em testes de regressão; não é novo requisito de execução pelo
auditor. Não autentica snapshots, não verifica independência da sessão e não
emite parecer. O auditor deve conferir os valores diretamente nas fontes.
