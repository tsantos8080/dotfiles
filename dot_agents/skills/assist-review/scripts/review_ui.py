"""Painel do review: roda no tmux, mostra e coleta. Não investiga nem escreve comentários.

Fala só com o canal (review_channel) e lê o estado pelo registro
(review_store.state). Quem investiga, conversa e redige está do outro lado.

Uma aplicação de tela cheia do Prompt Toolkit: cabeçalho e rodapé fixos, o
meio rola. Cada atividade tem a sua tela (visão geral, achado, evidências,
conversa, arquivos, resumo...), empilhadas: esc volta para a anterior, na
mesma posição. O Rich desenha o conteúdo de cada tela na largura do momento,
então redimensionar o pane só redesenha.

Navegar, decidir, editar e criar comentário acontecem aqui, sem esperar o
agente: o painel só registra. As ações que precisam do agente mostram um
indicador no rodapé até a resposta chegar; enquanto isso só a rolagem e o
ctrl+c funcionam.

Atalhos de letra simples, sem ctrl: não colidem com o prefixo do tmux (ctrl+b).
Cores: nomes ANSI, que seguem a paleta do terminal. Nada de cinza escuro para
texto que se lê (o fundo do terminal pode ser transparente): a hierarquia vem
de posição, negrito, espaço e da cor de destaque.
"""

from __future__ import annotations

import asyncio
import io
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.formatted_text.utils import split_lines
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import (BufferControl, ConditionalContainer, FormattedTextControl, HSplit, Layout,
                                   Window)
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.styles import Style
from rich.console import Console, Group
from rich.padding import Padding
from rich.syntax import Syntax
from rich.table import Table
from rich.segment import Segment
from rich.text import Text

import review_channel as channel
import review_diff
import review_github as github
import review_store as store

# Texto mais largo que isso cansa a leitura; em pane largo, sobra margem à direita.
MAX_WIDTH = 100
# Abaixo desta altura, o rodapé mostra uma linha só de atalhos (? mostra todos).
COMPACT_ROWS = 18

# Cores com sentido fixo. Neutro (texto normal) para tudo o que não for uma destas.
ACCENT = "cyan"      # títulos de seção, navegação, teclas
OK = "green"         # aprovado, confirmado
WARN = "yellow"      # atenção, incerteza, limitação
BAD = "red"          # crítico, alteração necessária
RULE = "bright_black"  # só traço decorativo, nunca texto

SEVERITY = {"critical": ("severidade crítica", f"bold {BAD}"), "high": ("severidade alta", BAD),
            "medium": ("severidade média", WARN), "low": ("severidade baixa", ""), "nit": ("nit", "")}
STATUS = {"approved": ("✓", OK, "Aprovado"), "pending": ("○", "bold", "Pendente"),
          "discarded": ("×", "", "Descartado"), "withdrawn": ("⊘", "", "Retirado pela IA")}
BASIS = {"confirmed": ("✓", OK, "confirmada"), "inferred": ("~", WARN, "inferida"),
         "unknown": ("?", WARN, "sem definição")}
CHECK = {"ok": ("✓", OK), "pass": ("✓", OK), "success": ("✓", OK), "fail": ("×", BAD), "failure": ("×", BAD),
         "warn": ("!", WARN), "skip": ("–", ""), "skipped": ("–", ""), "pending": ("○", WARN)}
CONFIDENCE = {"high": "confiança alta", "medium": "confiança média", "low": "confiança baixa"}
ORIGIN = {"introduced": "introduzido no PR", "worsened": "piorado pelo PR", "pre-existing": "pré-existente"}
FILE_STATUS = {"added": "novo", "removed": "removido", "deleted": "removido", "renamed": "renomeado"}
EVENT_LABEL = {"PENDING": "review pendente", "COMMENT": "Comment", "APPROVE": "Approve",
               "REQUEST_CHANGES": "Request changes"}

PRESETS = {
    "1": "No meu estilo pessoal (veja os meus comentários anteriores).",
    "2": "Mais conciso.",
    "3": "Mais didático, explicando o termo técnico na primeira vez.",
    "4": "Mais direto.",
    "5": "Em formato de pergunta ao autor.",
    "6": "Em português técnico controlado (sem ambiguidade).",
    "7": "No formato Conventional Comments (label: assunto).",
}
PRESET_LABELS = {"1": "meu estilo", "2": "conciso", "3": "didático", "4": "direto", "5": "pergunta",
                 "6": "português controlado", "7": "conventional comments"}
PERSPECTIVES = ["John Ousterhout", "Robert Martin", "Linus Torvalds", "Martin Fowler", "Eric Evans", "SRE",
                "Security", "Business", "Devil's advocate", "Comparar perspectivas"]

STYLE = Style.from_dict({
    "key": "ansicyan bold",
    "sep": "ansibrightblack",
    "rule": "ansibrightblack",
    "arrow": "ansicyan bold",
    "input-label": "ansicyan bold",
    "toast.ok": "ansigreen",
    "toast.warn": "ansiyellow",
    "toast.bad": "ansired",
    "toast.info": "",
    "spinner": "ansicyan",
})
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"



# --- peças de desenho -----------------------------------------------------------

def blank() -> Text:
    return Text("")


def heading(title: str, color: str = ACCENT) -> Text:
    return Text(title, f"bold {color}")


def section(title: str, body, color: str = ACCENT) -> list:
    """Linha em branco, título e corpo. Corpo vazio: nada."""
    if not body:
        return []
    return [blank(), heading(title, color), body if not isinstance(body, str) else Text(body)]


class Bar:
    """Título e, abaixo, o texto atrás de uma barra vertical (como o bloco do usuário no learn-quiz).

    A barra acompanha cada linha quebrada, então o texto longo continua marcado.
    """

    def __init__(self, title: Text | str | None, text: str, color: str):
        self.title = Text(title, f"bold {color}") if isinstance(title, str) else title
        self.text = Text(text or "")
        self.color = color

    def __rich_console__(self, console, options):
        if self.title is not None:
            yield self.title
        bar = Segment("│ ", console.get_style(self.color))
        for line in console.render_lines(self.text, options.update(width=max(1, options.max_width - 2)),
                                         pad=False):
            yield bar
            yield from line
            yield Segment.line()


def bar_block(title: Text | str | None, text: str, color: str = ACCENT) -> Bar:
    return Bar(title, text, color)


def location_view(version: dict) -> Group:
    """Onde está o achado: arquivo e linhas em destaque, a pasta embaixo (caminho longo não quebra no meio)."""
    if not version.get("path"):
        return Group(Text(location(version), ACCENT))
    folder, _, name = version["path"].rpartition("/")
    span = f"{version['start_line']}-{version['line']}" if version.get("start_line") else f"{version['line']}"
    side = " (linha removida)" if version.get("side") == "LEFT" else ""
    rows = [Text(f"{name}:{span}{side}", f"bold {ACCENT}")]
    if folder:
        rows.append(Text(folder + "/"))
    return Group(*rows)


def bullets(items: list, mark: str = "·", color: str = "") -> Table:
    """Lista com marca alinhada; o texto quebra recuado sob ele mesmo."""
    grid = Table.grid(padding=(0, 1))
    grid.add_column(no_wrap=True)
    grid.add_column()
    for item in items:
        text = item if isinstance(item, Text) else Text(str(item))
        text.overflow = "fold"  # caminho longo, sem espaço, quebra em vez de ser cortado
        grid.add_row(Text(mark, color), text)
    return grid


def labeled(rows: list[tuple[str, str]]) -> Table:
    """Pares rótulo e valor, rótulos alinhados."""
    grid = Table.grid(padding=(0, 2))
    grid.add_column(no_wrap=True, style="bold")
    grid.add_column()
    for label, value in rows:
        grid.add_row(label, Text(str(value)))
    return grid


def code_view(rows: list[dict], path: str) -> Group:
    """Linhas do diff com número, sinal e realce. Linha longa quebra (não some)."""
    if not rows:
        return Group()
    lexer = Syntax.guess_lexer(path)
    highlighted = Syntax("", lexer, theme="ansi_dark").highlight("\n".join(r["text"] for r in rows))
    grid = Table.grid(padding=(0, 1))
    grid.add_column(no_wrap=True, justify="right")
    grid.add_column(no_wrap=True)
    grid.add_column(overflow="fold")
    for row, code in zip(rows, highlighted.split("\n", allow_blank=True)):
        sign, color = {"+": ("+", OK), "-": ("-", BAD), " ": (" ", "")}[row["kind"]]
        number = row["new"] if row["kind"] != "-" else row["old"]
        mark = ("▶", f"bold {ACCENT}") if row.get("mark") else (" ", "")
        code.rstrip()
        grid.add_row(Text.assemble(mark, f"{number or '':>4}"), Text(sign, color), code)
    return Group(grid)


def location(version: dict) -> str:
    if not version.get("path"):
        return "comentário geral (corpo da review)"
    span = f"{version['start_line']}-{version['line']}" if version.get("start_line") else f"{version['line']}"
    side = " (linha removida)" if version.get("side") == "LEFT" else ""
    return f"{version['path']}:{span}{side}"


def short_location(version: dict) -> str:
    """Arquivo e linha sem a pasta, para listas."""
    if not version.get("path"):
        return "comentário geral"
    return location({**version, "path": version["path"].rpartition("/")[2]})


def status_text(entry: dict) -> Text:
    if entry["status"] == "pending" and entry["invalidated"]:
        return Text("◐ Aprovação invalidada", f"bold {WARN}")
    symbol, color, label = STATUS[entry["status"]]
    return Text(f"{symbol} {label}", color)


def plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def task_key(info: dict) -> str:
    """Chave do Jira no título ou na branch; sem chave, o número do PR."""
    for source in (info.get("title") or "", (info.get("head_ref") or "").upper()):
        found = re.search(r"\b([A-Z][A-Z0-9]+-\d+)\b", source)
        if found:
            return found.group(1)
    return f"#{info.get('number', '')}"


def render(renderable, width: int) -> list[list]:
    """Renderiza com o Rich na largura dada e devolve linhas de fragmentos do Prompt Toolkit."""
    buffer = io.StringIO()
    Console(file=buffer, width=width, force_terminal=True, color_system="standard", highlight=False,
            emoji=False).print(renderable)
    return list(split_lines(to_formatted_text(ANSI(buffer.getvalue().rstrip("\n")))))


@dataclass
class Focus:
    """Bloco que a rolagem mantém à vista (o item escolhido numa lista)."""
    renderable: object


@dataclass
class Wait:
    action_id: str | None
    types: set[str]
    label: str
    on_reply: Callable[[dict], None]
    started: float


@dataclass
class Ask:
    label: str
    on_submit: Callable[[str], None]
    on_cancel: Callable[[], None] | None
    keys: list[tuple[str, str]]
    validate: Callable[[str], str | None] | None


# --- telas ------------------------------------------------------------------------

class Screen:
    """Uma atividade do painel. A interface desenha `body`, mostra `keys` e passa as teclas a `handle`."""

    suffix = ""
    list_mode = False  # ↑↓ escolhem um item em vez de rolar

    def __init__(self, ui: ReviewUi):
        self.ui = ui
        self.scroll = 0
        self.follow = True

    def right(self) -> str:
        return ""

    def body(self, width: int) -> list:
        return []

    def keys(self) -> list[tuple[str, str]]:
        return []

    def handle(self, key: str) -> bool:
        return False

    def entered(self) -> None:
        """Chamado quando a tela aparece, ao abrir ou ao voltar a ela."""


class HomeScreen(Screen):
    def right(self) -> str:
        info = self.ui.info
        tags = [f"#{info.get('number')}"] if task_key(info) != f"#{info.get('number')}" else []
        tags += ["draft"] if info.get("draft") else []
        tags += ["seu PR"] if info.get("own") else []
        return " · ".join(tags)

    def body(self, width):
        ui = self.ui
        briefing = ui.state()["briefing"] or {}
        stats = review_diff.stats(ui.index)
        findings = ui.state()["findings"]
        nits = sum(1 for f in findings if f["current"].get("severity") == "nit" and f["source"] != "user")
        relevant = len(findings) - nits
        found = "nenhum achado relevante" if not relevant else plural(relevant, "achado", "achados")
        scope = (f"{plural(stats['files'], 'arquivo', 'arquivos')} · +{stats['additions']} "
                 f"−{stats['deletions']} · {found}" + (f" · {plural(nits, 'nit oculto', 'nits ocultos')}"
                                                       if nits else ""))
        out = [Text(briefing.get("title") or ui.info.get("title", ""), "bold"), Text(scope)]
        out += section("Objetivo", briefing.get("goal"))
        out += section("Solução", briefing.get("solution"))
        rules = briefing.get("rules") or []
        if rules:
            rows = Table.grid(padding=(0, 1))
            rows.add_column(no_wrap=True)
            rows.add_column()
            for rule in rules:
                mark, color, _ = BASIS.get(rule.get("basis"), BASIS["confirmed"])
                rows.add_row(Text(mark, f"bold {color}"), Text(rule.get("text", "")))
            used = [BASIS[b] for b in ("confirmed", "inferred", "unknown")
                    if any(r.get("basis", "confirmed") == b for r in rules)]
            legend = Text("   ".join(f"{m} {label}" for m, _, label in used))
            out += [blank(), heading("Regras de negócio"), rows, legend]
        out += [blank(), heading("Validação"), self.validation(briefing)]
        published = [p.get("result") for p in ui.state()["published"] if p.get("result")]
        if published:
            out += section("Publicação", ui.result_line(published[-1]))
        if not briefing:
            out += [blank(), Text("O agente ainda está preparando o briefing.", WARN)]
        return out

    @staticmethod
    def validation(briefing: dict) -> Text:
        """Uma linha: o estado de cada check e quantas limitações. Os detalhes ficam em `v`."""
        parts: list = []
        checks = briefing.get("checks")
        if isinstance(checks, list):
            for check in checks:
                mark, color = CHECK.get(str(check.get("status", "")).lower(), ("·", ""))
                parts += [(f"{mark} ", f"bold {color}"), (check.get("name", ""), ""), ("   ", "")]
        elif checks:
            parts += [("checks descritos em detalhes", ""), ("   ", "")]
        limits = briefing.get("limits") or []
        if limits:
            parts += [("! ", f"bold {WARN}"), (plural(len(limits), "limitação", "limitações"), WARN)]
        return Text.assemble(*parts) if parts else Text("nenhum check informado")

    def keys(self):
        return [("enter", "revisar"), ("v", "detalhes"), ("c", "conversar"), ("f", "arquivos"),
                ("s", "resumo"), ("q", "sair")]

    def handle(self, key):
        ui = self.ui
        if key == "enter":
            ui.open_findings(0)
        elif key == "v":
            ui.push(DetailsScreen(ui))
        elif key == "c":
            ui.push(ThreadScreen(ui, "chat", {"kind": "briefing"}, "Visão geral do PR"))
        elif key == "f":
            ui.push(FilesScreen(ui))
        elif key == "s":
            ui.push(SummaryScreen(ui))
        elif key in ("q", "escape"):
            ui.push(QuitScreen(ui))
        else:
            return False
        return True


class DetailsScreen(Screen):
    """Tudo o que a visão geral resume: fonte de cada regra, checks, tarefa, limitações."""

    suffix = "detalhes"

    def body(self, width):
        briefing = self.ui.state()["briefing"] or {}
        out: list = [Text(briefing.get("title") or self.ui.info.get("title", ""), "bold")]
        rules = briefing.get("rules") or []
        if rules:
            out += [blank(), heading("Regras de negócio")]
            for rule in rules:
                mark, color, label = BASIS.get(rule.get("basis"), BASIS["confirmed"])
                out.append(bullets([Text.assemble((rule.get("text", ""), ""), ("\n", ""),
                                                  (f"{label}" + (f" · {rule['source']}" if rule.get("source")
                                                                 else ""), color))],
                                   mark, f"bold {color}"))
        checks = briefing.get("checks")
        if isinstance(checks, list) and checks:
            rows = []
            for check in checks:
                mark, color = CHECK.get(str(check.get("status", "")).lower(), ("·", ""))
                rows.append(Text.assemble((f"{mark} ", f"bold {color}"), (check.get("name", ""), "bold"),
                                          (f"  {check['detail']}" if check.get("detail") else "", "")))
            out += [blank(), heading("Validação"), Group(*rows)]
        elif checks:
            out += section("Validação", str(checks))
        out += section("Tarefa", briefing.get("task"))
        limits = briefing.get("limits") or []
        if limits:
            out += [blank(), heading("Limitações da análise", WARN), bullets(limits, "!", f"bold {WARN}")]
        stats = review_diff.stats(self.ui.index)
        out += section("Escopo", f"{plural(stats['files'], 'arquivo', 'arquivos')}, +{stats['additions']} "
                                 f"−{stats['deletions']} · lista em f")
        return out

    def keys(self):
        return [("f", "arquivos"), ("c", "conversar"), ("esc", "voltar")]

    def handle(self, key):
        if key == "f":
            self.ui.push(FilesScreen(self.ui))
        elif key == "c":
            self.ui.push(ThreadScreen(self.ui, "chat", {"kind": "briefing"}, "Visão geral do PR"))
        elif key in ("escape", "q"):
            self.ui.pop()
        else:
            return False
        return True


class FindingScreen(Screen):
    """Um achado por vez: o que é, onde, o impacto e o comentário proposto."""

    def __init__(self, ui, position: int):
        super().__init__(ui)
        self.position = position
        self.more = False

    def items(self) -> list[dict]:
        return self.ui.visible()

    def entry(self) -> dict | None:
        items = self.items()
        if not items:
            return None
        self.position = max(0, min(self.position, len(items) - 1))
        return items[self.position]

    def right(self):
        items = self.items()
        return f"{self.position + 1:02d}/{len(items):02d}" if items else ""

    def body(self, width):
        entry = self.entry()
        if entry is None:
            return [Text("Nenhum achado para mostrar.", "bold"), blank(),
                    Text("Zero achados é um resultado válido. f navega pelos arquivos, m cria um comentário seu "
                         "e s leva ao resumo, onde dá para encerrar sem publicar nada.")]
        version = entry["current"]
        severity, color = SEVERITY.get(version.get("severity"), ("", ""))
        meta = [status_text(entry)]
        for value, style in ((severity, color), (version.get("category", ""), "")):
            if value:
                meta += [Text(" · "), Text(value, style)]
        if version.get("blocking"):
            meta += [Text(" · "), Text("bloqueante", f"bold {BAD}")]
        if entry["source"] == "user":
            meta += [Text(" · "), Text("seu")]
        out: list = [Text.assemble(*meta), blank(), Text(version.get("title", ""), "bold"),
                     location_view(version)]
        if entry["withdrawn"]:
            out += [blank(), Text(f"Retirado pela IA: {entry['withdrawn']} (a recupera)", WARN)]
        out += section("Problema", version.get("explanation"))
        out += section("Cenário", version.get("scenario"))
        out += section("Impacto", version.get("impact"))
        assumptions = version.get("assumptions") or []
        if assumptions:
            out += [blank(), heading("Depende de", WARN), bullets(assumptions, "~", f"bold {WARN}")]
        out += [blank(), self.ui.comment_block(entry, "Comentário sugerido")]
        return out

    def keys(self):
        if self.entry() is None:
            return [("f", "arquivos"), ("m", "comentário seu"), ("s", "resumo"), ("esc", "voltar")]
        main = [("a", "aprovar"), ("d", "descartar"), ("e", "editar"), ("r", "refinar"), ("c", "conversar"),
                ("v", "evidências"), ("p", "perspectivas"), ("l", "aprender"),
                ("←", "anterior"), ("→", "próximo")]
        if self.more:
            main += [("o", "abrir código"), ("h", "versões"), ("m", "comentário seu"), ("f", "arquivos"),
                     ("t", "mostrar nits" if not self.ui.show_nits else "ocultar nits"), ("s", "resumo"),
                     ("?", "menos")]
        else:
            main += [("?", "mais")]
        return main + [("esc", "voltar")]

    def handle(self, key):
        ui = self.ui
        if key in ("escape", "q"):
            ui.pop()
            return True
        if key == "?":
            self.more = not self.more
            return True
        if key in ("f", "m", "s", "t"):
            if key == "f":
                ui.push(FilesScreen(ui))
            elif key == "m":
                ui.push(CommentScreen(ui))
            elif key == "s":
                ui.push(SummaryScreen(ui))
            else:
                ui.show_nits = not ui.show_nits
                ui.notify("nits visíveis" if ui.show_nits else "nits ocultos")
            return True
        entry = self.entry()
        if entry is None:
            return False
        version = entry["current"]
        context = {"kind": "finding", "fid": entry["fid"]}
        label = f"Achado {self.position + 1:02d} · {version.get('title', '')}"
        if key in ("right", "n", "left", "b"):
            step = 1 if key in ("right", "n") else -1
            if 0 <= self.position + step < len(self.items()):
                self.position += step
                self.scroll = 0
            else:
                ui.notify("último achado · s mostra o resumo" if step > 0 else "primeiro achado")
        elif key == "a":
            ui.accept(entry)
        elif key == "d":
            ui.tell({"type": "decide", "fid": entry["fid"], "vid": version["vid"], "decision": "discard"})
            ui.notify("× descartado · a recupera")
        elif key == "e":
            ui.edit(entry)
        elif key == "r":
            ui.push(RefineScreen(ui, entry["fid"]))
        elif key == "c":
            ui.push(ThreadScreen(ui, "chat", context, label))
        elif key == "p":
            ui.push(ThreadScreen(ui, "perspective", context, label))
        elif key == "l":
            ui.push(ThreadScreen(ui, "learn", context, label))
        elif key == "v":
            ui.push(EvidenceScreen(ui, entry["fid"], self.right()))
        elif key == "o":
            ui.open_code(version)
        elif key == "h":
            ui.push(VersionsScreen(ui, entry["fid"]))
        else:
            return False
        return True


class EvidenceScreen(Screen):
    suffix = "evidências"

    def __init__(self, ui, fid: str, counter: str):
        super().__init__(ui)
        self.fid = fid
        self.counter = counter

    def right(self):
        return self.counter

    def body(self, width):
        entry = self.ui.entry(self.fid)
        version = entry["current"]
        out: list = [Text(version.get("title", ""), "bold"), location_view(version)]
        facts = [CONFIDENCE.get(version.get("confidence"), ""), ORIGIN.get(version.get("origin"), ""),
                 "bloqueante" if version.get("blocking") else "", version.get("kind") or ""]
        out.append(Text(" · ".join(f for f in facts if f)))
        evidence = version.get("evidence") or []
        out += [blank(), heading("Evidências")]
        if evidence:
            out.append(bullets([Text.assemble((item.get("label", ""), ""),
                                              (f"\n{item['ref']}" if item.get("ref") else "", ACCENT))
                                for item in evidence], "•"))
        else:
            out.append(Text("Nenhuma evidência citada.", WARN))
        assumptions = version.get("assumptions") or []
        if assumptions:
            out += [blank(), heading("Premissas e incertezas", WARN), bullets(assumptions, "~", f"bold {WARN}")]
        if version.get("path"):
            rows = review_diff.snippet(self.ui.index, version["path"], version["line"],
                                       version.get("side") or "RIGHT", version.get("start_line"))
            if rows:
                out += [blank(), heading("Código"), code_view(rows, version["path"])]
            out += section("No GitHub", Text(github.file_url(self.ui.info, version["path"], version["line"],
                                                             version.get("side") or "RIGHT"), ACCENT))
        if entry["withdrawn"]:
            out += section("Retirado pela IA", entry["withdrawn"], WARN)
        return out

    def keys(self):
        return [("o", "abrir código"), ("c", "conversar"), ("esc", "voltar")]

    def handle(self, key):
        entry = self.ui.entry(self.fid)
        if key == "o":
            self.ui.open_code(entry["current"])
        elif key == "c":
            self.ui.push(ThreadScreen(self.ui, "chat", {"kind": "finding", "fid": self.fid},
                                      entry["current"].get("title", "")))
        elif key in ("escape", "q"):
            self.ui.pop()
        else:
            return False
        return True


class VersionsScreen(Screen):
    suffix = "versões"

    def __init__(self, ui, fid: str):
        super().__init__(ui)
        self.fid = fid

    def body(self, width):
        entry = self.ui.entry(self.fid)
        out: list = [Text(entry["current"].get("title", ""), "bold"),
                     Text("Recuperar uma versão cria uma nova, que precisa de nova aprovação.")]
        total = len(entry["versions"])
        for number, version in enumerate(entry["versions"], 1):
            author = "você" if version["by"] == "user" else "IA"
            tags = [f"v{number}", author] + ([version["note"]] if version.get("note") else [])
            current = number == total
            title = Text.assemble((" · ".join(tags), "bold" if not current else f"bold {ACCENT}"),
                                  ("  atual" if current else "", ACCENT))
            out += [blank(), bar_block(title, version.get("comment") or "", ACCENT if current else "default")]
        return out

    def keys(self):
        total = len(self.ui.entry(self.fid)["versions"])
        return ([("1-9", "recuperar")] if total > 1 else []) + [("esc", "voltar")]

    def handle(self, key):
        entry = self.ui.entry(self.fid)
        if key in ("escape", "q"):
            self.ui.pop()
            return True
        if key.isdigit():
            number = int(key)
            if not 1 <= number < len(entry["versions"]):
                self.ui.notify(f"v{number} não existe ou já é a atual", "warn")
                return True
            self.ui.tell({"type": "restore", "fid": self.fid, "vid": entry["versions"][number - 1]["vid"]})
            self.ui.pop()
            self.ui.notify(f"↺ v{number} recuperada como nova versão · precisa de nova aprovação (a)", "warn")
            return True
        return False


class RefineScreen(Screen):
    """Pede à IA outra redação. Mostra a atual e a proposta, uma sobre a outra."""

    suffix = "refinar"

    def __init__(self, ui, fid: str):
        super().__init__(ui)
        self.fid = fid
        self.proposal: dict | None = None
        self.base: str | None = None
        self.base_text: str | None = None
        self.instruction = ""

    def entered(self):
        if self.proposal is None and self.ui.waiting is None and self.ui.input is None:
            self.ask_instruction()

    def ask_instruction(self):
        self.ui.ask("O que mudar no texto? (1-7: um dos estilos)", self.send,
                    on_cancel=self.cancel,
                    keys=[("enter", "enviar"), ("1-7", "estilo"), ("alt+enter", "nova linha"), ("esc", "voltar")])

    def cancel(self):
        if self.proposal is None:
            self.ui.pop()

    def send(self, text: str):
        text = text.strip()
        if not text:
            self.cancel()
            return
        entry = self.ui.entry(self.fid)
        if self.base is None:
            self.base, self.base_text = entry["current"]["vid"], entry["current"].get("comment")
        self.instruction = PRESETS.get(text, text)
        sent = self.ui.tell({"type": "refine", "fid": self.fid, "base": self.base, "base_text": self.base_text,
                             "instruction": self.instruction})
        self.proposal = None
        self.ui.wait(sent["id"], {"proposal"}, "refinando", self.received)

    def received(self, proposal: dict):
        self.proposal = proposal
        self.scroll = 0

    def body(self, width):
        entry = self.ui.entry(self.fid)
        version = entry["current"]
        number = len(entry["versions"])
        out: list = [Text(version.get("title", ""), "bold"), blank(),
                     bar_block(Text.assemble(("Atual", "bold"), (f"  v{number}", "")), version.get("comment") or "",
                               "default")]
        if self.proposal:
            out += [blank(), bar_block("Proposta", self.proposal["comment"], ACCENT)]
            if self.proposal.get("note"):
                out.append(Text(self.proposal["note"]))
            if self.proposal.get("editorial") is False:
                out += [blank(), Text("! Muda o sentido técnico: aprovar depois também reavalia o mérito.",
                                      f"bold {WARN}")]
        else:
            if self.instruction:
                out += section("Pedido", self.instruction)
            styles = Table.grid(padding=(0, 1))
            styles.add_column(no_wrap=True, style=f"bold {ACCENT}")
            styles.add_column()
            for key, label in PRESET_LABELS.items():
                styles.add_row(key, label)
            out += [blank(), heading("Estilos"), styles]
        return out

    def keys(self):
        if self.proposal:
            return [("a", "usar proposta"), ("r", "refinar de novo"), ("e", "editar"), ("esc", "manter atual")]
        return [("r", "pedir"), ("esc", "voltar")]

    def handle(self, key):
        ui = self.ui
        if key in ("escape", "q"):
            if self.proposal:
                ui.notify("mantido o texto atual")
            ui.pop()
        elif key == "r":
            if self.proposal:
                self.base, self.base_text = self.proposal["id"], self.proposal["comment"]
            self.ask_instruction()
        elif key == "a" and self.proposal:
            ui.tell({"type": "adopt", "fid": self.fid, "proposal_id": self.proposal["id"]})
            ui.pop()
            ui.notify("✓ proposta adotada como nova versão · precisa de nova aprovação (a)", "warn")
        elif key == "e" and self.proposal:
            def save(text: str):
                if text.strip():
                    ui.tell({"type": "edit", "fid": self.fid, "comment": text.strip()})
                    ui.pop()
                    ui.notify("✎ nova versão sua · precisa de nova aprovação (a)", "warn")
            ui.ask("Editar a proposta", save, default=self.proposal["comment"])
        else:
            return False
        return True


class ThreadScreen(Screen):
    """Conversa sobre um assunto (achado, trecho, visão geral): livre, perspectiva ou explicação.

    O histórico vem do registro, então sobrevive a fechar e reabrir o painel.
    """

    TITLES = {"chat": "conversa", "perspective": "perspectivas", "learn": "aprender"}

    def __init__(self, ui, kind: str, context: dict, label: str):
        super().__init__(ui)
        self.kind = kind
        self.context = context
        self.label = label
        self.suffix = self.TITLES[kind]
        self.scroll = 10 ** 6  # abre no fim da conversa, onde está o campo de texto

    def entered(self):
        if self.ui.waiting is None and self.ui.input is None:
            self.prompt()

    def prompt(self):
        ui = self.ui
        if self.kind == "chat":
            ui.ask("Você", self.send, on_cancel=ui.pop,
                   keys=[("enter", "enviar"), ("alt+enter", "nova linha"), ("ctrl+x ctrl+e", "editor"),
                         ("pgup/pgdn", "rolar"), ("esc", "voltar")])
        elif self.kind == "perspective":
            ui.ask("Perspectiva (número, ou descreva outra)", self.send, on_cancel=ui.pop,
                   keys=[("enter", "pedir"), ("pgup/pgdn", "rolar"), ("esc", "voltar")])
        else:
            ui.ask("Aprender sobre (enter: o assunto atual)", self.send, on_cancel=ui.pop, allow_empty=True,
                   keys=[("enter", "pedir"), ("pgup/pgdn", "rolar"), ("esc", "voltar")])

    def send(self, text: str):
        text = text.strip()
        ui = self.ui
        if self.kind == "chat":
            if not text:
                ui.pop()
                return
            sent = ui.tell({"type": "chat", "context": self.context, "text": text})
            label = "pensando"
        elif self.kind == "perspective":
            if not text:
                ui.pop()
                return
            lens = PERSPECTIVES[(int(text) - 1) % 10] if text.isdigit() and 0 <= int(text) <= 10 else text
            sent = ui.tell({"type": "perspective", "context": self.context, "lens": lens})
            label = f"analisando · {lens}"
        else:
            sent = ui.tell({"type": "learn", "context": self.context, "topic": text or None})
            label = "preparando a explicação"
        self.scroll = 10 ** 6  # vai para o fim, onde a resposta vai aparecer
        ui.wait(sent["id"], {"reply"}, label, lambda _reply: self.replied())

    def replied(self):
        self.scroll = 10 ** 6
        self.prompt()

    def history(self) -> list[tuple[dict, dict | None]]:
        events = [e for e in store.read_jsonl(self.ui.run / channel.TO_AGENT)
                  if e.get("type") == self.kind and e.get("context") == self.context]
        replies = {m.get("reply_to"): m for m in store.read_jsonl(self.ui.run / channel.TO_UI)
                   if m.get("type") == "reply"}
        return [(event, replies.get(event["id"])) for event in events]

    def body(self, width):
        out: list = [Text(self.label, "bold")]
        if self.kind == "perspective":
            menu = Table.grid(padding=(0, 1))
            menu.add_column(no_wrap=True, style=f"bold {ACCENT}", justify="right")
            menu.add_column()
            for number, name in enumerate(PERSPECTIVES, 1):
                menu.add_row(str(number % 10), name)
            out += [blank(), menu]
        history = self.history()
        if not history and self.kind == "chat":
            out += [blank(), Text("Pergunte o que quiser sobre este assunto. A conversa fica registrada na rodada.")]
        for event, reply in history:
            question = {"chat": event.get("text", ""), "perspective": f"perspectiva · {event.get('lens', '')}",
                        "learn": f"aprender · {event.get('topic') or 'o assunto atual'}"}[self.kind]
            out += [blank(), bar_block("você", question, ACCENT)]
            if reply is None:
                out.append(Padding(Text("aguardando resposta", WARN), (0, 0, 0, 2)))
                continue
            out += [blank(), heading("IA", "default"), Padding(Text(reply.get("text", "")), (0, 0, 0, 2))]
            sources = reply.get("evidence") or []
            if sources:
                out.append(Padding(bullets([Text.assemble((s.get("label", ""), ""),
                                                          (f"  {s['ref']}" if s.get("ref") else "", ACCENT))
                                            for s in sources], "fonte", "bold"), (0, 0, 0, 2)))
        return out

    def keys(self):
        return [("enter", "escrever"), ("esc", "voltar")]

    def handle(self, key):
        if key == "enter":
            self.prompt()
        elif key in ("escape", "q"):
            self.ui.pop()
        else:
            return False
        return True


class CheckScreen(Screen):
    """Antes de aprovar um bloqueante: o usuário explica o cenário com as próprias palavras."""

    suffix = "compreensão"

    def __init__(self, ui, fid: str):
        super().__init__(ui)
        self.fid = fid
        self.answer = ""
        self.result: dict | None = None

    def entered(self):
        if self.result is None and self.ui.waiting is None and self.ui.input is None:
            self.ui.ask("Sua explicação", self.send, on_cancel=self.ui.pop)

    def send(self, text: str):
        if not text.strip():
            self.ui.pop()
            return
        self.answer = text.strip()
        sent = self.ui.tell({"type": "check", "fid": self.fid, "answer": self.answer})
        self.ui.wait(sent["id"], {"check_result"}, "conferindo", self.received)

    def received(self, result: dict):
        self.result = result
        if result.get("ok"):
            self.ui.pop()
            self.ui.approve(self.ui.entry(self.fid), "✓ explicação confere · aprovado: mérito e texto desta versão")

    def body(self, width):
        entry = self.ui.entry(self.fid)
        out: list = [Text(entry["current"].get("title", ""), "bold"), blank(),
                     Text("Este achado bloqueia a entrega. Antes de aprovar: em qual cenário o problema ocorre e por "
                          "que ele deveria impedir o merge?", "bold")]
        if self.answer:
            out += [blank(), bar_block("você", self.answer, ACCENT)]
        if self.result:
            color = OK if self.result.get("ok") else WARN
            out += [blank(), heading("IA", "default"),
                    Padding(Text(self.result.get("text", ""), color), (0, 0, 0, 2))]
        return out

    def keys(self):
        if self.result and not self.result.get("ok"):
            return [("a", "aprovar mesmo assim"), ("r", "explicar de novo"), ("v", "evidências"), ("esc", "voltar")]
        return [("esc", "voltar")]

    def handle(self, key):
        ui = self.ui
        if key in ("escape", "q"):
            ui.pop()
        elif key == "a" and self.result and not self.result.get("ok"):
            ui.pop()
            ui.approve(ui.entry(self.fid), "✓ aprovado sem a explicação conferir")
        elif key == "r" and self.result:
            self.result = None
            ui.ask("Sua explicação", self.send, on_cancel=ui.pop)
        elif key == "v":
            ui.push(EvidenceScreen(ui, self.fid, ""))
        else:
            return False
        return True


class FilesScreen(Screen):
    suffix = "arquivos"
    list_mode = True

    def __init__(self, ui):
        super().__init__(ui)
        self.paths = list(ui.index)
        self.selected = 0

    def right(self):
        return plural(len(self.paths), "arquivo", "arquivos")

    def body(self, width):
        if not self.paths:
            return [Text("O diff está vazio.")]
        findings = self.ui.visible()
        out: list = []
        if any(f["current"].get("path") for f in findings):
            out.append(Text("◆ = arquivo com achado (o número diz quantos)"))
        folder_seen = None
        for number, path in self.ordered():
            entry = self.ui.index[path]
            folder, _, name = path.rpartition("/")
            if folder != folder_seen:
                folder_seen = folder
                out += [blank(), Text(folder + "/" if folder else "(raiz)", ACCENT)]
            added = sum(i["kind"] == "+" for h in entry["hunks"] for i in h["lines"])
            removed = sum(i["kind"] == "-" for h in entry["hunks"] for i in h["lines"])
            notes = sum(1 for f in findings if f["current"].get("path") == path and f["status"] != "withdrawn")
            chosen = number == self.selected
            line = Text.assemble(("❯ " if chosen else "  ", f"bold {ACCENT}"),
                                 (f"◆{notes} " if notes else "   ", f"bold {ACCENT}"),
                                 (name, "bold" if chosen else ""), (f"  +{added} −{removed}", ""),
                                 (f"  {FILE_STATUS[entry['status']]}" if entry["status"] in FILE_STATUS else "",
                                  WARN))
            out.append(Focus(line) if chosen else line)
        return out

    def ordered(self) -> list[tuple[int, str]]:
        """Arquivos agrupados por pasta, na ordem em que cada pasta aparece no diff."""
        folders: dict[str, list] = {}
        for number, path in enumerate(self.paths):
            folders.setdefault(path.rpartition("/")[0], []).append((number, path))
        return [item for group in folders.values() for item in group]

    def keys(self):
        return [("↑↓", "escolher"), ("enter", "abrir"), ("m", "comentário geral"), ("s", "resumo"),
                ("esc", "voltar")]

    def handle(self, key):
        if key in ("escape", "q"):
            self.ui.pop()
        elif key in ("up", "k", "down", "j") and self.paths:
            order = [number for number, _ in self.ordered()]
            here = order.index(self.selected) + (-1 if key in ("up", "k") else 1)
            self.selected = order[max(0, min(len(order) - 1, here))]
            self.follow = True
        elif key == "enter" and self.paths:
            order = [path for _, path in self.ordered()]
            self.ui.push(FileScreen(self.ui, order, order.index(self.paths[self.selected])))
        elif key == "m":
            self.ui.push(CommentScreen(self.ui, path=None, general=True))
        elif key == "s":
            self.ui.push(SummaryScreen(self.ui))
        else:
            return False
        return True


class FileScreen(Screen):
    suffix = "arquivo"

    def __init__(self, ui, paths: list[str], position: int):
        super().__init__(ui)
        self.paths = paths
        self.position = position

    @property
    def path(self) -> str:
        return self.paths[self.position]

    def right(self):
        return f"{self.position + 1:02d}/{len(self.paths):02d}"

    def body(self, width):
        entry = self.ui.index[self.path]
        status = FILE_STATUS.get(entry["status"], "")
        out: list = [Text.assemble((self.path, "bold"), (f"  {status}" if status else "", WARN))]
        findings = [(n, f) for n, f in enumerate(self.ui.visible(), 1) if f["current"].get("path") == self.path]
        if findings:
            out += [blank(), heading("Achados neste arquivo")]
            out.append(bullets([Text.assemble((f"{n:02d} ", "bold"), (f["current"].get("title", ""), ""),
                                              (f"  linha {f['current'].get('line')}", ACCENT))
                                for n, f in findings], "◆", f"bold {ACCENT}"))
        if entry["binary"]:
            out += [blank(), Text("Arquivo binário: sem linhas para mostrar.")]
        for hunk in entry["hunks"]:
            out += [blank(), Text(hunk["header"], ACCENT), code_view(hunk["lines"], self.path)]
        out += [blank(), Text.assemble(("Linhas comentáveis  ", "bold"), review_diff.ranges(self.ui.index, self.path)
                                       or "nenhuma")]
        return out

    def keys(self):
        return [("c", "conversar sobre trecho"), ("m", "comentar trecho"), ("l", "explicar arquivo"),
                ("←", "anterior"), ("→", "próximo"), ("s", "resumo"), ("esc", "lista")]

    def handle(self, key):
        ui = self.ui
        if key in ("escape", "q"):
            ui.pop()
        elif key in ("right", "n", "left", "b"):
            self.position = (self.position + (1 if key in ("right", "n") else -1)) % len(self.paths)
            self.scroll = 0
        elif key == "c":
            path = self.path

            def chosen(spec):
                line, side, start = spec
                context = {"kind": "code", "path": path, "line": line, "side": side, "start_line": start}
                label = path if line is None else location({"path": path, "line": line, "side": side,
                                                            "start_line": start})
                ui.push(ThreadScreen(ui, "chat", context, label))
            ui.ask_location(path, chosen, allow_whole=True)
        elif key == "m":
            ui.push(CommentScreen(ui, path=self.path))
        elif key == "l":
            ui.push(ThreadScreen(ui, "learn", {"kind": "code", "path": self.path}, self.path))
        elif key == "s":
            ui.push(SummaryScreen(ui))
        else:
            return False
        return True


class CommentScreen(Screen):
    """Comentário do próprio usuário, em passos: arquivo, trecho, título, texto. Nasce aprovado."""

    suffix = "comentário seu"

    def __init__(self, ui, path: str | None = None, general: bool = False):
        super().__init__(ui)
        self.path = path
        self.general = general
        self.spec: tuple | None = None
        self.title: str | None = None
        self.started = False

    def entered(self):
        if not self.started:
            self.started = True
            self.next_step()

    def next_step(self):
        ui = self.ui
        if self.path is None and not self.general:
            def chosen(text):
                text = text.strip()
                if text and text not in ui.index:
                    return f"{text} não está no diff"
                return None

            def set_path(text):
                self.path = text.strip() or None
                self.general = self.path is None
                self.next_step()
            ui.ask("Arquivo (enter: comentário geral, no corpo da review)", set_path, on_cancel=ui.pop,
                   validate=chosen, allow_empty=True)
        elif self.path and self.spec is None:
            def set_spec(spec):
                self.spec = spec
                self.next_step()
            ui.ask_location(self.path, set_spec, on_cancel=ui.pop)
        elif self.title is None:
            def set_title(text):
                self.title = text.strip() or "Comentário meu"
                self.next_step()
            ui.ask("Título (opcional)", set_title, on_cancel=ui.pop, allow_empty=True)
        else:
            ui.ask("Texto do comentário", self.save, on_cancel=ui.pop)

    def save(self, text: str):
        ui = self.ui
        if not text.strip():
            ui.pop()
            ui.notify("comentário vazio: nada criado")
            return
        line, side, start = self.spec if self.spec else (None, None, None)
        ui.tell({"type": "create", "fid": f"u-{channel.new_id()[:6]}", "path": self.path, "line": line,
                 "side": side, "start_line": start, "title": self.title, "comment": text.strip(),
                 "kind": "comment", "severity": "low", "confidence": "high"})
        ui.pop()
        ui.notify("✓ comentário seu criado e aprovado", "ok")

    def body(self, width):
        where = "comentário geral (corpo da review)" if self.general else (self.path or "a escolher")
        rows = [("Onde", where)]
        if self.spec:
            line, side, start = self.spec
            rows.append(("Trecho", location({"path": self.path, "line": line, "side": side, "start_line": start})))
        if self.title:
            rows.append(("Título", self.title))
        out: list = [labeled(rows), blank(),
                     Text("Comentário seu nasce aprovado: foi você quem escreveu. Ele entra no plano de publicação, "
                          "que você confere antes de enviar.")]
        if self.path and self.spec is None:
            out += [blank(), Text.assemble(("Linhas comentáveis  ", "bold"),
                                           review_diff.ranges(self.ui.index, self.path) or "nenhuma")]
        return out

    def keys(self):
        return [("esc", "cancelar")]

    def handle(self, key):
        if key in ("escape", "q"):
            self.ui.pop()
            return True
        return False


class SummaryScreen(Screen):
    """Decisões tomadas e como encerrar. Publicar sempre passa pelo plano e pelo `enviar`."""

    suffix = "resumo"
    list_mode = True

    def __init__(self, ui):
        super().__init__(ui)
        self.selected = 0
        self.result: dict | None = None

    def options(self) -> list[tuple[str, str, str]]:
        """(ação, rótulo, explicação). Aprovar o PR é diferente de aprovar um achado: está escrito."""
        rows = [("PENDING", "Salvar como review pendente", "só você vê; envia depois pelo GitHub"),
                ("COMMENT", "Publicar como comentário", "review do tipo Comment, visível ao autor")]
        if not self.ui.info.get("own"):
            rows += [("APPROVE", "Aprovar o PR", "Approve no GitHub, não os achados"),
                     ("REQUEST_CHANGES", "Solicitar alterações", "Request changes no GitHub")]
        rows += [("continue", "Continuar revisando", ""), ("quit", "Sair sem publicar", "o agente monta o diagnóstico")]
        return rows

    def body(self, width):
        current = self.ui.state()
        counts = current["counts"]
        out: list = [Text(f"{plural(counts['approved'], 'aprovado', 'aprovados')} · "
                          f"{plural(counts['pending'], 'pendente', 'pendentes')} · "
                          f"{plural(counts['discarded'], 'descartado', 'descartados')}"
                          + (f" · {plural(counts['withdrawn'], 'retirado', 'retirados')}" if counts["withdrawn"]
                             else ""), "bold")]
        if counts["blocking_approved"]:
            out.append(Text(f"{plural(counts['blocking_approved'], 'bloqueante aprovado', 'bloqueantes aprovados')}",
                            f"bold {BAD}"))
        groups = [("approved", "Vão no plano de publicação", OK), ("pending", "Pendentes (não vão)", WARN),
                  ("discarded", "Descartados", "default"), ("withdrawn", "Retirados pela IA", "default")]
        for status, title, color in groups:
            entries = [e for e in current["findings"] if e["status"] == status]
            if not entries:
                continue
            out += [blank(), heading(title, ACCENT if color == "default" else color)]
            for entry in entries:
                mark = status_text(entry)
                out.append(bullets([Text.assemble((entry["current"].get("title", ""), ""), ("\n", ""),
                                                  (short_location(entry["current"]), ACCENT))],
                                   mark.plain.split()[0], mark.style))
        if not current["findings"]:
            out += [blank(), Text("Nenhum achado nem comentário. Dá para encerrar sem publicar nada.")]
        if self.result:
            out += [blank(), heading("Última publicação"), *self.ui.result_view(self.result)]
        else:
            published = [p.get("result") for p in current["published"] if p.get("result")]
            if published:
                out += section("Publicações anteriores", Group(*[self.ui.result_line(r) for r in published]))
        rows = []
        for number, (_, label, note) in enumerate(self.options()):
            chosen = number == self.selected
            rows.append((Text.assemble(("❯ " if chosen else "  ", f"bold {ACCENT}"),
                                       (label, "bold" if chosen else "")), Text(note)))
        if width < 56:
            # Pane estreito: explicação embaixo do rótulo, em vez de numa coluna espremida.
            menu = Group(*[Group(name, Padding(note, (0, 0, 0, 4))) if note.plain else name for name, note in rows])
        else:
            menu = Table.grid(padding=(0, 2))
            menu.add_column(no_wrap=True)
            menu.add_column()
            for name, note in rows:
                menu.add_row(name, note)
        out += [blank(), heading("Finalizar revisão"), Focus(menu)]
        return out

    def keys(self):
        return [("↑↓", "navegar"), ("enter", "selecionar"), ("esc", "voltar")]

    def handle(self, key):
        options = self.options()
        shortcuts = {"1": "PENDING", "2": "COMMENT", "3": "APPROVE", "4": "REQUEST_CHANGES", "c": "continue",
                     "x": "quit"}
        if key in ("escape", "q"):
            self.ui.pop()
            return True
        if key in ("up", "k", "down", "j"):
            self.selected = max(0, min(len(options) - 1, self.selected + (-1 if key in ("up", "k") else 1)))
            self.follow = True
            return True
        if key == "enter":
            action = options[self.selected][0]
        elif key in shortcuts and any(o[0] == shortcuts[key] for o in options):
            action = shortcuts[key]
        else:
            return False
        if action == "continue":
            self.ui.pop()
        elif action == "quit":
            self.ui.push(QuitScreen(self.ui))
        else:
            self.request(action)
        return True

    def request(self, event: str):
        ui = self.ui

        def send(body: str):
            sent = ui.tell({"type": "publish_request", "event": event, "body": body.strip()})
            ui.wait(sent["id"], {"publish_plan", "notice"}, "conferindo o PR no GitHub", self.planned)

        if event == "PENDING":
            send("")
        else:
            ui.ask(f"Texto da review ({EVENT_LABEL[event]}; enter: sem texto)", send, allow_empty=True)

    def planned(self, message: dict):
        if message["type"] == "notice":
            self.ui.notify(message.get("text", ""), "warn")
            return
        plan = message.get("plan") or {}
        if not plan.get("blocked") and not self.ui.sendable(plan, set()):
            self.ui.notify("nada a enviar · nada foi enviado", "warn")
            return
        self.ui.push(PlanScreen(self.ui, plan, self))


class PlanScreen(Screen):
    """O texto exato que vai para o GitHub. Só sai com `enviar` digitado."""

    suffix = "publicação"

    def __init__(self, ui, plan: dict, summary: SummaryScreen | None):
        super().__init__(ui)
        self.plan = plan
        self.summary = summary
        self.excluded: set[int] = set()

    def right(self):
        return EVENT_LABEL.get(self.plan.get("event"), "")

    def entered(self):
        if not self.plan.get("blocked") and self.ui.waiting is None and self.ui.input is None:
            self.prompt()

    def prompt(self):
        self.ui.ask("Digite enviar para publicar", self.typed, on_cancel=self.cancel,
                    keys=[("enviar", "publica"), ("-N", "tira ou recoloca o item N"), ("pgup/pgdn", "rolar"),
                          ("esc", "cancela")])

    def cancel(self):
        self.ui.pop()
        self.ui.notify("cancelado · nada foi enviado")

    def typed(self, text: str):
        text = text.strip()
        ui = self.ui
        if text.startswith("-") and text[1:].isdigit():
            self.excluded ^= {int(text[1:])}
            if not ui.sendable(self.plan, self.excluded):
                ui.notify("com esse item fora, não sobra nada para enviar", "warn")
            self.prompt()
            return
        if text.lower() != "enviar":
            ui.notify("digite exatamente enviar, ou esc para cancelar", "warn")
            self.prompt()
            return
        if not ui.sendable(self.plan, self.excluded):
            ui.notify("nada a enviar", "warn")
            self.prompt()
            return
        sent = ui.tell({"type": "publish_confirm", "plan_id": self.plan["plan_id"], "typed": text,
                        "exclude": sorted(self.excluded)})
        ui.wait(sent["id"], {"publish_result", "notice"}, "enviando para o GitHub", self.done)

    def done(self, message: dict):
        ui = self.ui
        ui.pop()
        if message["type"] == "notice":
            ui.notify(message.get("text", ""), "warn")
            return
        result = message.get("result") or {}
        if self.summary:
            self.summary.result = result
        ui.notify(ui.result_line(result).plain, "ok" if result.get("ok") else "bad")

    def body(self, width):
        plan = self.plan
        event = EVENT_LABEL.get(plan.get("event"), plan.get("event"))
        out: list = [Text.assemble(("Vai para o GitHub como ", "bold"), (event, f"bold {ACCENT}")),
                     Text(f"{plan.get('repo')}#{plan.get('number')} @ {str(plan.get('head', ''))[:7]}")]
        if plan.get("blocked"):
            out.append(bullets([Text(r, BAD) for r in plan["blocked"]], "×", f"bold {BAD}"))
        if plan.get("blocked"):
            out += [Text("Nada foi enviado.", "bold")]
        if plan.get("warnings"):
            out.append(bullets([Text(w, WARN) for w in plan["warnings"]], "!", f"bold {WARN}"))
        for item in plan.get("items", []):
            if item["target"] == "skip":
                mark, color, state = "·", "default", "não vai"
            elif item["n"] in self.excluded:
                mark, color, state = "−", "default", "tirado"
            else:
                mark, color, state = "✓", OK, ""
            where = location(item) if item["target"] == "inline" else (
                "corpo da review" + (f" ({item['path']}:{item['line']})" if item.get("path") else ""))
            title = Text.assemble((f"{mark} {item['n']}  ", f"bold {color}"), (where, "bold"),
                                  (f"  {state}" if state else "", WARN))
            out += [blank(), bar_block(title, item["body"], color)]
            notes = list(item.get("notes", []))
            for other in item.get("similar", []):
                preview = (other.get("body") or "").splitlines()[0] if other.get("body") else ""
                who = f"@{other['author']}" if other.get("author") else "sua review pendente"
                notes.append(f"já há comentário de {who} nessas linhas: \"{preview}\" (não foi removido nada)")
            if notes:
                out.append(bullets([Text(n, WARN) for n in notes], "!", f"bold {WARN}"))
        if plan.get("body"):
            out += [blank(), bar_block("Corpo da review", plan["body"], ACCENT)]
        return out

    def keys(self):
        if self.plan.get("blocked"):
            return [("esc", "voltar")]
        return [("enter", "digitar enviar"), ("esc", "cancelar")]

    def handle(self, key):
        if key in ("escape", "q"):
            self.cancel() if not self.plan.get("blocked") else self.ui.pop()
        elif key == "enter" and not self.plan.get("blocked"):
            self.prompt()
        else:
            return False
        return True


class QuitScreen(Screen):
    suffix = "encerrar"

    def body(self, width):
        counts = self.ui.state()["counts"]
        out: list = [Text("Encerrar a revisão?", "bold"), blank(),
                     Text("O agente monta o diagnóstico. Encerrar não publica nada; o que não foi enviado fica "
                          "salvo na rodada.")]
        if counts["approved"]:
            approved = plural(counts["approved"], "achado aprovado", "achados aprovados")
            out += [blank(), Text(f"! Há {approved}. Se ainda não publicou, s leva ao resumo.", WARN)]
        return out

    def keys(self):
        return [("q", "encerrar com diagnóstico"), ("s", "resumo"), ("esc", "voltar")]

    def handle(self, key):
        ui = self.ui
        if key in ("q", "enter"):
            sent = ui.tell({"type": "quit"})
            ui.finish(sent)
        elif key == "s":
            ui.pop()
            if not isinstance(ui.top(), SummaryScreen):
                ui.push(SummaryScreen(ui))
        elif key == "escape":
            ui.pop()
        else:
            return False
        return True


class DiagnosisScreen(Screen):
    suffix = "diagnóstico"

    def __init__(self, ui, end: dict):
        super().__init__(ui)
        self.end = end

    def body(self, width):
        diagnosis = self.end.get("diagnosis") or {}
        counts = diagnosis.get("counts") or self.ui.state()["counts"]
        status = diagnosis.get("status", "")
        color = {"concluído": OK, "interrompido": WARN, "cobertura limitada": WARN}.get(status, "")
        out: list = []
        if status:
            out.append(Text(f"Review {status}", f"bold {color}"))
        out.append(Text(f"{counts.get('approved', 0)} aprovados · {counts.get('pending', 0)} pendentes · "
                        f"{counts.get('discarded', 0)} descartados · {counts.get('withdrawn', 0)} retirados"))
        published = [p for p in diagnosis.get("published") or [] if p]
        out.append(Text(f"Publicação: {published[-1].get('state') or published[-1].get('error') or ''}"
                        if published else "Nada publicado"))
        for title, key, color in (("Bloqueantes", "blocking", BAD), ("Não bloqueantes", "non_blocking", ACCENT),
                                  ("Questões pendentes", "open_questions", WARN), ("Áreas analisadas", "analyzed", OK),
                                  ("Áreas pouco analisadas", "not_analyzed", WARN), ("Limitações", "limits", WARN),
                                  ("Conhecimentos adquiridos", "learned", ACCENT)):
            items = diagnosis.get(key) or []
            if items:
                out += [blank(), heading(title, color), bullets([str(i) for i in items])]
        out += [blank(), Text("Sem achado não quer dizer sem defeito: o review cobre só o que está acima.")]
        return out

    def keys(self):
        return [("q", "fechar o painel")]

    def handle(self, key):
        if key in ("q", "enter", "escape"):
            self.ui.app.exit()
            return True
        return False


# --- aplicação ----------------------------------------------------------------------

class ReviewUi:
    """Uma rodada de review numa pasta. Pode ser reaberta: retoma de onde parou."""

    def __init__(self, run: Path):
        self.run = run
        self.inbox = channel.Reader(run / channel.TO_UI)
        self.info = store.meta(run)
        self.index = store.diff_index(run)
        self.show_nits = False
        self.all_keys = False
        self.stack: list[Screen] = []
        self.toast: tuple[str, str] | None = None
        self.waiting: Wait | None = None
        self.input: Ask | None = None
        self.allow_empty = False
        self.buffer = Buffer(multiline=True)
        self._state: dict | None = None
        self.revision = 0
        self._cache: tuple | None = None
        self.app = self.build()

    # estado ------------------------------------------------------------------------

    def state(self) -> dict:
        if self._state is None:
            self._state = store.state(self.run)
        return self._state

    def changed(self) -> None:
        self._state = None
        self.revision += 1

    def entry(self, fid: str) -> dict:
        return next(f for f in self.state()["findings"] if f["fid"] == fid)

    def visible(self) -> list[dict]:
        return [f for f in self.state()["findings"]
                if self.show_nits or f["current"].get("severity") != "nit" or f["source"] == "user"]

    # canal -------------------------------------------------------------------------

    def tell(self, message: dict) -> dict:
        sent = channel.send(self.run / channel.TO_AGENT, message)
        self.changed()
        return sent

    def wait(self, action_id: str | None, types: set[str], label: str, on_reply: Callable[[dict], None]) -> None:
        """Espera a resposta do agente sem travar a tela; `on_reply` recebe a mensagem."""
        self.waiting = Wait(action_id, types, label, on_reply, time.monotonic())
        self.app.invalidate()

    async def poll(self) -> None:
        while True:
            messages = self.inbox.read()
            if messages:
                self.changed()
                # Achados que chegam junto com o briefing são a carga inicial, não novidade.
                quiet = any(m.get("type") == "briefing" for m in messages)
                for message in messages:
                    self.dispatch(message, quiet)
                self.app.invalidate()
            await asyncio.sleep(0.2)

    def dispatch(self, message: dict, quiet: bool = False) -> None:
        waiting = self.waiting
        if (waiting and message.get("type") in waiting.types
                and (waiting.action_id is None or message.get("reply_to") in (waiting.action_id, None))):
            self.waiting = None
            waiting.on_reply(message)
            top = self.top()
            if top and self.waiting is None and self.input is None:
                top.entered()
            return
        kind = message.get("type")
        if quiet and kind == "finding":
            return
        if kind == "finding":
            versions = len(self.entry(message["fid"])["versions"])
            note = f": {message['note']}" if message.get("note") else ""
            self.notify(f"◆ achado {'atualizado' if versions > 1 else 'novo'} · {message.get('title')}{note}", "info")
        elif kind == "withdraw":
            self.notify(f"⊘ achado retirado pela IA: {message.get('reason', '')}", "warn")
        elif kind in ("notice", "reply"):
            self.notify(message.get("text", ""), "warn" if kind == "notice" else "info")

    # pilha de telas ------------------------------------------------------------------

    def top(self) -> Screen | None:
        return self.stack[-1] if self.stack else None

    def push(self, screen: Screen) -> None:
        self.stack.append(screen)
        self.revision += 1
        screen.entered()

    def pop(self) -> None:
        self.close_input()
        if len(self.stack) > 1:
            self.stack.pop()
        self.revision += 1
        top = self.top()
        if top and self.waiting is None:
            top.entered()

    def notify(self, text: str, kind: str = "info") -> None:
        self.toast = (text, kind)
        self.app.invalidate()

    # entrada de texto -----------------------------------------------------------------

    def ask(self, label: str, on_submit: Callable[[str], None], *, default: str = "",
            on_cancel: Callable[[], None] | None = None, keys: list[tuple[str, str]] | None = None,
            validate: Callable[[str], str | None] | None = None, allow_empty: bool = False) -> None:
        """Abre o campo de texto no rodapé. Enter envia, alt+enter quebra a linha, esc desiste."""
        self.input = Ask(label, on_submit, on_cancel,
                         keys or [("enter", "enviar"), ("alt+enter", "nova linha"), ("esc", "voltar")], validate)
        self.allow_empty = allow_empty
        self.buffer.reset()
        self.buffer.insert_text(default)
        self.app.layout.focus(self.input_window)
        self.revision += 1

    def close_input(self) -> None:
        self.input = None
        self.buffer.reset()
        try:
            self.app.layout.focus(self.body_window)
        except ValueError:
            pass

    def submit(self) -> None:
        spec = self.input
        if spec is None:
            return
        text = self.buffer.text
        if not text.strip() and not self.allow_empty and spec.on_cancel is not None:
            self.cancel()
            return
        if spec.validate:
            problem = spec.validate(text)
            if problem:
                self.notify(problem, "warn")
                return
        self.close_input()
        self.toast = None
        spec.on_submit(text)
        self.revision += 1

    def cancel(self) -> None:
        spec = self.input
        self.close_input()
        if spec and spec.on_cancel:
            spec.on_cancel()
        self.revision += 1

    def ask_location(self, path: str, on_done: Callable[[tuple], None], *, allow_whole: bool = False,
                     on_cancel: Callable[[], None] | None = None) -> None:
        hint = "Trecho: 24, R22-24 ou L23" + (" (enter: o arquivo todo)" if allow_whole else "")

        def check(text: str) -> str | None:
            if not text.strip():
                return None if allow_whole else "diga a linha: 24, R22-24 ou L23"
            try:
                line, side, start = review_diff.parse_spec(text)
            except ValueError as error:
                return str(error)
            problem = review_diff.validate(self.index, path, line, side, start)
            return None if allow_whole else problem

        def done(text: str):
            on_done((None, None, None) if not text.strip() else review_diff.parse_spec(text))

        self.ask(hint, done, on_cancel=on_cancel or (lambda: None), validate=check, allow_empty=True,
                 keys=[("enter", "confirma"), ("esc", "voltar")])

    # ações compartilhadas -----------------------------------------------------------------

    def open_findings(self, position: int) -> None:
        self.push(FindingScreen(self, position))

    def accept(self, entry: dict) -> None:
        if entry["current"].get("requires_check"):
            self.push(CheckScreen(self, entry["fid"]))
            return
        self.approve(entry, "✓ aprovado: mérito técnico e texto desta versão")

    def approve(self, entry: dict, message: str) -> None:
        self.tell({"type": "decide", "fid": entry["fid"], "vid": entry["current"]["vid"], "decision": "accept"})
        self.notify(message, "ok")

    def edit(self, entry: dict) -> None:
        current = entry["current"].get("comment") or ""

        def save(text: str):
            if text.strip() == current.strip():
                self.notify("sem mudança")
                return
            self.tell({"type": "edit", "fid": entry["fid"], "comment": text.strip()})
            self.notify("✎ nova versão sua · o texto precisa de nova aprovação (a)", "warn")

        self.ask("Editar o comentário", save, default=current, on_cancel=lambda: self.notify("sem mudança"),
                 keys=[("enter", "salvar"), ("alt+enter", "nova linha"), ("ctrl+x ctrl+e", "editor"),
                       ("esc", "desistir")])

    def open_code(self, version: dict) -> None:
        if not version.get("path"):
            self.notify(f"comentário geral · {self.info.get('url', '')}")
            return
        url = github.file_url(self.info, version["path"], version["line"], version.get("side") or "RIGHT")
        worktree = self.info.get("worktree")
        editor = os.environ.get("EDITOR")
        opened = []
        if worktree and editor and os.environ.get("TMUX") and version.get("side") != "LEFT":
            path = Path(worktree) / version["path"]
            subprocess.run(["tmux", "new-window", "-n", "pr-code", f"{editor} +{version['line']} '{path}'"],
                           capture_output=True)
            opened.append(f"{Path(editor).name} na janela pr-code")
        opener = shutil.which("wslview") or shutil.which("xdg-open")
        if opener:
            subprocess.Popen([opener, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            opened.append("navegador")
        self.notify(("aberto: " + ", ".join(opened) + " · " if opened else "") + url)

    @staticmethod
    def sendable(plan: dict, excluded: set[int]) -> bool:
        items = [i for i in plan.get("items", []) if i["target"] in ("inline", "body") and i["n"] not in excluded]
        return bool(items or plan.get("event") != "PENDING" or plan.get("body"))

    def comment_block(self, entry: dict, title: str) -> Bar:
        version = entry["current"]
        author = "você" if version["by"] == "user" else "IA"
        tags = [f"v{len(entry['versions'])}", author] + (["humanizado ✓"] if version.get("humanized") else [])
        return bar_block(Text.assemble((title, f"bold {ACCENT}"), (f"  {' · '.join(tags)}", "")),
                         version.get("comment") or "", ACCENT)

    @staticmethod
    def result_line(result: dict) -> Text:
        sent = sum(1 for i in result.get("items", []) if i.get("status") == "sent")
        if result.get("ok"):
            state = {"PENDING": "review pendente criada; envie pelo GitHub quando quiser"}.get(
                result.get("state"), result.get("state") or "")
            return Text(f"✓ {plural(sent, 'comentário enviado', 'comentários enviados')} · {state}", OK)
        return Text(f"× publicação incompleta: {result.get('error') or 'itens recusados'}"
                    + (f" · {sent} enviado(s)" if sent else ""), BAD)

    def result_view(self, result: dict) -> list:
        out: list = [self.result_line(result)]
        for item in result.get("items", []):
            if item.get("status") == "failed":
                out.append(Text(f"× {location(item)}: {item.get('error')}", BAD))
        if not result.get("ok"):
            out.append(Text("O que não foi enviado continua aprovado aqui; dá para tentar de novo."))
        if result.get("url"):
            out.append(Text(result["url"], ACCENT))
        return out

    # início e retomada -------------------------------------------------------------------

    def boot(self) -> None:
        history = self.inbox.read()
        current = self.state()
        if current["finished"]:
            end = next(m for m in reversed(history) if m.get("type") == "end")
            self.push(DiagnosisScreen(self, end))
            return
        self.push(HomeScreen(self))
        if store.read_jsonl(self.run / channel.TO_AGENT):
            counts = current["counts"]
            self.notify(f"retomando · {counts['approved']} aprovados, {counts['pending']} pendentes, "
                        f"{counts['discarded']} descartados")
        if not current["briefing"]:
            self.wait(None, {"briefing"}, "preparando o briefing", lambda _m: None)
            return
        if current["waiting_for"]:
            self.resume(current["waiting_for"])

    def resume(self, action: dict) -> None:
        """Ao reabrir, mostra a resposta que ficou devendo (se o agente ainda não respondeu, espera)."""
        kind = action["type"]
        if kind == "quit":
            self.finish(action)
        elif kind in ("chat", "perspective", "learn"):
            context = action.get("context") or {"kind": "briefing"}
            screen = ThreadScreen(self, kind, context, self.context_label(context))
            self.stack.append(screen)
            screen.scroll = 10 ** 6
            self.wait(action["id"], {"reply"}, "aguardando o agente", lambda _r: screen.replied())
        elif kind == "refine":
            screen = RefineScreen(self, action["fid"])
            screen.base, screen.base_text = action.get("base"), action.get("base_text")
            screen.instruction = action.get("instruction", "")
            self.stack.append(screen)
            self.wait(action["id"], {"proposal"}, "refinando", screen.received)
        elif kind == "check":
            screen = CheckScreen(self, action["fid"])
            screen.answer = action.get("answer", "")
            self.stack.append(screen)
            self.wait(action["id"], {"check_result"}, "conferindo", screen.received)
        elif kind in ("publish_request", "publish_confirm"):
            summary = SummaryScreen(self)
            self.stack.append(summary)
            if kind == "publish_request":
                self.wait(action["id"], {"publish_plan", "notice"}, "conferindo o PR no GitHub", summary.planned)
            else:
                def done(message: dict):
                    if message["type"] == "notice":
                        self.notify(message.get("text", ""), "warn")
                    else:
                        summary.result = message.get("result") or {}
                        self.notify(self.result_line(summary.result).plain,
                                    "ok" if summary.result.get("ok") else "bad")
                self.wait(action["id"], {"publish_result", "notice"}, "enviando para o GitHub", done)

    def context_label(self, context: dict) -> str:
        if context.get("kind") == "finding":
            try:
                return self.entry(context["fid"])["current"].get("title", "")
            except StopIteration:
                return "achado"
        if context.get("kind") == "code":
            return context["path"] if context.get("line") is None else location(context)
        return "Visão geral do PR"

    def finish(self, action: dict) -> None:
        def ended(end: dict):
            self.stack = []
            self.push(DiagnosisScreen(self, end))
        self.wait(action["id"], {"end"}, "montando o diagnóstico (ctrl+c sai sem ele)", ended)

    # desenho ------------------------------------------------------------------------------

    def columns(self) -> int:
        try:
            return self.app.output.get_size().columns
        except Exception:
            return shutil.get_terminal_size().columns

    def rows(self) -> int:
        try:
            return self.app.output.get_size().rows
        except Exception:
            return shutil.get_terminal_size().lines

    def width(self) -> int:
        return max(20, min(self.columns() - 2, MAX_WIDTH))

    def header_text(self):
        screen = self.top()
        width = self.width()
        left = Text.assemble(("assist-review", "bold"), (f" / {task_key(self.info)}", ""),
                             (f" / {screen.suffix}" if screen and screen.suffix else "", ""))
        right = Text(screen.right() if screen else "", "bold")
        pad = width - left.cell_len - right.cell_len
        line = Text.assemble(left, " " * max(2, pad), right) if pad >= 2 else Group(left, right)
        lines = render(Padding(Group(line, Text("─" * width, RULE)), (0, 1)), width + 2)
        return self.join(lines)

    def body_lines(self) -> tuple[list[list], tuple[int, int] | None]:
        screen = self.top()
        width = self.width()
        key = (id(screen), self.revision, width, self.show_nits)
        if self._cache and self._cache[0] == key:
            return self._cache[1], self._cache[2]
        lines: list[list] = []
        focus = None
        for block in (screen.body(width) if screen else []):
            target = block.renderable if isinstance(block, Focus) else block
            rendered = render(Padding(target, (0, 1)), width + 2)
            if isinstance(block, Focus):
                focus = (len(lines), len(lines) + len(rendered))
            lines += rendered
        self._cache = (key, lines, focus)
        return lines, focus

    def body_height(self) -> int:
        info = self.body_window.render_info
        return info.window_height if info else max(5, self.app.output.get_size().rows - 6)

    def body_text(self):
        screen = self.top()
        lines, focus = self.body_lines()
        height = self.body_height()
        if screen:
            if focus and screen.follow:
                start, end = focus
                if start < screen.scroll:
                    screen.scroll = start
                elif end > screen.scroll + height:
                    screen.scroll = end - height
                screen.follow = False
            # screen.scroll guarda o desejado (10**6 = o fim); a altura muda quando o campo de texto abre.
            lines = lines[self.offset(screen, len(lines), height):]
        return self.join(lines)

    @staticmethod
    def offset(screen: Screen, total: int, height: int) -> int:
        return max(0, min(screen.scroll, total - height))

    @staticmethod
    def join(lines: list[list]) -> list:
        out: list = []
        for number, line in enumerate(lines):
            if number:
                out.append(("", "\n"))
            out += line
        return out

    def status_text(self):
        """Linha de estado: espera pelo agente ou aviso da última ação, e a posição da rolagem."""
        rows: list = []
        if self.waiting:
            elapsed = int(time.monotonic() - self.waiting.started)
            frame = SPINNER[int(time.monotonic() * 10) % len(SPINNER)]
            rows.append(Text.assemble((f"{frame} ", ACCENT), f"{self.waiting.label} · {elapsed}s"))
        elif self.toast:
            text, kind = self.toast
            rows.append(Text(text, {"ok": OK, "warn": WARN, "bad": BAD}.get(kind, "")))
        screen = self.top()
        if screen:
            lines, _ = self.body_lines()
            height = self.body_height()
            if len(lines) > height:
                first = self.offset(screen, len(lines), height) + 1
                last = min(len(lines), first - 1 + height)
                arrows = ("↑" if first > 1 else " ") + ("↓" if last < len(lines) else " ")
                rows.append(Text(f"{arrows} linhas {first}-{last} de {len(lines)}"))
        if not rows:
            return [("", "")]
        return self.join(render(Padding(Group(*rows), (0, 1)), self.width() + 2))

    def keys_text(self):
        if self.waiting:
            pairs = [("↑↓", "rolar"), ("ctrl+c", "sair sem esperar")]
        elif self.input:
            pairs = self.input.keys
        else:
            screen = self.top()
            pairs = screen.keys() if screen else []
        width = self.columns() - 2
        if self.rows() < COMPACT_ROWS and not self.all_keys and not self.input:
            # Pane baixo: uma linha de atalhos e o "?" para ver os outros; sobra espaço para o conteúdo.
            room = width - len("? atalhos") - 3
            fitted, used = [], 0
            for key, label in pairs:
                size = len(key) + 1 + len(label) + (3 if fitted else 0)
                if used + size > room:
                    break
                fitted.append((key, label))
                used += size
            if len(fitted) < len(pairs):
                pairs = fitted + [("?", "atalhos")]
        parts: list = [("", " ")]
        used = 0
        for index, (key, label) in enumerate(pairs):
            size = len(key) + 1 + len(label)
            if index and used + 3 + size > width:
                parts.append(("", "\n "))
                used = 0
            elif index:
                parts.append(("class:sep", " · "))
                used += 3
            parts += [("class:key", key), ("", f" {label}")]
            used += size
        return parts

    def input_label(self):
        return [("", " "), ("class:input-label", self.input.label if self.input else "")]

    def build(self) -> Application:
        typing = Condition(lambda: self.input is not None)
        waiting = Condition(lambda: self.waiting is not None)
        bindings = KeyBindings()

        @bindings.add("c-c")
        def _interrupt(event):
            if self.waiting or isinstance(self.top(), (QuitScreen, DiagnosisScreen)):
                event.app.exit()
            else:
                self.close_input()
                self.push(QuitScreen(self))

        @bindings.add("pageup")
        def _page_up(event):
            self.scroll_by(-max(1, self.body_height() - 2))

        @bindings.add("pagedown")
        def _page_down(event):
            self.scroll_by(max(1, self.body_height() - 2))

        @bindings.add("enter", filter=typing & ~waiting)
        def _submit(event):
            self.submit()

        # Alt+Enter chega como esc seguido de enter; por isso o esc sozinho espera um instante.
        @bindings.add("escape", "enter", filter=typing)
        def _newline(event):
            event.current_buffer.insert_text("\n")

        @bindings.add("escape", filter=typing, eager=False)
        def _cancel(event):
            self.cancel()

        @bindings.add("c-x", "c-e", filter=typing)
        def _editor(event):
            event.current_buffer.open_in_editor()

        @bindings.add(Keys.Any, filter=~typing)
        def _key(event):
            self.on_key(event.key_sequence[0])

        self.body_window = Window(FormattedTextControl(self.body_text, focusable=True), wrap_lines=False,
                                  always_hide_cursor=True)
        self.input_window = Window(
            BufferControl(self.buffer), wrap_lines=True, height=Dimension(min=1, max=8),
            get_line_prefix=lambda line, wrap: [("class:arrow", " ❯ " if line == 0 and not wrap else "   ")],
            dont_extend_height=True,
        )
        input_area = ConditionalContainer(HSplit([
            Window(FormattedTextControl(lambda: [("class:rule", "─" * self.columns())]), height=1),
            Window(FormattedTextControl(self.input_label), height=1),
            self.input_window,
        ]), filter=typing)
        layout = Layout(HSplit([
            Window(FormattedTextControl(self.header_text), dont_extend_height=True),
            self.body_window,
            input_area,
            Window(FormattedTextControl(self.status_text), dont_extend_height=True,
                   height=Dimension(min=1, max=5)),
            Window(FormattedTextControl(self.keys_text), dont_extend_height=True),
        ]), focused_element=self.body_window)
        app = Application(layout=layout, key_bindings=bindings, style=STYLE, full_screen=True,
                          refresh_interval=0.2, mouse_support=False)
        app.timeoutlen = 0.35
        app.ttimeoutlen = 0.05
        return app

    def scroll_by(self, lines: int) -> None:
        screen = self.top()
        if screen:
            total = len(self.body_lines()[0])
            screen.scroll = max(0, self.offset(screen, total, self.body_height()) + lines)

    def on_key(self, pressed) -> None:
        key = pressed.key
        name = key.value if isinstance(key, Keys) else key
        name = {"c-m": "enter", "c-j": "enter", "c-i": "tab"}.get(name, name)
        screen = self.top()
        if screen is None:
            return
        if self.waiting:
            if name in ("up", "down", "k", "j"):
                self.scroll_by(-1 if name in ("up", "k") else 1)
            return
        self.toast = None
        if name == "?":
            self.all_keys = not self.all_keys
        if not screen.handle(name):
            if name in ("up", "k"):
                self.scroll_by(-1)
            elif name in ("down", "j", " "):
                self.scroll_by(1 if name != " " else max(1, self.body_height() - 2))
            elif name == "home":
                screen.scroll = 0
            elif name == "end":
                screen.scroll = 10 ** 6
        self.revision += 1

    def main(self) -> None:
        def start():
            self.app.create_background_task(self.poll())
            self.boot()
        self.app.run(pre_run=start)
