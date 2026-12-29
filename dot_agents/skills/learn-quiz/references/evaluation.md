# Como perguntar e avaliar no /learn-quiz

O objetivo é saber se o usuário consegue executar, discutir e defender a
atividade sem ajuda. Cada regra abaixo existe para não confundir isso com
"lembrou do texto que leu há pouco".

## Dimensões

Escolha as que a atividade tem. Nenhuma é obrigatória.

| Dimensão | Pergunta típica |
|---|---|
| Contexto de negócio | Que problema isso resolve, para quem, o que acontecia antes? |
| Requisitos | Que regra ou restrição a solução precisa respeitar? |
| Compreensão técnica | O que acontece, passo a passo, quando X? |
| Decisões | Por que A e não B? O que se ganha e o que se paga? |
| Alternativas | O que foi descartado e por quê? |
| Evidências | Como sabemos que isso é verdade? O que foi testado? |
| Riscos | O que pode dar errado? Que hipótese ainda não foi confirmada? |
| Aplicação | Se mudar Y, o que muda na solução? |
| Continuidade | Onde parou e qual é o próximo passo, e por quê? |

Atividade de investigação sem código (por exemplo, análise de uma API) pesa
mais em Evidências, Riscos e Continuidade. Atividade com código pesa mais em
Compreensão técnica e Decisões.

## Níveis

Cada pergunta mira um nível. Suba de nível conforme o usuário acerta.

1. **Reconhecimento:** identifica algo quando vê. Evite: é o nível que a
   leitura recente infla.
2. **Memorização:** lembra o fato sem pista. Use pouco, só para o que precisa
   estar na cabeça (a regra central, a restrição que não pode ser quebrada).
3. **Compreensão:** explica por quê e como, com as próprias palavras.
4. **Aplicação:** usa o raciocínio num caso que não foi discutido ("e se o
   parceiro mandar duas vezes com 25 horas de diferença?").

`--quick`: compreensão das 3 coisas que mais importam. `--deep`: chega à
aplicação em pelo menos metade das dimensões e inclui riscos.

## Boas perguntas

- Abertas, uma ideia por vez, respondíveis em 1 a 4 frases.
- Sem a resposta embutida no enunciado. "Por que descartamos a referência
  externa como chave, já que a API não garante unicidade?" entrega a
  resposta.
- Nada que se consulta em segundos: nome de arquivo, número de linha, id,
  valor exato de config, data. Exceção: quando o número é a regra ("quantos
  dias o estorno fica reservado?" numa tarefa que é sobre isso).
- Cenários concretos tirados da própria atividade, de preferência com
  valores.
- A primeira pergunta é de Contexto ou Compreensão, de dificuldade média: um
  erro logo no início não deve vir de pergunta capciosa.

Para cada pergunta, o plano guarda: os pontos essenciais (o que precisa
aparecer para ser "correto"), variações aceitas, equívocos típicos, a fonte de
cada ponto e uma dica.

## Dicas

A dica aponta onde procurar na memória, sem dizer o que está lá.

- Boa: "Compare o que a documentação promete com o que foi testado."
- Ruim: "A documentação não garante unicidade." (é a resposta)
- Ruim: "Pense bem." (não ajuda)

Resposta com dica (`assist: hint`) pode ser "correto", mas no diagnóstico
conta como lembrado com apoio.

## Estados

| Estado | Quando |
|---|---|
| `correct` | Os pontos essenciais estão lá, com qualquer vocabulário. |
| `partial` | Há compreensão, mas falta um ponto essencial ou há uma imprecisão que mudaria uma decisão. |
| `incorrect` | Contradiz as evidências: o mecanismo, a regra ou o motivo está errado. |
| `not_recalled` | "Não lembro", resposta vazia de conteúdo, ou chute declarado. O `skip` é isso. |
| `not_assessable` | A pergunta não tem fonte suficiente para dizer o certo, ou a resposta traz algo que as fontes não cobrem e que não deu para verificar. |

Não penalize:

- vocabulário diferente ("a doc não promete que é única" = "a API não garante
  unicidade");
- falta de detalhe que não muda nada;
- alternativa tecnicamente válida que chega ao mesmo resultado;
- algo que ainda não tinha sido descoberto na atividade (se a pergunta exige
  isso, a pergunta está errada).

Convicção não conta: uma resposta segura e errada é `incorrect`, e o feedback
diz claramente o que está errado e qual é a fonte.

## Contraponto

As decisões da atividade não são automaticamente certas. Se a resposta
contradiz uma decisão com um argumento técnico:

1. Separe o que é fato (o que as fontes dizem) do argumento do usuário.
2. Se o argumento se sustenta, diga isso no feedback, cite o que ele levanta
   que a decisão não considerou, e avalie a compreensão: quem argumenta bem
   contra a decisão normalmente entendeu a decisão. O estado é `correct` se
   ele também mostra conhecer o motivo original, ou `not_assessable` se não
   dá para saber.
3. Se não se sustenta, explique por quê com a evidência.
4. Se depende de algo não verificado, diga que é hipótese e qual verificação
   resolveria. Vale anotar como lacuna da atividade (não do usuário) no
   diagnóstico.

Pode consultar uma fonte no meio do quiz só para isso.

## Feedback

Curto: o estado, uma ou duas frases e a lacuna, se houver.

- Diga o que estava certo antes do que faltou.
- Em `partial`, `incorrect` e `not_recalled`, diga o essencial que faltou:
  agora a resposta pode ser revelada, porque o usuário já tentou.
- Cite a fonte em `evidence` (label curto e, se houver, a referência: chave,
  commit, documento e seção, sessão e data). O usuário vê com `e`.
- Não elogie nem amenize. Não repita a pergunta.

## Dúvidas (`ask`)

Depois do feedback, o usuário pode perguntar sobre o que você disse ("como
assim a postagem gera um débito?"). Isso é bom sinal: ele está tentando
entender, não decorar.

- Responda a dúvida em si, em 2 a 5 frases, com um exemplo concreto da
  atividade (valores, passo a passo). Explique termos que o feedback usou
  sem explicar.
- Separe fato de inferência e cite a fonte (`evidence`). Se precisar, consulte
  a fonte antes de responder (código, Jira): é o único caso, além do
  contraponto, em que vale fazer outra chamada no meio do quiz.
- A dúvida não muda o estado da pergunta já avaliada. Se ela revelar uma base
  que falta (por exemplo, não saber o que é um débito na carteira), anote
  como lacuna no diagnóstico e use na adaptação.
- Não responda perguntas que adiantam a resposta de uma pergunta ainda não
  feita do plano. Diga que isso vem mais adiante.

## Adaptação

Depois de cada resposta, escolha a próxima pergunta do plano ou da reserva:

- `correct` sem ajuda: suba um nível na mesma dimensão ou passe para outra.
- `correct` com dica: mantenha o nível e mude de ângulo antes de subir.
- `partial`: na sequência, uma pergunta de outro ângulo sobre o ponto que
  faltou (não a mesma pergunta).
- `incorrect` em algo central: volte um nível na mesma dimensão, para achar
  onde o modelo mental quebra.
- `not_recalled` em sequência (duas ou mais): baixe a dificuldade e volte ao
  contexto; o usuário pode estar sem a base.

O total (`total`) pode mudar no meio da rodada. Respeite o limite do modo.

## Revisão de lacunas (`r` e `--retry`)

O risco aqui é medir a memória da correção que o usuário acabou de ler.

- A pergunta de revisão é sempre inédita: outro enunciado e, de preferência,
  outro nível (aplicação ou um cenário novo). Nunca reformule a pergunta
  original trocando palavras.
- No popup, `r` logo depois do feedback dá `assist: after_feedback`. Uma
  resposta certa aí mostra que a correção foi entendida, não que o
  conhecimento já existia. O diagnóstico diz isso.
- `--retry` em outro dia vale como resposta independente: o intervalo é o
  que torna a revisão útil. Compare com o estado anterior no diagnóstico
  ("na rodada de 29/12, parcial; agora correto, sem ajuda").

## Diagnóstico (`end`)

O comando acrescenta sozinho as contagens (`stats`: estados, ajuda,
dimensões, uma linha por pergunta) e a latência. Você escreve:

```json
{"partial_run": false,
 "strong": ["o que foi compreendido, em uma frase cada"],
 "gaps": [{"impact": "alto", "affects": "executar",
           "text": "a lacuna, dita como conhecimento que falta",
           "review": "o que reler, o mais específico possível",
           "ref": "onde está"}],
 "misconceptions": ["equívoco técnico relevante e qual é o certo"],
 "refs": ["fontes para revisar, as mais úteis primeiro"],
 "retry": "/learn-quiz PTB-7114 --retry"}
```

- Impacto, pela capacidade de seguir com a atividade: `alto` impede executar
  o próximo passo ou defender a solução numa revisão; `médio` atrapalha
  discutir alternativas ou riscos; `baixo` é detalhe que se consulta.
- `affects`: `executar`, `discutir` ou `defender`.
- `review` aponta a seção, não o documento inteiro.
- Sem percentual nem nota. As contagens bastam, e o popup já avisa que os
  estados são julgamento do agente.
- Diagnóstico parcial (`quit`): só o que foi respondido. Não tire conclusão
  sobre dimensão que não foi perguntada.
- Lacuna da atividade (algo que ninguém verificou) vai em `gaps` com
  `"affects": "defender"` e o texto deixando claro que é da atividade.
