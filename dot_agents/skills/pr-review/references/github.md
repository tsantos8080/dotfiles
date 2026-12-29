# API do GitHub: o que foi verificado

Testes de 29/12/2026 no repositório privado `tsantos8080/pr-review-sandbox`
(PR #1, dados fictícios), com `gh` 2.102, e na documentação oficial
(docs.github.com/en/rest/pulls/reviews, /rest/pulls/comments,
/graphql/reference/pulls).

| Comportamento | Como foi verificado |
|---|---|
| `POST .../reviews` sem `event` cria review `PENDING`, visível só ao autor | sandbox (T1) e doc |
| `comments[]` aceita `line`, `side`, `start_line`, `start_side` (a doc lista sem descrever) | sandbox (T1): RIGHT, LEFT, várias linhas de cada lado, contexto |
| LEFT aceita linha de contexto pela numeração antiga (a doc fala só em removidas) | sandbox: LEFT 22-24 com a 24 de contexto; LEFT 19 sozinha, ancorada em `def apply_coupon` |
| Uma linha fora do diff faz o REST recusar a review inteira (422 "Line could not be resolved"), sem gravar nada | sandbox (T5) |
| Segunda review pendente da mesma pessoa no mesmo PR: 422 "User can only have one pending review per pull request" (a doc não diz) | sandbox (T3) |
| O REST não acrescenta comentário a review pendente existente; `addPullRequestReviewThread` (GraphQL) acrescenta e preserva os anteriores | doc e sandbox (T4) |
| `addPullRequestReviewThread` com linha fora do diff devolve `thread: null` **sem erro** | sandbox (T4b) |
| `GET .../reviews` lista a review pendente do próprio usuário; `GET .../pulls/<n>/comments` não lista comentários pendentes | sandbox (T2) |
| Em review pendente, `GET .../reviews/<id>/comments` devolve `line` e `side` nulos; o GraphQL (comentários da review) devolve os certos | sandbox |
| `startLine` do objeto thread pode vir maior que `line` em comentário de uma linha; o do comentário vem certo | sandbox |
| Depois de um push, o GitHub reposiciona os comentários e marca `isOutdated` o que caiu em linha alterada | sandbox (T6) |
| Review criada com `commit_id` antigo fica com a linha do commit antigo, sem reposicionar | sandbox (T10): por isso a skill bloqueia a publicação se o HEAD mudou |
| `POST .../reviews/<id>/events` envia; `DELETE .../reviews/<id>` apaga pendente | sandbox (T7, T8) e doc |
| COMMENT sem corpo e sem comentários: 422 | sandbox (T9) |
| APPROVE no próprio PR: 422 "Can not approve your own pull request" | sandbox (T7a) |
| Âncora de arquivo na aba Files: `#diff-<sha256 do caminho>R<linha>` | uso comum; não há doc oficial |
| Criar conteúdo rápido demais pode cair no limite secundário | doc |

Não verificado: aprovar ou pedir mudanças no PR de outra pessoa (o sandbox só
tem PRs do próprio usuário) e o limite secundário na prática.
