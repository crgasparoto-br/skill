# #119: diagnóstico consultivo de origem da evidência nativa (proposta)

Esta etapa observa metadados, origem e bytes; não publica status do GitHub,
não avalia o conteúdo misto fora do seu job protegido, não atesta independência
e não autoriza merge. Preserva integralmente as regras existentes.

O chamador deve usar base confiável, leituras GET autenticadas e completas,
download original do GitHub por ID e identidade obtida da PR viva. Não aceite
tupla proveniente exclusivamente do pacote. Não execute código da PR com
credenciais. Não transforme o retorno em regra, recibo independente ou status
verde. Um workflow alterado na prévia exige bootstrap/auditoria separados;
o diagnóstico não valida a própria instalação.

Trilha prospectiva: executar observação em PR elegível sem alterações de
workflow; registrar positivo e negativo na mesma política vigente, sem
mudar rulesets. A validação de conteúdo misto continua no job de coleta/
validação protegido. A adoção e o cutover são marcos distintos de #119.

Execução em checkout confiável, com a conexão GitHub já autorizada e apenas
leituras: `python scripts/observe_native_advisory.py NUMERO_PR`. O comando
reusa o cliente GitHub existente; não exige novos tokens ou permissões. Retorno
confirmado significa apenas que a observação de transporte pôde ser refeita.


## Recorte reaproveitado da PR #316

Falha, cancelamento ou ausência de execução bem-sucedida do coletor/verificador
não contam como evidência observada. O diagnóstico não baixa o ZIP nesses casos.
Mesmo com digest válido, o evento arquivado deve existir uma única vez e
corresponder ao repositório, PR, branch de destino, base, HEAD e prévia vivos.

Os testes com respostas GitHub simuladas verificam essa recusa e a ausência de
download; não demonstram o comportamento do agendador do GitHub nem que
o ruleset bloqueia o merge. As mudanças de workflows da #316 não fazem parte
deste recorte. Não há instalação de gate, certificação retroativa ou cutover.
