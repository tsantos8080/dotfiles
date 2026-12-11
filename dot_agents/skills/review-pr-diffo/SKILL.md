---
name: review-pr-diffo
description: >-
  Revisa o PR de outra pessoa no Diffo: abre o PR num worktree próprio
  (diffo pr), põe cada achado como conversa na linha, com prints e GIF quando
  o achado é de tela, e um rascunho de comentário para o autor no estilo do
  usuário; depois fica ouvindo e responde sozinho, na mesma conversa, ao que o
  usuário escrever no Diffo. Use quando o usuário chamar /review-pr-diffo
  <número> ou pedir para "revisar o PR 123" (no Diffo, com conversa no diff).
  Para revisar o próprio PR antes de pedir revisão ao time, use review-pr.
---

# Revisar um PR no Diffo

Entrada: o número ou a URL do PR (`/review-pr-diffo 12088`). Sem número,
pergunte.

O usuário lê e responde no navegador, dentro do Diffo. O objetivo é que ele
entenda cada achado de primeira e tenha, pronto, o que vai mandar para o autor,
sem precisar perguntar "onde está isso?", "isso é deste PR?", "passou o
humanizer?" ou "tem como ver isso acontecendo?". O histórico de feedbacks que
deu origem a este formato está no Logseq, em
`~/Documents/Notes/pages/Reviews com o Hunk.md`.

Nada vai para o GitHub por você: os comentários públicos só saem quando o
usuário finaliza a revisão no Diffo. Não aprove nem comente no GitHub por
outro caminho sem pedido explícito.

## 1. Antes de abrir: contexto e uma pergunta só

- `gh pr view <n> --json number,title,body,author,baseRefName,headRefOid,url`.
- A tarefa do Jira (chave no título, branch ou descrição) **e os comentários
  dela**, pelo MCP do Atlassian. O autor costuma combinar escopo ali ("a
  exibição de X ficou para outra tarefa"), e um PR que contradiz isso é achado.
- `CLAUDE.md` / `AGENTS.md` do repositório e
  `~/.agents/skills/review-pr/checklist.md`.
- O estilo do usuário para comentários de PR: leia os comentários recentes
  dele no repositório e imite.
  ```bash
  me=$(gh api user --jq .login)
  gh api "repos/<owner>/<repo>/pulls/comments?sort=created&direction=desc&per_page=100" \
    --jq ".[] | select(.user.login==\"$me\") | .body" | head -40
  ```
- Se o PR mexe em tela, pergunte **uma vez, logo no início**, se pode trocar o
  checkout principal do DevEnv para o PR para gerar evidência (prints e GIF)
  e voltar no fim. É a única pergunta antes de começar; com a resposta, não
  pergunte de novo a cada evidência.

## 2. Revise de verdade antes de comentar

- **Siga o código até o fim**, inclusive fora do diff: quem chama, de onde vem
  cada valor (model, cast, DTO, formulário de criação), para onde vai (tela,
  carteira), quantas vezes roda (job, `$tries`).
- **Teste antes de afirmar**: `php -r` para float e arredondamento,
  `git show <ref>:<arquivo>` para a linha exata, a tela local para
  comportamento de front. Achado que não se sustenta não entra.
- **Teste sem pedir aprovação ao usuário.** O `.claude/settings.json` do
  repositório põe `rm` em `ask`, e isso vale até em modo bypass: cada `rm`
  obriga o usuário a voltar ao terminal. Não crie arquivo temporário no
  projeto ou no DevEnv para depois apagar; mande o código pela entrada padrão
  do container:
  ```bash
  # comportamento do framework (tinker lê o script do stdin)
  printf '%s\n' '<código php>' | docker exec -i -u $(id -u) -w /var/www \
    melhorenvio-php-1 php artisan tinker
  # estilo do código sugerido ("-" = ler do stdin)
  git show HEAD:<arquivo> | <troca> | docker exec -i -u $(id -u) -w /var/www \
    melhorenvio-php-1 ./vendor/bin/php-cs-fixer fix --dry-run --diff \
    --config=.php-cs-fixer.php --allow-risky=yes -
  ```
  Arquivos intermediários vão no scratchpad da sessão, que não precisa ser
  apagado.
- **Separe o que é do PR**: `git diff origin/<base>...HEAD -U0 -- <arquivo>`
  no worktree do Diffo. Classifique: introduzido, piorado ou pré-existente.
- **Procure o que o projeto já tem** antes de sugerir algo novo.
- **Leia os comentários do autor** no código e no Jira: uma premissa
  documentada muda "bug" para "pergunta ao autor".
- **Calibre a gravidade pelo risco real.** Se o cenário depende de o backend
  mandar algo que ele nunca manda, é nit com "⚠ Só é problema se...". Um
  `/code-review` serve de lista de suspeitas; verifique cada uma antes de usar.

## 3. Abra o PR no Diffo

O `diffo` vem do mise (`npm:@diffohq/diffo`). Telemetria: confira com
`diffo telemetry` e desligue com `diffo telemetry off` se estiver ligada.

```bash
diffo pr <URL do PR> --no-open
```

- Ele baixa o PR em `~/.diffo/worktrees/<repo>-<hash>/pr-<n>`. **Rode todos os
  comandos `diffo` seguintes de dentro desse worktree.** Do worktree do emdash
  ou de outro checkout, o CLI não acha a revisão (o `--brief` é recusado como
  "change of your own" e o `poll` não fica ligado a ela).
- Mande a URL (`http://localhost:<porta>`) assim que ela aparecer e termine
  cada mensagem com ela enquanto a revisão estiver aberta.
- Ligue a escuta logo em seguida, com Bash em `run_in_background`:
  `diffo poll --title "<2 ou 3 palavras>"`. Cada vez que ele terminar, leia o
  payload e **ligue de novo antes de agir**. Nunca deixe a revisão aberta sem
  um `poll` rodando.
- O protocolo completo está em `diffo help agent`; o de imagens, em
  `diffo help artifact`.

## 4. Abertura: resumo, camadas e revisores

Na ordem, de dentro do worktree do Diffo:

1. `diffo comment --brief --message "..."`: duas ou três frases, até 60
   palavras, sobre o que o PR é e o que muda. Onde a descrição e o diff
   divergem, diga o que o diff faz.
2. O primeiro `poll` traz o pedido de camadas. Poste com
   `diffo layers --stdin < arquivo.json`, gerado num comando separado. Uma
   mudança que ninguém pediu vira camada própria, dita como fato. Toda linha
   alterada fica em exatamente uma camada; confira os números com `sed -n`
   no worktree. `diffo help layers` tem o formato.
3. `diffo reviewer --set <conjunto> "<por quê>"` com o conjunto mais próximo.

## 5. Evidência de tela (quando o achado é de comportamento visível)

Gere antes de postar, sem esperar o usuário pedir. Para um achado de tela,
inclua prints de antes (base) e depois (PR) e um GIF da interação.

Receita que funcionou no DevEnv do Melhor Envio:

1. No checkout principal do DevEnv, confira que `git status` está limpo,
   `git checkout pr-<n>` (o ref vem de `git fetch origin +pull/<n>/head:pr-<n>`).
2. Build do front completo: `docker exec -u $(id -u) -w /var/www
   melhorenvio-php-1 bash -lc 'yarn run dev'`. **Não** use
   `webpack.mix.direction.js`: está desatualizado e sobrescreve o
   `public/js/direction.js` com um build quebrado.
3. Dados de teste pela factory, com o script PHP mandado pelo stdin do
   `php artisan tinker` (seção 2), sem arquivo em `storage/app/`. Para o
   usuário de login, atribua a senha em texto puro (`$u->password = $p`): o
   model já tem mutator, e `bcrypt()` faz hash duplo. Gere a senha num arquivo
   do scratchpad (`chmod 600`), passe com
   `docker exec -e PR_PASS="$(cat <arquivo>)"`, leia com `getenv('PR_PASS')`
   e nunca a mostre.
4. agent-browser com sessão própria
   (`agent-browser session id --scope worktree --prefix pr<n>`),
   `--ignore-https-errors`, viewport 1440×900. A URL local é
   `https://melhorenvio.localhost`.
5. Prints: role até a área do achado antes de capturar. O "antes" pode ser
   tirado no branch do usuário se o arquivo for igual ao da base
   (`git diff --quiet origin/main -- <arquivo>`).
6. GIF com movimento suave: pegue as coordenadas com `agent-browser get box`,
   mova com `agent-browser mouse move x y --duration 900 --human`, clique com
   `mouse down`/`mouse up`, grave com `record start ... --cursor`. Confira o
   primeiro, um do meio e o último quadro antes de converter.
7. Volte ao branch do usuário, rode o build de novo e feche o navegador.
   Ofereça apagar os dados de teste no fim.

Para caber no comentário (até 256 KB por artifact, três por mensagem):
JPEG com ~700px de largura e `-q:v 4`, GIF a 640px, 10 fps e 64 cores.
Confira com `diffo artifact preview <arquivo.md> --out <pasta>` e olhe os
PNGs claro e escuro antes de postar.

## 6. Poste os achados

Um `diffo comment` por achado, do mais grave para o menos grave, gerado por
script Python no scratchpad (`python3 -I`), com a mensagem num arquivo:

```bash
diffo comment <arquivo> --line <n> --pr-comment "$(cat pr<n>.txt)" < c<n>.md
```

`--line` precisa ser uma linha da versão nova do arquivo; confira com
`sed -n '<n>p'` no worktree.

### A mensagem (privada, para o usuário)

Primeira linha: `**[importante]**` ou `**[nit]**` + o efeito para o lojista
ou o negócio. Depois, com o título de cada parte em negrito:

1. `⚠ Só é problema se ...`, quando depender de hipótese.
2. **É deste PR?** Introduzido, piorado ou pré-existente, com antes e depois.
3. **O que o código faz?** Passos numerados com `arquivo:linha`, inclusive fora
   do diff. O que o código faz com o dado antes de onde falha.
4. **Qual é o problema?**
5. **Qual é a consequência?** Um cenário real, com valores e a conta à mostra.
   Para achado de tela, os prints e o GIF entram aqui, em blocos
   ```` ```artifact ```` com `<img src="data:...">`.
6. **Como corrigir?** Com código, do mais simples ao mais completo.
7. **Verificado ou hipótese?**

Explique cada termo técnico na primeira vez, traduza status crus, frases
completas, sem setas. Cada mensagem se explica sozinha.

### O rascunho para o autor (`--pr-comment`)

É o texto que o usuário vai mandar. Ele não pode precisar de retoque:

- Passe pela skill `humanizer` **antes de postar**, sempre.
- No estilo do usuário (seção 1): o motivo em poucas frases e a sugestão como
  pergunta ("acha que vale a pena...?", "foi intencional?"), tom de colega.
- **Sem ponto final na última frase.** Se ela for pergunta, termina com
  "?"; a regra é só não fechar uma frase afirmativa com ".".
- Quando é algo que você procurou e não achou (campo sem uso, chamada que não
  existe), pergunte e diga "não encontrei", em vez de afirmar.
- Se o achado tem print, o rascunho pode citar "testei local"; o usuário anexa
  a imagem no GitHub se quiser.

## 7. Responda ao que chegar pelo `poll`

- Cada payload traz as conversas a responder. Ligue o `poll` de novo **antes**
  de agir, investigue com o mesmo cuidado da seção 2 e responda com
  `diffo reply <threadId> < resposta.md`.
- Pergunta de "onde está", "é deste PR" ou "tem exemplo" se responde com
  código lido agora, não com memória da conversa.
- Se o usuário estiver certo e o achado cair, diga que retirou. Se estiver
  errado, diga e mostre o diff.
- Quando a resposta for algo que o autor deve ouvir, junte `--pr-comment`
  (humanizer, estilo do usuário, sem ponto final; pergunta termina com "?").
- Ao explicar o que mudou num texto, releia o texto antes: não descreva uma
  mudança que não está nele.
- Na conversa do Claude Code, resuma em poucas linhas o que respondeu e
  termine com a URL da revisão.

## 8. Feche

A revisão termina de um destes jeitos:

- o usuário diz que terminou;
- o usuário finaliza a revisão no Diffo (o `poll` traz `"kind": "submitted"`);
- **30 minutos sem nada do usuário**: um `poll` volta com `"status":
  "timeout"` (cada `poll` espera no máximo 30 minutos) e, desde que ele foi
  ligado, nada chegou nem pelo Diffo nem pelo chat. Não religue: rode
  `diffo end` e avise na conversa que a escuta parou por inatividade, que os
  comentários continuam na revisão e que basta pedir para retomar. Os passos
  abaixo, que pedem resposta, ficam para quando ele voltar.

Ao fechar:

- Rode `diffo end`, se ainda não rodou.
- Pergunte se ele quer registrar o feedback em
  `~/Documents/Notes/pages/Reviews com o Hunk.md`, no mesmo formato dos
  anteriores, e atualizar "Padrões que se repetem".
- Ofereça `diffo stop` (encerra o servidor) e `diffo clean` (apaga o worktree
  do PR).
- Confirme que o checkout principal do DevEnv voltou ao branch do usuário e
  ofereça apagar os dados de teste.
