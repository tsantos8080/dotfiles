# Dívida técnica planejada: infraestrutura copiada do /task-quiz

Decisão de 29/12/2026: enquanto o `/task-quiz` ainda muda em outra sessão, o
`/pr-review` usa uma cópia dos componentes dele, sem tocar nos arquivos de lá.
A extração para uma pasta compartilhada fica para quando as duas skills
estiverem estáveis.

## Versão copiada

O `/task-quiz` não tinha revisão no git (pasta não rastreada no chezmoi). A
cópia foi tirada às 10:31 de 29/12/2026 e identificada pelo hash da lista de
hashes dos arquivos: **`task-quiz@e9ffae30c013`**. Os 22 testes do quiz
passaram nessa cópia. A lista está no fim deste arquivo (`sha256sum` de cada
arquivo, a partir da pasta da skill instalada).

Logo depois da cópia, o quiz passou a abrir num popup do tmux em vez do painel
lateral. Em 29/12 o `/pr-review` passou a fazer o mesmo, a pedido do usuário:
`popup_fits`, `open_popup`, `ui_alive` e o `close` por pid foram copiados de
`task-quiz@bdfc5be` (`scripts/quiz.py`).

## O que foi copiado e o que pode virar compartilhado

| Componente | Origem no task-quiz | Cópia no pr-review | Diferença |
|---|---|---|---|
| Canal JSONL (trava, linhas completas, idempotência) | `scripts/quiz_channel.py` | `scripts/review_channel.py` | só `default_key` |
| Pasta e arquivo privados, gravação atômica, ligação com a sessão | `scripts/quiz_store.py` (início) | `scripts/review_store.py` (seção "arquivos") | nenhuma |
| Abertura do popup do tmux, tamanho, painel vivo por pid | `scripts/quiz.py` (`popup_fits`, `open_popup`, `ui_alive`, `cmd_close`) em `bdfc5be` | `scripts/review.py` | até 104 colunas em vez de 100; título " pr-review "; apaga o pid do painel anterior antes de abrir |
| Lado do agente: `turn`, `wait_user`, leitor persistente, `log` | `scripts/quiz.py` | `scripts/review.py` | `turn` aceita várias mensagens; `log` guarda a última ação entre chamadas (no quiz ela se perde entre chamadas) |
| SIGHUP vira `closed` | `scripts/quiz.py` (`cmd_ui`) | `scripts/review.py` (`cmd_ui`) | nenhuma |
| Identidade visual: barra de atalhos `tecla rótulo · ...`, bloco com barra à esquerda, contador `01/02`, spinner com segundos | `scripts/quiz_ui.py` | `scripts/review_ui.py` | só o visual foi seguido; o código não é mais cópia. O painel do review virou tela cheia (cabeçalho e rodapé fixos, telas empilhadas), o quiz continua inline. Teclas em ciano e rótulos na cor normal, para ler sobre fundo transparente |
| Teste ponta a ponta em tmux oculto | `tests/test_e2e_tmux.py` | `tests/test_e2e_tmux.py` | `wait_for` antes de cada tecla |

Candidatos a uma pasta compartilhada (por exemplo `~/.agents/skills/_agent-panel/`):
o canal inteiro, as funções de arquivo, o painel do tmux (com o modo popup que
o quiz ganhou), o lado do agente do `turn`. A UI deixou de ser candidata: os dois painéis
não têm mais o mesmo modelo (inline no quiz, tela cheia aqui).
Ficam em cada skill: o redutor de estado, as telas e as mensagens.

Duas melhorias da cópia valem para o quiz também: o `log` que guarda a última
ação entre chamadas e o tempo menor de espera do esc.

## Quando pagar

Quando o `/task-quiz` estiver commitado e sem mudanças por uma semana, e o
`/pr-review` tiver substituído o `/review-pr-github`. Os testes das duas
skills protegem a extração.

## Hashes da versão copiada

```text
15c00d41c7cd30d43a0e148f0f2da477bb5398e69ac6f369e70c8c0124185b8f  ./agents/openai.yaml
ba1a3196d6d31d4bebf23c6a0e238f5961db8b1dc770847be8b85073312abcc1  ./README.md
6868193e2d285a2f02e53da02fb26b55b0ac9da0695250e93bcadf0c7d404ce2  ./references/evaluation.md
147a4581317bab769af0002dd84cba78db0a11efb61b547ed61d01a98a6f65ff  ./references/scenarios.md
8915fd82c5b23b2f6ab9c01fc581cfb9fa4a1560ff7eb116fbb98d54264d0576  ./scripts/quiz_channel.py
17e1b76194873fd439437603edc2ebebb548bdb6328aa52076a9238152320201  ./scripts/quiz.py
fcb312597f309d17513dc048c00e2707211b3f9cd0307925c45dc50db4a88c2d  ./scripts/quiz_store.py
cea091efbe4b24e3e51b6294c287e0756eab9a511966a4ffd53788bd042e2606  ./scripts/quiz_ui.py
31274c568aea29d3e9aaadd614615ab29f89699f9ecbec7c6d837a5fbbffd0db  ./SKILL.md
06861592c7649f34729bb4e74b6a90602f32083cdeb896164ec9fdd55085e6e4  ./tests/test_e2e_tmux.py
1da548085d4d073fde0ab6c0399a6a560e79ff3a6a09b0b5b2766f17fde847f5  ./tests/test_quiz.py
```
