---
name: learn-simulate
description: Monta uma página HTML interativa em que a pessoa mexe numa regra do sistema, dá um palpite e vê o resultado passo a passo, para entender um comportamento, um problema apontado em revisão ou a diferença entre soluções. O modelo é conferido contra o código real. Use quando o usuário chamar /learn-simulate ou pedir "monta um simulador", "faz um joguinho pra eu entender", "quero brincar com essa regra" ou "simula esse caso". Para explicar uma mudança inteira, use learn-diff.
metadata:
  summary: "Experimentar comportamentos"
---

# Simulador

O objetivo é a pessoa conseguir prever sozinha o que o sistema faz. Ela escolhe um caso, dá um palpite e compara com o resultado.

Vale a pena quando o resultado depende de estado, ordem, limites ou combinação de condições. Se duas frases e um exemplo resolvem, responda assim e diga por que não montou a página.

## 1. Entender antes de montar

1. Escreva em uma frase a dúvida que o simulador precisa resolver. Se ela veio de um comentário de PR ou tarefa, leia a conversa inteira.
2. Siga o código até o fim: quem chama, quais condições vêm antes, quem muda cada dado. Anote `arquivo:linha` e o commit.
3. Separe o que já existe do que é proposta. Proposta é interpretação sua: diga isso na página e no chat.
4. Confira se a premissa da dúvida está certa. Se não estiver, avise antes de montar.

## 2. Montar a página

Copie `template.html` (na pasta desta skill) para `~/Documents/explain-diff/AAAA-MM-DD-simulador-<assunto>.html` e troque o exemplo fictício. Fica fora do repositório e não é publicado em lugar nenhum sem pedido. O modelo serve para estado que muda com eventos; se a dúvida for sobre ordem, fila ou limite, troque os cartões por uma fila e use campos numéricos, mantendo o resto.

- Uma dúvida por simulador. O primeiro caso reproduz a dúvida; os outros mudam uma coisa de cada vez. De 3 a 5 casos.
- Use números pequenos, que dê para conferir de cabeça.
- Peça o palpite antes de mostrar o resultado, com a opção de pular. Não entregue a resposta nos textos dos casos nem no chat.
- Depois do palpite, explique o motivo com os valores daquele momento, não com a regra genérica.
- Para comparar soluções, mostre todas lado a lado sobre a mesma sequência. Inclua os casos em que a solução proposta também falha.
- Se há uma decisão em aberto, transforme em opção de ligar e desligar.
- Botões dizem o que acontece ("Equipe marca a conta como invadida"), não o nome interno do comando. Explique cada termo na primeira vez.
- Só mostre o alerta de problema quando o resultado é mesmo indesejado, não sempre que a condição aparece. Guarde o fato que gera o alerta num campo separado da marca criada pela proposta; senão, a proposta esconde o próprio erro.
- Termine com "O que o simulador simplifica": o que ficou de fora e onde a regra está no código. Se ele avalia um item por vez, diga que não prova nada sobre processos simultâneos.

A regra fica em funções puras, sem tocar na tela, entre `/*ENGINE*/` e `/*END ENGINE*/`. É esse trecho que os testes usam.

## 3. Conferir contra o código real

Um simulador errado ensina errado, então esta etapa não é opcional.

1. Extraia o bloco ENGINE e rode no Node, gerando entradas e resultados: os casos da página e combinações variadas de eventos ou valores.
2. Rode as mesmas entradas no código real, num teste temporário no ambiente de testes do projeto, e compare cada passo. Nunca use banco de produção ou compartilhado.
3. Se divergir, descubra qual dos dois está errado. Pode ser um bug real: conte ao usuário em vez de ajustar o modelo em silêncio.
4. Apague os temporários e confirme com `git status` que o repositório não mudou.

Se não der para rodar o código real, compare lendo o código e diga na página e no chat que a conferência foi só por leitura.

Depois teste a tela com a skill `browser-agent`: percorra cada caso até o fim, confira se não há erro de JavaScript e se não há rolagem lateral em 390 px.

## 4. Entregar

No chat, em poucas linhas:

- o caminho completo do arquivo e se você o abriu no navegador;
- por qual caso começar e o que observar, sem contar o resultado;
- o que foi conferido contra o código real (quantos casos, em qual commit) e o que não foi.

Se a pessoa discordar de um resultado, trate como sinal: refaça o caminho com os valores dela e verifique no código antes de responder. Se a dúvida for sobre processos simultâneos, ofereça um teste de concorrência de verdade.
