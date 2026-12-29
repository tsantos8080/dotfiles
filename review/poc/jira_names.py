import asyncio, json, sys
sys.path.insert(0, "poc"); sys.argv = ["x", "probe"]
import jira_poc as j
servers = [s.rsplit(":", 1)[0] for s in json.load(open("poc/results/jira_probe.json"))[0]["servers"]]
others = [s for s in servers if s != "claude.ai Atlassian"]
j.VARIANTS.clear()
for name in ["Atlassian", "claude_ai_Atlassian", "claude-ai-atlassian"]:
    j.VARIANTS[f"allow:{name}"] = dict(setting_sources=["user"], settings=json.dumps({"allowedMcpServers": [{"serverName": name}]}))
j.VARIANTS["deny_others"] = dict(setting_sources=["user"], settings=json.dumps({"deniedMcpServers": [{"serverName": s} for s in others]}))
async def main():
    out = []
    for v in j.VARIANTS:
        r = await j.run(v, "Responda só OK."); r.pop("text"); r["servers"] = [s for s in r.get("servers", [])][:6]
        out.append(r); print(json.dumps({k: r.get(k) for k in ("variant","tools","atlassian_tools","servers","wall_s","input_total")}, ensure_ascii=False))
    open("poc/results/jira_names.json", "w").write(json.dumps(out, ensure_ascii=False, indent=2))
asyncio.run(main())
