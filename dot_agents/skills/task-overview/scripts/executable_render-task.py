#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = ["rich"]
# ///
"""Renderiza o relatório do /task-overview no terminal.

Lê o JSON montado pela skill, imprime o relatório e grava a mesma saída em
--out, para o usuário ver com `! cat <arquivo>`. Usa o Rich quando está
instalado; sem ele, cai num texto simples com a mesma ordem.

Uso:
  uv run -q --script render-task.py dados.json --out relatorio.ansi [--timeline]
  python3 render-task.py dados.json --out relatorio.txt                # sem Rich

Formato do JSON (campos opcionais entre colchetes; seção ausente ou vazia some):
  {
    "key": "PTB-7114", "title": "...",
    ["status": [{"text": "Em andamento", "tone": "progress"}]],
    ["last_activity": "23/12 08:53"],
    "resume": {"action": "...", "why": "..."},
    ["decision": {"question": "...",
                  "options": [{"label": "A", "title": "...", ["pro": "..."], ["con": "..."], ["doubt": "..."]}]}],
    ["context": [{"label": "Problema", "text": "..."}]],
    ["problem": {"title": "...", ["intro": "..."],
                 ["table": {"columns": ["Passo", "Carteira", "Sacável"],
                            "rows": [{"cells": ["...", "...", "..."], ["kind": "expected" | "wrong"]}]}],
                 ["notes": [{"label": "Risco", "text": "..."}]]}],
    ["changes": {"since": "23/12", "items": [{"when": "28/12", "text": "...", ["tone": "ok"]}]}],
    ["decisions": [{"title": "...", ["why": "..."]}]],
    ["pending": [{"text": "...", ["after": "depois de ..."]}]],
    ["next": ["Combinar com o João ...", "Ver as evidências"]],
    ["timeline": [{"when": "09/12", "text": "..."}]],
    ["refs": [{"label": "Branches", "text": "..."}]],
    ["links": {"PTB-7114": "https://...", "#12329": "https://..."}]
  }

Tons: progress, ok, warn, bad, sec. A linha do tempo só aparece com
--timeline; sem a opção, o rodapé avisa que ela existe. Links (OSC 8): todo
trecho igual a uma chave de `links` vira link sublinhado, sem mostrar a URL.
"""

import argparse
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import signal
import sys
import tempfile
import textwrap

C = {
    "progress": "#5fafff",
    "info": "#5fafff",
    "ok": "#5fd787",
    "warn": "#ffaf5f",
    "bad": "#ff5f5f",
    "sec": "#b8b8b8",
    "label": "#9e9e9e",
    "key": "bold #d7afff",
}
CHANGE_MARK = "◇"


def load(path):
    with open(path, encoding="utf-8") if path != "-" else sys.stdin as fh:
        data = json.load(fh)
    missing = [f for f in ("key", "title", "resume") if f not in data]
    missing += [f"resume.{f}" for f in ("action", "why") if f not in data.get("resume", {})]
    if missing:
        sys.exit(f"render-task: faltam campos no JSON: {', '.join(missing)}")
    return data


# --- Rich -------------------------------------------------------------------


def render_rich(data, width, timeline, out):
    from rich import box
    from rich.console import Console, Group
    from rich.padding import Padding
    from rich.panel import Panel
    from rich.style import Style
    from rich.table import Table
    from rich.text import Text

    con = Console(file=out, force_terminal=True, color_system="truecolor", width=width)
    wide = width >= 90
    links = data.get("links", {})
    pattern = re.compile(
        "|".join(r"(?<![\w#/])" + re.escape(k) + r"(?!\w)" for k in sorted(links, key=len, reverse=True))
    ) if links else None

    def lk(text):
        if pattern:
            for m in pattern.finditer(text.plain):
                text.stylize(Style(link=links[m.group()], underline=True), m.start(), m.end())
        return text

    def T(*parts):
        return lk(Text.assemble(*parts))

    def grid(*widths):
        t = Table.grid(padding=(0, 1))
        for w in widths:
            t.add_column(width=w, no_wrap=True) if w else t.add_column(ratio=1, overflow="fold")
        return t

    def label_grid(rows, style=None):
        lw = max(len(r["label"]) for r in rows)
        g = grid(lw, None)
        for r in rows:
            g.add_row(Text(r["label"], style=C["label"]), T((r["text"], style or "")))
        return g

    def section(title, body, note=None):
        con.print()
        head = Text(f" {title}", style="bold")
        if note:
            head.append(f"  {note}", style=C["label"])
        con.print(lk(head))
        con.print(Padding(body, (0, 0, 0, 1)))

    def panel(body, title, color):
        return Panel(body, title=f"[bold]{title}[/]", title_align="left", border_style=color,
                     box=box.ROUNDED, padding=(0, 1))

    # 1. Cabeçalho e status
    con.print(T(("Task Overview  ", "bold"), (data["key"], C["key"]), (f"  {data['title']}", C["sec"])))
    status = []
    for s in data.get("status", []):
        color = C.get(s.get("tone"), C["sec"])
        status += [("● ", color), (s["text"], color), "   "]
    if data.get("last_activity"):
        status.append((f"última atividade {data['last_activity']}", C["sec"]))
    if status:
        con.print(T(*status))
    con.print()

    # 2. Retomar daqui
    g = grid(7, None)
    g.add_row(Text("Ação", style=C["label"]), T((data["resume"]["action"], "bold")))
    g.add_row(Text("Por quê", style=C["label"]), T(data["resume"]["why"]))
    con.print(panel(g, "Retomar daqui", C["info"]))

    # 3. Decisão em aberto
    dec = data.get("decision")
    if dec and dec.get("options"):
        def option(o):
            body = T((o["title"], "bold"))
            for mark, color, field in (("+ ", "ok", "pro"), ("− ", "bad", "con"), ("? ", "warn", "doubt")):
                if o.get(field):
                    body.append("\n" + mark, style=C[color])
                    body.append(o[field], style=C["sec"])
            row = grid(len(o["label"]), None)
            row.add_row(Text(o["label"], style=C["key"]), lk(body))
            return row

        opts = [option(o) for o in dec["options"]]
        if wide and len(opts) in (2, 3):
            body = Table.grid(padding=(0, 3), expand=True)
            for _ in opts:
                body.add_column(ratio=1)
            body.add_row(*opts)
        else:
            body = Group(*opts)
        section("Decisão em aberto", body, dec.get("question"))

    # 4. Contexto essencial
    if data.get("context"):
        section("Contexto", label_grid(data["context"]))

    # 5. Problema técnico
    prob = data.get("problem")
    if prob:
        parts = []
        if prob.get("intro"):
            parts.append(T(prob["intro"]))
        tab = prob.get("table")
        if tab and tab.get("rows"):
            ex = Table(box=box.SIMPLE_HEAD, padding=(0, 1), show_edge=False, header_style=C["label"], expand=True)
            for i, col in enumerate(tab["columns"]):
                if i == 0:
                    ex.add_column(col, ratio=1, overflow="fold")
                else:
                    ex.add_column(col, justify="right", no_wrap=True)
            for r in tab["rows"]:
                kind = r.get("kind")
                style = {"expected": f"bold {C['ok']}", "wrong": f"bold {C['bad']}"}.get(kind, "")
                mark = {"expected": "✓ ", "wrong": "✗ "}.get(kind, "")
                cells = [T((c, style if j in (0, len(r["cells"]) - 1) else "")) for j, c in enumerate(r["cells"])]
                if mark and r["cells"][-1]:
                    cells[-1] = T((mark + r["cells"][-1], style))
                ex.add_row(*cells)
            parts.append(ex)
        for n in prob.get("notes", []):
            parts.append(T((f"{n['label']}: ", "bold"), (n["text"], C["sec"])))
        con.print()
        con.print(panel(Group(*parts), prob.get("title", "Problema técnico"), C["warn"]))

    # 6. O que mudou
    ch = data.get("changes")
    if ch and ch.get("items"):
        ww = max(len(i.get("when", "")) for i in ch["items"])
        g = grid(1, max(ww, 1), None)
        for i in ch["items"]:
            g.add_row(Text(CHANGE_MARK, style=C.get(i.get("tone"), C["label"])),
                      Text(i.get("when", ""), style=C["label"]), T(i["text"]))
        section(f"Mudou desde {ch['since']}" if ch.get("since") else "O que mudou", g)

    # 7. Decisões anteriores
    if data.get("decisions"):
        g = grid(1, None)
        for d in data["decisions"]:
            g.add_row(Text("✓", style=C["ok"]), T(d["title"], (f" — {d['why']}" if d.get("why") else "", C["sec"])))
        section("Decisões anteriores", g)

    # 8. Pendências
    if data.get("pending"):
        has_after = any(p.get("after") for p in data["pending"])
        g = grid(len(str(len(data["pending"]))), None)
        if has_after:
            g.add_column(width=26 if wide else 18, overflow="fold")
        for n, p in enumerate(data["pending"], 1):
            row = [Text(str(n), style=C["label"]), T(p["text"])]
            if has_after:
                row.append(Text("↳ " + p["after"] if p.get("after") else "", style=C["label"]))
            g.add_row(*row)
        section("Pendências", g)

    if timeline and data.get("timeline"):
        g = grid(max(len(t["when"]) for t in data["timeline"]), None)
        for t in data["timeline"]:
            g.add_row(Text(t["when"], style=C["label"]), T((t["text"], C["sec"])))
        section("Linha do tempo", g)

    # Como continuar
    if data.get("next"):
        g = grid(len(str(len(data["next"]))), None)
        for n, o in enumerate(data["next"], 1):
            g.add_row(Text(str(n), style=C["key"]), T((o, "bold" if n == 1 else "")))
        section("Como continuar", g, "responda com o número")

    # 9. Referências e limitações
    refs = list(data.get("refs", []))
    if data.get("timeline") and not timeline:
        refs.append({"label": "Mais", "text": "linha do tempo: é só pedir"})
    if refs:
        con.print()
        con.print(Padding(label_grid(refs, C["sec"]), (0, 0, 0, 1)))


# --- Texto simples (sem Rich) ----------------------------------------------


def render_plain(data, width, timeline, out):
    def put(s=""):
        out.write(s + "\n")

    def hang(prefix, text, indent):
        put(textwrap.fill(text, width, initial_indent=prefix, subsequent_indent=" " * indent))

    def title(t):
        put()
        put(t.upper())

    hang("", f"Task Overview · {data['key']} — {data['title']}", 2)
    head = [s["text"] for s in data.get("status", [])]
    if data.get("last_activity"):
        head.append(f"última atividade {data['last_activity']}")
    if head:
        hang("", " · ".join(head), 0)

    title("Retomar daqui")
    hang("  Ação     ", data["resume"]["action"], 11)
    hang("  Por quê  ", data["resume"]["why"], 11)

    dec = data.get("decision")
    if dec and dec.get("options"):
        title("Decisão em aberto")
        if dec.get("question"):
            hang("  ", dec["question"], 2)
        for o in dec["options"]:
            hang(f"  {o['label']} ", o["title"], 4)
            for mark, field in (("+", "pro"), ("-", "con"), ("?", "doubt")):
                if o.get(field):
                    hang(f"    {mark} ", o[field], 6)

    for name, rows in (("Contexto", data.get("context")),):
        if rows:
            title(name)
            lw = max(len(r["label"]) for r in rows)
            for r in rows:
                hang(f"  {r['label']:<{lw}}  ", r["text"], lw + 4)

    prob = data.get("problem")
    if prob:
        title(prob.get("title", "Problema técnico"))
        if prob.get("intro"):
            hang("  ", prob["intro"], 2)
        tab = prob.get("table")
        if tab and tab.get("rows"):
            rows = [tab["columns"]] + [r["cells"] for r in tab["rows"]]
            ws = [max(len(r[i]) for r in rows) for i in range(len(tab["columns"]))]
            for k, r in enumerate(rows):
                kind = tab["rows"][k - 1].get("kind") if k else None
                mark = {"expected": "OK ", "wrong": "X  "}.get(kind, "   ")
                put("  " + mark + "  ".join(c.ljust(ws[0]) if i == 0 else c.rjust(ws[i]) for i, c in enumerate(r)))
        for n in prob.get("notes", []):
            hang(f"  {n['label']}: ", n["text"], 4)

    ch = data.get("changes")
    if ch and ch.get("items"):
        title(f"Mudou desde {ch['since']}" if ch.get("since") else "O que mudou")
        for i in ch["items"]:
            hang(f"  {CHANGE_MARK} {i.get('when', ''):<5} ", i["text"], 10)

    if data.get("decisions"):
        title("Decisões anteriores")
        for d in data["decisions"]:
            hang("  ✓ ", d["title"] + (f" — {d['why']}" if d.get("why") else ""), 4)

    if data.get("pending"):
        title("Pendências")
        for n, p in enumerate(data["pending"], 1):
            hang(f"  {n} ", p["text"] + (f" (↳ {p['after']})" if p.get("after") else ""), 4)

    if timeline and data.get("timeline"):
        title("Linha do tempo")
        for t in data["timeline"]:
            hang(f"  {t['when']:<5} ", t["text"], 8)

    if data.get("next"):
        title("Como continuar (responda com o número)")
        for n, o in enumerate(data["next"], 1):
            hang(f"  {n} ", o, 4)

    refs = list(data.get("refs", []))
    if data.get("timeline") and not timeline:
        refs.append({"label": "Mais", "text": "linha do tempo: é só pedir"})
    if refs:
        put()
        lw = max(len(r["label"]) for r in refs)
        for r in refs:
            hang(f"{r['label']:<{lw}}  ", r["text"], lw + 2)


STATE = os.path.expanduser("~/.local/state/task-overview/last.json")
TITLE = "Task Overview"
MIN_WIDTH, DEFAULT_WIDTH, MAX_WIDTH = 60, 100, 120

POPUP_SIZE = ("-w", "95%", "-h", "95%")
UV_FALLBACK = os.path.expanduser("~/.local/share/mise/shims/uv")


def render(data, width, plain=False, timeline=False):
    buf = io.StringIO()
    try:
        if plain:
            raise ImportError
        render_rich(data, width, timeline, buf)
    except ImportError:
        render_plain(data, width, timeline, buf)
    return buf.getvalue()


def save_state(data):
    """Guarda o último relatório fora do git, só para este usuário (pasta 700, arquivo 600)."""
    folder = os.path.dirname(STATE)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    os.chmod(folder, 0o700)
    tmp = STATE + ".tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, STATE)


def rich_command(*args):
    """Comando que roda este script com o Rich (pelo uv); sem uv, o texto simples."""
    script = os.path.abspath(__file__)
    uv = shutil.which("uv") or (UV_FALLBACK if os.access(UV_FALLBACK, os.X_OK) else None)
    base = [uv, "run", "-q", "--script", script] if uv else [sys.executable, script]
    return shlex.join(base + list(args))


def open_popup(*args):
    """Abre o relatório guardado num popup do tmux. Devolve None se abriu, ou o motivo da falha."""
    if not os.environ.get("TMUX") or not shutil.which("tmux"):
        return "fora do tmux"
    try:
        proc = subprocess.Popen(["tmux", "display-popup", "-E", *POPUP_SIZE, rich_command("--pager", *args)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
    except OSError as exc:
        return str(exc)
    try:
        code = proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        return None  # o popup está aberto, esperando o usuário fechar
    if code != 0:
        return proc.stderr.read().decode(errors="replace").strip() or f"tmux saiu com {code}"
    return None


def notify(message):
    if os.environ.get("TMUX") and shutil.which("tmux"):
        subprocess.run(["tmux", "display-message", message], check=False)
    print(message, file=sys.stderr)


OPEN_LINK_EXIT = 79  # código de saída do less quando a tecla "o" é apertada


def report_links(data):
    """Links do relatório, na ordem do JSON: (texto, URL)."""
    links = list((data.get("links") or {}).items())
    seen = {url for _, url in links}
    for section in ("actions", "attention", "waiting"):
        for item in data.get(section) or []:
            url = item.get("url")
            if url and url not in seen:
                seen.add(url)
                links.append((item.get("key", url), url))
    return links


def pick_and_open_link(links):
    """Escolhe um link (fzf, ou número sem fzf) e abre no navegador."""
    def where(url):
        return re.sub(r"^\w+://", "", url)[:70]

    fzf = shutil.which("fzf")
    if fzf:
        lines = "\n".join(f"{text}\t{where(url)}\t{url}" for text, url in links)
        proc = subprocess.run([fzf, "--reverse", "--no-info", "--prompt", "abrir link> ", "--cycle",
                               "--delimiter", "\t", "--with-nth", "1,2", "--tabstop", "14"],
                              input=lines.encode(), stdout=subprocess.PIPE)
        if proc.returncode != 0 or not proc.stdout.strip():
            return
        url = proc.stdout.decode().rstrip("\n").split("\t")[-1]
    else:
        for i, (text, url) in enumerate(links, 1):
            print(f"{i:>2}  {text}  {where(url)}")
        choice = input("Número do link (Enter volta): ").strip()
        if not choice.isdigit() or not 1 <= int(choice) <= len(links):
            return
        url = links[int(choice) - 1][1]
    subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)



def pager(timeline=False):
    """Roda dentro do popup: renderiza na largura do popup e abre no less.

    q fecha; o mostra os links do relatório e abre o escolhido no navegador.
    Se a janela muda de tamanho, fecha o less e renderiza de novo na largura nova.
    """
    keys = None
    try:
        data = load(STATE)
        if not shutil.which("less"):
            sys.stdout.write(render(data, DEFAULT_WIDTH, timeline=timeline))
            input("Enter fecha.")
            return
        links = report_links(data) if shutil.which("xdg-open") else []
        prompt = f"-Ps{TITLE}  ·  [o] links  ·  [q] close" if links else f"-Ps{TITLE}  ·  [q] close"
        cmd = ["less", "-R", "-+F", prompt]
        if links:
            fd, keys = tempfile.mkstemp(prefix="overview-lesskey-")
            with os.fdopen(fd, "w") as fh:
                fh.write(f"#command\no quit {chr(OPEN_LINK_EXIT)}\n")
            cmd.append(f"--lesskey-src={keys}")
        resized = []

        def on_resize(signum, frame):
            resized.append(True)
            if less.poll() is None:
                less.terminate()

        signal.signal(signal.SIGWINCH, on_resize)
        while True:
            try:
                cols = os.get_terminal_size(sys.stdout.fileno()).columns
            except OSError:
                cols = DEFAULT_WIDTH
            text = render(data, max(MIN_WIDTH, min(cols, MAX_WIDTH)), timeline=timeline)
            resized.clear()
            less = subprocess.Popen(cmd, stdin=subprocess.PIPE, env={**os.environ, "LESSCHARSET": "utf-8"})
            try:
                less.stdin.write(text.encode())
                less.stdin.close()
            except BrokenPipeError:
                pass
            less.wait()
            if resized:
                continue
            if links and less.returncode == OPEN_LINK_EXIT:
                pick_and_open_link(links)
                continue
            return
    except KeyboardInterrupt:
        return
    except BaseException as exc:  # mantém o erro visível em vez de o popup sumir
        print(f"Falha ao mostrar o relatório: {exc}")
        input("Enter fecha.")
    finally:
        if keys:
            os.unlink(keys)


def main():
    p = argparse.ArgumentParser(description="Renderiza o relatório do /task-overview.")
    p.add_argument("data", nargs="?", help="arquivo JSON, ou - para ler da entrada padrão")
    p.add_argument("--out", help="grava também neste arquivo, para ver com `! cat`")
    p.add_argument("--width", type=int, default=int(os.environ.get("TASK_OVERVIEW_WIDTH") or DEFAULT_WIDTH),
                   help=f"largura em colunas, de {MIN_WIDTH} a {MAX_WIDTH} (padrão {DEFAULT_WIDTH} ou $TASK_OVERVIEW_WIDTH)")
    p.add_argument("--plain", action="store_true", help="força o texto simples, sem Rich")
    p.add_argument("--show", action="store_true",
                   help="guarda o relatório e abre num popup do tmux; sem tmux, imprime como sempre")
    p.add_argument("--reopen", action="store_true", help="reabre o último relatório guardado, sem nova análise")
    p.add_argument("--pager", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--timeline", action="store_true", help="mostra a linha do tempo")
    args = p.parse_args()
    extra = ("--timeline",) if args.timeline else ()

    if args.pager:
        return pager(args.timeline)
    if args.reopen:
        if not os.path.exists(STATE):
            notify("task-overview: nenhum relatório guardado ainda")
            sys.exit(1)
        error = open_popup(*extra)
        if error:
            notify(f"task-overview: o popup não abriu ({error})")
            sys.exit(1)
        return
    if not args.data:
        p.error("informe o arquivo JSON (ou use --reopen)")

    data = load(args.data)
    if args.show:
        save_state(data)
        error = open_popup(*extra)
        if not error:
            print(f"popup: aberto · reabrir: prefix + T · guardado em {STATE}")
            return
        print(f"popup: não abriu ({error}); saída convencional abaixo", file=sys.stderr)

    text = render(data, max(MIN_WIDTH, min(args.width, MAX_WIDTH)), args.plain, timeline=args.timeline)
    sys.stdout.write(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)


if __name__ == "__main__":
    main()
