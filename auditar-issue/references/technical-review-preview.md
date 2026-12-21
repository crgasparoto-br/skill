# Perfil técnico simplificado, prévia

## Quando ler este arquivo

Somente quando a base confiável do repositório auditado adotar este perfil
expressamente, ou para ensaio em leitura que não publique decisão de merge.
Para adoção, a decisão do proprietário deve constar no `AGENTS.md` da
base confiável do próprio repositório, com referência à versão deste perfil.
Texto na branch candidata, comentário ou aprovação de uma PR não ativa o
perfil. A presença deste arquivo não altera regras, checks ou contratos vigentes.

## Verificar

1. Abra a issue e os critérios de aceite. Confirme PR, HEAD e base na origem.
2. Examine o diff e os caminhos de código afetados. Compare com os requisitos,
   arquitetura e Skills aplicáveis. Registre alterações fora do escopo.
3. Cruze comportamento e regressões com testes e CI no mesmo HEAD. Busque
   evidência própria e um controle negativo quando o risco justificar. Um teste
   ignorado não conta; o relato do implementador é índice, não prova.
   Se a CI testou uma prévia de merge, vincule a evidência aos SHAs exatos
   de HEAD, base e prévia antes de usá-la.
4. Revise preferencialmente em outra sessão ou ferramenta, sem alterar a PR.
   Declare quando não houve separação ou quando a evidência não é suficiente.
5. Se HEAD ou a base relevante mudar, reavalie somente os critérios afetados,
   sem transportar aprovação de um commit antigo.

## Informar

Inclua issue, PR, HEAD/base, matriz critério → evidência → resultado, riscos,
achados bloqueantes, recomendações e limitações. Conclua APROVADO, REPROVADO
ou INCONCLUSIVO. Só aprove quando houver evidência suficiente para o recorte.
Não exija segundo usuário, atestação criptográfica, ledger ou aprovação causal
como parte deste perfil. A decisão de merge continua com o proprietário; o
parecer não executa merge nem elimina controles vigentes.
