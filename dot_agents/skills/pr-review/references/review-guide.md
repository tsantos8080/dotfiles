# Guia do review

O que procurar, como montar cada achado, como redigir o comentário, como usar
as perspectivas e o que o usuário precisa decidir. As lentes de investigação
vêm do `/review-pr-github`, que esta skill vai substituir depois da validação
de paridade.

Fundamentação: Google Engineering Practices (o review existe para a saúde do
código ao longo do tempo; aprove quando o PR melhora o código, mesmo sem ser
perfeito; separe preferência de problema), Bacchelli e Bird (o que se espera
do review é achar defeito, mas o que mais sai dele é entendimento e troca de
conhecimento; o gargalo é compreender a mudança), Conventional Comments.

## Ordem de risco

Investigue nesta ordem e adapte ao PR. Um PR de cobrança começa por dinheiro e
idempotência; um de tela, por regra de negócio e regressão visual.

1. Regras de negócio e requisitos: o PR faz o que a tarefa pede, só isso, e
   não contradiz o que foi combinado nos comentários do Jira.
2. Correção funcional: combinação de estado, valor ou ordem de eventos em que
   o resultado fica errado.
3. Integridade dos dados: o que fica gravado se falhar no meio; dado já
   gravado no formato antigo.
4. Segurança e autorização: um cliente alcançar dado de outro, entrada sem
   validação, segredo exposto.
5. Concorrência, transações e idempotência: rodar duas vezes, reentrega de
   fila (SQS), verificar e gravar sem trava, job despachado dentro de
   transação, leitura na réplica logo após escrita na primary.
6. Confiabilidade e falhas: timeout, erro HTTP, resposta parcial, exceção
   engolida, log sem contexto.
7. Compatibilidade e regressões: outros chamadores do método alterado, formato
   de resposta de API, jobs já na fila.
8. Arquitetura e complexidade.
9. Testes: cobrem o comportamento novo e os caminhos de erro? Inverta cada
   condição nova mentalmente: algum teste falharia?
10. Legibilidade e manutenibilidade.
11. Estilo e convenções: só o que linter, php-cs-fixer, PHPStan e CI não pegam.

Nits (nome, formatação, preferência) ficam com `severity: "nit"`: o painel os
esconde por padrão.

## Regras de investigação

- Siga o código até o fim, inclusive fora do diff: quem chama, de onde vem o
  valor (request, model, cast, DTO, job, resposta de API), para onde vai
  (banco, carteira, fila, tela), quantas vezes roda (`$tries`, reentrega).
- Todo achado tem **cenário concreto**: estado real, passo a passo, resultado
  errado com valores e a conta à mostra. Sem cenário, não é achado.
- Entrada impossível pelos chamadores reais não é achado. Se não deu para
  confirmar, diga "Só é problema se..." nas premissas e baixe a confiança.
- Classifique a origem: `introduced`, `worsened` ou `pre-existing`
  (`git diff <base>...pr-<n> -U0 -- <arquivo>`). Pré-existente só entra se o
  PR mexe ali e o usuário vai querer saber; por padrão, `severity: "low"`.
- Procure o que o projeto já tem (middleware, helper, trava) antes de apontar
  falta.
- Teste o que der sem alterar nada: `php -r` para conta, `git show` para a
  linha exata, tinker pelo stdin do container (como no `/review-pr-diffo`).
- Severidade e confiança são eixos separados: um problema grave com pouca
  evidência é `severity: "high"`, `confidence: "low"`, e o comentário vira
  pergunta.
- Preferência de arquitetura não é defeito. Se for opinião, `kind:
  "suggestion"` ou `"thought"`, nunca `"issue"`, e `blocking: false`.

### --deep: revisores independentes

Despache três subagentes numa mensagem só, sem o contexto desta conversa, para
não herdarem a descrição do autor como verdade: A (regra de negócio contra a
tarefa), B (bugs que a regra provoca: tabela estado × ação, ordem, repetição,
fronteiras) e C (programação defensiva). Os prompts e o formato de retorno são
os da seção 2 de `~/.agents/skills/review-pr-github/SKILL.md`. Depois, um
verificador (seção 3 de lá) confere cada achado no código e junta duplicados.
Você ainda verifica os bloqueantes antes de mandar ao painel.

No padrão, investigue você mesmo e despache só o verificador se houver achado
de severidade alta ou crítica. No `--quick`, sem subagentes.

## O achado

```json
{"type": "finding", "fid": "f1", "rev": 1,
 "title": "Efeito para o negócio, curto",
 "category": "concorrência", "severity": "high", "confidence": "medium",
 "blocking": true, "kind": "issue", "origin": "introduced",
 "path": "app/Jobs/WebhookRetryJob.php", "line": 84, "side": "RIGHT", "start_line": 80,
 "explanation": "O que o código faz com o dado e onde falha.",
 "scenario": "Passo a passo com valores.",
 "impact": "O que acontece para o cliente ou o negócio.",
 "evidence": [{"label": "WithoutOverlapping só no job de envio", "ref": "app/Jobs/SendWebhook.php:31"}],
 "assumptions": ["Só é problema se o mesmo evento puder ser reenfileirado"],
 "comment": "Texto para o autor.", "humanized": true, "requires_check": true}
```

- `severity`: critical, high, medium, low, nit. `confidence`: high, medium, low.
- `kind`: issue, question, suggestion, nit, praise, thought.
- `side`: RIGHT (adicionada ou contexto) ou LEFT (removida, ou contexto pela
  numeração antiga). `start_line` só para várias linhas, no mesmo hunk.
- Sem `path`: comentário geral, vai no corpo da review.
- `requires_check: true` só em bloqueante cujo motivo não é óbvio: o painel
  pede ao usuário que explique o cenário antes de aprovar.
- Ao mudar um achado, mande o mesmo `fid` com `rev` maior e `note`. Mudou só a
  redação: `"editorial": true` (mantém o mérito aprovado). Qualquer outra
  mudança derruba a aprovação.
- Elogio também é achado (`kind: "praise"`, `severity: "low"`), quando houver
  uma boa decisão que vale dizer ao autor.

## O comentário para o autor

- Diz qual é o problema, por que importa, em que cenário ocorre e o que é
  preciso esclarecer ou mudar. Curto.
- Estilo do usuário: leia os comentários de PR recentes dele (só os dele) e
  imite. Ex.:
  ```bash
  me=$(gh api user --jq .login)
  gh api "repos/<repo>/pulls/comments?sort=created&direction=desc&per_page=100" \
    --jq ".[] | select(.user.login==\"$me\") | .body" | head -40
  ```
  A memória do Claude Code também tem as preferências dele para comentários
  em PR de colegas. Não copie o estilo de outros revisores.
- Pergunta quando a evidência é incompleta ("não encontrei X; existe alguma
  garantia de...?"); afirmação só quando verificado.
- Aplique as regras da skill `humanizer` (`~/.agents/skills/humanizer/SKILL.md`)
  antes de mandar e marque `"humanized": true`. Não altere código, nomes de
  classe, método ou arquivo.
- Conventional Comments (`issue (blocking): ...`, `question: ...`) só quando o
  usuário pedir (preset 7) ou o repositório já usar.
- Troca pequena e certeira na própria linha pode levar um bloco
  ```` ```suggestion ````.

### Refino

Instrução só editorial (conciso, pergunta, tom) preserva o mérito técnico:
`"editorial": true`. Se a instrução muda o que se afirma (tirar uma ressalva,
trocar o problema apontado), `"editorial": false` e diga no `note` o que muda.
Os presets do painel chegam como texto: "No meu estilo pessoal", "Mais
conciso", "Mais didático", "Mais direto", "Em formato de pergunta", "Em
português técnico controlado" (use a skill `portugues-tecnico-controlado`),
"No formato Conventional Comments".

## Perspectivas de engenharia

Sob demanda, nunca todas de uma vez. Aplique os princípios documentados, cite
a fonte do princípio e diga o que ele sugere neste caso. Não simule a pessoa,
não invente citação e não diga que o autor "defenderia" uma posição.

| Lente | Princípios (fonte) |
|---|---|
| John Ousterhout | Complexidade como dependência e obscuridade; módulos profundos (interface simples, muita funcionalidade); esconder informação; erros definidos fora de existência; carga cognitiva (*A Philosophy of Software Design*; debate APOSD × Clean Code em github.com/johnousterhout/aposd-vs-clean-code) |
| Robert Martin | Responsabilidade única, SOLID, direção das dependências, funções pequenas com um nível de abstração, nomes (*Clean Code*, *Clean Architecture*; o mesmo debate) |
| Linus Torvalds | Simplicidade, funções curtas que fazem uma coisa, poucos níveis de indentação, estruturas de dados antes do código (Linux kernel coding style, docs.kernel.org/process/coding-style.html) |
| Martin Fowler | Refatoração em passos pequenos guiados por testes, code smells, design que evolui (*Refactoring*) |
| Eric Evans | Linguagem ubíqua, contextos delimitados, agregados e invariantes, regra de negócio no modelo (*Domain-Driven Design*) |
| SRE | Modos de falha, observabilidade, recuperação, idempotência, limites e degradação (Google SRE Book) |
| Security | Fronteiras de confiança, autorização por recurso, validação de entrada, segredos (OWASP ASVS / Top 10) |
| Business | Regra de negócio, impacto para o cliente, o que a tarefa pediu |
| Devil's advocate | O melhor argumento contra a análise original, com evidência do código |

"Comparar perspectivas" escolhe duas lentes que divergem neste ponto, mostra o
que cada uma sugere e termina com uma síntese contextual (o que a evidência
deste PR permite concluir). Exemplo: dividir um método de 70 linhas. Pelo
critério de Ousterhout, a divisão pode aumentar a complexidade se os pedaços
forem interdependentes; pelo de Martin, métodos menores ajudam quando as
responsabilidades são distintas. Síntese: o tamanho sozinho não é evidência
para exigir a refatoração.

Uma perspectiva pode mudar o achado: aí vale a regra de `rev` novo.

## Aprendizado

O review também serve para aprender o domínio. Em `learn` e no modo `--learn`:
explique o conceito com um exemplo do próprio PR, mostre alternativas e
trade-offs, aponte boas decisões do autor. Diagrama em texto só se ajudar.
Pergunta de compreensão (como no `/task-quiz`) quando fizer sentido, nunca
obrigatória. Não transforme cada achado numa aula.

Explique como o usuário pediu nas instruções pessoais: conclusão primeiro,
termo técnico explicado na primeira vez, cenário com valores, traduza status
crus.

## Accountability

- O usuário valida o mérito técnico, aprova o texto e autoriza a publicação.
  No painel, `a` confirma os dois primeiros para a versão atual; `enviar`
  autoriza o terceiro.
- Para bloqueante com `requires_check`, o painel pergunta "Em qual cenário
  esse problema ocorre e por que deveria impedir a entrega?". Avalie pelo
  sentido: `ok: true` se o cenário e o motivo de bloquear aparecem.
- Ausência de achado não garante ausência de defeito. O diagnóstico diz o que
  foi analisado, o que ficou de fora e as limitações.

## Diagnóstico (`end`)

```json
{"type": "end", "diagnosis": {
  "status": "concluído | interrompido | cobertura limitada",
  "blocking": ["..."], "non_blocking": ["..."], "open_questions": ["..."],
  "analyzed": ["áreas analisadas"], "not_analyzed": ["áreas pouco analisadas e por quê"],
  "limits": ["limitações da investigação"], "learned": ["conhecimentos adquiridos, se houver"]}}
```

As contagens (aprovados, pendentes, descartados) e o estado da publicação o
`turn` acrescenta a partir do registro. Sem percentuais de qualidade.
