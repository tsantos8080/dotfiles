#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = ["rich"]
# ///
"""Renderiza o relatório do /work-overview no terminal.

Lê o JSON montado pela skill, imprime o relatório e grava a mesma saída em
--out, para o usuário ver com `! cat <arquivo>`. Usa o Rich quando está
instalado (cores e painéis); sem ele, cai num texto simples com a mesma ordem.

Uso:
  uv run -q --script render-overview.py dados.json --out relatorio.ansi
  python3 render-overview.py dados.json --out relatorio.txt   # sem Rich

Formato do JSON (campos opcionais entre colchetes):
  {
    "date": "ter 29/12",
    ["period": "Desde seg 28/12"],
    ["kpis": [{"n": 3, "label": "em andamento", "tone": "progress", ["keep": true]}]],
    "top": {"key": "PTB-7114", ["title": "..."], "action": "...", "why": "...",
            "command": "/task-overview PTB-7114"},
    ["actions": [{"key": "PTB-7027", "action": "...", ["why": "..."]}]],
    ["attention": [{"key": "Bugsnag", "msg": "...", ["kind": "security" | "ops"]}]],
    ["waiting": [{"key": "ADR", "msg": "..."}]],
    ["footer": ["..."]],
    ["links": {"PTB-7114": "https://...", "#12329": "https://..."}]
  }

Links (OSC 8): `links` liga um texto exato a uma URL. Todo trecho igual a uma
chave de `links` vira link, inclusive o `key` dos itens; o texto mostrado não
muda. Um item pode ter "url" próprio, que vale só para o seu `key` (use quando
dois itens têm o mesmo `key` com destinos diferentes). Terminais sem suporte
ignoram o link e mostram só o texto; o texto simples não tem links. Links
aparecem sublinhados.

Alertas: "kind": "security" (vazamento de dado, credencial, acesso indevido)
sai em vermelho com ◆ e vem primeiro; "ops" (o padrão: job travado, dado
inconsistente) sai em laranja com ●.

Tons dos indicadores: progress, ready, review, blocked, done, news.
Indicador com n = 0 some, a não ser que tenha "keep": true.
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

TONES = {
    "progress": "#5fafff",  # em andamento
    "ready": "#5fd7d7",  # pronta para merge ou deploy
    "review": "#d7afff",  # aguardando revisão
    "blocked": "#ff5f5f",  # bloqueada
    "done": "#5fd787",  # concluída
    "news": "#ffaf5f",  # com novidades
}
C = {
    "info": "#5fafff",
    "warn": "#ffaf5f",
    "bad": "#ff5f5f",
    "sec": "#b8b8b8",
    "label": "#9e9e9e",
    "key": "bold #d7afff",
}
KEY_W = 8
ALERT = {"security": ("◆", "bad"), "ops": ("●", "warn")}


def alerts(data):
    items = data.get("attention", [])
    return sorted(items, key=lambda a: a.get("kind") != "security")


def load(path):
    with open(path, encoding="utf-8") if path != "-" else sys.stdin as fh:
        data = json.load(fh)
    missing = [f for f in ("date", "top") if f not in data]
    missing += [f"top.{f}" for f in ("key", "action", "why", "command") if f not in data.get("top", {})]
    if missing:
        sys.exit(f"render-overview: faltam campos no JSON: {', '.join(missing)}")
    data["kpis"] = [k for k in data.get("kpis", []) if k.get("n") or k.get("keep")]
    return data


def key_width(data):
    keys = [data["top"]["key"]] + [i["key"] for s in ("actions", "attention", "waiting") for i in data.get(s, [])]
    return max([KEY_W] + [len(k) for k in keys])


# --- Rich -------------------------------------------------------------------


def render_rich(data, width, out):
    from rich import box
    from rich.console import Console
    from rich.panel import Panel
    from rich.style import Style
    from rich.table import Table
    from rich.text import Text

    console = Console(file=out, force_terminal=True, color_system="truecolor", width=width)
    kw = key_width(data)
    links = data.get("links", {})
    pattern = re.compile(
        "|".join(r"(?<![\w#/])" + re.escape(k) + r"(?![\w])" for k in sorted(links, key=len, reverse=True))
    ) if links else None

    def lk(text):
        if pattern:
            for m in pattern.finditer(text.plain):
                text.stylize(Style(link=links[m.group()], underline=True), m.start(), m.end())
        return text

    def key(item, style):
        t = Text(item["key"], style=style)
        url = item.get("url") or links.get(item["key"])
        if url:
            t.stylize(Style(link=url, underline=True))
        return t

    def grid(*widths):
        t = Table.grid(padding=(0, 1))
        for w in widths:
            t.add_column(width=w, no_wrap=True) if w else t.add_column(ratio=1, overflow="fold")
        return t

    def panel(body, title, color):
        return Panel(body, title=f"[bold]{title}[/]", title_align="left",
                     border_style=color, box=box.ROUNDED, padding=(0, 1))

    def section(title):
        console.print(Text(f" {title}", style="bold"))

    console.print(Text.assemble(("Work Overview", "bold"), (f"  {data['date']}", C["sec"])))
    if data.get("period"):
        console.print(Text(data["period"], style=C["sec"]))
    if data["kpis"]:
        console.print(Text("  ").join(
            Text.assemble((f"{k['n']} ", f"bold {TONES.get(k.get('tone'), C['sec'])}"),
                          (k["label"], TONES.get(k.get("tone"), C["sec"])))
            for k in data["kpis"]))
    console.print()

    top = data["top"]
    g = grid(max(kw, 7), None)
    g.add_row(key(top, C["key"]), lk(Text(top.get("title", ""), style=C["sec"])))
    g.add_row(Text("Ação", style=C["label"]), lk(Text(top["action"], style="bold")))
    g.add_row(Text("Por quê", style=C["label"]), lk(Text(top["why"])))
    g.add_row(Text("Ver", style=C["label"]), Text(top["command"], style=f"bold {C['info']}"))
    console.print(panel(g, "Retomar primeiro", C["info"]))

    if data.get("actions"):
        section("Próximas ações")
        g = grid(2, kw, None)
        for i, a in enumerate(data["actions"], 2):
            body = Text()
            body.append(a["action"], style="bold")
            if a.get("why"):
                body.append("\n" + a["why"], style=C["sec"])
            g.add_row(Text(str(i), style=C["label"], justify="right"), key(a, C["key"]), lk(body))
        console.print(g)
        console.print()

    if data.get("attention"):
        g = grid(1, kw, None)
        for a in alerts(data):
            glyph, tone = ALERT.get(a.get("kind"), ALERT["ops"])
            g.add_row(Text(glyph, style=C[tone]),
                      key(a, f"bold {C[tone]}" if tone == "bad" else "bold"), lk(Text(a["msg"])))
        console.print(panel(g, "Atenção", C["warn"]))

    if data.get("waiting"):
        section("Aguardando terceiros")
        g = grid(2, kw, None)
        for w in data["waiting"]:
            g.add_row(Text(""), key(w, "bold"), lk(Text(w["msg"], style=C["sec"])))
        console.print(g)
        console.print()

    for line in data.get("footer", []):
        console.print(lk(Text(line, style=f"italic {C['sec']}")))


# --- Texto simples (sem Rich) ----------------------------------------------


def render_plain(data, width, out):
    kw = key_width(data)

    def put(s=""):
        out.write(s + "\n")

    def hang(prefix, text, indent):
        put(textwrap.fill(text, width, initial_indent=prefix, subsequent_indent=" " * indent))

    put(f"Work Overview · {data['date']}")
    head = [data["period"]] if data.get("period") else []
    head += [f"{k['n']} {k['label']}" for k in data["kpis"]]
    if head:
        hang("", " · ".join(head), 0)
    put()

    top = data["top"]
    hang("", f"RETOMAR PRIMEIRO  {top['key']}" + (f" — {top['title']}" if top.get("title") else ""), 18)
    for label, value in (("Ação", top["action"]), ("Por quê", top["why"]), ("Ver", top["command"])):
        hang(f"  {label:<8} ", value, 11)
    put()

    if data.get("actions"):
        put("PRÓXIMAS AÇÕES")
        ind = 4 + kw + 1
        for i, a in enumerate(data["actions"], 2):
            hang(f" {i:>2} {a['key']:<{kw}} ", a["action"], ind)
            if a.get("why"):
                hang(" " * ind, a["why"], ind)
        put()

    for title, items in (("ATENÇÃO", alerts(data)), ("AGUARDANDO TERCEIROS", data.get("waiting"))):
        if items:
            put(title)
            for a in items:
                mark = ALERT.get(a.get("kind"), ALERT["ops"])[0] if title == "ATENÇÃO" else " "
                hang(f"  {mark} {a['key']:<{kw}} ", a["msg"], 5 + kw)
            put()

    for line in data.get("footer", []):
        hang("", line, 0)


STATE = os.path.expanduser("~/.local/state/work-overview/last.json")
TITLE = "Work Overview"
MIN_WIDTH, DEFAULT_WIDTH, MAX_WIDTH = 60, 80, 100

POPUP_SIZE = ("-w", "95%", "-h", "95%")
UV_FALLBACK = os.path.expanduser("~/.local/share/mise/shims/uv")


def render(data, width, plain=False):
    buf = io.StringIO()
    try:
        if plain:
            raise ImportError
        render_rich(data, width, buf)
    except ImportError:
        render_plain(data, width, buf)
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



def pager():
    """Roda dentro do popup: renderiza na largura do popup e abre no less.

    q fecha; o mostra os links do relatório e abre o escolhido no navegador.
    Se a janela muda de tamanho, fecha o less e renderiza de novo na largura nova.
    """
    keys = None
    try:
        data = load(STATE)
        if not shutil.which("less"):
            sys.stdout.write(render(data, DEFAULT_WIDTH))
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
            text = render(data, max(MIN_WIDTH, min(cols, MAX_WIDTH)))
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
    p = argparse.ArgumentParser(description="Renderiza o relatório do /work-overview.")
    p.add_argument("data", nargs="?", help="arquivo JSON, ou - para ler da entrada padrão")
    p.add_argument("--out", help="grava também neste arquivo, para ver com `! cat`")
    p.add_argument("--width", type=int, default=int(os.environ.get("WORK_OVERVIEW_WIDTH") or DEFAULT_WIDTH),
                   help=f"largura em colunas, de {MIN_WIDTH} a {MAX_WIDTH} (padrão {DEFAULT_WIDTH} ou $WORK_OVERVIEW_WIDTH)")
    p.add_argument("--plain", action="store_true", help="força o texto simples, sem Rich")
    p.add_argument("--show", action="store_true",
                   help="guarda o relatório e abre num popup do tmux; sem tmux, imprime como sempre")
    p.add_argument("--reopen", action="store_true", help="reabre o último relatório guardado, sem nova análise")
    p.add_argument("--pager", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args()
    extra = ()

    if args.pager:
        return pager()
    if args.reopen:
        if not os.path.exists(STATE):
            notify("work-overview: nenhum relatório guardado ainda")
            sys.exit(1)
        error = open_popup(*extra)
        if error:
            notify(f"work-overview: o popup não abriu ({error})")
            sys.exit(1)
        return
    if not args.data:
        p.error("informe o arquivo JSON (ou use --reopen)")

    data = load(args.data)
    if args.show:
        save_state(data)
        error = open_popup(*extra)
        if not error:
            print(f"popup: aberto · reabrir: prefix + W · guardado em {STATE}")
            return
        print(f"popup: não abriu ({error}); saída convencional abaixo", file=sys.stderr)

    text = render(data, max(MIN_WIDTH, min(args.width, MAX_WIDTH)), args.plain)
    sys.stdout.write(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)


if __name__ == "__main__":
    main()
