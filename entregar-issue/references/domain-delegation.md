# Delegacao de especialidades

## Regra geral

Delegar somente quando a especialidade possui trabalho material que nao cabe em checklist interno. Cada delegacao recebe requisito, caminhos, identidade, write ownership e fingerprint. Nenhuma especialidade possui ciclo, plano global, freeze, publicacao ou decisao final.

## Design de interface

Acionar para mudanca percebida ou operada pelo usuario: conteudo, estado, interacao, layout, navegacao, responsividade, acessibilidade ou design system. Criacao de nova tela, pagina, rota navegavel ou dashboard e sempre aplicavel.

Para o fluxo padrao do `entregar-issue`, executar duas chamadas com fingerprints distintos:

1. `mode=guidance`, `phase=pre-implementation`: antes da primeira edicao visual, produzir hierarquia, acao primaria, estados, estrategia responsiva, acessibilidade e componentes/tokens do design system a reutilizar. Operar sem escrita.
2. `mode=internal-verification`, `phase=post-implementation`: depois do diff estabilizar e antes do gate final, verificar o recorte implementado em leitura e devolver findings/evidencias.

Usar `implementation` somente quando o controlador atribuir caminhos visuais exclusivos a `design-interface`. Nunca permitir escrita concorrente no mesmo caminho. Nao reduzir a aplicabilidade porque a issue descreve apenas comportamento e nao fornece preferencias esteticas.

## Fluxos conversacionais

Acionar quando etapa futura recuperar contexto persistido ou quando houver correlacao, callback, fila, retry, idempotencia, expiracao, cancelamento, concorrencia ou isolamento.

## Documentacao do repositorio

Manter atualizacao simples como modulo interno. Acionar a Skill completa apenas para descoberta ampla, ADR, API, runbook, reorganizacao, fontes geradas ou varredura global de contradicoes.

## Resultado

Validar contrato, `input_fingerprint`, `reused`, identidade, artefatos e caminhos. Resultado de especialidade e evidencia interna; nao encerra a entrega.

## Procedimento por fase

**Implementacao interna**

0. Quando o plano marcar `design-interface` em `pre-implementation`, executar primeiro a chamada em `mode=guidance`, passando requisitos visuais, rotas/cenarios, caminhos planejados, design system relacionado e `input_fingerprint`. Nao iniciar a edicao visual enquanto essa orientacao nao tiver definido hierarquia, estados, interacao, estrategia responsiva, acessibilidade e componentes/tokens a reutilizar. A implementacao continua pertencendo ao `write_owner` definido pelo controlador.

**Especialidades condicionais**

- `design-interface`: para qualquer impacto visual material, executar **duas fases com fingerprints distintos**: `mode=guidance`, `phase=pre-implementation`, antes da primeira edicao visual; e `mode=internal-verification`, `phase=post-implementation`, depois que o diff estabilizar e antes do gate final. Nova tela/pagina/rota navegavel e sempre impacto visual material, mesmo quando a issue nao prescreve estilo. A verificacao deve cobrir ao menos hierarquia/acao primaria, estados aplicaveis, responsividade, teclado/foco/acessibilidade e aderencia ao design system real.
- `fluxos-conversacionais`: acionar uma vez por fingerprint quando houver continuidade persistida, callbacks, filas, retry, idempotencia, expiracao, cancelamento ou concorrencia.
- `documentacao-repositorio`: acionar somente para reorganizacao ampla, ADR/runbook/API, contradicao global ou impacto documental que exceda o delta local.

Canonicalizar pedidos por `skill + requirements + paths + input_fingerprint`. Para `reuse-candidate`, verificar hash, identidade, resultado e artefato antes de pular a chamada.

## Gatilhos e invariantes do control plane

**Especialidades**

- `design-interface`: duas fases com fingerprints distintos, `mode=guidance` antes primeira edicao visual e `mode=internal-verification` apos diff e antes gate final. Nova tela/pagina/rota navegavel sempre impacto visual material; aplicar verificacao integral em `references/domain-delegation.md`.
- `fluxos-conversacionais`: continuidade persistida, callbacks, filas, retry, idempotencia, expiracao, cancelamento ou concorrencia.
- `documentacao-repositorio`: somente impacto amplo, ADR/runbook/API ou contradicao global.

Canonicalizar por `skill + requirements + paths + input_fingerprint`; `reuse-candidate` exige hash, identidade, resultado e artefato.
