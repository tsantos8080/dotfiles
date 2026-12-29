# Protocolo do painel

Dois arquivos JSONL na pasta da rodada (`review_channel.py`). O `turn`
completa `id`, `key`, `at` e `reply_to`; o agente não precisa escrever esses
campos.

## Agente para o painel (`to_ui.jsonl`)

Mande dado, não texto formatado: o painel decide como mostrar. Cada campo é
curto e diz uma coisa (`text` de uma regra é a regra, a fonte vai em
`source`); a visão geral mostra o resumo e guarda o resto para a tela de
detalhes. `checks` em texto corrido ainda é aceito, mas aí só aparece nos
detalhes.

| Tipo | Campos | Quando |
|---|---|---|
| `briefing` | `title`, `goal`, `solution`, `rules` [{`text`, `basis`: confirmed, inferred ou unknown, `source`}], `checks` [{`name`, `status`: ok, fail, warn, skip ou pending, `detail`}], `task`, `limits` [] | Uma vez, no primeiro `turn`. |
| `finding` | ver `review-guide.md` | No primeiro `turn` e sempre que um achado nasce ou muda (`rev` maior, `note`, `editorial`). |
| `withdraw` | `fid`, `reason` | A IA retira o achado (falso positivo confirmado na conversa). O usuário pode recuperar com `a`. |
| `reply` | `text`, `evidence` [] | Resposta a `chat`, `perspective` e `learn`. |
| `proposal` | `fid`, `comment`, `editorial`, `note` | Resposta a `refine`. |
| `check_result` | `fid`, `ok`, `text` | Resposta a `check`. |
| `publish_plan` | `plan_id` | Resposta a `publish_request`; o `turn` anexa o plano do `preflight`. |
| `publish_result` | `plan_id` | Resposta a `publish_confirm`; o `turn` anexa o resultado do `publish`. |
| `notice` | `text` | Aviso (erro do GitHub, PR mudou). Também encerra a espera de uma publicação. |
| `end` | `diagnosis` | Resposta a `quit`. O `turn` não espera depois dele. |

O `turn` recusa achado com campo faltando, severidade ou confiança fora da
lista e linha que o GitHub não aceitaria (diz as faixas válidas).

## Painel para o agente (`to_agent.jsonl`)

Acordam o agente: `chat` (`context`, `text`), `perspective` (`context`,
`lens`), `learn` (`context`, `topic`), `refine` (`fid`, `base`, `base_text`,
`instruction`), `check` (`fid`, `answer`), `publish_request` (`event`:
PENDING, COMMENT, APPROVE ou REQUEST_CHANGES; `body`), `publish_confirm`
(`plan_id`, `typed`, `exclude` [números dos itens tirados]), `quit`, `closed`.

Só registro (o painel não espera): `decide` (`fid`, `vid`, `decision`:
accept, discard ou reopen), `edit` (`fid`, `comment`), `restore` (`fid`,
`vid`), `adopt` (`fid`, `proposal_id`), `create` (`fid` `u-...`, `path`,
`line`, `side`, `start_line`, `title`, `comment`).

`context` diz sobre o que é a conversa: `{"kind": "briefing"}`,
`{"kind": "finding", "fid": "f1"}`, `{"kind": "code", "path": "...", "line":
24, "side": "RIGHT", "start_line": null}` (linha nula: o arquivo todo) ou
`{"kind": "general"}`.

## Estado

`review_store.state()` monta o estado só a partir do registro, sem relógio:
cada mensagem do agente entra logo depois da ação a que responde (`reply_to`).
Versão de um achado = uma mensagem `finding`, `edit`, `restore`, `adopt` ou
`create`; `vid` é o id dela. Uma decisão vale para a versão que o usuário via
(`vid`); se já existe outra, é ignorada.

| Estado | Significado |
|---|---|
| pendente | sem decisão, ou a versão mudou depois de aprovada ("aprovação invalidada") |
| aprovado | mérito e texto da versão atual aprovados; vai no plano de publicação |
| descartado | o usuário descartou |
| retirado | a IA retirou (`withdraw`) |

## Sem painel (`log`)

Uma mensagem por linha, com `"to": "agent"` (o que o usuário fez) ou `"to":
"ui"` (o que você mostrou). A última ação que acorda o agente fica salva entre
chamadas, então as respostas seguintes apontam para ela.

```bash
$R log --session S <<'EOF'
{"to": "agent", "type": "decide", "fid": "f1", "vid": "<vid do status>", "decision": "accept"}
{"to": "agent", "type": "publish_request", "event": "PENDING", "body": ""}
EOF
$R preflight --session S      # mostre o plano no chat; o usuário digita enviar
$R log --session S <<'EOF'
{"to": "agent", "type": "publish_confirm", "plan_id": "<id>", "typed": "enviar", "exclude": []}
EOF
$R publish --session S --plan <id>
```
