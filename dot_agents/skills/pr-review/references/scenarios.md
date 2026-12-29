# Critérios de aceite: como cada um foi validado

Estado em 29/12/2026, P0. "Mecanismo" quer dizer que o painel, o estado e a
publicação fazem o que o critério pede; "semântico" quer dizer que depende do
agente investigar e julgar bem, o que só se valida com um review de verdade.

| # | Critério | Validação | Estado |
|---|---|---|---|
| 1 | PR com tarefa no Jira | semântico | falta: primeiro review real |
| 2 | PR sem documentação suficiente | semântico (briefing marca regras inferidas e desconhecidas) | falta |
| 3 | Problema de regra de negócio | semântico | falta |
| 4 | Falso positivo descartado após discussão | mecanismo: `withdraw` (unidade); semântico falta | parcial |
| 5 | Conversa com várias interações | mecanismo: laço da conversa (e2e com uma troca por conversa, duas conversas) | parcial |
| 6 | Dúvida que o agente não tinha levantado | semântico | falta |
| 7 | Achado alterado durante a conversa | e2e: `finding` rev 2 no meio do `chat`, aprovação invalidada | ok |
| 8 | Refinamentos sucessivos com prompt livre | unidade: duas propostas adotadas em sequência | ok (mecanismo) |
| 9 | Edição manual e volta à versão anterior | unidade (edit + restore) e e2e (edit) | ok |
| 10 | Aprovação revalidada após mudar o comentário | unidade (editorial × material, decisão atrasada ignorada) e e2e | ok |
| 11 | Review sem achados | e2e: briefing "nenhum achado relevante", navegação, comentário próprio | ok (mecanismo) |
| 12 | Review pendente com comentários inline | sandbox real: 5 inline + 1 no corpo | ok |
| 13 | Linhas adicionadas e removidas | sandbox real: RIGHT, LEFT, LEFT contexto, várias linhas | ok |
| 14 | Commits novos antes de publicar | sandbox real: plano bloqueado; `refresh` aponta só o achado cuja linha mudou | ok |
| 15 | Sem comentário duplicado | sandbox real: versão já enviada fica fora; comentário parecido vira aviso, nada é retirado | ok |
| 16 | Falha de comunicação com o GitHub | unidade com `gh` falso: offline, thread nula; progresso local mantido; reenvio sem duplicar | ok |
| 17 | Cancelar sem publicar | e2e: esc na confirmação; `publish` recusa sem `enviar` (unidade e sandbox) | ok |
| 18 | Painel fechado de repente | e2e: matar a sessão do tmux vira `closed` | ok |
| 19 | Sem processo órfão | e2e: `pgrep` depois de fechar e depois de `q` | ok |
| 20 | Fora do tmux | `open` sem `$TMUX` responde `ui: chat (fora do tmux)` | ok (mecanismo); fluxo no chat falta |

Os de estado "falta" e "parcial" precisam de um review real conduzido pelo
agente. Primeiro alvo sugerido: um PR do próprio usuário (não publica nada em
PR de colega) ou um PR de colega só até o plano, sem `enviar`.
