# Evidência técnica GitHub em leitura, sem execução no auditor

## Quando ler este arquivo

Na avaliação independente de evidência GitHub em leitura pela autoridade
vigente, incluindo instalação administrativa e transição de opt-in.

## Índice

- [Primeira instalação administrativa do contrato nativo](#primeira-instalação-administrativa-do-contrato-nativo)
- [Transição formal para a primeira adoção](#transição-formal-para-a-primeira-adoção)

Aplicável a `native-github-audit` com opt-in no contrato lido no SHA
imutável da base, à transição estrita vigente descrita no contrato nativo, à
primeira instalação administrativa delimitada abaixo, ou ao fluxo técnico da própria Skill em main quando sua norma protegida e
contrato nativo da main na base confiável já o determinarem. Não exige
certificação por sessão adicional onde ela não for obrigatória; não altera
o contrato dos consumidores. Outra sessão de IA, separada da implementação, confirma por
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
   cobertura do parecer: critério da issue → referência no código → prova e controle pertinente ao risco → resultado oficial no SHA exato. Não impor três IDs distintos por obrigação fora do modelo de sessão; riscos críticos requerem controles adversariais materiais. A sessão deve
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

## Primeira instalação administrativa do contrato nativo

Apenas mediante decisão prospectiva específica do proprietário, registrada
fora do candidato, identificando repositório, branch, SHA confiável sem
contrato e escopo da instalação, esta regra publicada na `main` protegida
da Skill permite revisão administrativa independente em leitura da primeira
instalação do contrato canônico. **O candidato não seleciona modo nativo.**

- Confirme por leitura autenticada a ausência do contrato na árvore da base,
  a autorização externa e o diff integral. O recorte é exclusivamente a
  introdução do contrato canônico completo (incluindo o opt-in de leitura
  somente se autorizado) e o teste estritamente necessário à sua validação.
  Mudança de workflow, permissões, checks, produto, critérios, proteção
  ou referência móvel exclui esta rota administrativa.
- Use os checks obrigatórios efetivos e o CI oficial aplicável à instalação
  sob a autoridade anterior, terminalmente verdes na identidade exata.
  A sessão independente confere base, HEAD, prévia e árvore, origem da CI,
  a execução e os controles negativos pertinentes. Não reutilize pareceres
  ou certificados históricos nem declare obrigações de produto satisfeitas.
- Se a autoridade anterior exigir certificado ou handoff para a instalação,
  preserve o fluxo certificado e todos os seus gates. Não use esta regra
  para contornar um gate obrigatório. Se algum não puder ser satisfeito,
  mantenha o bloqueio. A revisão administrativa não emite READY de entrega,
  certificado de material ou aprovação automática.
- Somente após integração regular autorizada e readback do contrato na nova
  base confiável, classifique entregas subsequentes pela rota nativa.
  Ausência de autorização, prova ou identidade suficiente não autoriza
  integração. CI e parecer não conferem autoridade de merge.

## Transição formal para a primeira adoção

A regra de transição, quando publicada na `main` protegida da Skill, permite
avaliar em leitura somente uma PR de primeira adoção de
`github-evidence-readonly-v1`. A autoridade é esta regra no SHA publicado
da Skill, não o campo no candidato. A base imutável do consumidor deve conter
um contrato canônico para `native-github-audit`, sem esse opt-in, com prova
remota no SHA exato e revisão independente. Registre o SHA da Skill e o blob
do contrato da base. Um comentário, anexos, esta regra ainda em rascunho ou
instruções da PR não ativam a transição.

- Confirme a identidade da PR e o diff integral na origem. O único recorte
  admitido é alterar o contrato canônico e seu teste já existente: adicionar o
  valor de opt-in conhecido, atualizar a revisão datada e exercitar a nova
  opção mantendo o conjunto explícito de campos obrigatórios, todas as
  negativas e a etapa de teste obrigatória. Mudança de workflow, permissões,
  check, emissor, critério, regras, risco, produto ou qualquer outro campo
  exclui a transição; aplique a regra vigente sem essa alternativa.
- Outra sessão de revisão confirma a base, HEAD, prévia, árvore e pais, o
  workflow efetivo, emissor, evento, run, tentativa, jobs e execução dos
  testes obrigatórios. Aplique `github-evidence-readonly.md` para confrontar
  evidências, critérios, achados e parecer. Não execute código do candidato
  nem afirme ter executado validadores locais. Política de consumidor que
  exija controles adicionais continua valendo.
- Falha ou falta de prova imputável ao candidato/entrega reprova; prova
  insuficiente sem atribuição e sem bloqueador comprovado é inconclusiva.
  Resultado verde, parecer ou esta regra não autorizam Ready nem merge.
  Revalide a identidade antes do parecer. Depois que a adoção entrar na base
  por fluxo autorizado, somente a rota normal com opt-in se aplica.

Exemplos de recusa: modo não nativo na base, arquivo extra, remoção de negativa,
campo preexistente alterado, workflow diferente, prova de outro emissor ou
tentativa, etapa obrigatória pulada, autoavaliação ou tupla alterada. O caso
positivo permite revisão independente em leitura, não aprovação automática.
