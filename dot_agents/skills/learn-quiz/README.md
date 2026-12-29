# learn-quiz

Quiz de recuperação ativa sobre uma atividade de trabalho. Mostra se você
consegue explicar, defender e aplicar o que foi feito, sem olhar a
documentação, e aponta o que revisar.

| Skill | Pergunta |
|---|---|
| `/work-overview` | Por onde eu começo? |
| `/task-overview` | Onde eu parei nisto? |
| `/learn-quiz` | Eu entendi mesmo isto? |

O quiz é opcional e independente: nenhuma outra skill depende dele. Se uma
delas já rodou na conversa, ele aproveita o que ela trouxe.

## Uso

```text
/learn-quiz PTB-7114            # 5 a 8 perguntas, adaptadas às respostas
/learn-quiz PTB-7114 --quick    # 3 perguntas, só o essencial
/learn-quiz PTB-7114 --deep     # 8 a 12, com aplicação e riscos
/learn-quiz PTB-7114 --retry    # só as lacunas da última rodada, com perguntas novas
/learn-quiz                     # pela branch, pelo worktree ou pela conversa
```

O agente lê o contexto sem mostrar nada e abre um popup do tmux com 95% da
altura e até 100 colunas. As perguntas aparecem uma
por vez; você responde com as suas palavras.

| Tecla | Enquanto responde | Depois do feedback |
|---|---|---|
| `enter` | envia a resposta | próxima pergunta (ou o diagnóstico) |
| `alt+enter` | quebra a linha | |
| `ctrl+t` | dica, sem a resposta | |
| `ctrl+s` | "não lembro" | |
| `e` | | evidências usadas na avaliação |
| `p` | | pergunta algo sobre o feedback ("como assim?"); não muda a avaliação |
| `r` | | outra pergunta sobre a mesma lacuna |
| `esc` | encerra (com diagnóstico parcial) | encerra |
| `ctrl+o` | histórico no `less` | histórico no `less` (também no diagnóstico) |
| `q` | | fecha o popup, no diagnóstico |

Fora do tmux, ou com a janela pequena demais, o quiz acontece no chat, com as
palavras "dica", "não lembro", "evidências", "outra" e "parar".

Se o popup fechar no meio, ou o Claude Code cair, rode `/learn-quiz` com a
mesma chave: ele oferece continuar de onde parou.

## Como funciona

```text
 popup do tmux                     Claude Code (esta sessão)
 quiz_ui.py                         SKILL.md + references/evaluation.md
   mostra, lê teclas, mede espera     contexto, perguntas, avaliação
        │                                  ▲
        ▼                                  │
 to_agent.jsonl ── quiz.py turn ──▶  ação do usuário
 to_ui.jsonl    ◀── quiz.py turn ──  feedback e próxima pergunta
```

- **Interface** (`scripts/quiz_ui.py`): Rich desenha, Prompt Toolkit lê o
  teclado, em modo inline (o popup não rola para trás; `ctrl+o` remonta a conversa do registro e abre no `less`). Não avalia
  nada.
- **Canal** (`scripts/quiz_channel.py`): dois arquivos JSONL, um escritor
  cada. Escrita única com trava; leitura só de linhas completas; chave de
  idempotência para descartar mensagem repetida.
- **Persistência** (`scripts/quiz_store.py`): rodadas, ligação com a sessão,
  progresso, latência e histórico, em `~/.local/state/task-quiz` (pasta 700,
  arquivos 600). Fora do git e dos dotfiles, porque guarda respostas sobre
  tarefas da empresa.
- **Avaliação**: o agente da sessão, seguindo `references/evaluation.md`.
- **Comando** (`scripts/quiz.py`): junta as partes. Para o agente, cada ação
  do usuário custa uma chamada (`turn`), que manda a mensagem e espera a
  próxima ação.

## Decisões

- **O avaliador é o agente desta sessão**, não um `claude -p` separado. Ele já
  tem o contexto da atividade (e o que `/task-overview` trouxe), não precisa
  de chave de API e adapta as perguntas sem reenviar o contexto. Na medição
  de 29/12, um `claude -p` levou 19 s na primeira chamada e 7 s na segunda, e
  a primeira gravou 820 mil tokens no cache, por carregar todos os servidores
  MCP.
- **Arquivos, não socket**: sobrevivem ao fechamento de qualquer lado, dão o
  registro da rodada de graça e permitem retomar.
- **Estado pela causalidade, não pelo relógio**: cada mensagem do agente
  responde a uma ação do usuário (`reply_to`). Comparar horários falhava
  quando resposta e feedback caíam no mesmo milissegundo.
- **Popup, não painel**: o popup dá largura para ler (um painel ao lado
  ficava com 68 colunas) e segue o padrão do `/task-overview`. A largura
  para em 100 colunas porque o campo de digitação sempre ocupa a largura
  toda: com o texto limitado a menos, o que se digitava passava da coluna
  do texto. O que
  ele não tem é rolagem para trás; o `ctrl+o` cobre isso com o registro do
  canal no `less`. `ctrl+h` seria mais natural, mas o terminal manda o
  mesmo código do Backspace.
- **Trocar o avaliador** (por um processo headless, por exemplo) só pede outro
  programa do lado do agente falando o mesmo protocolo. A interface e o canal
  não mudam. Essa troca não está implementada.

## Limitações conhecidas

- A sessão do Claude Code fica ocupada durante o quiz, e cada resposta
  aparece no chat como uma chamada de ferramenta.
- A espera pelo feedback é o tempo de o agente pensar. A interface mede e
  mostra no diagnóstico; ainda não há medição com uso real.
- Sem o tmux, não há popup: o quiz vai para o chat, com a mesma dinâmica e
  sem os atalhos.
- O `esc` espera um instante antes de valer, porque o terminal usa o mesmo
  código para começar o `alt+enter`.
- O plano da rodada (com as respostas esperadas) fica na pasta da rodada,
  legível pelo próprio usuário. É um quiz de autoavaliação: não há o que
  proteger aí.
- No Codex, o popup deve funcionar (é só Bash), mas não foi testado.

## Testes

```bash
cd ~/.agents/skills/learn-quiz
PYTHONDONTWRITEBYTECODE=1 uv run -q --with rich --with prompt_toolkit \
  python -m unittest discover -s tests -p 'test_*.py'
```

Os cenários, incluindo os de avaliação semântica que precisam do agente,
estão em `references/scenarios.md`.
