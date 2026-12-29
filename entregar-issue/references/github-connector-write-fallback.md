# Implementacao via conector GitHub quando checkout local falhar

## Quando ler este arquivo

Consultar quando checkout/escrita pelo conector ou runtime local inelegível exigir avaliar o fallback. Ler o gatilho e, antes de qualquer pré-publicação excepcional, todas as condições da seção correspondente; não usar o índice como substituto dos gates.

## Índice

- [Gatilho](#gatilho)
- [Pré-validação excepcional por runtime indisponível](#pré-validação-excepcional-por-runtime-indisponível)
- [Sequencia obrigatoria](#sequencia-obrigatoria)
- [Classificacao de impedimento](#classificacao-de-impedimento)
- [Controle negativo do proprio processo](#controle-negativo-do-proprio-processo)
- [Relatorio](#relatorio)
- [Gatilhos e invariantes do control plane](#gatilhos-e-invariantes-do-control-plane)

## Gatilho

Aplicar quando `git clone/fetch`, DNS, proxy, token de checkout ou indisponibilidade do ambiente local bloquear o acesso ao repositorio, **mas o conector GitHub permitir leitura e escrita no alvo**. Falha do clone, isoladamente, nao e impedimento terminal nem autoriza encerrar a entrega apenas com diagnostico. Nao repetir tentativas de clone sem fato novo.

## Pré-validação excepcional por runtime indisponível

Este recorte estende `validation-runtime-unavailable` mesmo quando o checkout for possível. É última alternativa a runtime local comprovadamente inelegível: documentar causa e testes locais executáveis, sem repetir comandos terminais; não se aplica a gate material vermelho, controle não executado por conveniência, aprovação ausente ou falha que o candidato precise corrigir.

Antes de qualquer escrita, o proprietário/operador externo ao candidato deve revisar o material exact-SHA e, sob a norma protegida vigente, registrar decisão **específica e prospectiva** para única publicação de pré-validação. Não é aprovação independente, dispensa de gate nem autorização automatizada. Para a primeira integração desta norma, somente uma decisão extraordinária explícita da autoridade proprietária sob a norma ainda vigente pode sustentar essa ação; o candidato normativo não pode se autorizar nem presumir que a exceção já vale. Sem decisão externa autenticável, STOP. Autorização de preparo local, revisão, merge genérico, comentário do candidato, plano, certificado, arquivo de H ou `publication.allowed` não concedem a ação.

Registrar no ledger/work item do controlador existente (não criar controlador, sistema de recibos ou nova execução): repositório/issue, base/ref B e H completo/árvore, diff completo e paths, branch de trabalho explícita (nunca protegida/default), ref antes da escrita ou ausência confirmada, identidade/digest de todos workflows e comandos/gates aplicáveis, causa de inelegibilidade local, resultados focados reais, referência autenticável ao parecer técnico prévio e à decisão proprietária exact-H.

Revisar independentemente o delta inteiro, incluindo dependências transitivas, scripts/entrypoints, permissões e todos workflows acionados (inclusive efeitos downstream) por push natural: workflows inalterados, tokens do Actions somente leitura para a carga, sem segredos, escrita privilegiada, recursos produtivos ou endpoint privilegiado, checkout/persistência de credenciais e caches avaliados e confinados. Risco de segurança não demonstravelmente controlado, hardening necessário, workflow alterado, ref protegida ou identidade divergente = STOP; não alterar workflow/proteções para criar caminho alternativo. Não presumir sandbox integral do job existente.

- Somente após essa decisão e verificação externa da identidade e segurança, o proprietário/operador autorizado pode criar/atualizar a branch por CAS da ref esperada, sem force, um push natural do material exact-H, sem PR (nem draft). Readback autenticado da ref/árvore/diff. Não fabricar commit, dispatch ou rerun. A autorização é consumida por esse H/push; drift, novo material ou conflito exige decisão exact-H renovada, nunca nova tentativa artificial.
- Manter situação descritiva `pre-validation-pending` no work item/ledger corrente, com `publication.allowed=false` e sem `--local-green`, freeze, READY, certificado, handoff, PR, aprovação, merge ou fechamento. É uma pré-escrita extraordinária sob decisão externa, não uma autorização de escrita do plano determinístico, e não ativa permissões de execução ou publicação automatizada. O mesmo controlador permanece dono desta subfase e observa somente o run de push do H, até terminal; sem envelope de freeze fictício, ciclo novo, callback ou polling duplo.
- Conferir por fonte GitHub autenticada e fora de H: repositório, ref, H/árvore/B iguais à decisão e ao readback, ID/path/blob do workflow, evento push, run/job/attempt 1 daquele push, ordem e completude dos steps, comandos, resultados, logs e artefatos próprios. Não inferir por check agregado, saída de H, teste parcial ou run de outro SHA/preview. Falha, cancelamento, skip de controle obrigatório, execução ausente/incompleta ou divergência = BLOCK e requisitos abertos. Um control plane pendente não avança. Nenhuma repetição terminal sem novo material/causa comprovada e nova decisão.
- Para a Skill, exigir o workflow original `Validate skills`, job `Structure and tests`, com os 28 passos canônicos e mesma sequência de execução (incluindo instalação hash-pinned, duas resoluções reais do fechamento dos locks, suíte quatro workers/limpeza, empacotamento/upload e replays obrigatórios). Não substituir por lane nativa parcial, smoke, mocks, histórico ou aggregate. Preservar todas as exigências de isolamento/grounding, evidência específica, revisão e outros gates aplicáveis; se um comando ou prova não tiver equivalência autenticada completa, permanece pendente. O push de pré-validação não satisfaz os runs de PR.
- Após terminal integral favorável, reconsultar identidade e registrar somente provas dos comandos/gates efetivamente executados e equivalentes como remotas (nunca `local green`); retomar gate final normal no mesmo ciclo, fechar todas as provas faltantes, sem repetir controles já integralmente comprovados para o H. Só quando todos os gates finais do perfil estiverem favoráveis, congelar o H mesmo, abrir PR pelo fluxo autorizado e obter CI obrigatória de PR e lane nativa aplicável. Preservar os contratos de auditoria independente, certificação, proteções/merge e fechamento. Sem equivalência ou outro gate executável, manter BLOCK, não freeze/PR. A subfase não modifica o envelope pós-freeze nem o ownership normal de `corrigir-ci`.

Nenhum dado declarado pelo candidato autentica o registro ou a execução: esta conferência exige operador externo e fonte GitHub autenticada. A situação no ledger é descritiva, não novo gate técnico ou mecanismo automático de liberação.

## Sequencia obrigatoria

1. Resolver issue/PR/branch/base e HEAD por leitura remota fresca. Conferir permissoes de leitura e escrita, conflitos da PR e instrucoes do repositorio. Manter a PR/branch original sempre que possivel; nunca escrever por engano na branch default.
2. Usar `fetch_file` por path e ref da branch para obter conteudo integral e `sha` do blob. Para arquivos ainda inexistentes, confirmar ausencia antes de `create_file`. Buscar arquivos correlatos por busca de codigo e ler os trechos integrais necessarios antes de editar.
3. Preparar o patch minimo em memoria ou workspace efemero. Preservar integralmente bytes/semantica fora do recorte; nao substituir arquivo grande por trechos incompletos. Comparar diff antes da publicacao. Se a ferramenta so permitir substituicao integral, partir sempre do conteudo integral recem-lido.
4. Para arquivo existente, usar `update_file` com o `sha` atual e `branch` explicita. Para arquivo novo, usar `create_file` na branch explicita. Para alteracoes multi-arquivo que devam ser atomicas, quando disponivel, criar blobs/tree/commit e atualizar ref com `expected_sha` (CAS), sem force; caso contrario, sequenciar commits pequenos e verificar cada um. Nao usar force-push nem deletar arquivos.
5. Em conflito de blob/ref, nao sobrescrever: reler HEAD/arquivo, reconciliar o delta e revalidar o patch. Observar continuamente o `work_item_start_sha` original, e registrar novos commits materiais.
6. Apos cada escrita, reler os paths modificados e o HEAD remoto e provar que o conteudo esperado foi publicado na PR correta. Atualizar a identidade do candidato material e invalidar evidencias/certificados herdados afetados.
7. Executar checks focados onde houver runner local utilizavel. Se a dependencia necessaria (por exemplo, Prettier) nao puder rodar localmente, **nao declarar o arquivo formatado por inspecao manual**: publicar apenas patch fundamentado, consumir diagnostico do check canonico no SHA exato, corrigir iterativamente via conector; delegar observacao/remediacao de CI a `corrigir-ci` segundo o contrato de ownership. Nunca mudar CI, gates, secrets ou required checks para encobrir falha. Nunca inventar logs/capturas/evidencias.
8. Para evidencias Chrome autenticadas, comparar artefatos exact-SHA de desktop/mobile, estados e modais, com controles negativos discriminantes. Se o conector nao expuser os artefatos ou nao permitir validacao obrigatoria, registrar exatamente qual gate nao foi possivel, manter o requisito aberto e nao emitir READY.
9. Seguir normalmente freeze, post-write-refreeze, handoff certificado ou auditoria nativa conforme o transporte escolhido; nenhuma mudanca material posterior pode reutilizar certificado anterior.

## Classificacao de impedimento

- `checkout-unavailable + connector-write-available` = **fallback executavel**, nao bloqueio terminal.
- `connector-read-only` = buscar outro canal de escrita autorizado; sem ele, explicar a operacao impedida.
- `validation-runtime-unavailable` = nao afirmar gate local verde; usar CI exact-SHA quando adequado e preservar checks visuais independentes; para pré-publicação sem runtime elegível, aplicar integralmente a exceção acima, sem liberar automaticamente.
- `head-conflict` = reconciliar antes de nova escrita; nao sobrepor alteracoes concorrentes.
- `artifact-inaccessible` = evidencias dependentes do artefato permanecem abertas; nao aprovar visual por CI verde.

## Controle negativo do proprio processo

Simular mentalmente uma edicao errada que passa por leitura remota mas sobrescreve alteracao de terceiro. Exigir SHA do blob e HEAD fresco, erro de concorrencia tratado por releitura, diff minimo, branch explicita e verificacao pos-escrita. Simular falha de Prettier ou visual validation: o processo deve manter estado bloqueado/remediacao, nunca declarar entrega concluida a partir do commit publicado.

## Relatorio

Registrar na PR paths editados, SHA anterior e posterior, estrategia de escrita (Contents API ou tree/commit/ref), checks executados/nao executados, resultados exact-SHA e pendencias reais. Nao tratar uso de connector como excecao aos contratos de dominio, testes, seguranca ou handoff.

## Gatilhos e invariantes do control plane

**Preflight**

2.1. Se o checkout falhar mas GitHub connector permitir leitura e escrita, **continuar implementacao pelo conector** conforme `references/github-connector-write-fallback.md`, preservando SHA/branch, diff minimo, CAS por blob/ref, leitura pos-escrita e verificacao exact-SHA. Falha de `git clone`, DNS ou ambiente local nao encerra a rodada enquanto houver alternativa remota executavel. Falta de Prettier/Chrome local nao permite atestar teste verde; consumir gates canonicos remotos e delegar CI a `corrigir-ci`, sem relaxar cobertura ou evidencias.
