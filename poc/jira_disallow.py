"""Carrega as configurações do usuário, mas tira do contexto as ferramentas de todo servidor que não é o Atlassian."""
import os
import asyncio, json, re, sys
sys.path.insert(0, "poc")
import jira_poc as j
servers = [s.rsplit(":", 1)[0] for s in json.load(open("poc/results/jira_probe.json"))[0]["servers"]]
prefix = lambda s: "mcp__" + re.sub(r"[^A-Za-z0-9_-]", "_", s)
others = [prefix(s) for s in servers if s != "claude.ai Atlassian"] + [l.strip() for l in open("poc/results/extra_disallow.txt")] if __import__("os").path.exists("poc/results/extra_disallow.txt") else [prefix(s) for s in servers if s != "claude.ai Atlassian"]
j.VARIANTS.clear()
j.VARIANTS["disallow_others"] = dict(setting_sources=["user"], disallowed_tools=others, allowed_tools=["mcp__claude_ai_Atlassian__getJiraIssue", "mcp__claude_ai_Atlassian__listJiraIssueComments"], system_prompt="Você busca tarefas no Jira e devolve só o JSON pedido.")
async def main():
    mode = sys.argv[1]
    if mode == "probe":
        r = await j.run("disallow_others", "Responda só OK.")
    else:
        r = await j.run("disallow_others", f"Busque a tarefa {sys.argv[2]} no Jira (cloudId {os.environ['JIRA_SITE']}) com getJiraIssue e os comentários com listJiraIssueComments. Devolva só um JSON com summary, status, description e comments (autor, data, corpo), sem comentar nada.")
    text = r.pop("text"); names = r.pop("tool_names", []); print("LEFT", sorted({n.rsplit("__",1)[0] for n in names})); open("poc/results/atlassian_tools.txt","w").write("\n".join(names)); r["servers"] = r.get("servers", [])[:3]
    print(json.dumps(r, ensure_ascii=False)); print("TEXT_CHARS", len(text)); print(text[:400])
    open(f"poc/results/jira_disallow_{mode}.json", "w").write(json.dumps({**r, "text_chars": len(text)}, ensure_ascii=False, indent=2))
asyncio.run(main())
