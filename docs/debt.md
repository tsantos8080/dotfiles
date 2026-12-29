# Dívida técnica: núcleo copiado da skill assist-review

Decisão de 29/12/2026. O `review` começou com uma cópia dos scripts da skill
`assist-review` em `src/review/core/`, sem alterar nenhum deles. Assim a skill
continua funcionando enquanto o programa não prova que faz tudo o que ela faz.

## O que foi copiado

Origem: `~/.agents/skills/assist-review/scripts/` (chezmoi
`dot_agents/skills/assist-review/scripts/`), commit `1137313` do chezmoi.
O hash de cada arquivo está em `src/review/core/SOURCE.sha`.

| Arquivo | Uso no review |
|---|---|
| `review_channel.py` | canal JSONL entre o painel e quem responde |
| `review_store.py` | estado das rodadas, recalculado do registro |
| `review_diff.py` | linhas em que o GitHub aceita comentário |
| `review_github.py` | plano, verificações e publicação |
| `review_ui.py` | o painel; o `review` só troca o cabeçalho e abre o worker quando preciso (`ui.py`) |
| `review.py` | `validate`, `send_to_ui`, `line_text` (o resto, como popup e `turn`, não é usado) |

Os testes da skill também foram copiados (`tests/core/`) e rodam contra a
cópia pelo link `tests/scripts`.

## Regra enquanto a cópia existir

- Correção de bug no núcleo vai para os dois lados no mesmo dia. Depois, confira
  com `sha256sum` que os arquivos continuam iguais, ou registre aqui a diferença.
- Código novo do programa fica fora de `core/`.

## Plano para remover a duplicação

Quando a paridade for validada (critérios abaixo):

1. O pacote `review` passa a ser a única fonte do núcleo.
2. Os scripts da skill viram uma casca: `review.py` chama o pacote instalado
   (`uv tool install` feito pelo chezmoi), e os outros arquivos saem do chezmoi.
3. A skill fica com `SKILL.md` e `references/` (a metodologia), lidos pelo
   programa e pelo `/assist-review`.
4. Os testes da skill passam a viver só aqui.

Critérios de paridade:

- Um review real feito do começo ao fim pelo `review`: análise, conversa,
  refino, perspectiva, `check` de bloqueante e publicação como review pendente.
- Retomada de uma rodada antiga criada pela skill (decisões preservadas).
- Uma semana de uso sem precisar voltar para o `/assist-review`.
