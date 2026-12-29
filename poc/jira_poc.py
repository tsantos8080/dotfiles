"""Jira por um claude -p pontual: dá para carregar só o conector do Atlassian?

Variantes medidas com um "OK" (só a carga) e depois a busca real da tarefa.
Uso: uv run python poc/jira_poc.py probe | fetch <variante> <CHAVE>
"""
import os
import asyncio, json, sys, time
from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, SystemMessage, AssistantMessage, TextBlock, ToolUseBlock, query
from claude_agent_sdk.types import HookMatcher
from pathlib import Path

RESULTS = Path(__file__).parent / "results"
ATLASSIAN_READ = {"mcp__claude_ai_Atlassian__getJiraIssue", "mcp__claude_ai_Atlassian__listJiraIssueComments",
                  "mcp__claude_ai_Atlassian__getAccessibleAtlassianResources", "ToolSearch"}
seen = []

async def guard(i, tid, ctx):
    name = i.get("tool_name"); ok = name in ATLASSIAN_READ
    seen.append({"tool": name, "allowed": ok})
    return {} if ok else {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": "só leitura do Jira"}}

ONLY_ATLASSIAN = json.dumps({"allowedMcpServers": [{"serverName": "claude.ai Atlassian"}]})
VARIANTS = {
    "user_all": dict(setting_sources=["user"]),
    "user_allowlist": dict(setting_sources=["user"], settings=ONLY_ATLASSIAN),
    "user_toolsearch": dict(setting_sources=["user"], env={"ENABLE_TOOL_SEARCH": "true"}),
    "user_allowlist_toolsearch": dict(setting_sources=["user"], settings=ONLY_ATLASSIAN, env={"ENABLE_TOOL_SEARCH": "true"}),
    "none_strict": dict(setting_sources=[], strict_mcp_config=True),
    "none_loose": dict(setting_sources=[], strict_mcp_config=False),
}

async def run(variant, prompt):
    seen.clear()
    opts = ClaudeAgentOptions(tools=[], permission_mode="default", max_turns=8,
                              hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[guard])]},
                              cwd=str(Path(__file__).parent / "sandbox"), **VARIANTS[variant])
    started = time.monotonic(); info = {"variant": variant}; texts = []; calls = []
    async for m in query(prompt=prompt, options=opts):
        if isinstance(m, SystemMessage) and m.subtype == "init":
            tools = m.data.get("tools", [])
            info["tool_names"] = tools; info.update(init_s=round(time.monotonic() - started, 2), apiKeySource=m.data.get("apiKeySource"),
                        tools=len(tools), claude_ai_tools=len([t for t in tools if t.startswith("mcp__claude_ai")]),
                        atlassian_tools=len([t for t in tools if "Atlassian" in t]),
                        servers=sorted(s["name"] + ":" + s.get("status", "") for s in m.data.get("mcp_servers", [])))
        elif isinstance(m, AssistantMessage):
            for b in m.content:
                if isinstance(b, TextBlock): texts.append(b.text)
                elif isinstance(b, ToolUseBlock): calls.append(b.name)
        elif isinstance(m, ResultMessage):
            u = m.usage or {}
            info.update(wall_s=round(time.monotonic() - started, 2), subtype=m.subtype, turns=m.num_turns,
                        input_total=(u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0),
                        cache_creation=u.get("cache_creation_input_tokens"), output=u.get("output_tokens"),
                        usd=m.total_cost_usd)
    info.update(calls=calls, hook=seen[:], text="\n".join(texts))
    return info

async def main():
    out = []
    if sys.argv[1] == "probe":
        for v in VARIANTS:
            try: r = await run(v, "Responda só OK.")
            except Exception as e: r = {"variant": v, "error": f"{type(e).__name__}: {e}"[:300]}
            r.pop("text", None); out.append(r); print(json.dumps(r, ensure_ascii=False)[:600])
        name = "jira_probe"
    else:
        v, key = sys.argv[2], sys.argv[3]
        prompt = (f"Busque a tarefa {key} no Jira (cloudId {os.environ['JIRA_SITE']}) com getJiraIssue e os comentários "
                  "com listJiraIssueComments. Devolva só um JSON com summary, status, description e comments "
                  "(autor, data, corpo), sem comentar nada.")
        r = await run(v, prompt); out.append(r)
        print(json.dumps({k: v for k, v in r.items() if k != "text"}, ensure_ascii=False)); print("TEXT_CHARS", len(r["text"]))
        name = f"jira_fetch_{v}"
    (RESULTS / f"{name}.json").write_text(json.dumps(out, ensure_ascii=False, indent=2))
if __name__ == "__main__":
    asyncio.run(main())
