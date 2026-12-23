# Eficiencia de execucao

## Quando ler este arquivo

Ler sempre: define a regra central de custo, os orçamentos de conclusão e de espera remota e a barreira terminal de handoff.

## Índice

- [Regra central](#regra-central)
- [Custos proibidos](#custos-proibidos)
- [Fingerprints](#fingerprints)
- [Validacao](#validacao)
- [Delegacao](#delegacao)
- [Orcamento de conclusao](#orcamento-de-conclusao)
- [Orcamento de espera remota](#orcamento-de-espera-remota)
- [Publicacao atomica](#publicacao-atomica)
- [Fast path de auditoria](#fast-path-de-auditoria)
- [Estabilidade do head](#estabilidade-do-head)
- [Orcamento de churn de PR](#orcamento-de-churn-de-pr)
- [Barreira terminal de handoff](#barreira-terminal-de-handoff)
- [Baseline reproduzivel](#baseline-reproduzivel)

## Regra central

Usar um unico controlador, plano e estado. Implementacao, documentacao por delta, higiene, gates e remediacao sao etapas internas de `entregar-issue`, nao chamadas de Skills.

## Custos proibidos

- recalcular o mesmo plano sem input material novo;
- reler integralmente issue, diff ou documentacao quando o manifesto vigente cobre a etapa;
- transformar o diff produzido em invalidacao da propria implementacao;
- executar suite completa durante ajustes intermediarios;
- criar handoff entre etapas internas;
- chamar uma especialidade para checklist simples;
- revelar um finding barato por ciclo quando erros irmaos podem ser agrupados;
- repetir clone, instalacao de dependencias ou materializacao de checkout depois que o mesmo impedimento foi comprovado e nenhuma evidencia material mudou;
- publicar uma mesma rodada multi-arquivo como uma sequencia de commits por arquivo quando a API suporta commit atomico;
- fazer polling, `sleep` ou consultas repetidas **pelo owner `entregar-issue`** esperando workflow futuro aparecer ou concluir; quando for necessario aguardar, transferir a propriedade para `corrigir-ci` em vez de devolver o controle ao usuario;
- usar o gate final ou a auditoria independente como primeira descoberta de ataque barato ou superficie material ja derivavel do contrato ou do `produced_diff`;
- em otimizacao de latencia, usar apenas benchmark agregado sem inventariar trabalho do caminho produtivo, cobertura das metricas por etapa e operacoes caras nao consumidas.

## Fingerprints

Separar:

- `implementation_scope`: caminhos planejados para a edicao;
- `produced_diff`: saida observada, usada por documentacao, dominios, higiene e gates descendentes;
- `work_item_fingerprint`: causa/remediacao que reabre implementacao;
- identidade material: head, base e merge preview;
- fontes, baseline, workflows, politica e permissoes.

Timestamps e telemetria nao invalidam trabalho.

## Validacao

Durante edicao, executar checks focados. Depois que `produced_diff` estabilizar, executar uma unica reconciliacao incremental de superficies novas contra `requirement-attack-matrix.json`; nao recalcular o plano nem reabrir requisitos estaveis. Superficie nova recebe controle focado no mesmo work item. Executar gate final completo uma vez antes do freeze e novamente somente depois de correcao material que invalide esse gate.

O gate final confirma saturacao, nao substitui o shift-left: ataque barato que estreia apenas no gate final deve voltar diretamente para implementacao antes de qualquer handoff independente.

## Delegacao

`skill_plan` contem apenas Skills externas. `internal_plan` contem implementation, documentation-delta e hygiene. Uma especialidade externa e acionada no maximo uma vez por fingerprint e recebe write ownership exclusivo.

## Orcamento de conclusao

Ao entrar em freeze, ativar `completion-first`: nenhuma nova descoberta ampla, expansao de matriz, releitura integral ou especialidade pode iniciar, exceto a delegacao necessaria a `corrigir-ci`. 
Reservar o restante da invocacao para `gate final -> freeze -> publicacao material -> CI autopilot -> finalize-after-ci -> post-write-refreeze se necessario -> resolver audit_transport -> fechamento terminal`. 
Em `certified-handoff`, o fechamento e `pacote minimo -> result-only -> leitura remota -> validate_terminal_handoff`; em `native-github-audit`, e `releitura exact-head -> terminal_native_audit_ready`, sem `.audit`. 
`finalize-after-ci` e checkpoint fechado: proibir discovery, readiness, replanejamento e repeticao da suite material se o SHA verde nao mudou.

Se faltar artefato exigido pelo perfil, produzir a forma minima valida antes de qualquer evidencia opcional. Para `standard`, isso significa `standard-evidence.json`, nao uma matriz critica. Para `critical`, reutilizar controles equivalentes e referencias de evidencia em vez de duplicar narrativas. Sharding, enriquecimento de relatorio e telemetria sao posteriores ao fechamento semantico e nao podem impedir a publicacao quando existe representacao menor suportada.

Depois que material head, inputs e gates permanecem identicos, uma nova invocacao em `handoff-only` nao pode repetir discovery, planejamento, suite, saturacao ou especialidades. Revalidar somente identidade, hashes dos artefatos ja fechados, alvo corrente, parent/allowlist e publicacao terminal.

## Orcamento de espera remota

Depois do freeze/publicacao material, `entregar-issue` faz no maximo **uma observacao inicial** de CI por SHA candidato. Ler jobs, steps, logs e artefatos ja existentes faz parte desse snapshot. Se o SHA nao estiver terminal verde — inclusive `pending-no-run`, `queued`, `in_progress`, `waiting` ou `completed/failure` — encerrar a propriedade `delivery-snapshot` e transferir imediatamente para `corrigir-ci` na mesma invocacao de nivel superior.

A espera longa pertence a `corrigir-ci`: ela pode reobservar com backoff moderado ate terminal, diagnosticar falhas, corrigir causas `actionable-delivery`, publicar novo material e continuar observando, sempre sem novo prompt. Essa delegacao nao e custo proibido nem polling duplicado porque os owners sao mutuamente exclusivos. `entregar-issue` nao responde ao usuario apenas porque a CI ainda esta em andamento.

Quando `corrigir-ci` devolver verde, sua propriedade termina. Validar o envelope v2 e entrar diretamente em `finalize-after-ci`. Se o material SHA mudou, executar `post-write-refreeze` e revalidar apenas descendentes invalidados; se nao mudou, reutilizar freeze/gates ainda validos. Nunca chamar `corrigir-ci` de volta como parte da recertificacao do mesmo material. Somente impedimento real de runtime/infraestrutura pode encerrar a invocacao sem CI verde. Nao usar rerun/dispatch para fabricar evidencia.

## Publicacao atomica

Quando uma rodada altera varios arquivos por GitHub API, preparar todos os blobs e uma unica tree/commit antes de mover a ref. Usar commits sequenciais somente quando houver dependencia semantica de SHA entre fases; nesse caso limitar a duas fases: commit material e commit exclusivamente de resultados/evidencia. Nunca usar commits por arquivo como mecanismo normal de edicao.

## Fast path de auditoria

Se uma auditoria imediatamente anterior ja forneceu findings estruturados e a identidade ainda e compativel, consumir esses findings como work items. Revalidar apenas o delta de identidade e os requisitos/gates afetados; nao repetir discovery, readiness ou decomposicao integral da issue.

## Estabilidade do head

Capturar o head no preflight e reconsulta-lo imediatamente antes da escrita. Mudanca externa exige reconciliacao do delta, nao force-push para restaurar SHA **material** antigo. Para um head que seja comprovadamente apenas `result-only-child` stale, a excecao estreita de `references/result-only-pr-recovery.md` pode substituir somente o ref por um filho irmao ja prevalidado, preservando todo o material. Depois da publicacao atomica, tratar o novo head como unico candidato da rodada.

## Orcamento de churn de PR

Preservar a PR original sempre que tecnicamente seguro. `replacement_pr_budget=1` e teto por invocacao, nao meta: abrir substituta somente quando a original estiver indisponivel ou irrecuperavel sem reescrever material. Uma PR substituta deve permanecer no material head enquanto o pacote e validado localmente; somente um filho de resultados integralmente prevalidado pode ser publicado. Falha de pacote nao autoriza encadear novas PRs substitutas.


## Barreira terminal de handoff

Depois de existir material head congelado e localmente pronto, nao retornar enquanto a CI material puder continuar sendo acompanhada por `corrigir-ci`. Com a CI terminal verde, todo caminho de sucesso passa pela barreira do `audit_transport`: `certified-handoff` gera certificado/result-only e valida parent/allowlist; `native-github-audit` reconsulta identidade e checks exact-head e nao publica `.audit`. Se a CI ou a barreira selecionada nao puderem ser satisfeitas por impedimento real, o resultado e bloqueio concreto e nao convite para auditoria.

## Baseline reproduzivel

Medir antes de otimizar com `scripts/report_controller_baseline.py`. A entrada e a identidade JSON do material (coorte, `subject_sha`/`tree_sha`, base, comando, ambiente, `provenance` e, quando houver, run/attempt/job/artefato), o JUnit oficial e, opcionalmente, o recibo `test-execution-facts`; a saida e um JSON deterministico e um diagnostico Markdown. O relatorio mede bytes de control planes e referencias contra o orcamento efetivo, casos e tempos por modulo e hotspot, a relacao entre tempo de parede e soma dos casos e as invocacoes diretas e indiretas de pytest declaradas nos workflows. O relatorio nao autentica a execucao nem converte bytes em tokens: `provenance` distingue fixture de observacao, `runner` distingue GitHub-hosted de execucao local e metrica ausente permanece `UNKNOWN`. Ele nao aprova, nao publica parecer nem substitui a auditoria independente.

### Entradas versionadas

As entradas declaradas ficam em `references/` e são lidas por caminho, não presumidas: `controller-baseline-history.json` registra as observações históricas (três runs, JUnit da PR #234 e o snapshot develop/main de 30/11) como índice declarado, nunca como coorte medida. `controller-baseline-g0.json` é o registro somente leitura da #119 com SHAs e árvores de develop/main, rulesets com visibilidade de bypass, disparo de cada workflow, checks obrigatórios, runs com attempt e proveniência da coleta.

`controller-baseline-controls.json` mapeia área, teste, risco e oráculo da #112, e `controller-baseline-hotspots.json` classifica o risco dos hotspots medidos (obrigatório mantido, desperdício candidato, sem regra fica UNKNOWN). `controller-baseline-cohorts.json` declara a coorte medida e os checkpoints pendentes de #246, #247 e G5, cada um com disposição própria. `controller-baseline-workflow-map.json` declara propósito, ownership e gate dos workflows que executam pytest. `controller-baseline-flows.json` é a fixture de modelo dos cenários normal, remediação, retomada e limite, sem `subject_sha` de propósito para não envelhecer a cada commit. `controller-baseline-budgets.json` declara orçamento por fase e ownership (bytes, casos ou segundos) com a medida que o alimenta, e `controller-baseline-reconciliation.json` reconcilia a baseline com as issues #112 (governança de testes), #179 (falso positivo de path fidelity) e #241 (pré-validação de pacote, JUnit e matriz antes da auditoria).

Sem arquivo, cada seção correspondente vira `UNKNOWN` com motivo, e o registro G0 nunca é reconstruído. O histórico declarado não é benchmark, não substitui a baseline e não autoriza atribuir métrica histórica a SHA novo; a fixture de fluxo é modelo declarado, não sessão real.

### Orçamentos e candidatos

O orçamento por fase compara limite declarado com a medida disponível: carga inicial das control planes em bytes, casos ou soma dos casos em segundos, além de ciclos, tentativas, observações, chamadas ao GitHub, materializações e substituição de PR (estas sem instrumentação e por isso `UNKNOWN`). Quando a fase traz `reference_value`, a diferença para o consumo medido é registrada como `reference_delta` e divergência vira `budget-source-divergent`, nunca silêncio. Fase sem medida fica `UNKNOWN`; limite excedido vira achado `budget-exceeded`, nunca aprovação. Os candidatos nomeados (eval-harness, higiene, saturação semântica, postcondição de handoff, codebase grounding e publisher) só têm custo medido quando o módulo correspondente aparece no JUnit; ausência é `UNKNOWN`, não zero.

### Controles de recusa

O relatório recusa identidade incompleta, checkout divergente ou sujo fora das saídas da medição (`checkout-dirty`), JUnit de outro material, digest de artefato stale, ID de caso repetido, totais declarados que não fecham, total de testes menor que os casos, execução sem sucesso, coorte misturada, cenário de outro SHA e ambiente local divergente do runtime. Subtestes só são contados quando o recibo de fatos traz a contagem própria e ela coincide com a diferença entre total declarado e casos lidos; sem ela ficam `UNKNOWN`. Sem nenhum tempo por caso, a soma e a comparação de parede ficam `UNKNOWN`, nunca zero.

Execução `github-hosted` exige o recibo de fatos com run/attempt e o SHA medido gravado dentro do próprio JUnit (`skill.subject_sha`/`skill.tree_sha`): um recibo escrito à mão não reaproveita o XML de outro commit. Execução local confere `os` e `python` declarados contra o runtime. O merge preview é registrado quando declarado e permanece `UNKNOWN` quando ausente, sem presumir equivalência entre HEAD e merge SHA. Um baseline gravado em commit posterior ao material é aceito como `stored-record` somente quando o commit medido é ancestral do checkout e a árvore declarada é a árvore desse commit.

Quando a identidade declara `head_sha` e `merge_preview_sha`, o relatório registra a divergência entre merge preview, material e HEAD e a igualdade das árvores resolvidas; árvore não resolvida fica `UNKNOWN`. Módulo sem nenhum tempo por caso fica com segundos e participação `UNKNOWN`, nunca `0.0`.

### Caminho em GitHub Actions

O script de CI `measure_controller_baseline_ci.py` (raiz do repositório, fora do pacote da skill) sempre executa a suíte, mede o tempo de parede com relógio monotônico, grava o SHA/tree medidos dentro do JUnit e registra o código de saída observado no recibo de fatos: a execução não é declarada bem-sucedida por presunção. A identidade vem do run (`GITHUB_SHA` como material lido, `GITHUB_EVENT_PATH` como HEAD da PR e merge preview quando difere, árvore e base resolvidas), o ambiente é o runtime observado e o recibo remoto exige subject_sha, digest do JUnit e exit_code.

A medição roda no workflow próprio `.github/workflows/controller-baseline.yml` (passo "Run skill tests and measure controller baseline"), e não no workflow de validação: o workflow obrigatório "Structure and tests" não pode ser alterado pela PR que ele mesmo valida, e o pacote de auditoria recusa essa alteração. O workflow é `workflow_dispatch` com concurrency e publica `baseline.json`, `baseline.md`, `junit.xml`, `baseline-facts.json` e `baseline-identity.json` como artefato do SHA medido, com retenção de 90 dias; a suíte roda dentro da medição para que o mesmo processo observe tempo e código de saída. O comando de medição é documentado em bloco próprio, e o validador de classificação confere a paridade dos dois blocos.

### Consumo canônico

A baseline medida fica versionada na raiz (`baseline.json`, `baseline.md`, `junit.xml`, `baseline-identity.json`, `baseline-facts.json`, `baseline-artifact.json`) e é reproduzida com as fixtures de `references/`:

```bash
python entregar-issue/scripts/report_controller_baseline.py --root . \
  --identity baseline-identity.json --junit junit.xml --facts baseline-facts.json \
  --artifact-record baseline-artifact.json \
  --workflow-map entregar-issue/references/controller-baseline-workflow-map.json \
  --flows entregar-issue/references/controller-baseline-flows.json \
  --g0 entregar-issue/references/controller-baseline-g0.json \
  --history entregar-issue/references/controller-baseline-history.json \
  --controls entregar-issue/references/controller-baseline-controls.json \
  --budgets entregar-issue/references/controller-baseline-budgets.json \
  --hotspots entregar-issue/references/controller-baseline-hotspots.json \
  --cohorts entregar-issue/references/controller-baseline-cohorts.json \
  --reconciliation entregar-issue/references/controller-baseline-reconciliation.json
```

Como o commit que grava a baseline é posterior ao material, o checkout é aceito como `stored-record` somente quando o SHA medido é ancestral e a árvore declarada confere. O `baseline-artifact.json` é produzido após o upload por `record_baseline_artifact.py` (`entregar-issue/scripts/`), que lê run e artefato pela API oficial, confere o HEAD do run, grava o digest do artefato e o sha256 de cada arquivo e acrescenta `artifact` à identidade. Identidade com artefato sem registro é recusada, e o registro é recusado quando o `junit.xml` lido não é o arquivo do run.

`scripts/report_controller_efficiency.py --baseline baseline.json` consome o relatório sem recomputar nem declarar ganho, e preserva os KPIs existentes. A #247 seleciona otimizações por custo e risco a partir dessa saída; a #248 compara workload equivalente com a baseline preservada.

Para `publication_amplification`, o numerador é a soma de `material_commits` e `handoff_commits`; para `remote_collections_per_material_commit`, é `remote_collections`. Ambos usam `material_commits` como denominador, a partir dos contadores do contexto do controlador. Se o denominador for zero, o relatório usa `null` para cada indicador e registra `zero_material_commits` em `kpi_unknowns` para cada chave. Os contadores brutos permanecem em `raw_metrics`. Com denominador positivo, zero no numerador é uma medida válida, não uma lacuna.
