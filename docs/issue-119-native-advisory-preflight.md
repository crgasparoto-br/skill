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
