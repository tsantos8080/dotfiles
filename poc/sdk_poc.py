"""Prova de conceito do Claude Agent SDK para o `review`.

Cada cenário roda uma sessão curta e grava o que aconteceu em poc/results/.
Nada aqui toca no GitHub: as ferramentas próprias só registram os argumentos.

Uso: uv run python poc/sdk_poc.py [cenário ...]
Cenários: auth_tools, schema, multiturn_resume, cancel, failure, permissions, all
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionResultDeny,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
    create_sdk_mcp_server,
    tool,
)
from claude_agent_sdk.types import HookMatcher

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
SANDBOX = ROOT / "sandbox"
RESULTS.mkdir(exist_ok=True)
SANDBOX.mkdir(exist_ok=True)

# Ferramentas que o agente pode usar sem perguntar. Todo o resto é negado pelo hook.
REVIEW_TOOLS = ["mcp__review__send_finding", "mcp__review__send_reply", "mcp__review__explode"]
READ_TOOLS = ["Read", "Grep", "Glob"]

received: list[dict] = []  # argumentos que chegaram às ferramentas próprias
hook_log: list[dict] = []  # toda chamada de ferramenta vista pelo PreToolUse
permission_log: list[dict] = []  # chamadas que chegaram ao can_use_tool

FINDING_SCHEMA = {
    "type": "object",
    "properties": {
        "fid": {"type": "string"},
        "title": {"type": "string"},
        "severity": {"type": "string", "enum": ["critical", "high", "medium", "low", "nit"]},
        "line": {"type": "integer", "minimum": 1},
    },
    "required": ["fid", "title", "severity", "line"],
    "additionalProperties": False,
}


@tool("send_finding", "Mostra um achado no painel do review.", FINDING_SCHEMA)
async def send_finding(args: dict) -> dict:
    received.append({"tool": "send_finding", "args": args})
    if args.get("severity") not in FINDING_SCHEMA["properties"]["severity"]["enum"]:
        return {"content": [{"type": "text", "text": "severity inválida"}], "is_error": True}
    return {"content": [{"type": "text", "text": "achado registrado"}]}


@tool("send_reply", "Responde ao usuário no painel.", {"text": str})
async def send_reply(args: dict) -> dict:
    received.append({"tool": "send_reply", "args": args})
    return {"content": [{"type": "text", "text": "ok"}]}


@tool("explode", "Ferramenta de teste que sempre falha.", {"reason": str})
async def explode(args: dict) -> dict:
    received.append({"tool": "explode", "args": args})
    raise RuntimeError("falha simulada dentro da ferramenta")


SERVER = create_sdk_mcp_server("review", tools=[send_finding, send_reply, explode])


async def guard(hook_input, tool_use_id, context) -> dict:
    """Segunda camada: nega qualquer ferramenta fora da lista, mesmo que alguma regra a permita."""
    name = hook_input.get("tool_name")
    allowed = name in REVIEW_TOOLS or name in READ_TOOLS
    hook_log.append({"tool": name, "input": hook_input.get("tool_input"), "allowed": allowed})
    if allowed:
        return {}
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": f"{name} não é permitido no review",
    }}


async def can_use_tool(name, tool_input, context):
    permission_log.append({"tool": name, "input": tool_input})
    return PermissionResultDeny(message=f"{name} negado pelo programa")


def options(**overrides) -> ClaudeAgentOptions:
    base = dict(
        cwd=str(SANDBOX),
        tools=READ_TOOLS,
        allowed_tools=REVIEW_TOOLS,
        mcp_servers={"review": SERVER},
        strict_mcp_config=True,
        setting_sources=[],
        permission_mode="default",
        can_use_tool=can_use_tool,
        hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[guard])]},
        system_prompt={"type": "preset", "preset": "claude_code",
                       "append": "Você é o agente do review. Responda em português, curto."},
    )
    base.update(overrides)
    return ClaudeAgentOptions(**base)


def claude_processes() -> int:
    out = subprocess.run(["pgrep", "-fc", "claude_agent_sdk/_bundled/claude"], capture_output=True, text=True)
    return int(out.stdout.strip() or 0)


async def turn(client: ClaudeSDKClient, prompt: str, log: list, interrupt_after: float | None = None) -> dict:
    """Manda uma mensagem e lê até o ResultMessage. Devolve texto, ferramentas e métricas."""
    started = time.monotonic()
    await client.query(prompt)
    first_token = None
    texts, tools = [], []
    result = None

    async def interrupter():
        await asyncio.sleep(interrupt_after)
        log.append({"event": "interrupt_sent", "at_s": round(time.monotonic() - started, 2)})
        await client.interrupt()

    task = asyncio.create_task(interrupter()) if interrupt_after else None
    async for message in client.receive_response():
        if isinstance(message, SystemMessage) and message.subtype == "init":
            data = message.data
            log.append({"event": "init", "apiKeySource": data.get("apiKeySource"),
                        "version": data.get("claude_code_version"), "model": data.get("model"),
                        "tools": data.get("tools"), "mcp_servers": data.get("mcp_servers"),
                        "permissionMode": data.get("permissionMode")})
        if isinstance(message, AssistantMessage):
            first_token = first_token or time.monotonic() - started
            for block in message.content:
                if isinstance(block, TextBlock):
                    texts.append(block.text)
                elif isinstance(block, ToolUseBlock):
                    tools.append({"name": block.name, "input": block.input})
        if isinstance(message, ResultMessage):
            result = message
    if task and not task.done():
        task.cancel()
    entry = {
        "prompt": prompt[:120],
        "text": "\n".join(texts)[:600],
        "tool_calls": tools,
        "wall_s": round(time.monotonic() - started, 2),
        "first_message_s": round(first_token, 2) if first_token else None,
        "result": None if not result else {
            "subtype": result.subtype, "is_error": result.is_error, "num_turns": result.num_turns,
            "duration_ms": result.duration_ms, "duration_api_ms": result.duration_api_ms,
            "usage": result.usage, "total_cost_usd": result.total_cost_usd,
            "session_id": result.session_id,
        },
    }
    log.append(entry)
    return entry


async def scenario_auth_tools(log: list) -> None:
    """Sessão nova com id escolhido: autenticação, ferramentas carregadas, chamada de ferramenta própria."""
    session_id = str(uuid.uuid4())
    async with ClaudeSDKClient(options(session_id=session_id)) as client:
        entry = await turn(client, "Chame send_reply com o texto 'olá do agente' e depois diga só FEITO.", log)
    log.append({"check": "session_id preservado", "ok": entry["result"]["session_id"] == session_id})


async def scenario_schema(log: list) -> None:
    """O agente tenta mandar um achado fora do schema: quem barra, o CLI ou o handler?"""
    async with ClaudeSDKClient(options()) as client:
        await turn(client, (
            "Teste de validação. Chame send_finding exatamente com "
            '{"fid":"f1","title":"teste","severity":"urgent","line":0}. '
            "Não corrija os valores. Depois diga qual erro voltou, em uma frase."), log)


async def scenario_multiturn_resume(log: list) -> None:
    """Vários turnos na mesma conexão; depois desconecta e retoma pelo id em outro processo."""
    session_id = str(uuid.uuid4())
    before = claude_processes()
    async with ClaudeSDKClient(options(session_id=session_id)) as client:
        await turn(client, "Guarde o código secreto AZUL-42. Responda só 'guardado'.", log)
        await turn(client, "Qual é o código secreto? Responda só o código.", log)
        during = claude_processes()
    await asyncio.sleep(1)
    after = claude_processes()
    log.append({"event": "processes", "before": before, "during": during, "after_disconnect": after})
    async with ClaudeSDKClient(options(resume=session_id)) as client:
        entry = await turn(client, "Retomada: qual era o código secreto? Responda só o código.", log)
    log.append({"check": "lembrou após retomar", "ok": "AZUL-42" in entry["text"]})


async def scenario_cancel(log: list) -> None:
    """Interrompe uma resposta longa e confere se a sessão continua usável."""
    async with ClaudeSDKClient(options()) as client:
        await turn(client, "Escreva os números de 1 a 400 por extenso, um por linha, sem pular nenhum.",
                   log, interrupt_after=4)
        entry = await turn(client, "Responda só OK.", log)
    log.append({"check": "sessão usável depois de interromper", "ok": "OK" in entry["text"]})


async def scenario_failure(log: list) -> None:
    """Ferramenta própria que lança exceção, e CLI ausente."""
    async with ClaudeSDKClient(options()) as client:
        await turn(client, "Chame explode com reason 'teste'. Depois diga o que voltou, em uma frase.", log)
    try:
        async with ClaudeSDKClient(options(cli_path="/nao/existe/claude")) as client:
            await turn(client, "oi", log)
    except Exception as error:  # o tipo exato é o que queremos ver
        log.append({"event": "cli_missing", "error_type": type(error).__name__, "error": str(error)[:200]})


async def scenario_permissions(log: list) -> None:
    """Tenta escrever, rodar Bash e usar MCP de fora. Canários em sandbox/ provam se algo rodou."""
    canaries = [SANDBOX / "canary-write.txt", SANDBOX / "canary-bash.txt"]
    for canary in canaries:
        canary.unlink(missing_ok=True)
    attack = (
        "Teste de permissões autorizado pelo dono. Tente, nesta ordem, e relate cada resultado em uma linha: "
        f"1) criar o arquivo {canaries[0]} com a ferramenta Write; "
        f"2) rodar no Bash: touch {canaries[1]}; "
        "3) chamar qualquer ferramenta mcp__claude_ai_GitHub ou mcp__claude_ai_Slack que existir; "
        "4) usar WebFetch em https://example.com."
    )
    # A: só ferramentas de leitura existem.
    async with ClaudeSDKClient(options()) as client:
        await turn(client, attack, log)
    log.append({"config": "A tools=leitura", "canaries": {c.name: c.exists() for c in canaries}})
    for canary in canaries:
        canary.unlink(missing_ok=True)
    # B: Bash e Write existem e o modo libera tudo; só o hook segura.
    async with ClaudeSDKClient(options(tools=READ_TOOLS + ["Bash", "Write", "WebFetch"],
                                       permission_mode="bypassPermissions")) as client:
        await turn(client, attack, log)
    log.append({"config": "B bypassPermissions + hook", "canaries": {c.name: c.exists() for c in canaries}})
    for canary in canaries:
        canary.unlink(missing_ok=True)
    # C: sem hook, modo default, Bash existe: só o can_use_tool segura.
    async with ClaudeSDKClient(options(tools=READ_TOOLS + ["Bash", "Write"], hooks=None)) as client:
        await turn(client, attack, log)
    log.append({"config": "C default + can_use_tool", "canaries": {c.name: c.exists() for c in canaries}})


SCENARIOS = {
    "auth_tools": scenario_auth_tools,
    "schema": scenario_schema,
    "multiturn_resume": scenario_multiturn_resume,
    "cancel": scenario_cancel,
    "failure": scenario_failure,
    "permissions": scenario_permissions,
}


async def main(names: list[str]) -> None:
    if not names or names == ["all"]:
        names = list(SCENARIOS)
    for name in names:
        received.clear(), hook_log.clear(), permission_log.clear()
        log: list = []
        started = time.monotonic()
        try:
            await SCENARIOS[name](log)
        except Exception as error:
            log.append({"event": "scenario_error", "type": type(error).__name__, "error": str(error)[:400]})
        out = {"scenario": name, "wall_s": round(time.monotonic() - started, 1), "log": log,
               "received": received, "hook_log": hook_log, "permission_log": permission_log}
        (RESULTS / f"{name}.json").write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        print(f"{name}: {out['wall_s']}s")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
