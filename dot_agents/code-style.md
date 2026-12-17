---
paths:
  - "**/*.{php,vue,js,ts}"
---

# Estilo de código

Meus gostos ao implementar, tirados das minhas revisões. Escreva já seguindo
esta lista. Se uma regra atrapalhar no caso concreto ou bater com o padrão do
projeto, diga isso em vez de seguir ou ignorar em silêncio.

## Onde fica cada coisa

- Consulta ao banco fica no repository, nunca em job, command, listener ou
  action.
- Job e command só coordenam: recebem, chamam e enfileiram. A regra de negócio
  fica numa action ou service. Não simule um evento nem chame o método de um
  listener para reaproveitar código; extraia uma action que os dois usem.
- Cada conceito fica no módulo dono dele. Ex.: "meta" é do cashback e não
  aparece no nome nem no comentário do repository de pedidos.
- Uma regra em um lugar só. Se duas partes precisam da mesma conta, uma chama a
  outra.
- Não crie classe ou método que só repassa a chamada. Cada camada acrescenta
  algo (um job acrescenta fila, tentativas e trava). Se o padrão do projeto
  exigir a camada, siga o projeto.
- Entre soluções que resolvem igual, prefira a que mexe em menos arquivos.
- Em decisão importante de desenho, me mostre duas opções bem diferentes, com
  prós e contras e a sua recomendação, antes de implementar.

## Como escrever

- Pouco aninhamento: retorno antecipado ou métodos privados com nome claro. Só
  extraia um método se der para entendê-lo sozinho, sem ler quem o chama.
- Nome diz exatamente o que o valor é: `$monthStart` para a data de início do
  mês, não `$month`. Não use o mesmo nome para duas coisas parecidas, como
  `$transaction` para o pagamento no gateway e para o lançamento na carteira.
- Erro se identifica por exceção própria, nunca procurando texto na mensagem.
- Se o resultado desejado já existe, não é erro: siga em frente (ex.: etiqueta
  que já recebeu cashback). Nunca esconda uma falha que alguém precisa saber.
- Vários valores juntos voltam num DTO, não em array com chaves que quem chama
  precisa adivinhar (`['ok' => true, 'total' => 10]`). Lista de um tipo só, como
  ids, pode ser array ou Collection.
- Use o que o Laravel e o projeto já têm antes de escrever à mão: `rescue`,
  `Decimal` para dinheiro, propriedade (`$tries`, `$backoff`) em vez de método
  quando o valor é fixo.
- Nada de comportamento diferente por ambiente (`if env`), nem valor padrão de
  config que afete quem não configurou nada.
- Quebre linhas longas.

## Comentários

No estilo John Ousterhout, para quem lê o código pela 1ª vez.

- Cabeçalho em classe, interface e método público (privado, só se ajudar): o
  que faz e o que é preciso saber para usar, como efeitos colaterais, exceções,
  limites, unidade, ordem e o que significa null. Em job e listener, diga também
  quando roda. Sem detalhe interno que não importa para quem usa.
- Escreva o cabeçalho antes do código. Se ficar longo ou difícil de escrever,
  reveja o desenho.
- Dentro do método, só o que não é óbvio: o que um bloco faz e por quê, não
  como. Método curto normalmente não precisa de nenhum.
- Não escreva, nem no cabeçalho, o que dá para deduzir do nome, da assinatura
  ou da linha ao lado (ex.: "Canais de envio: só e-mail" em `via()`). Na dúvida
  entre comentar o óbvio e não comentar, não comente. Método já explicado na
  interface não repete o comentário na implementação.
- Regra difícil ganha um exemplo com números.
- O motivo de uma decisão fica no código, não só no commit, e em um lugar só.
- Não cite outra classe no texto. Se dois trechos precisam mudar juntos, use
  `@see`.
- Ao mudar o código, confira se os comentários continuam verdadeiros.
- Se eu não entender um comentário, reescreva-o ou simplifique o código; não
  explique só no chat.

```php
// Cabeçalho
// Ruim: repete o nome e conta como funciona por dentro.
/** Busca as etiquetas pendentes com uma subconsulta e um whereNotExists. */
// Bom: diz o que volta, em que ordem, o alcance e o que não faz.
/**
 * Etiquetas do cliente que deveriam ter gerado cashback e não geraram, da mais
 * antiga para a mais nova. Olha o mês atual e o anterior. Só consulta, não
 * credita.
 */

// Campo
// Ruim
/** Tempo da trava. */
public int $uniqueFor = 3600;
// Bom: unidade e o que quebra se mudar.
/** Segundos. Maior que a espera do job, senão a trava vence antes de ele rodar. */
public int $uniqueFor = 3600;

// Dentro do método
// Ruim: descreve a linha.
// Divide o saldo pelo valor e arredonda.
// Bom: diz a regra e dá a conta.
// Sempre para baixo: com R$ 5,99 restantes e R$ 2 por etiqueta, cabem 2.
```

## Antes e depois da minha revisão

- Antes de me chamar para revisar ou de abrir o Diffo, releia o diff inteiro
  contra esta lista e corrija o que escapou. Só me conte o que decidiu não
  seguir e por quê.
- Depois da minha revisão, se uma correção minha não estiver coberta aqui e
  parecer gosto geral, ou já tiver aparecido antes, sugira a regra nova. Só
  grave depois do meu ok. Se a regra já existia e falhou, sugira um exemplo
  curto para ela, em vez de outra regra.
