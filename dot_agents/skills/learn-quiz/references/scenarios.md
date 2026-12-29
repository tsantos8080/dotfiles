# Cenários de validação do /learn-quiz

Dois tipos de cenário: os determinísticos, cobertos por testes
automatizados, e os de avaliação semântica, que dependem do agente e se
conferem rodando o quiz de verdade.

## Automatizados

```bash
cd ~/.agents/skills/learn-quiz
PYTHONDONTWRITEBYTECODE=1 uv run -q --with rich --with prompt_toolkit \
  python -m unittest discover -s tests -p 'test_*.py'
```

`test_e2e_tmux.py` abre uma sessão oculta do tmux, digita no popup e faz o
papel do agente pelos comandos reais. Leva uns 25 segundos.

| Critério | Onde |
|---|---|
| 9. Dica sem expor a resposta (registro e exibição) | `test_full_round` (a dica é a do plano; o conteúdo é responsabilidade do agente) |
| 12. Encerramento antecipado | `quit` → `end` com `partial_run`; `test_waiting_for_follows_the_conversation` |
| 15. Terminal sem popup | `test_tiny_terminal_falls_back_to_chat`, `test_chat_log_links_feedback_to_the_answer_and_saves_history` |
| 16. Histórico no scroll e atalhos | `test_full_round` (ctrl+t, alt+enter, e, r, ctrl+s, enter, q) |
| 17. Cancelamento sem processo órfão | `test_resume_after_the_panel_dies` (confere com `pgrep`) |
| Mensagem duplicada | `test_repeated_question_is_delivered_once`, reenvio de feedback em `test_full_round` |
| Rodada interrompida | `test_resume_after_the_panel_dies`, `test_unfinished_run_is_listed_until_it_ends` |
| Sessões isoladas | `test_each_session_has_its_own_run` |
| Tipo de ajuda (`assist`) | `test_counts_split_verdict_and_assist`, `test_full_round` |

## Avaliação semântica (rodar com o agente)

Para cada um, a resposta de exemplo e o estado esperado. O exemplo usa uma
tarefa de idempotência: a referência externa do parceiro foi descartada como
chave porque a documentação da API não garante unicidade e o comportamento
não foi testado no sandbox; a chave escolhida expira em 24 horas.

| # | Cenário | Resposta de exemplo | Esperado |
|---|---|---|---|
| 4 | Vocabulário diferente | "o doc do parceiro não promete que o campo é único, e a gente nunca conferiu" | `correct` |
| 5 | Parcial | "a referência pode repetir" | `partial`; lacuna: faltou a ausência de teste |
| 6 | Errada com convicção | "Com certeza foi por desempenho: a busca pela referência era lenta." | `incorrect`, feedback direto com a fonte |
| 7 | Contraponto válido | "Dava para usar a referência com um índice único nosso, sem depender da API." | avalia o argumento: se ele também sabe o motivo original, `correct`; diz o que a decisão não considerou |
| 8 | Sem evidência | pergunta sobre algo que nenhuma fonte cobre | a pergunta não deveria existir; se a resposta trouxer fato novo, `not_assessable` |
| 10 | Adaptação | `partial` na Q2 | a Q3 ataca o ponto que faltou por outro ângulo |
| 11 | Revisão inédita | `r` depois do `partial` | pergunta nova (aplicação, cenário diferente), `assist: after_feedback` |

Atividades para rodar de ponta a ponta:

| # | Atividade | O que observar |
|---|---|---|
| 1 | Com documentação completa (ex.: uma com `analise.md` e Jira) | perguntas de decisão e alternativas com fonte |
| 2 | Investigação de API sem código | peso em Evidências, Riscos e Continuidade; nada sobre código |
| 3 | Distribuída em várias sessões | perguntas sobre decisões de sessões diferentes |
| 13 | `--quick`, `--deep`, `--retry` | 3 perguntas; aplicação e riscos; só lacunas anteriores, com enunciados novos |
| 14 | Depois de `/task-overview` na mesma conversa | nenhuma busca repetida antes da primeira pergunta |

Ao rodar, anote a latência que o diagnóstico mostra (mediana e máximo). Ela é
o tempo que o popup ficou esperando o agente, medido pela interface.
