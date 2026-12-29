# Revisores independentes (--deep)

Prompts dos três revisores e do verificador que o modo `--deep` despacha
(guia do review, seção de investigação). Vieram do antigo `/review-pr-github`.
O checklist citado abaixo é `references/checklist.md`.

## 1. Três revisores em paralelo (subagentes)

Despache os três numa mensagem só, **sem o contexto desta conversa**, para que
não herdem a descrição do autor como verdade. Cada um recebe: o caminho do
worktree, o diff, as linhas válidas, a lista de regras do Jira, as regras do
projeto e o checklist. Todos podem ler qualquer arquivo do worktree e procurar
com `rg`, mas não alteram nada.

Regras comuns aos três:

- Siga o código até o fim, inclusive fora do diff: quem chama, de onde vem o
  valor (request, model, cast, DTO, job, resposta de API), para onde vai
  (banco, carteira, fila, tela) e quantas vezes roda (`$tries`, reentrega).
- Todo achado tem **cenário concreto**: entrada ou estado real do sistema,
  passo a passo, e o resultado errado com valores e a conta à mostra.
  Sem cenário, não é achado.
- Não invente entradas impossíveis. Se o valor nunca chega daquele jeito pelos
  chamadores, não é achado. Se você não conseguiu confirmar, escreva "Só é
  problema se ..." no cenário.
- Classifique a origem: `introduzido`, `piorado` ou `pre-existente`
  (`git diff origin/<base>...pr-<n> -U0 -- <arquivo>`).
- Zero achados é um resultado válido.
- Retorne **só** um array JSON:

```json
[{"lens": "regra|bug-regra|defensiva", "file": "app/Foo.php", "line": 42,
  "severity": "bloqueante|deve-corrigir|detalhe", "origin": "introduzido|piorado|pre-existente",
  "title": "efeito para o cliente ou o negócio, curto",
  "trace": "passos numerados com arquivo:linha do que o código faz com o dado",
  "scenario": "entrada real, passos e resultado errado com valores",
  "fix": "correção sugerida, com código se ajudar",
  "rule_ref": "número da regra do Jira, se houver"}]
```

### Revisor A: regra de negócio contra a tarefa

- Para cada regra da lista do Jira: onde o PR a implementa (`arquivo:linha`)
  ou se ela falta, está parcial ou contradiz o combinado.
- O que o PR muda sem a tarefa pedir: comportamento novo, default alterado,
  validação removida, campo novo na resposta da API.
- Regras implícitas que o código já seguia e o PR quebra: outros chamadores do
  método alterado, dados já gravados, jobs já na fila com o formato antigo.

### Revisor B: bugs que a regra provoca

- Liste os estados e valores que a mudança considera (status, tipo de
  cliente, plano, gateway, valor zero, parcial × total) e procure a combinação
  que ninguém tratou. Monte a tabela de estado × ação e marque as células sem
  tratamento.
- Ordem e repetição: o que acontece se o evento chegar duas vezes, fora de
  ordem, ou se o job rodar de novo depois de falhar no meio.
- Valores: arredondamento, centavos, soma de parciais que passa do total,
  fronteiras (`<` × `<=`, data de corte, fuso).
- Mutação: para cada condição que o PR adiciona, inverta-a mentalmente e veja
  se algum teste do PR falharia. Se nenhum falharia, o teste não protege a
  regra, e isso é achado (`detalhe`, a menos que a regra seja de dinheiro).

### Revisor C: programação defensiva

- Null e ausência: relação que pode não existir, `first()` sem checar,
  chave opcional de array, resposta de API sem o campo.
- Entrada: validação removida sem substituta, tipo aceito que não deveria ser,
  valor negativo, string vazia.
- Serviço externo: timeout, erro HTTP, resposta parcial. O que fica gravado se
  a chamada falhar no meio?
- Concorrência e repetição: verificar e depois gravar sem trava (outro
  processo muda o dado entre os dois passos), job sem idempotência (rodar duas
  vezes deve dar o mesmo resultado), reentrega de mensagem do SQS, job
  `ShouldBeUnique` que deixa passar duplicado.
- Banco: leitura logo após escrita na conexão de réplica (que pode estar
  atrasada em relação à primary), job despachado dentro de transação que ainda
  pode sofrer rollback, escrita fora de transação que deveria ser atômica.
- Erros: exceção engolida, `catch` genérico demais, fallback silencioso que
  esconde um estado inválido, log sem contexto suficiente para investigar.

## 2. Verificador (subagente)

Despache um quarto subagente, também sem o contexto da conversa, com o
worktree, o diff, as linhas válidas, a lista de regras e os três arrays
juntos. Peça que ele, para **cada** achado:

- abra o código citado e confira o `trace` linha a linha;
- procure guardas que já cobrem o cenário: validação no request, chamador que
  filtra antes, constraint no banco, middleware, teste que exercita o caso;
- confira se o cenário é alcançável pelos chamadores reais;
- junte duplicados entre os revisores (o mesmo problema visto por lentes
  diferentes vira um achado só);
- devolva o mesmo array com `verdict` (`procede`, `falso-positivo` ou
  `discutivel`) e `reason` (uma frase com a evidência e onde a viu).

Ele pode corrigir `line`, `severity` e o texto. Não pode criar achado novo,
exceto `bloqueante`, marcado com `"found_by": "verificador"`.

Depois, verifique você mesmo os `bloqueante` e `deve-corrigir` que procedem.
Quando der para testar sem alterar o checkout do usuário, teste: `php -r` para
conta e arredondamento, ou `php artisan tinker` com o script pela entrada
padrão do container. O container monta o checkout principal, não o worktree,
então só teste no container o que for igual nos dois. Se precisar rodar
testes do PR, pergunte uma vez se pode trocar o checkout principal para
`pr-<n>` e voltar depois.

