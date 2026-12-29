# pr-review

Code review interativo de um PR do GitHub. A IA recupera o contexto, investiga
por risco e redige; você entende, questiona, aprende, decide e publica.

| Skill | Para quê |
|---|---|
| `/pr-review` | Revisar o PR de alguém, com conversa e decisão achado por achado |
| `/review-pr` | Revisar o próprio PR antes de pedir revisão ao time |
| `/review-pr-diffo` | Revisar no Diffo, com conversa no navegador |
| `/review-pr-github` | Review automático direto para a review pendente (será substituído pelo `/pr-review` depois da validação de paridade) |

## Uso

```text
/pr-review                         # PR da branch atual (ou escolher entre os que pedem sua revisão)
/pr-review 4821
/pr-review https://github.com/org/repo/pull/4821
/pr-review 4821 --quick            # só crítico e alto, poucas interações
/pr-review 4821 --deep             # revisores independentes, fluxos completos
/pr-review 4821 --learn            # mais explicação do domínio e das técnicas
```

O agente junta PR, Jira, código, testes, checks e reviews anteriores, e abre
um popup do tmux sobre o Claude Code (95% da janela, até 104 colunas), como o
do `/task-quiz`. Fechar o popup não perde nada: `/pr-review` com o mesmo PR
retoma. Cabeçalho e atalhos fixos, conteúdo rolável no
meio, uma atividade por tela. Primeiro a visão geral (objetivo, solução,
regras de negócio marcadas como confirmada `✓`, inferida `~` ou sem definição
`?`, e uma linha de validação); a fonte de cada regra, os checks e as
limitações ficam em `v`. Depois os achados, um por vez.

### Atalhos

O rodapé de cada tela mostra os atalhos dela. Em popup baixo (menos de 18
linhas), só a primeira linha aparece e `?` mostra o resto. `pgup`/`pgdn` (e
`↑↓` onde não há lista) rolam o conteúdo em qualquer tela.

| Tela | Tecla | Ação |
|---|---|---|
| visão geral | `enter` `v` `c` `f` `s` `q` | revisar, detalhes, conversar, arquivos, resumo, sair |
| achado | `a` | aprovar: o mérito técnico e o texto desta versão (bloqueante pede antes a sua explicação) |
| | `d` | descartar (`a` recupera) |
| | `e` | editar o comentário (`ctrl+x ctrl+e` abre o `$EDITOR`) |
| | `r` | refinar com IA: instrução livre ou estilo 1-7; mostra a atual e a proposta |
| | `c` `p` `l` | conversar, perspectivas de engenharia, aprender (cada um na sua tela, com histórico) |
| | `v` | evidências, premissas, código e link do trecho no GitHub |
| | `←` `→` (ou `b` `n`) | anterior, próximo |
| | `?` | mais: `o` abrir código, `h` versões, `m` comentário seu, `f` arquivos, `t` nits, `s` resumo |
| | `esc` | voltar |
| arquivos | `↑↓` `enter` `m` | escolher, abrir, comentário geral; no arquivo: `c` conversar sobre um trecho, `m` comentar, `l` explicar, `←` `→` outro arquivo |
| conversa | `enter` `alt+enter` `esc` | enviar, nova linha, voltar (a posição da tela de antes fica) |
| resumo | `↑↓` `enter` | escolher como encerrar: salvar como review pendente, Comment, Approve, Request changes, continuar, sair sem publicar |
| publicação | `enviar` | confirma; `-N` tira ou recoloca o item N; `esc` cancela |

Estados de um achado: pendente, aprovado, descartado, retirado pela IA e
"aprovação invalidada" (mudou depois de aprovado e precisa de novo `a`).

A publicação padrão é a **review pendente**: os comentários ficam no GitHub só
para você, até clicar em "Submit review". Também dá para publicar como
Comment, Approve ou Request changes (os dois últimos não aparecem no seu
próprio PR). Antes de enviar, o painel mostra o texto exato de cada
comentário e os avisos (review pendente que já existe e será mantida,
comentário parecido de outra pessoa, PR que mudou, achados ainda pendentes).
Nada é enviado sem você digitar `enviar`.

Fora do tmux, ou com a janela pequena demais, o review acontece no chat, com a
mesma lógica. Se o painel fechar no meio, rode `/pr-review` de novo com o
mesmo PR: ele oferece continuar.

## Como funciona

```text
 painel do tmux (review_ui.py)            Claude Code (esta sessão)
 navega, edita, aceita/descarta           contexto, investigação, achados,
 sem esperar o agente                     conversa, refino, perspectivas
        │  to_agent.jsonl ── review.py turn ──▶  ação que precisa do agente
        ◀── to_ui.jsonl ──────────────────────  briefing, achados, respostas
                                                     │
                                  review_github.py (sem IA): diff, HEAD,
                                  review pendente, plano, envio, falhas
```

- **Painel** (`scripts/review_ui.py`): uma aplicação de tela cheia do Prompt
  Toolkit; cada tela é desenhada pelo Rich na largura do momento, então
  redimensionar só redesenha. Cores ANSI com sentido fixo (verde aprovado,
  amarelo atenção, vermelho crítico, ciano títulos e teclas), sem cinza escuro
  em texto que se lê. Não investiga.
- **Canal** (`scripts/review_channel.py`): dois JSONL, um escritor cada, com
  trava e chave de idempotência.
- **Estado** (`scripts/review_store.py`): rodadas em `~/.local/state/pr-review`
  (pasta 700, arquivos 600), fora do git e dos dotfiles. O estado de cada
  achado (versões, decisões, aprovação) é recalculado do registro.
- **Diff** (`scripts/review_diff.py`): onde o GitHub aceita comentário.
- **GitHub** (`scripts/review_github.py`): plano, verificações e publicação.
  Comportamentos da API verificados em `references/github.md`.
- **Comando** (`scripts/review.py`): junta as partes; para o agente, cada ação
  do usuário que precisa dele custa uma chamada (`turn`).
- **Investigação e redação**: o agente da sessão, seguindo
  `references/review-guide.md`.

## Decisões

- **O agente desta sessão investiga e conversa**, não um `claude -p`
  separado: já tem o contexto e não reenvia tudo a cada pergunta (mesma
  medição do `/task-quiz`). No `--deep`, subagentes sem o contexto da conversa
  revisam de forma independente, para não herdar a descrição do autor como
  verdade.
- **O painel só espera o agente quando precisa dele.** Navegar, aceitar,
  descartar, editar e criar comentário não esperam.
- **Mérito, texto e publicação são decisões separadas.** `a` aprova mérito e
  texto da versão atual; qualquer versão nova derruba a aprovação do texto, e
  uma mudança que não é só de redação derruba também o mérito. Publicar exige
  digitar `enviar`, e o `publish` confere esse registro antes de chamar o
  GitHub.
- **Comentário por comentário pelo GraphQL**, sobre uma review pendente criada
  vazia (ou a que já existe). Dá o resultado de cada um, preserva a review
  pendente que você já tinha e permite reenviar depois de uma falha sem
  duplicar. O REST criaria tudo de uma vez, mas recusa a review inteira por
  uma linha inválida e não acrescenta a uma review existente.
- **Nada é descartado por semelhança de texto.** Comentário parecido de outra
  pessoa nas mesmas linhas vira aviso; só fica de fora, também com aviso, a
  versão que esta rodada já enviou.
- **HEAD mudou, publicação bloqueada.** O `refresh` atualiza o diff e aponta
  os achados cujo trecho mudou, para o agente revalidar.
- **Infraestrutura copiada do `/task-quiz`**, como dívida planejada
  (`references/debt.md`).

## Limitações conhecidas

- A sessão do Claude Code fica ocupada durante o review, e cada ação que
  precisa do agente aparece no chat como uma chamada de ferramenta.
- A conversa no painel leva o tempo que o agente leva para pensar e
  investigar.
- Tecla apertada enquanto o agente responde fica no buffer do terminal e vale
  depois.
- Edição manual mantém o mérito aprovado: o agente não é consultado. Se a
  edição muda o sentido técnico, vale reabrir a conversa.
- Comentário em linha fora do diff vai para o corpo da review (limite do
  GitHub).
- Aprovar ou pedir mudanças no PR de outra pessoa não foi testado no GitHub
  real (o sandbox só tem PRs do próprio usuário).
- Os critérios que dependem do julgamento do agente ainda não foram
  validados com um review real (`references/scenarios.md`).
- No Codex, o painel deve funcionar (é só Bash), mas não foi testado.

## Testes

```bash
cd ~/.agents/skills/pr-review
PYTHONDONTWRITEBYTECODE=1 uv run -q --with rich --with prompt_toolkit \
  python -m unittest discover -s tests -p 'test_*.py'
```

Unidade (diff, estado, publicação com `gh` falso) e ponta a ponta (painel
real num tmux oculto). A integração com o GitHub real foi feita no sandbox
privado `tsantos8080/pr-review-sandbox`, com dados fictícios.
