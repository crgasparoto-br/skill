# Vinculo do pacote de entrega ao alvo atual

## Quando ler este arquivo

Ler quando o SKILL.md exige o procedimento, antes da fase correspondente.

## Índice

- [Objetivo](#objetivo)
- [Preflight obrigatorio](#preflight-obrigatorio)
- [Estados](#estados)
- [Regra de reset sem destruicao](#regra-de-reset-sem-destruicao)
- [Connector-only](#connector-only)
- [Controle discriminante canonico](#controle-discriminante-canonico)
- [Fronteira de escopo da issue](#fronteira-de-escopo-da-issue)
- [Procedimento por fase](#procedimento-por-fase)
- [Gatilhos e invariantes do control plane](#gatilhos-e-invariantes-do-control-plane)

> **Escopo:** as regras de `.audit/entregar-issue` e `result-only-child` deste documento aplicam-se somente a `audit_transport=certified-handoff`. Em `native-github-audit`, vincular o alvo diretamente por identidade remota exact-SHA e pelo contrato canonico confiavel, sem pacote `.audit`.

## Objetivo

Impedir reuso acidental de `.audit/entregar-issue` herdado da base, de outra issue, PR ou branch. Artefato internamente consistente nao pertence automaticamente ao trabalho atual.

## Preflight obrigatorio

Depois de resolver repositorio, issue/PR, base e branch e **antes de reutilizar qualquer artefato de entrega**, executar `scripts/delivery_target_binding.py` ou consumir a classificacao `artifact_reuse` criada por `controller_cli.py init-context`.

Comparar, quando conhecidos:

- `repository`;
- `issue_number` contra `specification-snapshot.issue`;
- `pull_request_number` contra a PR remota;
- `work_item_kind` e `work_item_number` apenas como identidade da invocacao/compatibilidade, sem substituir os dois numeros canonicos acima;
- `pull_request` como alias legado de `pull_request_number`;
- `base_ref`;
- `head_ref`;
- `specification-snapshot.repository` e `specification-snapshot.issue`.

## Estados

- `fresh`: nao existe pacote anterior utilizavel. Construir todos os artefatos correntes.
- `current-target`: o pacote existente pertence semanticamente ao alvo atual. E apenas candidato a reuso; fingerprints, SHA e gates ainda decidem validade.
- `inherited-base-artifact`: os artefatos de identidade observados pertencem a outro alvo **e sao byte-identicos aos mesmos paths no `base_sha` exato** (ou aos bytes da base materializada em runtime connector-only). Tratar como historico herdado da base, nunca como saida da entrega corrente. **Zero reuso** e novo handoff obrigatorio.
- `foreign-target`: pelo menos uma identidade observada pertence a outro alvo e nao foi provada como byte-identica a base. **Zero reuso** de snapshot, closure, attack matrix, saturation, inherited controls, evidence, certificate ou handoff.
- `partial-current-target`: existe snapshot corrente sem certificado corrente. Continuar a entrega, mas exigir novo handoff.
- `unbound-or-invalid`: pacote legado, invalido ou sem subject verificavel. Tratar como nao reutilizavel.

O exit code `3` do classificador significa `reset-required`, nao finding do produto e nao bloqueio da issue. O controlador deve continuar com estado corrente novo. A classificacao nao e eterna: sempre que `base_ref`, `head_ref`/branch ou `pull_request` mudarem, reexecutar a classificacao antes de qualquer reuso; depois de reconstruir o pacote atual, reexecutar novamente para provar a transicao para `current-target`.

## Regra de reset sem destruicao

Nao apagar historico apenas para limpar o workspace. Em `inherited-base-artifact`, `foreign-target`, `partial-current-target` ou `unbound-or-invalid`:

1. ignorar o pacote anterior como evidencia da entrega atual;
2. reconstruir `source-manifest`, `specification-snapshot`, requirement closure, attack matrix, risk saturation e demais artefatos necessarios a partir das fontes atuais;
3. sobrescrever somente os artefatos canonicos da entrega atual quando forem produzidos;
4. publicar um novo `result-only-child` atual; um `handoff-ready.json` herdado da base nunca satisfaz o terminal gate;
5. nunca selecionar `handoff-only` apenas porque existe um certificado stale de **outro** alvo.

Arquivos antigos que permanecam na base sao historicos e neutros enquanto nao forem usados como evidencia nem incluidos como resultados atuais. O certificado final deve listar/hash apenas artefatos atuais e o terminal guard deve confirmar o subject atual.

## Connector-only

Quando nao houver checkout, materializar no workspace efemero, se existirem no head remoto, `handoff-ready.json` e `specification-snapshot.json` antes da classificacao. Para distinguir heranca da base, materializar tambem os mesmos paths no **base SHA remoto exato** e passar `--base-audit-dir`; o classificador compara bytes. Nao inferir ausencia apenas porque o workspace local iniciou vazio e nao usar nome de branch como substituto do SHA remoto.

## Controle discriminante canonico

Cenario: uma branch nova para issue B nasce de uma base que contem `.audit/entregar-issue` de issue/PR A.

Implementacao errada plausivel: tratar o handoff de A como pronto para B porque os arquivos existem e seus hashes internos sao validos.

Esperado: quando os arquivos de identidade de A forem byte-identicos ao `base_sha`, classificar `inherited-base-artifact`, `reuse_allowed=false`, reconstruir o pacote de B e exigir novo result-only child antes de qualquer `Libera auditoria: SIM`. Se a branch tiver alterado qualquer artefato estrangeiro, manter `foreign-target`; nunca mascarar escrita no head como heranca da base.

## Fronteira de escopo da issue

A identidade do target nao prova autoria de todo o diff acumulado da PR. Capturar `work_item_start_sha` antes da primeira escrita material e certificar `work_item_start_sha..material_head_sha` como `issue_changed_paths`. Um path presente apenas em `base_ref..PR head` e ausente do issue-local diff e `inherited-pr-delta`: contexto historico, nao alteracao da issue corrente.

## Procedimento por fase

**Antes do reuso e a cada mudanca de identidade**

15. Antes de reutilizar qualquer `.audit/entregar-issue`, provar o vinculo semantico com o alvo atual. Quando houver `base_sha`, comparar os artefatos de identidade do head contra os mesmos paths no commit base exato; igualdade byte-a-byte + subject estrangeiro deve produzir `inherited-base-artifact`. Em connector-only, materializar os mesmos paths do base SHA e comparar bytes. `inherited-base-artifact`, `foreign-target`, `partial-current-target` ou `unbound-or-invalid` implicam `reuse_allowed=false`, reconstrucao dos artefatos correntes e novo handoff; certificado herdado de outro alvo nunca ativa `handoff-only`. Artefato estrangeiro alterado no head continua `foreign-target`. Reclassificar `artifact_reuse` sempre que `base_ref`, branch ou PR forem atualizados e novamente depois de reconstruir/publicar o pacote, para que a decisao final nunca dependa de uma classificacao feita antes da identidade terminal existir.

**Preflight antes da primeira escrita**

3. Antes de reutilizar qualquer artefato existente, aplicar `references/delivery-target-binding.md`. Em checkout local, `controller_cli.py init-context` classifica automaticamente `.audit/entregar-issue` e, quando `base_sha` estiver disponivel, prova origem herdada comparando bytes via Git contra esse SHA exato. Em `connector-only`, materializar `handoff-ready.json` e `specification-snapshot.json` do head remoto quando existirem, materializar os mesmos paths do base SHA em diretorio separado e executar `scripts/delivery_target_binding.py --base-audit-dir <base>`.
4. Se o estado for `inherited-base-artifact`, `foreign-target`, `partial-current-target` ou `unbound-or-invalid`, manter `reuse_allowed=false`, ignorar o pacote anterior como evidencia e reconstruir os artefatos canonicos da entrega atual. `inherited-base-artifact` e historico neutro da base, nao finding do produto e nao evidencia de que a entrega atual produziu handoff. Isso nao bloqueia a implementacao e nao autoriza apagar historico.

## Gatilhos e invariantes do control plane

**Estado e contratos**

Inicializar contexto uma vez por `scripts/controller_cli.py init-context`; o comando deve registrar `artifact_reuse` classificando qualquer pacote `.audit/entregar-issue` existente antes de permitir reuso. Atualizar identidade, fontes, baseline, workflows e metricas em uma unica chamada `refresh-context` quando possivel; `refresh-context` deve reclassificar o pacote contra `repository/base_ref/branch/PR` atuais mesmo quando nenhum outro campo material mudou.
   Depois de reconstruir/publicar um pacote que antes era `foreign-target`, executar `refresh-context` novamente e exigir `artifact_reuse.status=current-target` no modo com contexto local, ou a classificacao equivalente via `delivery_target_binding.py` em `connector-only`. Registrar `planning_runs`, `subskill_calls`, `focused_checks`, `full_suites`, `remote_collections`, `material_commits`, `handoff_commits` e reuso; timestamps e telemetria nao invalidam etapas. Gerar KPIs com `scripts/report_controller_efficiency.py` quando avaliar performance do controlador.

**Preflight**

6. Capturar `observed_head_before_work` como `work_item_start_sha` imutavel antes da primeira escrita material. Nunca substituir esse SHA pela base da PR nem pelo head corrente depois da implementacao. Reutilizar descoberta somente quando os fingerprints **e** `artifact_reuse.status=current-target` permitirem; `fresh` significa trabalho novo, nao reuso.
6.1. Manter identidade canonica separada: `issue_number=controller.issue` e `pull_request_number=controller.pull_request`. Quando a entrada vier como PR, resolver a issue entregue pela relacao remota/closure/handoff; nunca usar o numero da PR como `specification-snapshot.issue`.
6.2. Se PR aberta, aplicar `references/pr-conflict-resolution.md` antes da primeira escrita material, com head/base remotos frescos; conflito real resolvido na mesma PR.
6.3. Capturar `observed_head_before_work` no head integrado se antes da implementacao; preservar rastreabilidade e invalidar descendentes se posterior, conforme referencia.
