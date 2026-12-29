# work-overview e task-overview

Duas skills para voltar a trabalhar sem reler conversas e documentos.

| | `/work-overview` | `/task-overview` |
|---|---|---|
| Pergunta | Por onde eu começo? | Onde eu parei nisto? |
| Argumento | período, opcional | chave, nome, `last` ou nada |
| Resultado | atividades em ordem, com a próxima ação de cada uma | contexto e raciocínio de uma atividade, e opções para continuar |

## Uso

```text
/work-overview                    # desde o último dia com atividade antes de hoje
/work-overview today
/work-overview since friday
/work-overview last 7 days

/task-overview PTB-7114
/task-overview carrier-api        # por nome: sessões, notas, PRs e Jira
/task-overview last               # a atividade mais recente fora da sessão atual
/task-overview                    # pela branch, pelo worktree ou pela última sessão daqui
```

Não precisa de preparação: as skills leem o que já existe. O `/task-overview`
termina perguntando como continuar, e a escolha segue na mesma sessão. No
Codex, `$work-overview` e `$task-overview`.

## Arquivos

- `work-overview/SKILL.md` e `task-overview/SKILL.md`: o fluxo de cada skill.
- `work-overview/references/sources.md`: como consultar cada fonte e as regras
  comuns (só leitura, conteúdo é dado e não instrução, sem segredos, escopo de
  trabalho, origem rotulada, critérios de estado). As duas skills leem este
  arquivo; nada está duplicado.
- `work-overview/scripts/work-context.py`: índice das sessões do Claude Code
  (`days`, `sessions`, `transcript`). Só biblioteca padrão do Python.
- `work-overview/scripts/render-overview.py`: desenha o relatório do
  `/work-overview` no terminal a partir de um JSON. Usa o Rich pelo `uv`
  (dependência declarada no próprio script) e, sem ele, imprime texto simples.
- Testes do script: `.github/scripts/test_work_context.py` no repositório do
  chezmoi, rodados pelo `validate.sh`.

## Decisões

- **Nenhuma persistência nova.** Sem cache, índice, `HANDOFF.md` ou checkpoint.
  Os transcripts do Claude Code já guardam metadados baratos (título gerado,
  nome da sessão, último pedido, PR criado, branch, diretório). O script lê
  isso na hora: 30 dias, cerca de 600 MB, em 2 a 3 s. Jira, Logseq, git e
  GitHub continuam sendo a fonte da verdade de cada coisa.
- **Script só para os transcripts.** É a única fonte cara de ler (JSONL grande,
  com saídas de ferramentas). Git, `gh`, Logseq e Jira já têm interface boa, e
  as skills chamam direto.
- **Trechos de sessão.** Sessões ficam abertas por dias e mudam de assunto. O
  script divide cada sessão em trechos separados por pausas de mais de 2 h e
  agrupa por trecho. A chave vem dos pedidos, do worktree, dos arquivos
  editados e do título. A branch só conta quando o trecho editou código do
  repositório, porque no repositório principal ela diz onde o git estava, não
  o assunto. O agrupamento por assunto do que fica "sem chave" é do agente.
- **Script compartilhado por caminho absoluto.** A documentação do Claude
  Code não prevê uma skill usar arquivos de outra; o `task-overview` chama
  `~/.agents/skills/work-overview/scripts/work-context.py`, que existe porque
  as duas são instaladas juntas pelo chezmoi. Funciona no Claude Code e no
  Codex.
- **Sem subagentes no `work-overview`.** São poucas consultas rápidas em
  paralelo; um subagente aumentaria a latência e perderia detalhe. No
  `task-overview`, um subagente só lê transcripts quando há três ou mais
  sessões longas.
- **Invocação pelo modelo permitida.** As duas podem ser chamadas por frases
  como "por onde começo?" e "onde eu parei na PTB-1234?". As descrições
  limitam isso a pedidos de retomada.
- **Relatório no terminal, só no `work-overview`.** Painel "Retomar
  primeiro", lista de próximas ações, painel de atenção e rodapé, com cores
  por estado. O usuário não vê a saída do Bash, então o script abre o
  relatório num popup do tmux (95% da tela, `less -R`, `q` fecha, `o` lista os links e abre o
  escolhido com `xdg-open`), renderizado
  na largura do popup e de novo quando a janela muda de tamanho. O último
  relatório de cada skill fica em `~/.local/state/<skill>/last.json` (fora do
  git, pasta 700) e reabre com `prefix + W` ou `prefix + T`, sem nova análise.
  Os atalhos estão no `dot_tmux.conf` e só valem onde as skills estão
  instaladas. Fora do tmux, ou se o popup falhar, o script imprime do jeito
  convencional e grava o arquivo para `! cat`. O `task-overview` segue o mesmo modelo com o próprio script
  (`task-overview/scripts/render-task.py`), sem código compartilhado.
- **Só de trabalho.** Ficam no bloco de máquinas de trabalho do
  `.chezmoiignore`, como `start-task`.

## Limitações conhecidas

- Transcripts somem depois de `cleanupPeriodDays` (30 dias por padrão).
  Atividade mais velha só aparece pelo Jira, notas, git e documentos.
- O formato dos transcripts é interno do Claude Code e pode mudar. O script
  ignora o que não reconhece; se a saída ficar vazia de forma estranha, a
  skill avisa e segue com as outras fontes.
- Sessões do Codex não são indexadas pelo script; a skill só lista os arquivos
  e lê as mensagens do usuário do mais recente.
- A detecção de chave é por padrão (`ABC-123`). Chave escrita de outro jeito
  ("ptb 7114") não agrupa; o agente ainda pode juntar pelo assunto.
- O escopo de trabalho é por caminho (`--scope melhorenvio`). Uma sessão de
  assunto pessoal aberta num diretório de trabalho entra no índice; a skill
  separa pelo assunto.
- Feriados e férias só são detectados se estiverem na agenda.
- No fallback, a saída do `! cat` no Claude Code mostra as cores do relatório,
  mas não o sublinhado dos links. Num terminal comum, o sublinhado aparece. Ficou assim
  de propósito, para não mudar as cores só para marcar os links.
- Mascarar segredos é por padrão (nome de variável, sequência longa). Não é
  garantia; por isso a regra de nunca repetir valor com cara de credencial.

## Validação

O script tem testes automatizados com transcripts sintéticos. O comportamento
das skills foi conferido contra estes cenários; para cada um, a regra que o
cobre:

| # | Cenário | O que cobre |
|---|---|---|
| 1 | Retomada depois do fim de semana | período padrão pelo último dia com atividade (`days`); buraco de dias úteis consulta a agenda |
| 2 | Investigação de API sem código | sessões, documentos e Jira são fontes de primeira classe; git é opcional |
| 3 | Atividade em várias sessões | agrupamento por chave entre sessões e trechos (teste `test_groups_one_task...`) |
| 4 | Duas atividades no mesmo dia | trechos por pausa e chave por trecho (teste `test_long_session_is_split...`) |
| 5 | Bloqueada por terceiro | estado "bloqueada" exige dependência sem resposta; Slack em leitura para conferir |
| 6 | Documentação desatualizada | Jira e GitHub valem mais para status; a skill aponta a nota atrasada |
| 7 | Sem Jira | Jira é opcional; a resposta diz que não foi consultado e não afirma "sem mudança" |
| 8 | Pouco histórico | a skill diz que há pouco histórico e mostra só o que as fontes sustentam |
| 9 | Nomes parecidos | só junta com chave, branch, PR ou documento em comum; senão pergunta |
| 10 | Atividade concluída | critério de "concluída" na tabela de estados; não aparece como pendente |
| 11 | `/task-overview` sem argumento | branch, worktree, última sessão do diretório, conversa; pergunta se ambíguo |
| 12 | `/task-overview` depois de `/work-overview` | reaproveita o que já está na conversa |
| 13 | Vários repositórios | grupos juntam diretórios diferentes (teste `test_groups_one_task...`) |
| 14 | Fontes contraditórias | mostra as duas com data e fonte, e diz qual parece valer |
| 15 | Só no histórico de conversas | `--grep --deep` e `transcript`; a skill diz que a sessão é a única fonte |

Rodar os testes:

```bash
python3 ~/.local/share/chezmoi/.github/scripts/test_work_context.py
```
