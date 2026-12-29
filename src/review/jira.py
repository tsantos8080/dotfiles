"""Busca a tarefa do Jira e os comentários com um Claude pontual, antes do agente de review.

Por que assim: o agente de review roda sem as configurações do usuário (com
elas vêm 779 ferramentas de conectores e ~790 mil tokens por turno), então não
tem o conector do Atlassian. Este passo carrega as configurações, esconde com
`disallowed_tools` toda ferramenta que não é getJiraIssue ou
listJiraIssueComments, e um hook nega qualquer outra por garantia. O resultado
vem direto das respostas das ferramentas, sem o modelo reescrever o JSON.

Medido na prova (poc/RESULTS.md): ~14 s e ~36 mil tokens de entrada por tarefa
com a lista de bloqueio completa; a primeira busca, sem a lista aprendida, carrega
as 28 ferramentas do Atlassian e custa mais.

A lista de bloqueio fica em <estado>/jira_disallow.json. Se aparecer
ferramenta nova (conector novo), ela entra na lista para a próxima vez.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

import review_store as store

KEEP = ("mcp__claude_ai_Atlassian__getJiraIssue", "mcp__claude_ai_Atlassian__listJiraIssueComments")
KEY_PATTERN = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d{1,6})\b")


def find_key(*texts: str | None) -> str | None:
    """Primeira chave de tarefa no título, na branch ou na descrição, nessa ordem."""
    for text in texts:
        match = KEY_PATTERN.search(text or "")
        if match:
            return match.group(1)
    return None


def server_prefix(name: str) -> str:
    """Nome do servidor como aparece nas ferramentas: 'claude.ai BugSnag (Custom)' vira 'mcp__claude_ai_BugSnag_Custom'."""
    return "mcp__" + re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_")


def configured_servers() -> list[str]:
    """Servidores MCP das configurações do usuário (`claude mcp list`, ~9 s; só na primeira vez)."""
    out = subprocess.run(["claude", "mcp", "list"], capture_output=True, text=True, timeout=120).stdout
    return [line.split(":", 1)[0].strip() for line in out.splitlines() if re.match(r"^\S.*?: ", line)]


def disallow_file(state_root: Path) -> Path:
    return state_root / "jira_disallow.json"


def load_disallow(state_root: Path) -> list[str]:
    saved = store.read_json(disallow_file(state_root))
    if saved:
        return saved
    names = [server_prefix(s) for s in configured_servers() if s != "claude.ai Atlassian"]
    store.write_json(disallow_file(state_root), names)
    return names


def learn(state_root: Path, current: list[str], loaded_tools: list[str]) -> None:
    extra = [t for t in loaded_tools if t not in KEEP and t not in current]
    if extra:
        store.write_json(disallow_file(state_root), [*current, *extra])


async def _fetch(key: str, site: str, state_root: Path, cwd: Path) -> dict:
    from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ResultMessage, SystemMessage, ToolResultBlock,
                                  ToolUseBlock, UserMessage, query)
    from claude_agent_sdk.types import HookMatcher

    disallow = load_disallow(state_root)

    async def guard(hook_input, _tool_use_id, _context) -> dict:
        if hook_input.get("tool_name") in KEEP:
            return {}
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": "só leitura da tarefa do Jira"}}

    options = ClaudeAgentOptions(
        tools=[], allowed_tools=list(KEEP), disallowed_tools=disallow, setting_sources=["user"],
        permission_mode="default", max_turns=6, cwd=str(cwd),
        system_prompt="Você busca uma tarefa do Jira com as ferramentas e responde só FEITO.",
        hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[guard])]},
    )
    prompt = (f"Chame getJiraIssue para {key} (cloudId {site}) e listJiraIssueComments para {key}. "
              "Depois responda só FEITO.")
    started = time.monotonic()
    names: dict[str, str] = {}
    results: dict[str, str] = {}
    usage = {}
    async for message in query(prompt=prompt, options=options):
        if isinstance(message, SystemMessage) and message.subtype == "init":
            learn(state_root, disallow, [t for t in message.data.get("tools", []) if t.startswith("mcp__")])
        elif isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, ToolUseBlock):
                    names[block.id] = block.name.rsplit("__", 1)[-1]
        elif isinstance(message, UserMessage) and isinstance(message.content, list):
            for block in message.content:
                if isinstance(block, ToolResultBlock) and not block.is_error:
                    content = block.content
                    if isinstance(content, list):
                        content = "\n".join(part.get("text", "") for part in content if isinstance(part, dict))
                    results[names.get(block.tool_use_id, block.tool_use_id)] = content or ""
        elif isinstance(message, ResultMessage):
            usage = message.usage or {}
    return {"key": key, "issue": results.get("getJiraIssue"), "comments": results.get("listJiraIssueComments"),
            "seconds": round(time.monotonic() - started, 1),
            "input_tokens": sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens",
                                                             "cache_creation_input_tokens"))}


async def fetch(key: str, site: str, state_root: Path, cwd: Path) -> dict:
    """Tarefa e comentários como texto (o JSON que o conector devolve). Campos vazios se o Jira não respondeu."""
    try:
        return await _fetch(key, site, state_root, cwd)
    except Exception as error:  # Jira é contexto: a análise segue sem ele, com a lacuna registrada
        return {"key": key, "issue": None, "comments": None, "error": f"{type(error).__name__}: {error}"}


def compact(text: str | None, limit: int = 20000) -> str:
    """Corta respostas enormes (avatares e URLs ocupam muito) para não lotar o contexto."""
    if not text:
        return ""
    try:
        data = json.loads(text)
        text = json.dumps(data, ensure_ascii=False)
        text = re.sub(r'"avatarUrls":\{[^}]*\},?', "", text)
    except (json.JSONDecodeError, TypeError):
        pass
    return text[:limit]
