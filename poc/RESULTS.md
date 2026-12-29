# Prova de conceito do Claude Agent SDK (29/12/2026)

SDK `claude-agent-sdk` 0.2.205, que traz o próprio Claude Code 2.1.358 (`_bundled/claude`).
Modelo padrão da conta: `claude-opus-5-5`. Scripts: `sdk_poc.py`, `sdk_poc_extra.py`,
`sdk_poc_extra2.py`. Saída bruta de cada cenário em `results/`.

| Item | Resultado | Evidência |
|---|---|---|
| Autenticação | Login do Claude Code (`apiKeySource: none`), sem API key | `results/auth_tools.json` |
| Sessão com id escolhido | `session_id` devolvido igual ao pedido | `auth_tools.json` |
| Ferramenta própria com schema | O CLI valida antes do handler: `severity: "urgent"` nem chegou ao código | `schema.json` (`received: []`) |
| Vários turnos | Lembra o que foi dito no turno anterior | `multiturn_resume.json` |
| Retomada pelo id | Outro processo, `resume=<id>`: lembrou o código secreto | `multiturn_resume.json` |
| Processo ocioso | 1 processo durante a sessão, 0 depois de desconectar | `multiturn_resume.json` |
| Cancelamento | `interrupt()` encerra o turno na hora (`error_during_execution`); a sessão segue usável | `cancel.json` |
| Falha em ferramenta | Exceção no handler volta ao agente como erro; o turno termina normal | `failure.json` |
| CLI ausente | `CLINotFoundError` | `failure.json` |
| Permissões, só leitura | Write/Bash/WebFetch nem existem | `permissions.json` config A |
| Permissões, `bypassPermissions` + hook | Hook `PreToolUse` negou Write, Bash, WebFetch | config B |
| Permissões, default + `can_use_tool` | Callback negou Write e Bash | config C |
| Subagente | Bash do subagente passou pelo mesmo hook e foi negado, também com as configurações do usuário carregadas | `subagent2.json`, `subagent_user.json` |
| Conectores claude.ai | Não carregam com `setting_sources=[]`; com `["user"]` carregam 779 ferramentas | `connectors*.json` |

Latência (prompts triviais): abrir o processo ~3 s; primeiro texto em 0,8 a 2,2 s;
turno curto completo 0,8 a 4 s.

Tokens: ~6,4 mil tokens de contexto base por turno (prompt do preset `claude_code`),
quase todo lido do cache. Com `setting_sources=["user"]`, um "OK" custou
794.777 tokens de criação de cache e 15,8 s.

Limites encontrados:
- `allowed_tools` que libera uma ferramenta inteira pula o `can_use_tool`
  (o SDK avisa com `CanUseToolShadowedWarning`). O controle de verdade é o hook.
- Carregar as configurações do usuário é inviável (contexto e regras/hooks dele).
  Sem elas, o agente não tem o conector do Atlassian.
- `total_cost_usd` é o preço equivalente da API; com login de assinatura, consome
  a cota do plano.
- Não medido: uma análise real de PR pelo SDK (tempo e tokens de ponta a ponta).

## Jira por um Claude pontual (`jira_poc.py`, `jira_names.py`, `jira_disallow.py`)

| Variante | Ferramentas | Tokens de entrada | Tempo |
|---|---|---|---|
| Configurações do usuário, tudo carregado | 800 | 788.807 (só "OK") | 5,6 s |
| `allowedMcpServers` ou `deniedMcpServers` via `--settings` | 0 | 3.282 | 1,2 s |
| `--strict-mcp-config` / sem configurações do usuário | 0 | 612 | 1,1 s |
| Configurações do usuário + `disallowed_tools` por servidor | 28 (Atlassian) | 42.351 (só "OK") | 4,6 s |
| Idem + `disallowed_tools` nas outras 26 do Atlassian, busca real de uma tarefa | 2 | 36.206 | 14,4 s |

- A política de servidores (`allowedMcpServers`/`deniedMcpServers`) bloqueia
  todos os conectores do claude.ai, inclusive o Atlassian, qualquer que seja o
  nome usado. `--strict-mcp-config` também. Não servem para isolar.
- O que funciona: carregar as configurações do usuário e esconder com
  `disallowed_tools` toda ferramenta que não é `getJiraIssue` ou
  `listJiraIssueComments`. O OAuth do conector funcionou (`apiKeySource: none`).
- O nome do servidor vira prefixo com `_` no lugar de cada sequência de
  caracteres especiais, sem `_` no fim: `claude.ai BugSnag (Custom)` →
  `mcp__claude_ai_BugSnag_Custom`.
- As ferramentas precisam também estar em `allowed_tools`; só o hook liberando
  não basta (o modo `default` pergunta e, sem quem responda, nega).
- Um prompt de sistema mínimo não reduziu os tokens: o custo vem dos schemas
  das ferramentas e das configurações carregadas.
