---
name: trilha
description: Abre a branch da pasta atual no Trilha, o app local de revisão guiada (explicação com quiz, review guiado, review normal, decisões e diagramas), e devolve o endereço. Também mostra o que o usuário já fez na revisão (quiz, motivo, dúvidas) com `trilha status`. Use quando o usuário chamar /trilha ou pedir "abre no trilha", "quero revisar essa branch no trilha" ou "status da revisão".
---

# Trilha

O app faz tudo: congela o código, gera o guia e responde no chat. A skill só chama o comando e devolve o resultado. Não gere guia, explicação nem resumo por conta própria.

## Abrir

Na pasta da branch que o usuário quer revisar (pergunte se não estiver claro):

```bash
trilha --no-open            # ou: trilha --base develop --no-open
```

Devolva o endereço que o comando mostrar. Diga também que:

- o guia começa a ser gerado sozinho e conta no limite do plano (uns 4 minutos e US$ 2 em preço de API numa branch de 23 arquivos);
- a explicação e os diagramas só são gerados quando ele abrir esses modos;
- o endereço só funciona com o servidor no ar (`trilha stop` encerra).

Se o comando falhar, mostre a mensagem dele como veio. "Não há mudanças" quer dizer que a branch é igual à base; sugira `--base`.

## Status

```bash
trilha status               # mesma pasta e mesma base de quando abriu
```

Mostra, para a versão atual do código: se o quiz foi feito, o motivo que o usuário escreveu, os pontos que ele marcou com dúvida ou problema, as decisões que quer discutir e quantos arquivos leu. Um quiz ou motivo de outra versão aparece como antigo e não vale para esta.

Use isso na hora do PR: só pergunte ao usuário o que faltar (motivo não escrito, quiz não feito nesta versão). Não preencha o motivo por ele.
