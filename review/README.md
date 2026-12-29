# review

Painel de terminal para revisar PRs do GitHub com um agente do Claude. O agente
investiga e redige; você entende, questiona, decide e publica. Nada vai para o
GitHub sem você digitar `enviar`.

```text
review                 tela única, com o foco na lista de PRs
review 12329           a mesma tela com o PR escolhido (da pasta atual ou uma URL); analisa se preciso
review 12329 --deep    modo da análise: --quick, --deep ou --learn
review --mine          abre na aba ligada a --mine; também --requested e --history
review cancel 12329    cancela a análise em andamento
```

A tela é uma só, no estilo do Lazygit, com cinco painéis numerados:

```text
┌─ 1 PRs · Para mim 16 ──┐┌─ 4 app/Order.php +14 −6 ───────────────────────┐
│Direto Para mim Time …  ││@@ -381,6 +381,7 @@                             │
│❯ ● #12443 fix(open…    ││▶  384 +         'delivery_date',               │
└────────────────────────┘└────────────────────────────────────────────────┘
┌─ 2 Arquivos 3 ─────────┐┌─ 5 Achado 01/02 ───────────────────────────────┐
│❯ ● 1 Order.php  +14 −6 ││○ Pendente · severidade alta                    │
└────────────────────────┘│                                                │
┌─ 3 Achados 1/2 ────────┐│Problema                                        │
│❯ ○ ALTA  bloq Crédito… ││...                                             │
└────────────────────────┘└────────────────────────────────────────────────┘
```

- 1 PRs: os PRs da aba e o estado local de cada um. `[` e `]` trocam de
  aba (com o foco aqui, `←` e `→` também). `a` analisa, `enter` vai para os
  achados, `r` busca a aba de novo, `/` filtra, `w` abre no navegador e `x`
  cancela uma análise em andamento.
- 2 Arquivos e 4 Diff: os arquivos do PR e o diff colorido do arquivo
  escolhido. Num PR sem análise, o diff vem do `gh pr diff`, então dá para ler
  o código antes de apertar `a`. A busca espera o cursor parar por 0,3 s e
  fica 5 minutos em memória. No diff, `m` comenta e `c` conversa sobre a
  linha do cursor. Linhas longas quebram, e a continuação fica alinhada ao
  código, com a margem de números vazia; `w` no painel 4 liga e desliga a
  quebra.
- 3 Achados: os achados da IA. Escolher um leva o diff à linha dele. `a`,
  `d`, `r`, `c`, `p` e `l` agem no achado escolhido, e `s` abre o envio. Num PR
  sem análise, aparece "Não analisado · aperte a".
- 5 Detalhe: o achado escolhido ou o briefing (`b`; a borda diz para onde o
  `b` leva). Num PR sem análise, o título, o autor, as branches, os rótulos e
  a descrição do PR. Quando há mais texto abaixo, a borda de baixo diz quantas
  linhas faltam.

`tab` ou `1` a `5` trocam o foco, `+` amplia o painel com foco e `_` volta aos
cinco, e `q` sai. `?` abre um menu com as ações do painel com foco, uma linha
em branco e os atalhos globais. `↑↓` e `enter` executam um item, e `esc` ou
`?` fecham o menu. O que pede texto ou conferência (conversa, refino, check,
plano de envio) abre por cima, com as telas da skill, e `esc` volta. Em
terminal com menos de 90 colunas ou 20 linhas, aparece um painel por vez.

Cada aba é uma busca do GitHub definida em `[[sections]]` no
`~/.config/review/config.toml` (`title`, `query` e, opcionais, `short_title` para
a linha de abas, `flag` e `limit` até 100), como no gh-dash. Depois delas vem
uma aba fixa com as revisões locais que não aparecem em nenhuma busca. Só a
aba aberta é buscada. O resultado fica em cache por `section_cache_minutes`
(5 min) e continua aparecendo se a busca falhar. Na busca do GitHub, `org:` e
`repo:` na mesma query se somam: para um repositório só, use `repo:dono/nome`
sem `org:`.

## Como funciona

```text
 review (tela única)                   worker do PR (processo separado)
 lista, abre, decide, edita     ──▶    análise, conversa, refino (agente)
 to_agent.jsonl / to_ui.jsonl   ◀──    publicação (sem IA): preflight e publish
```

- Cada PR em análise tem um worker que continua rodando se você fechar a
  interface. Sem atividade por 10 minutos, ele desconecta o Claude e sai;
  quando você voltar, outro worker retoma a mesma sessão pelo id.
- No máximo 2 análises ao mesmo tempo (`max_concurrent`). As outras esperam
  na fila sem abrir o Claude. A vaga é um arquivo travado com `flock`: ocupar
  é atômico e a trava se solta se o processo morrer.
- Estados: Não analisado, Na fila, Analisando, Aguardando sua revisão, Em
  revisão, Publicado, Falha. Uma análise com falha ou cancelada é retomada
  com `a`.
- A metodologia vem dos arquivos de referência da skill (`review-guide.md`,
  `checklist.md`, `reviewers.md`). O programa só acrescenta o papel do agente
  e o protocolo das ferramentas.
- Com `jira_site` no config, a tarefa do Jira e os comentários são buscados antes da análise por um
  Claude pontual que só enxerga `getJiraIssue` e `listJiraIssueComments`.

## Segurança

O agente não tem Bash, Write, Edit, WebFetch nem conectores, e roda sem as suas
configurações do Claude Code. Ele lê arquivos só no worktree do PR, nas skills
e na pasta da rodada, e executa só `git` e `gh` de leitura (`gh api` com GET),
sem shell. Um hook PreToolUse nega qualquer outra ferramenta, inclusive as
chamadas de subagentes, e registra cada chamada em `agent_tools.jsonl`. O
agente não tem ferramenta de publicação: publicar é do programa, com as
verificações do núcleo (HEAD, linhas do diff, duplicados, review pendente,
versão aprovada) e só depois do `enviar`.

## Dados

As rodadas ficam em `~/.local/state/pr-review` (a mesma pasta da skill), com os
clones e worktrees em `repos/` e `worktrees/` dentro dela. Configuração em
`~/.config/review/config.toml`, instalada pelo chezmoi, e por cima dela
`~/.config/review/config.local.toml`, fora do git, para as abas e o site do Jira
da empresa.

## Desenvolvimento

O código mora nos dotfiles, em `review/` na fonte do chezmoi
(`~/.local/share/chezmoi/review`), numa pasta que o chezmoi não copia para o
home. O script `run_onchange_after_install-review.sh` instala o comando com
`uv tool install --editable` apontando para essa pasta, então uma edição ali vale
na hora; o script roda de novo quando o `pyproject.toml` ou o `uv.lock` mudam.

```bash
uv run python -m unittest discover -s tests/unit          # regras novas
cd tests/core && uv run python -m unittest discover -s .  # núcleo copiado da skill
```

`poc/` guarda a prova de conceito do SDK e os resultados (`poc/RESULTS.md`).
O núcleo em `src/review/core/` é uma cópia temporária da skill: veja
`docs/debt.md`.
