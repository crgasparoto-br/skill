# Modelo de resultado

## Checkpoint

```text
Ciclo: <n>/10
Estado: <estado>
Issue: <owner/repo#numero>
SHA congelado: <sha>
Auditoria: <nivel efetivo e parecer>
Escapes independentes: <quantidade e estado>
Achados bloqueantes abertos: <quantidade>
Recomendacoes opcionais: <quantidade>
Regressoes abertas: <quantidade>
Skills alteradas: <nomes ou nenhuma>
Decisao: <decisao>
Proxima etapa automatica: <acao>
```

## Resultado final

```text
# Resultado do Entregar Issue

Status: <aprovado-operacionalmente-sem-ressalvas | aprovado-internamente-pendente-auditoria-independente | bloqueado-por-impedimento-real>
Issue: <owner/repo#numero>
Ciclos executados: <n>/10
PR/branch: <identidade>
SHA/base/merge preview: <identidade final>
Nivel efetivo: <controller-adversarial | isolated-within-run | independent>
Portao de release: <liberado somente para independent | pendente>

## Implementacao
- Requisitos atendidos:
- Arquivos e camadas alterados:
- Gates e evidencias:
- Baseline e regressao:

## Auditoria final
- Parecer:
- Achados bloqueantes:
- Recomendacoes opcionais:
- Limitacoes materiais:
- Pacote neutro sem conclusoes do implementador: <sim/nao>
- CI material: <green|blocked>, subject_sha=<sha>
- Terminal handoff: <READY|NAO>, subject=<repository kind #numero / PR>, material_head=<sha>, published_handoff_head=<sha>
- Reconciliação de critérios: <not-applicable|planned|already-published|published>
- Comentário/fingerprint/read-back: <URL>, <sha256>, <autenticado|pendente>
- Corpo da issue: <preservado>; escrita de checkbox: <não tentada sem CAS atômico>

## Audit escapes
- Escape:
- Causa raiz:
- Skill corrigida:
- Controle adversarial reutilizavel:
- Evidencia de execucao:

## Pendencias
- <auditoria independente obrigatoria quando o nivel nao for independent>
```

Nunca chamar aprovacao interna de conclusao operacional. Nunca usar CI pendente como motivo voluntario para encerrar a entrega; continuar via `corrigir-ci` ate terminal. Nunca autorizar merge, fechamento ou release sem validade `independent`.

## Evidencias a declarar

- hash do `controller-audit-report` schema 3;
- quantidade de fontes no `source-manifest`;
- divergencias entre snapshot e rederivacao;
- familias de risco e controles adversariais aplicaveis;
- subskills obrigatorias executadas;
- quantidade de controles negativos e regressivos;
- gates atestados e hashes;
- evidencia do `validate_terminal_handoff.py` para o subject atual antes de liberar auditoria independente, incluindo `published_handoff_head_sha`, `current_head_sha` de leitura remota posterior a ultima escrita e prova de igualdade entre ambos;
- findings fechados com SHA corretivo;
- audit escapes, melhorias de Skills e controles reutilizaveis.

## Gatilhos e invariantes do control plane

**Saida**

Nunca afirmar independencia apenas por trocar de Skill no mesmo contexto. Para qualquer saida `aprovado-internamente-pendente-auditoria-independente`, exigir CI material terminal verde e fechamento coerente com `audit_transport`: em `certified-handoff`, `artifact_reuse` sem foreign target ativo e `terminal_handoff=READY` com `repository/work_item/PR`, `material_head_sha` e `published_handoff_head_sha`; em `native-github-audit`, contrato canonico confiavel no trusted anchor, `terminal_native_audit_ready=READY`, identidade remota exact-head e nenhuma dependencia de
   `.audit/entregar-issue`. Nao usar CI pendente como estado final voluntario e nao usar o rotulo vago `limite-atingido-com-pendencias`; se a execucao realmente nao puder continuar, descrever o impedimento concreto em `bloqueado-por-impedimento-real` e `Libera auditoria: NAO`. Entregar requisitos fechados/abertos, arquivos, comandos, evidencias, findings agrupados, SHA congelado, estado remoto e proximo gate real.
