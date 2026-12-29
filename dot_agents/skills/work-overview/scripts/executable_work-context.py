#!/usr/bin/env python3
"""Índice das sessões do Claude Code para retomar trabalho (work-overview, task-overview).

Só lê ~/.claude/projects. Não grava nada, não guarda cache. Mascara o que parece
credencial. O formato dos transcripts é interno do Claude Code e pode mudar; o
script ignora o que não reconhece.

Subcomandos:
    days        dias com atividade (para escolher o período sem argumento)
    sessions    sessões do período, agrupadas por atividade (chave do Jira, branch ou título)
    transcript  conversa compacta de uma sessão: pedidos, respostas e ferramentas, sem saídas

Exemplos:
    work-context.py days --scope melhorenvio
    work-context.py sessions --since 2026-12-24 --scope melhorenvio
    work-context.py sessions --days 30 --grep PTB-7114 --deep
    work-context.py transcript 8b9cb7bc --tail 60
"""
import argparse
import collections
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

PROJECTS = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")) / "projects"
HOME = str(Path.home())
WEEKDAYS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]

SECRET_ASSIGN = re.compile(
    r"(?i)(api[_-]?key|token|secret|password|passwd|senha|authorization|bearer|cookie)"
    r"([\"'\s:=]+)([^\s\"']{6,})"
)
LONG_OPAQUE = re.compile(r"\b[A-Za-z0-9_\-]{32,}\b")
ISSUE_KEY = re.compile(r"(?<![\w-])([A-Z][A-Z0-9]{1,9})-(\d{1,6})\b")
NOT_ISSUES = {"UTF", "SHA", "ISO", "RFC", "HTTP", "TLS", "SSL", "MD", "AES", "RSA", "WCAG", "ES", "PHP", "PSR", "COVID"}
COMMAND_TAG = re.compile(r"<command-name>\s*(/[^<\s]+)\s*</command-name>")
COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
TRUNK = {"main", "master", "develop", "HEAD", None, ""}
# Linhas grandes que não ajudam a retomar nada; pular antes do json.loads economiza tempo.
SKIP_TYPES = ('"type":"api-request', '"type":"file-history', '"type":"call-started"',
              '"type":"queue-operation"', '"type":"progress"')


def mask(text):
    text = SECRET_ASSIGN.sub(lambda m: m.group(1) + m.group(2) + "***", text)
    return LONG_OPAQUE.sub("***", text)


def clip(text, limit):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def short_path(path):
    return path.replace(HOME, "~", 1) if path else "?"


def parse_ts(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None


def fmt_ts(ts, with_day=True):
    if not ts:
        return "?"
    if with_day:
        return f"{WEEKDAYS[ts.weekday()]} {ts:%d/%m %H:%M}"
    return f"{ts:%H:%M}"


def text_blocks(content):
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        return [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
    return []


def user_prompt(text):
    """Texto digitado pelo usuário, ou o comando de barra com argumentos. None para lembretes do sistema."""
    command = COMMAND_TAG.search(text)
    if command:
        args = COMMAND_ARGS.search(text)
        return f"{command.group(1)} {args.group(1).strip() if args else ''}".strip()
    stripped = text.strip()
    if not stripped or stripped.startswith("<"):
        return None
    return stripped


NOISE = re.compile(r"^(/(clear|exit|resume|compact|model|login|logout|mcp|config|cost|status|help|fast|effort)\b\s*$"
                   r"|resume$|continue$|\[Request interrupted)", re.I)


def is_noise(prompt):
    return bool(NOISE.match(prompt.strip()))


def iter_entries(path):
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if any(marker in line[:80] for marker in SKIP_TYPES):
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict) and not entry.get("isSidechain"):
                yield entry


def summarize(path):
    s = {
        "id": path.stem, "path": path, "cwd": None, "branches": [], "start": None, "end": None,
        "titles": {}, "prompts": [], "last_reply": None, "prs": {}, "artifacts": {},
        "continued_in": None, "compacted": 0, "user_turns": 0, "edits": set(), "events": [],
        "texts": [],  # respostas e parâmetros de ferramentas, para --deep; sem metadados como gitBranch
    }
    for d in iter_entries(path):
        kind = d.get("type")
        s["cwd"] = d.get("cwd") or s["cwd"]
        branch = d.get("gitBranch")
        if branch and (not s["branches"] or s["branches"][-1] != branch):
            s["branches"].append(branch)
        ts = parse_ts(d.get("timestamp"))
        if ts:
            s["start"] = min(s["start"], ts) if s["start"] else ts
            s["end"] = max(s["end"], ts) if s["end"] else ts
        if kind == "custom-title":
            s["titles"]["custom"] = d.get("customTitle")
        elif kind == "agent-name":
            s["titles"]["agent"] = d.get("agentName")
        elif kind == "ai-title":
            s["titles"]["ai"] = d.get("aiTitle")
        elif kind == "pr-link" and d.get("prUrl"):
            s["prs"][d["prUrl"]] = d.get("prNumber")
        elif kind == "frame-link" and d.get("frameUrl"):
            s["artifacts"][d["frameUrl"]] = d.get("title") or ""
        elif kind == "continued-in":
            s["continued_in"] = d.get("continuedInSessionId")
        message = d.get("message")
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if kind == "user" and d.get("isCompactSummary"):
            s["compacted"] += 1
        elif kind == "user" and not d.get("isMeta"):
            for text in text_blocks(content):
                prompt = user_prompt(text)
                if prompt and not is_noise(prompt):
                    s["user_turns"] += 1
                    s["prompts"].append(mask(prompt))
                    s["events"].append({"ts": ts, "prompt": mask(prompt), "branch": branch})
        elif kind == "assistant" and isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    s["texts"].append(json.dumps(block.get("input") or {}, ensure_ascii=False)[:2000])
                if block.get("type") == "text" and block.get("text", "").strip():
                    s["last_reply"] = mask(block["text"])
                    s["texts"].append(block["text"])
                    if s["events"]:
                        s["events"][-1]["reply"] = s["last_reply"]
                        s["events"][-1]["reply_ts"] = ts
                elif block.get("type") == "tool_use" and block.get("name") in {"Edit", "Write", "NotebookEdit"}:
                    file_path = (block.get("input") or {}).get("file_path")
                    if file_path and not file_path.startswith(("/tmp/", "/private/tmp/")):
                        s["edits"].add(short_path(file_path))
                        if s["events"]:
                            s["events"][-1].setdefault("edits", set()).add(short_path(file_path))
    return s


def title(s):
    t = s["titles"]
    return t.get("custom") or t.get("agent") or t.get("ai") or (clip(s["prompts"][0], 70) if s["prompts"] else "(sem título)")


def keys_in(text, weight, upper=True):
    """Chaves no estilo do Jira (ABC-123). Em texto livre não converte para maiúsculas, para não pegar palavras."""
    found = collections.Counter()
    text = (text or "").replace("_", "-")
    for prefix, number in ISSUE_KEY.findall(text.upper() if upper else text):
        if prefix not in NOT_ISSUES:
            found[f"{prefix}-{number}"] += weight
    return found


def segments(s, gap_hours):
    """Divide a sessão em trechos separados por pausas longas: uma sessão aberta por dias muda de assunto."""
    parts = []
    for event in s["events"]:
        if not parts or (event["ts"] and parts[-1][-1]["ts"]
                         and event["ts"] - parts[-1][-1]["ts"] > timedelta(hours=gap_hours)):
            parts.append([])
        parts[-1].append(event)
    result = []
    for index, events in enumerate(parts):
        times = [t for e in events for t in (e["ts"], e.get("reply_ts")) if t]
        result.append({
            "session": s, "index": index, "of": len(parts), "events": events,
            "start": min(times) if times else s["start"], "end": max(times) if times else s["end"],
            "branches": [b for b in dict.fromkeys(e["branch"] for e in events) if b],
            "last_reply": next((e["reply"] for e in reversed(events) if e.get("reply")), None),
            "edits": sorted({f for e in events for f in e.get("edits", ())}),
        })
    return result


def segment_label(seg, previous=None):
    s = seg["session"]
    keys = collections.Counter()
    for e in seg["events"]:
        keys.update(keys_in(e["prompt"], 1, upper=False))
    # Sozinha, a branch não diz o assunto: no repositório principal ela só diz onde o git estava.
    # Mas editar código do repositório nessa branch é trabalhar na tarefa dela.
    root = short_path(s["cwd"] or "") + "/"
    if any(f.startswith(root) and "/.claude/" not in f[len(root) - 1:] for f in seg["edits"]):
        for b in seg["branches"]:
            keys.update(keys_in(b, 2))
    # Um worktree com a chave no caminho foi criado para aquela tarefa.
    keys.update(keys_in(s["cwd"], 2))
    for edited in seg["edits"]:
        keys.update(keys_in(edited, 2))
    # O título descreve a sessão inteira: forte numa sessão de um trecho, fraco quando ela muda de assunto.
    single = seg["of"] == 1
    keys.update(keys_in(s["titles"].get("custom") or s["titles"].get("agent"), 4 if single else 1))
    keys.update(keys_in(s["titles"].get("ai"), 3 if single else 1))
    seg["keys"] = keys
    if keys:
        return keys.most_common(1)[0][0]
    if previous and not previous.startswith("sem chave"):
        seg["inherited"] = True  # mesma conversa, retomada depois da pausa
        return previous
    name = title(s) if seg["of"] == 1 else clip(seg["events"][0]["prompt"], 70)
    return f"sem chave: {s['id'][:8]} {name}"


def select_files(args):
    if args.since:
        since = datetime.fromisoformat(args.since).astimezone()
    else:
        since = datetime.now().astimezone() - timedelta(days=args.days)
    files = []
    for path in PROJECTS.glob("*/*.jsonl"):
        if args.exclude and path.stem.startswith(args.exclude):
            continue
        if datetime.fromtimestamp(path.stat().st_mtime).astimezone() < since:
            continue
        files.append(path)
    return since, files


def in_scope(s, scopes):
    cwd = s["cwd"] or ""
    if cwd.startswith(("/tmp/", "/private/tmp/")) or "/scratchpad" in cwd:
        return False
    return not scopes or any(scope in cwd for scope in scopes)


def load(args):
    since, files = select_files(args)
    sessions = []
    for path in files:
        s = summarize(path)
        if not s["user_turns"] or not in_scope(s, args.scope):
            continue
        if s["end"] and s["end"] < since:
            continue
        if args.grep:
            needle = args.grep.lower()
            haystack = " ".join([title(s), " ".join(s["branches"]), s["cwd"] or "", " ".join(s["prompts"]),
                                 " ".join(s["prs"]), " ".join(s["artifacts"].values())]).lower()
            if needle not in haystack and not (args.deep and any(needle in t.lower() for t in s["texts"])):
                continue
        sessions.append(s)
    sessions.sort(key=lambda s: s["end"] or s["start"])
    return since, sessions


def cmd_days(args):
    since, sessions = load(args)
    if not sessions:
        print(f"Nenhuma sessão no período em {short_path(str(PROJECTS))}.")
        return
    days = collections.OrderedDict()
    for s in sessions:
        stamps = [t for e in s["events"] for t in (e["ts"], e.get("reply_ts")) if t and t >= since]
        for ts in stamps:
            day = days.setdefault(ts.date(), {"first": ts, "last": ts, "ids": set()})
            day["first"], day["last"] = min(day["first"], ts), max(day["last"], ts)
            day["ids"].add(s["id"])
    today = datetime.now().astimezone().date()
    print(f"# Dias com atividade (hoje: {WEEKDAYS[today.weekday()]} {today:%d/%m/%Y})")
    for day in sorted(days):
        info = days[day]
        print(f"{WEEKDAYS[day.weekday()]} {day:%d/%m}  {len(info['ids'])} sessões  {info['first']:%H:%M}–{info['last']:%H:%M}")
    oldest = min(p.stat().st_mtime for p in PROJECTS.glob("*/*.jsonl"))
    print(f"\nTranscript mais antigo ainda guardado: {datetime.fromtimestamp(oldest):%d/%m/%Y} "
          f"(o Claude Code apaga sessões depois de cleanupPeriodDays, 30 dias por padrão).")


def cmd_sessions(args):
    since, sessions = load(args)
    if not sessions:
        print(f"Nenhuma sessão desde {since:%d/%m %H:%M}" + (f" com '{args.grep}'." if args.grep else "."))
        return
    groups = collections.OrderedDict()
    for s in sessions:
        previous = None
        for seg in segments(s, args.gap):
            previous = segment_label(seg, previous)
            if seg["end"] and seg["end"] < since:
                continue
            groups.setdefault(previous, []).append(seg)
    ordered = sorted(groups.items(), key=lambda item: max(x["end"] for x in item[1]), reverse=True)
    mentions = []
    if args.grep:
        # Com --grep, só a atividade que bate aparece inteira; o resto vira uma linha por sessão.
        needle = args.grep.lower()

        def hits(label, items):
            return needle in label.lower() or any(
                needle in " ".join([e["prompt"] for e in x["events"]] + x["edits"] + [title(x["session"])]).lower()
                for x in items)
        mentions = [item for item in ordered if not hits(*item)]
        ordered = [item for item in ordered if hits(*item)]

    total = sum(len(v) for v in groups.values())
    print(f"# {len(sessions)} sessões ({total} trechos) em {len(groups)} atividades desde {fmt_ts(since)}, "
          f"mais recente primeiro. Trecho = parte de uma sessão separada por pausa de mais de {args.gap}h.\n")
    for label, items in ordered:
        start = min(x["start"] for x in items)
        end = max(x["end"] for x in items)
        print(f"## {label}  ({len(items)} trechos, {fmt_ts(start)} → {fmt_ts(end)})")
        places = collections.OrderedDict()
        for x in items:
            places.setdefault(short_path(x["session"]["cwd"]), set()).update(b for b in x["branches"] if b not in TRUNK)
        for place, branches in places.items():
            print(f"  onde: {place}" + (f"  (git em {', '.join(sorted(branches))})" if branches else ""))
        cited = collections.Counter()
        for x in items:
            cited.update(x["keys"])
        cited.pop(label, None)
        if cited:
            print(f"  também cita: {', '.join(f'{k} ({v})' for k, v in cited.most_common(6))}")
        prs = {url: 1 for x in items for url in x["session"]["prs"]}
        if prs:
            print(f"  PRs da sessão: {', '.join(prs)}")
        arts = {url: t for x in items for url, t in x["session"]["artifacts"].items()}
        for url, art_title in list(arts.items())[:4]:
            print(f"  artefato da sessão: {art_title} {url}")
        for x in sorted(items, key=lambda x: x["start"]):
            s = x["session"]
            span = f"{fmt_ts(x['start'])}–{fmt_ts(x['end'], with_day=x['start'].date() != x['end'].date())}"
            part = f" trecho {x['index'] + 1}/{x['of']}" if x["of"] > 1 else ""
            flags = []
            if s["compacted"]:
                flags.append(f"compactada {s['compacted']}x")
            if s["continued_in"]:
                flags.append(f"continuou em {s['continued_in'][:8]}")
            if x.get("inherited"):
                flags.append("sem chave no trecho; herdou a do trecho anterior")
            if x["edits"]:
                shown = ["/".join(Path(f).parts[-2:]) for f in x["edits"][:3]]
                flags.append(f"editou {', '.join(shown)}" + (f" +{len(x['edits']) - 3}" if len(x["edits"]) > 3 else ""))
            print(f"  - {s['id'][:8]}{part} {span} | {len(x['events'])} pedidos | {title(s)}"
                  + (f" | {', '.join(flags)}" if flags else ""))
            prompts = [e["prompt"] for e in x["events"]]
            print(f"      primeiro pedido: {clip(prompts[0], args.chars)}")
            if len(prompts) > 1:
                print(f"      último pedido: {clip(prompts[-1], args.chars)}")
            if x["last_reply"]:
                print(f"      última resposta: {clip(x['last_reply'], args.chars * 2)}")
        print()
    if mentions:
        print(f"# Outras sessões que citam '{args.grep}' só no meio da conversa (abra com transcript se precisar)")
        seen = set()
        for label, items in mentions:
            for x in items:
                s = x["session"]
                if s["id"] not in seen:
                    seen.add(s["id"])
                    print(f"  - {s['id'][:8]} {fmt_ts(s['start'])} → {fmt_ts(s['end'])} | {title(s)} | agrupada em: {label}")


def find_session(prefix):
    matches = [p for p in PROJECTS.glob("*/*.jsonl") if p.stem.startswith(prefix)]
    if not matches:
        sys.exit(f"Nenhuma sessão começa com '{prefix}'.")
    if len(matches) > 1:
        sys.exit("Prefixo ambíguo: " + ", ".join(p.stem for p in matches))
    return matches[0]


def tool_line(block):
    name = block.get("name", "?")
    args = block.get("input") or {}
    detail = (args.get("description") or args.get("file_path") or args.get("pattern") or args.get("skill")
              or args.get("query") or args.get("url") or args.get("subject") or "")
    if name.startswith("mcp__"):
        name = name.split("__", 2)[-1]
        detail = detail or ", ".join(f"{k}={clip(str(v), 40)}" for k, v in list(args.items())[:2])
    return f"{name}: {clip(short_path(mask(str(detail))), 120)}" if detail else name


def cmd_transcript(args):
    path = find_session(args.session)
    s = summarize(path)
    events = []
    pending_tools = []

    def flush_tools(ts):
        if pending_tools:
            counts = collections.Counter(pending_tools)
            listed = "; ".join(f"{k} (x{v})" if v > 1 else k for k, v in counts.items())
            events.append((ts, "ferramentas", clip(listed, 600)))
            pending_tools.clear()

    last_ts = None
    for d in iter_entries(path):
        ts = parse_ts(d.get("timestamp")) or last_ts
        last_ts = ts
        message = d.get("message")
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if d.get("type") == "user" and d.get("isCompactSummary"):
            flush_tools(ts)
            text = " ".join(text_blocks(content))
            events.append((ts, "resumo da compactação", clip(mask(text), args.chars * 4)))
        elif d.get("type") == "user" and not d.get("isMeta"):
            for text in text_blocks(content):
                prompt = user_prompt(text)
                if prompt and not is_noise(prompt):
                    flush_tools(ts)
                    events.append((ts, "usuário", clip(mask(prompt), args.chars * 2)))
        elif d.get("type") == "assistant" and isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and block.get("text", "").strip():
                    flush_tools(ts)
                    events.append((ts, "agente", clip(mask(block["text"]), args.chars)))
                elif block.get("type") == "tool_use":
                    pending_tools.append(tool_line(block))
    flush_tools(last_ts)

    print(f"# {title(s)}")
    print(f"sessão {s['id']} | {short_path(s['cwd'])} | branch {' → '.join(s['branches']) or '-'}")
    print(f"{fmt_ts(s['start'])} → {fmt_ts(s['end'])} | {s['user_turns']} pedidos"
          + (f" | compactada {s['compacted']}x" if s["compacted"] else ""))
    if s["prs"]:
        print(f"PRs: {', '.join(s['prs'])}")
    for url, art_title in s["artifacts"].items():
        print(f"artefato: {art_title} {url}")
    if s["edits"]:
        print(f"arquivos editados: {', '.join(sorted(s['edits']))}")
    if s["continued_in"]:
        print(f"continuou na sessão {s['continued_in']}")
    selected = events[-args.tail:] if args.tail else events
    if len(selected) < len(events):
        print(f"(mostrando os últimos {len(selected)} de {len(events)} eventos; use --tail 0 para todos)")
    print()
    previous_day = None
    for ts, who, text in selected:
        day = ts.date() if ts else None
        stamp = fmt_ts(ts) if day != previous_day else fmt_ts(ts, with_day=False)
        previous_day = day
        print(f"[{stamp}] {who}: {text}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("days", "sessions"):
        p = sub.add_parser(name)
        p.add_argument("--days", type=int, default=21 if name == "days" else 7, help="janela em dias, se não houver --since")
        p.add_argument("--since", help="data/hora ISO local, ex. 2026-12-24 ou 2026-12-24T18:00")
        p.add_argument("--scope", action="append", default=[], help="trecho do caminho do projeto; repetível")
        p.add_argument("--exclude", help="prefixo do id da sessão a ignorar (a sessão atual)")
        p.add_argument("--grep", help="só sessões que citam este texto (título, branch, pedidos, PRs)")
        p.add_argument("--deep", action="store_true", help="com --grep, procura também no transcript inteiro")
        p.add_argument("--chars", type=int, default=160, help="tamanho máximo de cada pedido mostrado")
        p.add_argument("--gap", type=float, default=2, help="pausa, em horas, que divide uma sessão em trechos")
    p = sub.add_parser("transcript")
    p.add_argument("session", help="id da sessão ou prefixo (8 caracteres bastam)")
    p.add_argument("--tail", type=int, default=80, help="últimos N eventos; 0 para todos")
    p.add_argument("--chars", type=int, default=500, help="tamanho máximo de cada resposta do agente")
    args = parser.parse_args()
    if not PROJECTS.is_dir():
        sys.exit(f"Sem transcripts do Claude Code em {PROJECTS}.")
    {"days": cmd_days, "sessions": cmd_sessions, "transcript": cmd_transcript}[args.command](args)


if __name__ == "__main__":
    main()
