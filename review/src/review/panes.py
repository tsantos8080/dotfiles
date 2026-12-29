"""A tela única do review, no estilo do Lazygit e do Lazydocker: cinco painéis sempre à vista.

    ┌─ 1 PRs · Para mim ─────┐┌─ 4 src/pantry.py +12 −3 ─────────────────────────┐
    │ Direto Para mim Time … ││ @@ -20,6 +20,9 @@                                 │
    │❯ ● #12443 fix(opens…   ││▶   23 + def apply_coupon(total, code):            │
    └────────────────────────┘│    24 +     ...                                   │
    ┌─ 2 Arquivos 3 ─────────┐└──────────────────────────────────────────────────┘
    │❯ ● 1 pantry.py   +12 −3│┌─ 5 Achado 01/02 ──────────────────────────────────┐
    └────────────────────────┘│ Problema ...                                      │
    ┌─ 3 Achados 1/2 ────────┐│                                                   │
    │❯ ○ BAIXA CAFE5 dá desc…││                                                   │
    └────────────────────────┘└──────────────────────────────────────────────────┘

1 PRs: as abas do config.toml (`[`/`]`, ou ←→ com o foco nele) e o estado
  local de cada PR. Mover a seleção carrega o PR nos outros painéis, depois de
  uma pausa curta (debounce) para não buscar cada PR por onde o cursor passa.
2 Arquivos e 4 Diff: vêm da rodada, se o PR já foi analisado; senão, direto
  do `gh pr diff` (cache em memória de alguns minutos). Dá para ler o código
  de qualquer PR antes de decidir analisar.
3 Achados e 5 Detalhe: os achados da rodada e o detalhe do escolhido, o
  briefing (`b`) ou, sem análise, a descrição do PR.

Tab, 1-5 trocam o foco; ↑↓ andam no painel com foco; `?` abre o menu com as
ações do painel e, depois de uma linha em branco, as globais. O que pede texto
ou conferência (conversa, refino, check, resumo, plano de envio, comentário
seu) abre por cima, em tela cheia, com as telas do núcleo (review_ui), e volta
com esc. `q` sai do review; a rodada fica salva.

O desenho do detalhe e do briefing é o mesmo das telas do núcleo
(FindingScreen.body e HomeScreen.body), renderizado na largura do painel.
"""

from __future__ import annotations

import json
import re
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import NamedTuple
from pathlib import Path

import review_channel as channel
import review_diff
import review_github as github
import review_store as store
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.data_structures import Point
from prompt_toolkit.filters import Condition
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.layout import (BufferControl, ConditionalContainer, Float, FloatContainer, FormattedTextControl,
                                   HSplit, Layout, ScrollOffsets, VSplit, Window)
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.styles import Style, merge_styles
from prompt_toolkit.styles.defaults import PYGMENTS_DEFAULT_STYLE
from prompt_toolkit.utils import get_cwidth
from pygments import lex
from pygments.lexers import PhpLexer, TextLexer, get_lexer_for_filename
from pygments.util import ClassNotFound
from collections import deque

from review_ui import (ACCENT, SEVERITY, SPINNER, WARN, bar_block, blank, bullets, heading, location_view,
                       section, status_text, STYLE, CommentScreen, DetailsScreen, DiagnosisScreen, EvidenceScreen,
                       Group, HomeScreen, Padding, QuitScreen, RefineScreen, Screen, SummaryScreen,
                       Text, ThreadScreen, VersionsScreen, location, plural, render)

from review import copying, prmeta, runs, slots
from review.config import Config
from review.home import LOCAL, Item, PrList
from review.markdown import ReplyMarkdown, markdownify
from review.ui import StandaloneUi

PRS, FILES, FINDINGS, DIFF, DETAIL = range(5)
NAMES = ["PRs", "Arquivos", "Achados", "Diff", "Detalhe"]
LEFT_SHARE = 0.32
LINE_CLASS = {"+": "class:diff.line.added", "-": "class:diff.line.removed", " ": ""}
MIN_COLUMNS = 90   # abaixo disso (ou de MIN_ROWS), um painel por vez, o do foco
MIN_ROWS = 20
DEBOUNCE = 0.3     # segundos parado num PR antes de carregá-lo
PREVIEW_TTL = 300  # segundos que o diff buscado pelo gh vale em memória
# Enquanto o agente trabalha, o núcleo só deixa rolar; nos painéis, navegar e mexer na lista também valem.
NAVIGATION = {"tab", "s-tab", "left", "right", "1", "2", "3", "4", "5", "up", "down", "j", "k", "home", "end",
              "b", "?", "q", "[", "]", "+", "_", "w", "/", "escape", "enter", "y", "Y", "V", "i", " "}
CODE_KINDS = ("+", "-", " ")
CARD_STATUS = {"pending": "pendente", "approved": "aprovado ✓", "discarded": "descartado"}
MODAL_SCREENS = (CommentScreen, RefineScreen)  # abrem numa caixa no meio, com os painéis à vista atrás
MENU_KEYS = {"←": "left", "→": "right"}  # tecla mostrada no menu e o nome que a tela recebe
WAIT_LABELS = {"pensando": "Respondendo a conversa", "preparando a explicação": "Preparando a explicação"}
PR_ACTIONS = {"a", "r", "x", "enter"}  # do painel 1, também durante uma espera
VIEW_FIELDS = ("number,title,body,author,headRefName,baseRefName,additions,deletions,changedFiles,isDraft,url,"
               "labels,createdAt,headRefOid,latestReviews,reviewRequests,statusCheckRollup,comments")

SEVERITY_TAG = {"critical": ("CRÍT", "class:sev.critical"), "high": ("ALTA", "class:sev.high"),
                "medium": ("MÉD", "class:sev.medium"), "low": ("BAIXA", "class:sev.low"),
                "nit": ("nit", "class:sev.nit")}
STATUS_MARK = {"approved": ("✓", "class:st.approved"), "pending": ("○", "class:st.pending"),
               "discarded": ("×", "class:st.discarded"), "withdrawn": ("⊘", "class:st.discarded")}
ROW_MARK = {runs.QUEUED: ("◔", "class:status.queued"), runs.ANALYZING: ("◑", "class:status.analyzing"),
            runs.WAITING: ("●", "class:status.waiting"), runs.REVIEWING: ("◕", "class:status.reviewing"),
            runs.PUBLISHED: ("✓", "class:status.published"), runs.FAILED: ("×", "class:status.failed")}

# O prompt_toolkit traz o tema claro padrão do Pygments (azul-escuro #19177c nas variáveis, cinza #666666 nos
# operadores), ilegível em fundo escuro. "noinherit" zera cada regra dele; a paleta abaixo usa só cores ANSI,
# que seguem o tema do terminal. As classes do Pygments são o nome completo do token: string é
# pygments.literal.string, número é pygments.literal.number.
PYGMENTS_RESET = Style.from_dict({key: "noinherit" for key in PYGMENTS_DEFAULT_STYLE})
CODE_COLORS = {
    "pygments.keyword": "ansimagenta", "pygments.keyword.type": "ansibrightmagenta",
    "pygments.keyword.constant": "ansibrightmagenta", "pygments.operator.word": "ansimagenta",
    "pygments.name.function": "ansibrightblue", "pygments.name.function.magic": "ansibrightblue",
    "pygments.name.class": "ansibrightblue bold", "pygments.name.namespace": "ansibrightblue",
    "pygments.name.exception": "ansibrightblue bold", "pygments.name.builtin": "ansicyan",
    "pygments.name.builtin.pseudo": "ansibrightmagenta", "pygments.name.variable": "ansibrightcyan",
    "pygments.name.attribute": "ansicyan", "pygments.name.property": "ansicyan", "pygments.name.tag": "ansimagenta",
    "pygments.name.decorator": "ansicyan", "pygments.name.constant": "ansibrightyellow",
    "pygments.name.label": "ansicyan", "pygments.name.entity": "ansibrightyellow",
    "pygments.literal.string": "ansiyellow", "pygments.literal.string.escape": "ansibrightyellow",
    "pygments.literal.string.interpol": "ansibrightyellow", "pygments.literal.string.doc": "ansibrightblack italic",
    "pygments.literal.number": "ansibrightyellow", "pygments.comment": "ansibrightblack italic",
    "pygments.comment.preproc": "ansibrightblack", "pygments.error": "ansired",
}
CODE_STYLE = Style.from_dict(CODE_COLORS)

PANES_STYLE = merge_styles([STYLE, PYGMENTS_RESET, CODE_STYLE, Style.from_dict({
    "pane.border": "ansibrightblack", "pane.title": "",
    "pane.focused pane.border": "ansigreen bold", "pane.focused pane.title": "ansigreen bold",
    "pane.counter": "", "pane.focused pane.counter": "ansigreen",
    "dir": "ansibrightblue", "tree": "ansibrightblack", "file.current": "ansicyan",
    "muted": "ansibrightblack", "cursor": "ansicyan bold", "selected": "noreverse bold", "folder": "ansibrightblack",
    "added": "ansigreen", "removed": "ansired", "status": "ansiyellow", "draft": "ansibrightblack",
    "tab.current": "ansigreen bold", "tab.other": "", "tab.sep": "ansibrightblack", "title": "bold",
    "status.queued": "ansiyellow", "status.analyzing": "ansicyan", "status.waiting": "ansigreen bold",
    "status.reviewing": "ansigreen", "status.published": "ansigreen", "status.failed": "ansired",
    "sev.critical": "ansired bold", "sev.high": "ansired", "sev.medium": "ansiyellow", "sev.low": "", "sev.nit": "",
    "st.approved": "ansigreen", "st.pending": "bold", "st.discarded": "ansibrightblack",
    "st.invalid": "ansiyellow bold",
    "mark.finding": "ansiyellow bold", "mark.approved": "ansigreen bold", "mark.user": "ansicyan bold",
    "mark.dim": "ansibrightblack", "mark.selected": "ansicyan bold",
    "diff.hunk": "ansicyan", "diff.number": "#8a8a8a", "diff.cursor": "reverse",
    "diff.sign.added": "ansibrightgreen bold", "diff.sign.removed": "ansibrightred bold",
    # Fundo da linha inteira, como no delta: verde e vermelho escuros da paleta de 256 cores (22 e 52), com o
    # realce do Pygments por cima. O prompt_toolkit desenha em 256 cores, então um tom mais suave em hex
    # viraria cinza.
    # Fundo escuro e sutil, como o do delta. Só com cor de 24 bits (TRUE_COLOR); em 256 cores, veja DIFF_256.
    "diff.line.added": "bg:#0b2612", "diff.line.removed": "bg:#2a0d0d",
    # Popups (o menu do ?). As classes não podem começar por "menu": o prompt_toolkit tem um estilo padrão
    # "menu" (bg:#888888) para o menu de barra dele, e ele valeria em todo "menu.*". Fundo sólido em todas as
    # células; o item escolhido troca fundo e texto juntos, para tecla e descrição ficarem legíveis.
    "popup": "bg:#1c1c1c #e4e4e4", "popup.border": "bg:#1c1c1c #5fd7ff bold",
    "popup.title": "bg:#1c1c1c #ffffff bold", "popup.key": "bg:#1c1c1c #ffd75f bold",
    "popup.text": "bg:#1c1c1c #e4e4e4", "popup.selected": "bg:#005f87 #ffffff bold noreverse",
    # Ação que não vale agora: continua no menu, riscada e apagada (depois de selected, para valer sobre ele).
    "review.approved": "ansigreen bold", "review.changes": "ansired bold", "review.author": "ansibrightblack",
    "letter.modified": "ansiyellow", "letter.added": "ansigreen", "letter.removed": "ansired",
    "letter.renamed": "ansicyan",
    # Linha escolhida da árvore: fundo na largura toda; mais forte com o foco no painel.
    "tree.line": "bg:#3a3a3a", "tree.focused": "bg:#005f87 #ffffff", "file.read": "ansigreen",
    "file.read.name": "ansibrightblack",
    # Cards inline no diff: recuo e barra discreta, fundo levemente diferente do código.
    "card": "bg:#1c1c1c #bcbcbc", "card.bar": "bg:#1c1c1c ansibrightblack", "card.title": "bg:#1c1c1c bold #e4e4e4",
    "card.user": "bg:#1c1c1c ansicyan", "diff.selected": "bg:#005f87 #ffffff",
    "step": "", "step.key": "ansicyan bold", "step.done": "ansigreen",
    "popup.disabled": "#767676 strike nobold", "popup.hint": "bg:#1c1c1c #8a8a8a italic",
    "activity": "ansibrightblack", "activity.now": "", "activity.ok": "ansigreen", "activity.bad": "ansired",
})])

EMPTY_COUNTS = {"approved": 0, "pending": 0, "discarded": 0, "withdrawn": 0, "blocking_approved": 0, "own": 0,
                "invalidated": 0, "total": 0}


# Terminal sem cor de 24 bits: o prompt_toolkit levaria #0b2612 ao cinza mais próximo da paleta de 256 (quase
# preto). Os mais escuros que ainda são verde e vermelho nessa paleta são o 22 e o 52.
TRUE_COLOR = os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit")
DIFF_256 = Style.from_dict({"diff.line.added": "bg:#005f00", "diff.line.removed": "bg:#5f0000"})


def fetch_preview(item: Item, with_diff: bool = True) -> tuple[dict, dict]:
    """Descrição, autoria, revisões e checks (`gh pr view`) e, se pedido, o diff (`gh pr diff`). Só leitura.
    PR já analisado tem o diff na rodada: aí vem só o view."""
    view = github.gh("pr", "view", str(item.number), "-R", f"{item.owner}/{item.repo}", "--json", VIEW_FIELDS)
    return view, review_diff.parse(github.fetch_diff(item.pr())) if with_diff else {}


@dataclass
class Row:
    """Uma linha do painel de diff: cabeçalho de hunk, linha de código ou aviso."""
    kind: str                 # "hunk", "+", "-", " ", "note" ou "card" (achado inline, fora do código)
    text: str = ""
    old: int | None = None
    new: int | None = None
    tokens: list | None = None  # fragmentos realçados do código

    def line(self, side: str) -> int | None:
        return self.old if side == "LEFT" else self.new


def remap(old: list, new: list, index: int | None) -> int:
    """Índice da mesma linha de código na lista nova (com ou sem cards)."""
    if index is None or not 0 <= index < len(old):
        return 0
    row = old[index]
    if row.kind == "card":  # não devia acontecer: o cursor pula os cards
        row = next((r for r in reversed(old[:index]) if r.kind != "card"), row)
    for number, candidate in enumerate(new):
        if candidate is row:
            return number
    return min(index, max(0, len(new) - 1))


def lexer_for(path: str):
    """Lexer do arquivo. Hunk de PHP quase nunca começa com <?php: startinline faz o lexer já começar no código."""
    if path.lower().endswith(".php"):
        return PhpLexer(startinline=True, stripnl=False, ensurenl=False)
    try:
        return get_lexer_for_filename(path, stripnl=False, ensurenl=False, startinline=True)
    except ClassNotFound:
        return TextLexer(stripnl=False, ensurenl=False)


def highlight(lines: list[str], path: str) -> list[list[tuple[str, str]]]:
    """Realça as linhas juntas (o lexer vê o contexto do hunk) e devolve os fragmentos de cada uma."""
    out: list[list[tuple[str, str]]] = [[]]
    for token, value in lex("\n".join(lines), lexer_for(path)):
        style = "class:pygments." + ".".join(token).lower() if token else ""
        for index, part in enumerate(value.split("\n")):
            if index:
                out.append([])
            if part:
                out[-1].append((style, part.replace("\t", "    ")))
    out += [[] for _ in range(len(lines) - len(out))]
    return out[: len(lines)]


def hunk_tokens(lines: list[dict], path: str) -> list[list[tuple[str, str]]]:
    """Realça cada lado do hunk como o código era (contexto e -) e como ficou (contexto e +).

    Lexar as linhas misturadas confundiria o lexer: uma string aberta numa linha removida
    "continuaria" na adicionada.
    """
    out: list = [None] * len(lines)
    for kinds in ((" ", "+"), ("-",)):
        side = (" ", "-") if kinds == ("-",) else kinds
        picked = [n for n, item in enumerate(lines) if item["kind"] in side]
        for n, fragments in zip(picked, highlight([lines[n]["text"] for n in picked], path)):
            if lines[n]["kind"] in kinds:
                out[n] = fragments
    return [fragments or [] for fragments in out]


def diff_rows(entry: dict, path: str) -> list[Row]:
    if entry.get("binary"):
        return [Row("note", "Arquivo binário: sem linhas para mostrar.")]
    if not entry.get("hunks"):
        return [Row("note", "Sem linhas alteradas (renomeado ou só permissão).")]
    rows: list[Row] = []
    for hunk in entry["hunks"]:
        rows.append(Row("hunk", hunk["header"]))
        rows += [Row(item["kind"], item["text"], item["old"], item["new"], fragments)
                 for item, fragments in zip(hunk["lines"], hunk_tokens(hunk["lines"], path))]
    return rows


@dataclass
class TreeRow:
    """Uma linha do painel de arquivos: pasta (que recolhe) ou arquivo."""
    kind: str          # "dir" ou "file"
    key: str           # caminho do arquivo, ou da pasta terminado em "/"
    label: str
    depth: int
    files: list[str]   # arquivos dentro da pasta (ou o próprio arquivo)


FILE_LETTER = {"modified": ("M", "class:letter.modified"), "added": ("A", "class:letter.added"),
               "deleted": ("D", "class:letter.removed"), "removed": ("D", "class:letter.removed"),
               "renamed": ("R", "class:letter.renamed")}


def build_tree(paths: list[str]) -> list[TreeRow]:
    """Árvore dos arquivos do diff: pastas antes de arquivos, na ordem do diff. Pasta com uma única subpasta e
    nada mais vira uma linha só (app/Modules/Financial), como no Lazygit, para o nome não ser cortado."""
    root: dict = {}
    for path in paths:
        node = root
        *folders, name = path.split("/")
        for folder in folders:
            node = node.setdefault(folder + "/", {})
        node[name] = path
    out: list[TreeRow] = []

    def walk(node: dict, prefix: str, depth: int) -> None:
        for name, child in [(k, v) for k, v in node.items() if isinstance(v, dict)]:
            label = name
            while len(child) == 1 and isinstance(next(iter(child.values())), dict):
                sub, child = next(iter(child.items()))
                label += sub
            row = TreeRow("dir", prefix + label, label.rstrip("/"), depth, [])
            out.append(row)
            start = len(out)
            walk(child, prefix + label, depth + 1)
            row.files = [r.key for r in out[start:] if r.kind == "file"]
        for name, path in [(k, v) for k, v in node.items() if not isinstance(v, dict)]:
            out.append(TreeRow("file", path, name, depth, [path]))

    walk(root, "", 0)
    return out


def counts(entry: dict) -> tuple[int, int]:
    lines = [item for hunk in entry.get("hunks", []) for item in hunk["lines"]]
    return sum(i["kind"] == "+" for i in lines), sum(i["kind"] == "-" for i in lines)


def clip(text: str, width: int) -> str:
    """Corta com reticências para caber em `width` colunas."""
    if width <= 0:
        return ""
    if get_cwidth(text) <= width:
        return text
    out = ""
    for char in text:
        if get_cwidth(out + char) > width - 1:
            break
        out += char
    return out + "…"


def clip_left(text: str, width: int) -> str:
    """Corta o começo (pasta longa): o fim do caminho é o que identifica."""
    if get_cwidth(text) <= width:
        return text
    return "…" + text[-(width - 1):] if width > 1 else ""


def covers(version: dict, path: str, row: Row) -> bool:
    """O achado (ou comentário) cai nesta linha do diff?"""
    if version.get("path") != path or row.kind in ("hunk", "note") or not version.get("line"):
        return False
    side = version.get("side") or "RIGHT"
    number = row.line(side)
    if number is None or (side == "RIGHT" and row.kind == "-") or (side == "LEFT" and row.kind == "+"):
        return False
    start = version.get("start_line") or version["line"]
    return start <= number <= version["line"]


class Entry(NamedTuple):
    """Um comando do menu. Desabilitado: aparece riscado e não roda."""
    key: str
    label: str
    enabled: bool = True


@dataclass
class Menu:
    """O menu do `?`: ações do painel com foco, uma linha em branco e as globais. Digitar filtra na hora."""
    local: list[Entry]
    common: list[Entry]
    selected: int = 0
    query: str = ""

    def groups(self) -> list[list[Entry]]:
        query = self.query.lower()

        def match(entry: Entry) -> bool:
            return not query or query in entry.key.lower() or query in entry.label.lower()

        return [[e for e in self.local if match(e)], [e for e in self.common if match(e)]]

    def entries(self) -> list[Entry]:
        return [entry for group in self.groups() for entry in group]

    def move(self, step: int) -> None:
        total = len(self.entries())
        if total:
            self.selected = (self.selected + step) % total

    def current(self) -> Entry | None:
        entries = self.entries()
        return entries[self.selected] if entries else None

    def key(self) -> str | None:
        entry = self.current()
        return entry.key if entry else None

    def type(self, text: str) -> None:
        self.query = text
        self.selected = 0


class PanesScreen(Screen):
    """A tela principal: o estado dos cinco painéis e o teclado deles."""

    def __init__(self, ui, focus: int = PRS):
        super().__init__(ui)
        self.focus = focus
        self.origin: int | None = None  # painel da esquerda de onde o foco foi para a direita
        self.reset_pr()

    def reset_pr(self) -> None:
        """Outro PR escolhido no painel 1: o resto começa do zero."""
        self.file_pos = 0
        self.finding_fid: str | None = None
        self.diff_cursor = 0
        self.anchor: int | None = None  # início da seleção V no diff (índice da linha), ou None
        self.detail_scroll = 0
        self.mode = "briefing"   # o painel 5 começa no briefing; escolher um achado troca para ele
        self._rows: dict[str, list[Row]] = {}
        self._with_cards: dict[str, tuple] = {}  # por arquivo: (chave, linhas com os cards)
        self.synced = False      # o diff ainda não foi levado ao primeiro achado
        self.collapsed: set[str] = set()  # pastas recolhidas no painel 2
        self.tree_key: str | None = None  # linha do cursor no painel 2 (pasta ou arquivo)
        self._tree: tuple | None = None

    # dados --------------------------------------------------------------------------

    def tree(self) -> list[TreeRow]:
        key = (id(self.ui.index), len(self.ui.index))
        if not self._tree or self._tree[0] != key:
            self._tree = (key, build_tree(list(self.ui.index)))
        return self._tree[1]

    def paths(self) -> list[str]:
        """Os arquivos na ordem da árvore (com as pastas abertas)."""
        return [row.key for row in self.tree() if row.kind == "file"]

    def tree_rows(self) -> list[TreeRow]:
        """As linhas à vista no painel 2: o que está dentro de uma pasta recolhida some."""
        out, hidden = [], None
        for row in self.tree():
            if hidden and row.key.startswith(hidden):
                continue
            hidden = row.key if row.kind == "dir" and row.key in self.collapsed else None
            out.append(row)
        return out

    def tree_pos(self) -> int:
        """Posição do cursor no painel 2; se a linha sumiu numa pasta recolhida, a pasta."""
        rows = self.tree_rows()
        keys = [row.key for row in rows]
        key = self.tree_key or self.path()
        if key in keys:
            return keys.index(key)
        parents = [n for n, row in enumerate(rows) if row.kind == "dir" and key and key.startswith(row.key)]
        return parents[-1] if parents else 0

    def reveal(self, path: str) -> None:
        """Abre as pastas do caminho e põe o cursor do painel 2 nele (o achado escolhido leva até o arquivo)."""
        self.collapsed = {folder for folder in self.collapsed if not path.startswith(folder)}
        self.tree_key = path

    def tree_action(self, key: str) -> None:
        """enter abre/recolhe a pasta (no arquivo, vai ao diff); ← recolhe ou sobe para a pasta; → abre."""
        rows = self.tree_rows()
        if not rows:
            return
        position = self.tree_pos()
        row = rows[position]
        opened = row.kind == "dir" and row.key not in self.collapsed
        if key == "enter":
            if row.kind == "file":
                self.focus = DIFF  # enter aprofunda: o diff do arquivo
            else:
                self.collapsed ^= {row.key}
                self.tree_key = row.key
        elif key == "left":
            if opened:
                self.collapsed.add(row.key)
                self.tree_key = row.key
            else:
                parent = next((r for r in reversed(rows[:position]) if r.kind == "dir" and r.depth < row.depth), None)
                if parent:
                    self.tree_key = parent.key
        elif key == "right" and row.kind == "dir" and not opened:
            self.collapsed.discard(row.key)
            self.tree_key = row.key

    def path(self) -> str | None:
        paths = self.paths()
        if not paths:
            return None
        self.file_pos = max(0, min(self.file_pos, len(paths) - 1))
        return paths[self.file_pos]

    def rows(self, path: str | None = None) -> list[Row]:
        """As linhas do diff do arquivo e, com os cards ligados (i), os achados embaixo da linha comentada.

        As linhas de código são os mesmos objetos com ou sem cards: quando os cards mudam (ligar, desligar, achado
        novo), o cursor e a seleção V são levados para a mesma linha de código na lista nova."""
        path = path or self.path()
        if path is None or path not in self.ui.index:
            return []
        if path not in self._rows:
            self._rows[path] = diff_rows(self.ui.index[path], path)
        base = self._rows[path]
        cards = self.card_specs(path) if self.ui.inline_cards else {}
        key = (path, id(base), tuple(sorted(cards.items())), self.ui.pane_width(DIFF) if cards else 0)
        cache = self._with_cards.get(path)
        if cache and cache[0] == key:
            return cache[1]
        rows: list[Row] = []
        for row in base:
            rows.append(row)
            for spec in cards.get(id(row), ()):
                rows += self.card_rows(spec)
        if cache and path == self.path():
            old = cache[1]
            self.diff_cursor = remap(old, rows, self.diff_cursor)
            self.anchor = remap(old, rows, self.anchor) if self.anchor is not None else None
        self._with_cards[path] = (key, rows)
        return rows

    def base_rows(self, path: str | None = None) -> list[Row]:
        """Só as linhas do diff, sem os cards (a largura dos números não depende deles)."""
        path = path or self.path()
        if path is None or path not in self.ui.index:
            return []
        if path not in self._rows:
            self._rows[path] = diff_rows(self.ui.index[path], path)
        return self._rows[path]

    def card_specs(self, path: str) -> dict[int, tuple]:
        """{id da linha de código: ((fid, título, estado, origem, severidade, comentário), ...)} dos achados
        ancorados nela (a linha do achado, no lado dele)."""
        out: dict[int, list] = {}
        base = self._rows.get(path) or []
        for entry in self.findings():
            version = entry["current"]
            if entry["status"] == "withdrawn" or version.get("path") != path or not version.get("line"):
                continue
            side = version.get("side") or "RIGHT"
            row = next((r for r in base if r.kind in CODE_KINDS and r.line(side) == version["line"]), None)
            if row is not None:
                out.setdefault(id(row), []).append(
                    (entry["fid"], version.get("title", ""), entry["status"], entry["source"],
                     version.get("severity") or "", (version.get("comment") or "").strip()))
        return {key: tuple(value) for key, value in out.items()}

    def card_rows(self, spec: tuple) -> list[Row]:
        """Duas linhas por achado: estado e título; o começo do comentário. Cortadas na largura (não quebram)."""
        _fid, title, status, source, severity, comment = spec
        ui = self.ui
        margin = ui.diff_margin()
        width = ui.pane_width(DIFF) - margin
        if source == "user":
            head = [("class:card.user", "✎ seu comentário"), ("class:card", " · ")]
        else:
            tag, style = SEVERITY_TAG.get(severity, ("", ""))
            head = [(f"class:card {style}", tag), ("class:card", " · ")] if tag else []
        head += [("class:card.title", title), ("class:card", f" · {CARD_STATUS.get(status, status)}")]
        first = comment.splitlines()[0] if comment else "(sem comentário proposto)"

        def line(parts: list) -> Row:
            parts = [("class:card.bar", "│ ")] + parts
            clipped, used = [], 0
            for style, text in parts:
                room = width - used
                if room <= 0:
                    break
                piece = clip(text, room) if get_cwidth(text) > room else text
                clipped.append((style, piece))
                used += get_cwidth(piece)
            clipped.append(("class:card", " " * max(0, width - used)))
            return Row("card", "", tokens=[("", " " * margin)] + clipped)

        return [line(head), line([("class:card", first)])]

    def findings(self) -> list[dict]:
        return self.ui.visible()

    def finding_pos(self) -> int:
        for number, entry in enumerate(self.findings()):
            if entry["fid"] == self.finding_fid:
                return number
        return 0

    def finding(self) -> dict | None:
        items = self.findings()
        if not items:
            return None
        position = self.finding_pos()
        self.finding_fid = items[position]["fid"]
        return items[position]

    def detail_tabs(self) -> list[str]:
        """Abas da visão ampliada: Achado & Conversa (se houver achado), Briefing (ou o PR) e a Conversa sobre
        código ou o PR, se houver uma."""
        tabs = []
        if self.ui.run is not None and self.finding() is not None:
            tabs.append("finding")
        tabs.append("briefing")
        thread = self.ui.thread
        if thread is not None and thread.context.get("kind") != "finding":
            tabs.append("chat")
        return tabs

    def switch_detail(self, step: int) -> None:
        tabs = self.detail_tabs()
        current = tabs.index(self.mode) if self.mode in tabs else 0
        self.mode = tabs[(current + step) % len(tabs)]
        self.detail_scroll = 10 ** 6 if self.mode == "chat" else 0

    def open_detail(self, mode: str) -> None:
        """Abre a visão ampliada (no lugar do diff) numa aba; esc volta ao painel de onde veio."""
        if self.focus != DETAIL:
            self.origin = self.focus if self.focus in (PRS, FILES, FINDINGS) else (self.origin or FINDINGS)
        self.mode = mode if mode in self.detail_tabs() else "briefing"
        self.detail_scroll = 0
        self.focus = DETAIL

    def close_detail(self) -> None:
        self.focus = self.origin if self.origin is not None else (FINDINGS if self.findings() else FILES)

    def sync(self) -> None:
        """Na primeira vez que achados e diff estão à mão, leva o diff ao primeiro achado."""
        if self.synced or not self.ui.index:
            return
        self.synced = True
        if self.finding():
            self.show_finding(sync_detail=False)
        else:
            self.diff_cursor = self.first_code_row()

    # sincronização ----------------------------------------------------------------------

    def select_file(self, position: int) -> None:
        self.file_pos = position
        self.anchor = None
        self.tree_key = self.path()
        self.diff_cursor = self.first_code_row()

    def first_code_row(self) -> int:
        return next((n for n, row in enumerate(self.rows()) if row.kind in ("+", "-", " ")), 0)

    def show_finding(self, sync_detail: bool = True) -> None:
        """Leva o diff até a linha do achado escolhido e mostra o detalhe dele."""
        entry = self.finding()
        if entry is None:
            return
        if sync_detail:
            self.mode = "finding"
            self.detail_scroll = 0
        version = entry["current"]
        path = version.get("path")
        if not path or path not in self.ui.index:
            return  # comentário geral: o diff fica onde está
        self.file_pos = self.paths().index(path)
        self.reveal(path)
        rows = self.rows(path)
        target = next((n for n in range(len(rows) - 1, -1, -1) if covers(version, path, rows[n])), None)
        self.diff_cursor = target if target is not None else self.first_code_row()

    def move(self, step: int) -> None:
        if self.focus == PRS:
            self.ui.prs.move(step)
            self.ui.selection_moved()
        elif self.focus == FILES:
            rows = self.tree_rows()
            if rows:
                row = rows[max(0, min(len(rows) - 1, self.tree_pos() + step))]
                self.tree_key = row.key
                if row.kind == "file":
                    self.select_file(self.paths().index(row.key))
        elif self.focus == FINDINGS:
            items = self.findings()
            if items:
                position = max(0, min(len(items) - 1, self.finding_pos() + step))
                self.finding_fid = items[position]["fid"]
                self.show_finding()
        elif self.focus == DIFF:
            rows = self.rows()
            if rows:
                target = max(0, min(len(rows) - 1, self.diff_cursor + step))
                direction = 1 if step > 0 else -1
                while rows[target].kind == "card" and 0 <= target + direction < len(rows):
                    target += direction  # os cards não são linhas de código: o cursor passa por cima
                while rows[target].kind == "card" and target > 0:
                    target -= 1
                self.diff_cursor = target
        else:
            self.detail_scroll = max(0, self.detail_scroll + step)

    def cursor_spec(self) -> tuple[int, str, int | None] | None:
        """(linha, lado, linha inicial) do diff sob o cursor, como o ask_location devolveria. Com a seleção V,
        o intervalo entre a âncora e o cursor, no lado do cursor."""
        rows = self.rows()
        if not rows or not 0 <= self.diff_cursor < len(rows):
            return None
        row = rows[self.diff_cursor]
        if row.kind not in CODE_KINDS:
            return None
        side = "LEFT" if row.kind == "-" else "RIGHT"
        line = row.line(side)
        selected = [r.line(side) for r in self.selection() if r.line(side) is not None]
        if len(selected) > 1:
            return max(selected), side, min(selected)
        return line, side, None

    def selection(self) -> list[Row]:
        """As linhas de código entre a âncora do V e o cursor (vazio sem V)."""
        if self.anchor is None:
            return []
        rows = self.rows()
        low, high = sorted((self.anchor, self.diff_cursor))
        return [row for row in rows[low:high + 1] if row.kind in CODE_KINDS]

    # menu e rodapé --------------------------------------------------------------------------

    def pane_actions(self) -> list[Entry]:
        """Ações do painel com foco, na ordem do menu. As que não valem agora vêm desabilitadas."""
        ui = self.ui
        analyzed = ui.run is not None
        approved = analyzed and ui.state()["counts"]["approved"] > 0
        if self.focus == PRS:
            item = ui.prs.current()
            running = bool(item and item.status.code in (runs.QUEUED, runs.ANALYZING))
            done = bool(item and item.run and item.status.code not in (runs.NOT_ANALYZED, runs.FAILED))
            return [Entry("a", "analisar", bool(item) and not running and not done),
                    Entry("enter", "abrir os achados", bool(item)), Entry("r", "atualizar a aba"),
                    Entry("/", "buscar na lista"), Entry("w", "abrir no navegador", bool(item)),
                    Entry("x", "cancelar a análise", running)]
        first = [] if analyzed else [Entry("a", "analisar este PR", ui.loaded is not None)]
        wrap = Entry("w", "desligar a quebra de linha" if ui.diff_wrap else "ligar a quebra de linha")
        if self.focus == FILES:
            return first + [Entry("enter", "abrir/recolher a pasta ou ir ao diff", bool(self.tree_rows())),
                            Entry("space", "marcar/desmarcar como lido", bool(self.tree_rows())),
                            Entry("←", "recolher ou subir de pasta"), Entry("→", "abrir a pasta"),
                            Entry("c", "conversar sobre o arquivo", analyzed),
                            Entry("l", "explicar o arquivo", analyzed),
                            Entry("m", "comentar no arquivo", analyzed), Entry("s", "enviar", approved)]
        if self.focus == DIFF:
            on_code = self.cursor_spec() is not None
            return first + [Entry("m", "comentar a linha (ou a seleção V)", analyzed and on_code),
                            Entry("c", "conversar sobre a linha", analyzed and on_code),
                            Entry("V", "selecionar linhas" if self.anchor is None else "desfazer a seleção", on_code),
                            Entry("y", "copiar arquivo:linha (ou o trecho selecionado)", on_code),
                            Entry("i", "ocultar os achados inline" if ui.inline_cards else "mostrar os achados inline"),
                            Entry("l", "explicar o arquivo", analyzed), Entry("s", "enviar", approved), wrap,
                            Entry("esc", "desfazer a seleção" if self.anchor is not None
                                  else "voltar ao painel da esquerda")]
        has = analyzed and self.finding() is not None
        opener = [Entry("enter", "abrir o achado (visão ampliada)", has)] if self.focus == FINDINGS else []
        actions = first + opener + [Entry("a", "aprovar", has), Entry("d", "descartar", has), Entry("e", "editar", has),
                           Entry("r", "refinar", has), Entry("c", "conversar", analyzed),
                           Entry("p", "perspectivas", has), Entry("l", "aprender", analyzed),
                           Entry("v", "evidências", has), Entry("h", "versões", has), Entry("o", "abrir o código", has),
                           Entry("m", "comentário seu", analyzed),
                           Entry("t", "mostrar nits" if not ui.show_nits else "ocultar nits", analyzed),
                           Entry("y", "copiar o comentário proposto", has),
                           Entry("Y", "copiar o achado completo (Markdown)", has),
                           Entry("s", "enviar", approved)]
        if self.focus == DETAIL:
            actions += [Entry("]", "próxima aba (Achado & Conversa, Briefing)", len(self.detail_tabs()) > 1),
                        Entry("+", "tela cheia" if not ui.zoom else "voltar"),
                        Entry("esc", "fechar a visão ampliada")]
        return actions

    def global_actions(self) -> list[Entry]:
        return [Entry("1", "focar PRs"), Entry("2", "focar Arquivos"), Entry("3", "focar Achados"),
                Entry("4", "focar Diff"), Entry("5", "abrir a visão ampliada"), Entry("tab", "próximo painel"),
                Entry("[", "aba de PRs anterior"), Entry("]", "próxima aba de PRs"),
                Entry("/", "filtrar a lista de PRs"),
                Entry("b", "abrir o briefing" if self.focus != DETAIL else "alternar Achado/Briefing"),
                Entry("+", "ampliar o painel" if not self.ui.zoom else "voltar aos 5 painéis"), Entry("q", "sair")]

    def keys(self):
        moves = "rolar" if self.focus == DETAIL else "navegar"
        pairs = [("↑↓", moves)]
        if self.focus == PRS:
            pairs += [("[ ]", "aba")]
        elif self.focus == FILES:
            pairs += [("enter", "abrir/recolher"), ("space", "lido")]
        elif self.focus == DETAIL:
            pairs += [("[ ]", "aba"), ("esc", "fechar")]
        elif self.focus == FINDINGS and self.finding():
            pairs += [("enter", "abrir")]
        pairs += [(e.key, e.label) for e in self.pane_actions() if e.enabled and e.key not in ("enter", "esc")][:4]
        pairs += [("tab", "painel"), ("?", "menu"), ("q", "sair")]
        seen, unique = set(), []
        for key, label in pairs:
            if key not in seen:
                seen.add(key)
                unique.append((key, label))
        return unique

    # teclado ------------------------------------------------------------------------------

    def handle(self, key):
        before = self.focus
        handled = self.dispatch(key)
        if before in (PRS, FILES, FINDINGS) and self.focus in (DIFF, DETAIL):
            self.origin = before  # esc nos painéis da direita volta para cá
        if before == DIFF and self.focus != DIFF:
            self.anchor = None  # a seleção V é do diff: sair dele desfaz
        return handled

    def dispatch(self, key):
        ui = self.ui
        if key == "escape" and self.focus == DIFF and self.anchor is not None:
            self.anchor = None  # primeiro esc desfaz a seleção V
            return True
        if key == "escape" and self.focus == DETAIL:
            self.close_detail()
            return True
        if key == "escape" and self.focus == DIFF:
            self.focus = self.origin if self.origin is not None else (FINDINGS if self.findings() else FILES)
            return True
        if self.focus == DETAIL and key in ("left", "right", "[", "]"):
            self.switch_detail(1 if key in ("right", "]") else -1)
            return True
        if key == "b":
            if self.focus == DETAIL:
                tabs = self.detail_tabs()
                self.mode = "briefing" if self.mode != "briefing" else ("finding" if "finding" in tabs else "briefing")
                self.detail_scroll = 0
            else:
                self.open_detail("briefing")
            return True
        if key in ("y", "Y"):
            self.copy(key)
            return True
        if key in (" ", "space") and self.focus == FILES:
            ui.toggle_read(self)
            return True
        if self.focus == DIFF and key == "V":
            self.anchor = self.diff_cursor if self.anchor is None and self.cursor_spec() is not None else None
            return True
        if self.focus == DIFF and key == "i":
            ui.inline_cards = not ui.inline_cards
            self.rows()  # leva o cursor para a mesma linha de código na lista nova
            ui.notify("achados inline visíveis" if ui.inline_cards else "achados inline ocultos (só o código)")
            return True
        if self.focus == PRS and key in ("left", "right"):
            ui.prs.switch(ui.prs.tab + (1 if key == "right" else -1))
            ui.selection_moved()
        elif key in ("[", "]"):
            ui.prs.switch(ui.prs.tab + (1 if key == "]" else -1))
            ui.selection_moved()
        elif self.focus == FILES and key in ("left", "right", "enter") and self.tree_rows():
            self.tree_action(key)  # no painel 2, ←→ e enter mexem na árvore; tab troca de painel
        elif key in ("tab", "right"):
            self.focus = (self.focus + 1) % 4 if self.focus != DETAIL else PRS
        elif key in ("s-tab", "left"):
            self.focus = (self.focus - 1) % 4 if self.focus != DETAIL else DIFF
        elif key in ("1", "2", "3", "4"):
            self.focus = int(key) - 1
        elif key == "5":
            self.open_detail("finding" if self.ui.run is not None and self.finding() else "briefing")
        elif key in ("up", "k", "down", "j"):
            self.move(-1 if key in ("up", "k") else 1)
        elif key in ("home", "end"):
            self.move(-10 ** 6 if key == "home" else 10 ** 6)
        elif key == "?":
            ui.open_menu()
        elif key == "q":
            ui.app.exit()
        elif key in ("+", "_"):
            ui.zoom = key == "+" and not ui.zoom
        elif key == "/":
            ui.ask("Filtrar a lista de PRs (vazio mostra todos)", lambda text: (ui.prs.set_query(text.strip()),
                                                                                ui.selection_moved()),
                   default=ui.prs.query, allow_empty=True, keys=[("enter", "filtrar"), ("esc", "voltar")])
        elif self.focus == DIFF and key == "w":
            ui.diff_wrap = not ui.diff_wrap
            ui.notify("quebra de linha ligada" if ui.diff_wrap else "quebra de linha desligada")
        elif self.focus == PRS:
            return self.pr_action(key)
        elif key == "w":
            ui.open_browser()
        elif ui.run is None:
            if key == "a":
                ui.analyze()
            elif key in ("d", "e", "r", "c", "p", "l", "v", "h", "o", "m", "s", "t", "enter"):
                ui.notify("PR não analisado · aperte a para analisar")
            else:
                return False
        elif key == "enter":
            if self.focus == FINDINGS and self.finding():
                self.show_finding()  # o diff já fica na linha do achado, para quando a visão fechar
                self.open_detail("finding")
        elif key == "s":
            ui.push(SummaryScreen(ui))
        elif key == "t":
            ui.show_nits = not ui.show_nits
            ui.notify("nits visíveis" if ui.show_nits else "nits ocultos")
        elif key == "m":
            self.comment()
        elif key == "c":
            self.converse()
        elif key == "l":
            self.learn()
        elif key == "v" and self.focus == DETAIL and self.mode == "briefing":
            ui.push(DetailsScreen(ui))
        elif key in ("a", "d", "e", "r", "p", "v", "h", "o"):
            return self.act(key)
        else:
            return False
        return True

    def pr_action(self, key: str) -> bool:
        ui = self.ui
        item = ui.prs.current()
        if key == "r":
            ui.prs.ensure_fresh(force=True)
            if item and ui.loaded and ui.loaded[0] == item.key:
                # O PR já está aberto: settle não recarrega o mesmo PR, então busca de novo aqui. O que está na
                # tela fica até a resposta chegar.
                ui.fetch_preview(item, force=True, with_diff=not ui.index)
            ui.selection_moved(force=True)
            ui.notify(f"atualizando {ui.prs.section.title}")
        elif item is None:
            return key in ("a", "x", "w", "enter")
        elif key == "a":
            ui.analyze()
        elif key == "x":
            ui.prs.cancel(item)
        elif key == "w":
            ui.open_browser()
        elif key == "enter":
            ui.settle(force=True)
            self.focus = FINDINGS if self.findings() else FILES
        else:
            return False
        return True

    def act(self, key: str) -> bool:
        """Ações sobre o achado escolhido no painel 3 (o detalhe mostra qual é)."""
        ui = self.ui
        entry = self.finding()
        if entry is None:
            ui.notify("nenhum achado para isso · m cria um comentário seu")
            return True
        version = entry["current"]
        self.mode = "finding"
        if key in ("a", "d"):
            if key == "a":
                ui.accept(entry)
            else:
                ui.tell({"type": "decide", "fid": entry["fid"], "vid": version["vid"], "decision": "discard"})
                ui.notify("× descartado · a recupera")
            if ui.top() is self:  # o bloqueante abre a checagem antes de aprovar: aí não avança
                self.advance(entry["fid"])
        elif key == "e":
            ui.edit(entry)
        elif key == "r":
            ui.push(RefineScreen(ui, entry["fid"]))
        elif key == "p":
            ui.start_thread("perspective", {"kind": "finding", "fid": entry["fid"]}, self.label(entry))
        elif key == "v":
            ui.push(EvidenceScreen(ui, entry["fid"], self.counter()))
        elif key == "h":
            ui.push(VersionsScreen(ui, entry["fid"]))
        elif key == "o":
            ui.open_code(version)
        return True

    def advance(self, decided: str) -> None:
        """Depois de aprovar ou descartar, o próximo achado pendente (depois deste, dando a volta)."""
        items = self.findings()
        fids = [e["fid"] for e in items]
        start = fids.index(decided) if decided in fids else -1
        ordered = items[start + 1:] + items[:start + 1]
        upcoming = next((e for e in ordered if e["status"] == "pending" and e["fid"] != decided), None)
        if upcoming is None:
            return
        self.finding_fid = upcoming["fid"]
        self.show_finding(sync_detail=self.focus == DETAIL)
        if self.focus == DETAIL:
            self.mode = "finding"

    def copy(self, key: str) -> None:
        """y: o comentário proposto (ou, no diff, arquivo:linha ou o trecho selecionado); Y: o achado completo."""
        ui = self.ui
        if self.focus == DIFF:
            spec = self.cursor_spec()
            if spec is None:
                ui.notify("nada para copiar aqui · ponha o cursor numa linha de código")
                return
            if len(self.selection()) > 1:
                text, what = "\n".join(row.text for row in self.selection()), "Trecho copiado"
            else:
                line, _side, start = spec
                text, what = copying.location_text(self.path(), start or line, line), "Local copiado"
        else:
            entry = self.finding() if ui.run is not None else None
            if entry is None or (self.focus == DETAIL and self.mode != "finding"):
                ui.notify("nenhum achado para copiar")
                return
            if key == "y":
                text, what = copying.comment_text(entry), "Comentário copiado"
            else:
                text, what = copying.finding_markdown(entry), "Achado copiado (Markdown)"
        ui.copy(text, what)

    def label(self, entry: dict) -> str:
        return f"Achado {self.finding_pos() + 1:02d} · {entry['current'].get('title', '')}"

    def counter(self) -> str:
        items = self.findings()
        return f"{self.finding_pos() + 1:02d}/{len(items):02d}" if items else ""

    def converse(self) -> None:
        ui = self.ui
        if self.focus == DIFF and self.cursor_spec():
            line, side, _ = self.cursor_spec()
            context = {"kind": "code", "path": self.path(), "line": line, "side": side, "start_line": None}
            ui.start_thread("chat", context, location(context))
        elif self.focus == FILES and self.path():
            ui.start_thread("chat", {"kind": "code", "path": self.path(), "line": None}, self.path())
        elif (self.focus == FINDINGS or self.mode == "finding") and self.finding():
            # No painel 3, a conversa é sempre sobre o achado escolhido, mesmo com o briefing no painel 5.
            entry = self.finding()
            ui.start_thread("chat", {"kind": "finding", "fid": entry["fid"]}, self.label(entry))
        else:
            ui.start_thread("chat", {"kind": "briefing"}, "Visão geral do PR")

    def learn(self) -> None:
        ui = self.ui
        if self.focus in (FILES, DIFF) and self.path():
            ui.start_thread("learn", {"kind": "code", "path": self.path()}, self.path())
        elif self.finding():
            entry = self.finding()
            ui.start_thread("learn", {"kind": "finding", "fid": entry["fid"]}, self.label(entry))

    def comment(self) -> None:
        """No diff, comenta a linha do cursor; em Arquivos, o arquivo escolhido; senão pergunta onde."""
        ui = self.ui
        spec = self.cursor_spec() if self.focus == DIFF else None
        if spec:
            screen = CommentScreen(ui, path=self.path())
            screen.spec = spec
            ui.push(screen)
        elif self.focus in (FILES, DIFF) and self.path():
            ui.push(CommentScreen(ui, path=self.path()))
        else:
            ui.push(CommentScreen(ui))

    def body(self, width):
        return []  # os painéis se desenham sozinhos


class PaneThread(ThreadScreen):
    """Conversa, aprender ou perspectivas mostradas na aba Conversa do painel 5, sem tela cheia.

    A pergunta vai por um campo rápido no rodapé; a resposta aparece no painel 5 (em Markdown), com o
    código à vista no painel 4. Diferente da tela do núcleo, esc só fecha o campo (lá ele fecharia a tela)
    e a resposta não reabre o campo sozinha: c de novo continua a conversa.
    """

    LABELS = {"chat": "Você", "perspective": "Perspectiva (número, ou descreva outra)",
              "learn": "Aprender sobre (enter: o assunto atual)"}

    def prompt(self):
        ui = self.ui
        ui.ask(self.LABELS[self.kind], self.send, on_cancel=lambda: None, allow_empty=self.kind == "learn",
               keys=[("enter", "enviar"), ("alt+enter", "nova linha"), ("esc", "fechar")])

    def send(self, text: str):
        if not text.strip() and self.kind != "learn":
            return  # o núcleo fecharia a tela; aqui, só não manda nada
        super().send(text)
        self.ui.screen.detail_scroll = 10 ** 6
        self.ui.revision += 1

    def replied(self):
        self.ui.screen.detail_scroll = 10 ** 6  # a resposta nova fica à vista
        self.ui.revision += 1


def agent_activity(run: Path) -> str:
    """O que o agente está fazendo, pela última ferramenta registrada em agent_tools.jsonl."""
    try:
        with open(run / "agent_tools.jsonl", "rb") as file:
            file.seek(0, 2)
            file.seek(max(0, file.tell() - 8192))
            last = json.loads(file.read().decode("utf-8", "replace").strip().splitlines()[-1])
    except (OSError, ValueError, IndexError):
        return ""
    tool, given = last.get("tool", ""), last.get("input") or {}
    if tool == "Read":
        return f"lendo {Path(given.get('file_path', '')).name}"
    if tool in ("Grep", "Glob"):
        return f"procurando “{str(given.get('pattern', ''))[:30]}”"
    if tool == "Bash":
        return "rodando " + " ".join(str(given.get("command", "")).split()[:3])
    if tool.endswith("send_finding"):
        return f"redigindo achado: {given.get('title', '')}"
    if tool.endswith("send_briefing"):
        return "montando o briefing"
    if tool.endswith("send_reply"):
        return "respondendo"
    return tool.rpartition("__")[2].replace("_", " ")


class PaneDiagnosis(DiagnosisScreen):
    """O diagnóstico de uma rodada encerrada abre por cima dos painéis e fecha voltando para eles."""

    def keys(self):
        return [("q", "voltar aos painéis")]

    def handle(self, key):
        if key in ("q", "enter", "escape"):
            self.ui.pop()
            return True
        return False


class Workspace(StandaloneUi):
    """A tela única: lista de PRs e o PR escolhido (com ou sem rodada), em cinco painéis."""

    def __init__(self, config: Config, flag: str = "", pinned: Item | None = None, focus: int = PRS):
        # Não chama o __init__ do núcleo: aqui a rodada muda com a seleção e pode não existir.
        self.config = config
        self.run: Path | None = None
        self.inbox = None
        self.info: dict = {}
        self.index: dict = {}
        self.show_nits = False
        self.all_keys = False
        self.stack: list[Screen] = []
        self.toast = None
        self.waiting = None
        self.input = None
        self.allow_empty = False
        self.buffer = Buffer(multiline=True)
        self._state = None
        self.revision = 0
        self._cache = None
        self.zoom = False
        self.thread: PaneThread | None = None  # a conversa aberta na visão ampliada
        self.inline_cards = True  # achados inline no diff (i alterna)
        self.read_files: set[str] = set()  # arquivos marcados como lidos (space), salvos na rodada
        self.events: deque = deque(maxlen=20)  # (hora, texto, tipo) da caixa Atividade
        self.watched: dict[Path, str] = {}     # último status visto de cada rodada
        self.diff_wrap = True  # linhas longas quebram no painel 4; w no painel alterna
        self.menu: Menu | None = None
        self.previews: dict[str, dict] = {}   # chave do PR: view, index, fetched, error
        self.fetching: set[str] = set()
        self.loaded: tuple | None = None       # (chave, rodada) carregados nos painéis 2 a 5
        self.moved_at = 0.0
        self.start_focus = focus
        self.prs = PrList(config, flag, notify=self.notify, on_change=self.invalidate)
        if pinned:
            self.prs.pinned = pinned
            self.prs.select(pinned.key)
        self.app = self.build()

    # estado da rodada (ou da falta dela) ------------------------------------------------------

    def state(self) -> dict:
        if self.run is None:
            return {"meta": self.info, "briefing": None, "findings": [], "counts": dict(EMPTY_COUNTS),
                    "waiting_for": None, "finished": False, "published": []}
        return super().state()

    def changed(self) -> None:
        self._state = None
        self.revision += 1
        if self.run is not None and not self.index:
            self.index = store.diff_index(self.run)

    def tell(self, message: dict) -> dict:
        if self.run is None:
            self.notify("PR não analisado · aperte a para analisar")
            return {}
        return super().tell(message)

    def invalidate(self) -> None:
        app = getattr(self, "app", None)
        if app:
            app.invalidate()

    def notify(self, text: str, kind: str = "info") -> None:
        self.toast = (text, kind)  # pode chegar de uma busca antes de a tela existir
        self.invalidate()

    def push(self, screen) -> None:
        if isinstance(screen, QuitScreen):
            self.app.exit()  # ctrl+c sai do review; encerrar a rodada com diagnóstico fica no resumo (s)
            return
        super().push(screen)

    def finish(self, action: dict) -> None:
        def ended(end: dict):
            while len(self.stack) > 1:
                self.stack.pop()
            self.push(PaneDiagnosis(self, end))
        self.wait(action["id"], {"end"}, "montando o diagnóstico", ended)

    def panes(self) -> PanesScreen | None:
        top = self.top()
        return top if isinstance(top, PanesScreen) else None

    @property
    def screen(self) -> PanesScreen:
        return self.stack[0]

    # seleção do painel 1 -------------------------------------------------------------------

    def selection_moved(self, force: bool = False) -> None:
        self.moved_at = 0.0 if force else time.monotonic()

    def settle(self, force: bool = False) -> None:
        """Carrega nos painéis 2 a 5 o PR escolhido, se a seleção parou (debounce) e mudou."""
        item = self.prs.current()
        wanted = (item.key, item.run) if item else None
        if wanted == self.loaded:
            return
        if not force and time.monotonic() - self.moved_at < DEBOUNCE:
            return
        self.load(item)

    def load(self, item: Item | None) -> None:
        self.loaded = (item.key, item.run) if item else None
        self.waiting = None  # uma espera era da rodada anterior
        self.thread = None
        self.read_files = set()
        self.screen.reset_pr()
        self._state = None
        self.revision += 1
        if item is None:
            self.run, self.inbox, self.info, self.index = None, None, {}, {}
            return
        if item.run is not None:
            self.run = item.run
            self.inbox = channel.Reader(item.run / channel.TO_UI)
            self.inbox.read()  # o histórico já está no estado; daqui em diante, só o novo
            self.info = store.meta(item.run)
            self.index = store.diff_index(item.run)
            if not self.state()["briefing"] and item.status.code in (runs.QUEUED, runs.ANALYZING):
                self.wait(None, {"briefing"}, f"{item.status.label.lower()} #{item.number}", lambda _m: None)
        else:
            self.run, self.inbox = None, None
            self.info = {**item.pr(), "head_ref": ""}
            self.index = {}
        preview = self.previews.get(item.key)
        if preview and preview.get("view"):
            self.info.setdefault("head_ref", preview["view"].get("headRefName", ""))
        self.load_read()
        self.fetch_preview(item, with_diff=not self.index)  # analisado: só autoria, reviewers e checks

    def fetch_preview(self, item: Item, force: bool = False, with_diff: bool = True) -> None:
        """Diff e descrição pelo gh, em segundo plano; o painel mostra quando chegam (se o PR ainda for o mesmo)."""
        cached = self.previews.get(item.key)
        if cached and not force and time.time() - cached["fetched"] < PREVIEW_TTL:
            self.apply_preview(item.key)
            return
        if item.key in self.fetching:
            return
        self.fetching.add(item.key)

        def work():
            try:
                view, index = fetch_preview(item, with_diff)
                self.previews[item.key] = {"view": view, "index": index, "fetched": time.time(), "error": None}
            except Exception as error:  # sem rede, PR apagado: o painel diz e a lista segue funcionando
                self.previews[item.key] = {"view": None, "index": {}, "fetched": time.time(),
                                           "error": str(error)[:200]}
            finally:
                self.fetching.discard(item.key)
            self.apply_preview(item.key)
            self.invalidate()

        threading.Thread(target=work, daemon=True).start()

    def apply_preview(self, key: str) -> None:
        if not self.loaded or self.loaded[0] != key:
            return
        preview = self.previews.get(key) or {}
        if not self.index and preview.get("index"):
            self.index = preview["index"]
            self.screen._rows = {}
            self.screen.synced = False
        self.revision += 1

    def current_preview(self) -> dict:
        return self.previews.get(self.loaded[0], {}) if self.loaded else {}

    # conversa no painel 5 ------------------------------------------------------------------

    def start_thread(self, kind: str, context: dict, label: str) -> None:
        """Abre (ou retoma) a conversa na visão ampliada e o campo para a pergunta. Sobre um achado, a conversa
        fica na aba Achado & Conversa, embaixo do card; sobre código ou o PR, na aba Conversa."""
        if self.run is None:
            self.notify("PR não analisado · aperte a para analisar")
            return
        thread = self.thread
        if thread is None or (thread.kind, thread.context) != (kind, context):
            thread = self.thread = PaneThread(self, kind, context, label)
        screen = self.screen
        about_finding = context.get("kind") == "finding"
        if about_finding:
            screen.finding_fid = context["fid"]
        screen.open_detail("finding" if about_finding else "chat")
        screen.detail_scroll = 10 ** 6
        self.revision += 1
        thread.prompt()

    # cópia, arquivos lidos ------------------------------------------------------------------------

    def copy(self, text: str, what: str) -> None:
        tool = copying.copy(text)
        if tool is None:
            self.notify("sem programa de clipboard (instale wl-clipboard, xclip ou xsel)", "warn")
            self.events.append((time.strftime("%H:%M"), "× Não deu para copiar: sem programa de clipboard", "bad"))
            return
        self.notify(f"✓ {what}", "ok")
        self.events.append((time.strftime("%H:%M"), f"✓ {what}", "ok"))

    def read_file_path(self) -> Path | None:
        """Onde ficam os arquivos lidos: na rodada; sem rodada, num arquivo do PR no estado do review."""
        if self.run is not None:
            return self.run / "read_files.json"
        item = self.prs.current()
        if item is None:
            return None
        return store.STATE_ROOT / "read_files" / f"{item.owner}__{item.repo}__{item.number}.json"

    def load_read(self) -> None:
        path = self.read_file_path()
        self.read_files = set(store.read_json(path, [])) if path and path.exists() else set()

    def toggle_read(self, screen) -> None:
        """space: marca ou desmarca o arquivo (numa pasta, todos os arquivos dela) e salva na hora."""
        rows = screen.tree_rows()
        if not rows:
            return
        files = set(rows[screen.tree_pos()].files)
        if files <= self.read_files:
            self.read_files -= files
        else:
            self.read_files |= files
        path = self.read_file_path()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            store.write_json(path, sorted(self.read_files))
        self.revision += 1

    # próximo passo -------------------------------------------------------------------------------

    def next_step(self) -> list:
        """A frase do cabeçalho: o que falta fazer nesta rodada, com as teclas em destaque."""
        def keyed(text: str) -> list:
            out = []
            for number, piece in enumerate(re.split(r"(\[[^\]]+\])", text)):
                if piece:
                    out.append(("class:step.key" if number % 2 else "class:step", piece))
            return out

        item = self.prs.current()
        if not self.loaded or item is None:
            return keyed("Escolha um PR no painel [1]")
        if self.run is None:
            return keyed("Leia o diff ou aperte [a] para analisar")
        current = self.state()
        if not current["briefing"]:
            return keyed(f"{item.status.label} · leia o diff enquanto isso")
        if any((p.get("result") or {}).get("ok") for p in current["published"]):
            return [("class:step.done", "✓ Publicado")]
        # Conta o que está na lista do painel 3 (nits ocultos ficam de fora, como lá).
        shown = [e for e in self.visible() if e["status"] != "withdrawn"]
        pending = sum(1 for e in shown if e["status"] == "pending")
        approved = sum(1 for e in shown if e["status"] == "approved")
        if pending:
            many = pending != 1
            return keyed(f"Falta{'m' if many else ''} {pending} achado{'s' if many else ''} para decidir "
                         "([a] aprovar · [d] descartar · [c] debater)")
        return keyed(f"Tudo decidido · aperte [s] para revisar e enviar ({plural(approved, 'comentário', 'comentários')})")

    # modais ------------------------------------------------------------------------------------

    def modal(self) -> bool:
        """Comentário e refino abrem numa caixa no meio, com os painéis à vista atrás."""
        return bool(self.stack) and isinstance(self.stack[0], PanesScreen) and isinstance(self.top(), MODAL_SCREENS)

    def base_visible(self) -> bool:
        return self.panes() is not None or self.modal()

    # O núcleo procura self.input_window e self.body_window na hora (ask, close_input, body_height). Na caixa,
    # as duas apontam para janelas dentro dela, com o mesmo Buffer; fora, para as do núcleo.
    @property
    def input_window(self):
        return self._modal_input if getattr(self, "_modal_input", None) and self.modal() else self._input_main

    @input_window.setter
    def input_window(self, window):
        self._input_main = window

    @property
    def body_window(self):
        return self._modal_body if getattr(self, "_modal_body", None) and self.modal() else self._body_main

    @body_window.setter
    def body_window(self, window):
        self._body_main = window

    def width(self) -> int:
        if self.modal():
            return self.modal_width() - 4  # bordas e a margem que o body_lines põe dos lados
        return super().width()

    def modal_width(self) -> int:
        return max(30, min(self.columns() - 6, 96))

    def modal_height(self) -> int:
        lines = len(self.body_lines()[0]) if self.modal() else 0
        typed = (self.buffer.document.line_count + 1) if self.input else 0
        return max(6, min(lines + typed + 2, max(8, int(self.rows() * 0.7))))

    def modal_title(self):
        top = self.top()
        return [("class:popup.title", f" {top.suffix or 'comentário'} ")] if top else []

    # caixa Atividade -----------------------------------------------------------------------------

    def watch_runs(self) -> None:
        """Compara o status das rodadas com o da última volta e registra o que mudou (análise concluída etc.)."""
        for key, run in self.prs.latest.items():
            try:
                status = store.meta(run).get("status", "")
            except Exception:
                continue
            before = self.watched.get(run)
            self.watched[run] = status
            if before is None or before == status:
                continue
            number = key.rpartition("#")[2]
            text = {runs.ANALYZING: (f"Analisando #{number}", "now"),
                    runs.WAITING: (f"✓ Análise concluída #{number}", "ok"),
                    runs.PUBLISHED: (f"✓ Publicado #{number}", "ok"),
                    runs.FAILED: (f"× Falha na análise #{number}", "bad")}.get(status)
            if text:
                self.events.append((time.strftime("%H:%M"), *text))

    def activity_text(self) -> list:
        """Uma linha, como o Command log do Lazygit: o que está rodando agora e, se couber, o último acontecimento;
        sem nada rodando, o último acontecimento."""
        width = self.pane_width(DETAIL)
        frame = SPINNER[int(time.monotonic() * 10) % len(SPINNER)]
        now: list[str] = []
        if self.waiting:
            label = self.waiting.label
            label = WAIT_LABELS.get(label, label[:1].upper() + label[1:])
            item = self.prs.current()
            now.append(f"{label}" + (f" no #{item.number}" if item and self.run else ""))
        for key, run in self.prs.latest.items():
            status = self.watched.get(run)
            number = key.rpartition("#")[2]
            if status == runs.ANALYZING and runs.worker_alive(run):
                detail = agent_activity(run)
                info = store.meta(run)
                if not info.get("worktree"):
                    detail = "preparando o código"
                elif self.config.jira_site and "jira" not in info:
                    detail = "buscando o Jira"
                now.append(f"Analisando #{number}" + (f" · {detail}" if detail else ""))
            elif status == runs.QUEUED and runs.worker_alive(run):
                now.append(f"Na fila: #{number}")
        last = None
        if self.events:
            at, text, kind = self.events[-1]
            last = (f"class:activity.{kind}", f"{text} · {at}")
        if not now:
            return [(last[0], clip(last[1], width))] if last else [("class:activity", "Nada em segundo plano.")]
        running = " | ".join(now)
        out = [("class:spinner", f"{frame} "), ("class:activity.now", clip(running, width - 2))]
        room = width - 2 - get_cwidth(running) - 3
        if last and room >= 12:
            out += [("class:activity", " | "), (last[0], clip(last[1], room))]
        return out

    # ações do PR --------------------------------------------------------------------------

    def analyze(self) -> None:
        item = self.prs.current()
        if item is None:
            return
        self.prs.analyze(item, done=lambda _run: self.selection_moved(force=True))

    def open_browser(self) -> None:
        item = self.prs.current()
        if item is None:
            return
        opener = shutil.which("wslview") or shutil.which("xdg-open")
        if opener:
            subprocess.Popen([opener, item.url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        self.notify(f"aberto no navegador · {item.url}" if opener else item.url)

    # menu ------------------------------------------------------------------------------------

    def open_menu(self) -> None:
        screen = self.screen
        self.menu = Menu(screen.pane_actions(), screen.global_actions())

    def menu_key(self, name: str) -> None:
        """Teclas no menu: digitar filtra; ↑↓ escolhem; enter roda; backspace apaga; esc limpa o filtro ou fecha."""
        menu = self.menu
        if name == "escape" or (name == "?" and not menu.query):
            if menu.query and name == "escape":
                menu.type("")
            else:
                self.menu = None
        elif name in ("up", "down"):
            menu.move(-1 if name == "up" else 1)
        elif name in ("c-h", "backspace"):
            menu.type(menu.query[:-1])
        elif name == "c-u":
            menu.type("")
        elif name == "enter":
            entry = menu.current()
            if entry is None:
                pass
            elif not entry.enabled:
                self.notify(f"{entry.label}: não vale agora", "warn")
            else:
                self.run_menu_key(entry.key)
        elif len(name) == 1 and name.isprintable():
            menu.type(menu.query + name)
        self.revision += 1

    def run_menu_key(self, key: str) -> None:
        self.menu = None
        self.screen.handle(MENU_KEYS.get(key, key) if key != "esc" else "escape")

    def wide(self) -> bool:
        return self.columns() >= MIN_COLUMNS and self.rows() >= MIN_ROWS and not self.zoom

    def left_width(self) -> int:
        return max(28, round(self.columns() * LEFT_SHARE))

    def pane_width(self, pane: int) -> int:
        """Largura útil (sem as bordas) de um painel."""
        if not self.wide():
            return self.columns() - 2
        return (self.left_width() if pane in (PRS, FILES, FINDINGS) else self.columns() - self.left_width()) - 2

    def pane_height(self, pane: int) -> int:
        info = self.pane_windows[pane].render_info
        return info.window_height if info else max(3, (self.rows() - 6) // 3)

    # conteúdo dos painéis -----------------------------------------------------------------

    def prs_text(self):
        prs = self.prs
        width = self.pane_width(PRS)
        out: list = []
        items = prs.visible()
        section = prs.section
        if not items:
            if section.query in prs.errors:
                message = f"A busca falhou: {prs.errors[section.query]} · r tenta de novo"
            elif section.query in prs.loading:
                message = "buscando no GitHub…"
            else:
                message = "nenhum PR com esse filtro." if prs.query else "nenhum PR nesta aba."
            return [("class:muted", clip(message, width))]
        current = prs.current()
        frame = SPINNER[int(time.monotonic() * 10) % len(SPINNER)]
        for item in items:
            chosen = item is current
            if out:
                out.append(("", "\n"))
            if chosen:
                out.append(("[SetCursorPosition]", ""))
            mark, style = ROW_MARK.get(item.status.code, (" ", ""))
            if item.status.code == runs.ANALYZING:
                mark = frame
            title = f"#{item.number} {item.title}"
            title_style = "class:draft" if item.draft else ("class:selected" if chosen else "")
            badges, title_room = self.row_tail(item, width - 4)
            name = clip(title, title_room)
            pad = " " * max(0, width - 4 - get_cwidth(name) - sum(get_cwidth(t) for _, t in badges))
            out += [("class:cursor", "❯ " if chosen else "  "), (style, f"{mark} "), (title_style, name), ("", pad),
                    *badges]
        return out

    MIN_TITLE = 22  # abaixo disso o @autor sai da linha, para o título continuar legível

    def row_tail(self, item: Item, room: int) -> tuple[list, int]:
        """O fim da linha do PR: ✓2 !1 (revisões) e o @autor, se couber. Devolve os pedaços e o espaço do título."""
        badges = prmeta.row_badges(item.approvals, item.changes)
        tail: list = []
        for style, text in badges:
            tail += [("", " "), (style, text)]
        author = [("", " "), ("class:review.author", f"@{item.author}")] if item.author else []
        used = sum(get_cwidth(t) for _, t in tail)
        if author and room - used - sum(get_cwidth(t) for _, t in author) >= self.MIN_TITLE:
            tail += author
        used = sum(get_cwidth(t) for _, t in tail)
        if room - used < 8:  # tela estreita demais: só o título
            return [], room
        return tail, room - used

    def pr_meta(self, item: Item) -> list:
        """Autor, checks e reviewers, no topo do briefing e do resumo do PR. O que não veio do gh não aparece."""
        view = self.current_preview().get("view") or {}
        out: list = []
        author = prmeta.author_line(view, item.author)
        if author:
            out.append(Text.assemble(("Autor     ", "bold"), (author, "")))
        checks = prmeta.checks_text(prmeta.checks(view.get("statusCheckRollup")) if view else None)
        if checks:
            pieces: list = [("Checks    ", "bold")]
            for number, (label, color) in enumerate(checks):
                pieces += [(" · " if number else "", "dim"), (label, color)]
            out.append(Text.assemble(*pieces))
        people = prmeta.reviewers(view) if view else []
        if people:
            pieces = [("Reviewers ", "bold")]
            for number, (login, state) in enumerate(people):
                mark, color = prmeta.REVIEW_MARK[state]
                pieces += [("  " if number else "", ""), (f"{mark} ", color), (login, "")]
            out.append(Text.assemble(*pieces))
        elif view and "latestReviews" in view:
            out.append(Text.assemble(("Reviewers ", "bold"), ("ninguém revisou nem foi pedido", "dim")))
        if not view and item.key in self.fetching:
            out.append(Text("carregando autoria e reviewers…", "dim"))
        return out

    def tabs_line(self, width: int, labels: list[str] | None = None, current: int | None = None,
                  sep: str = " - ") -> list:
        """Abas numa linha, separadas por `sep`; se não couberem, uma janela em volta da atual, com … nas pontas.
        Sem `labels`, as abas da lista de PRs."""
        if labels is None:
            labels, current = [section.label for section in self.prs.sections], self.prs.tab
        start, end = 0, len(labels)

        def size(a, b):
            return (sum(len(label) for label in labels[a:b]) + len(sep) * (b - a - 1)
                    + (2 if a else 0) + (2 if b < len(labels) else 0))

        while size(start, end) > width and end - start > 1:
            if current - start > end - 1 - current:
                start += 1
            else:
                end -= 1
        room = width - (2 if start else 0) - (2 if end < len(labels) else 0)
        out: list = [("class:tab.sep", "… ")] if start else []
        for index in range(start, end):
            if index > start:
                out.append(("class:tab.sep", sep))
            style = "class:tab.current" if index == current else "class:tab.other"
            out.append((style, clip(labels[index], room)))  # clip só age se nem a aba atual couber
        if end < len(labels):
            out.append(("class:tab.sep", " …"))
        return out

    def files_text(self):
        """A árvore como no Lazygit: pastas de caminho único numa linha, letra de status antes do nome (M, A, D, R),
        nomes alinhados pela profundidade e a linha escolhida com fundo na largura toda."""
        screen = self.screen
        width = self.pane_width(FILES)
        rows = screen.tree_rows()
        if not rows:
            return [("class:muted", self.missing_diff())]
        notes: dict[str, int] = {}
        for entry in self.visible():
            if entry["status"] != "withdrawn" and entry["current"].get("path"):
                notes[entry["current"]["path"]] = notes.get(entry["current"]["path"], 0) + 1
        position = screen.tree_pos()
        shown = screen.path()
        line = "class:tree.line" + (" class:tree.focused" if screen.focus == FILES else "")
        out: list = []
        for number, row in enumerate(rows):
            if number:
                out.append(("", "\n"))
            chosen = number == position
            base = line if chosen else ""
            if chosen:
                out.append(("[SetCursorPosition]", ""))  # a janela rola até a linha do cursor
            read = row.kind == "file" and row.key in self.read_files
            parts: list = [("class:file.read", "✓") if read else ("", " "), ("", "  " * row.depth)]
            if row.kind == "dir":
                closed = row.key in screen.collapsed
                inside = sum(notes.get(path, 0) for path in row.files)
                tail = f" ● {inside}" if closed and inside else ""
                used = 1 + 2 * row.depth + 2
                label = clip_left(row.label + "/", max(4, width - used - len(tail)))
                parts += [("class:tree", "▶ " if closed else "▼ "), ("class:dir", label),
                          ("class:mark.finding", tail)]
            else:
                entry = self.index[row.key]
                added, removed = counts(entry)
                letter, letter_style = FILE_LETTER.get(entry["status"], FILE_LETTER["modified"])
                mark = f" ● {notes[row.key]}" if notes.get(row.key) else ""
                tail = f"{mark} +{added} −{removed}"
                used = 1 + 2 * row.depth + 2
                room = width - used - len(tail)
                name = clip(row.label, max(4, room))
                pad = " " * max(0, room - get_cwidth(name))  # contagens alinhadas à direita
                name_style = ("class:file.current" if row.key == shown and not chosen else
                              "class:file.read.name" if read else "")
                parts += [(letter_style, letter + " "), (name_style, name + pad),
                          ("class:mark.finding", mark), ("class:added", f" +{added}"),
                          ("class:removed", f" −{removed}")]
            used = sum(get_cwidth(t) for _, t in parts)
            parts.append(("", " " * max(0, width - used)))  # o fundo da linha escolhida vai até a borda
            out += [(f"{style} {base}".strip(), text) for style, text in parts]
        return out

    def missing_diff(self) -> str:
        if not self.loaded:
            return "Escolha um PR no painel 1."
        if self.loaded[0] in self.fetching:
            return "carregando o diff…"
        error = self.current_preview().get("error")
        return f"Não deu para buscar o diff: {error}" if error else "Diff vazio."

    def findings_text(self):
        screen = self.screen
        width = self.pane_width(FINDINGS)
        item = self.prs.current()
        if self.run is None:
            return [("class:muted", "Não analisado · aperte "), ("class:key", "a")] if self.loaded else []
        items = screen.findings()
        if not items:
            if not self.state()["briefing"]:
                label = item.status.label if item and item.run == self.run else "Analisando"
                return [("class:status.analyzing", clip(f"{label}…", width))]
            return [("class:muted", clip("Nenhum achado. m cria um comentário seu.", width))]
        position = screen.finding_pos()
        out: list = []
        for number, entry in enumerate(items):
            version = entry["current"]
            if entry["status"] == "pending" and entry["invalidated"]:
                symbol, style = "◐", "class:st.invalid"
            else:
                symbol, style = STATUS_MARK[entry["status"]]
            tag, tag_style = SEVERITY_TAG.get(version.get("severity"), ("", ""))
            if entry["source"] == "user":
                tag, tag_style = "seu", "class:mark.user"
            blocking = "bloq " if version.get("blocking") else ""
            chosen = number == position
            room = width - 2 - 2 - (6 if tag else 0) - len(blocking)
            if number:
                out.append(("", "\n"))
            if chosen:
                out.append(("[SetCursorPosition]", ""))
            out += [("class:cursor", "❯ " if chosen else "  "), (style, f"{symbol} "),
                    (tag_style, f"{tag:<5} " if tag else ""), ("class:sev.critical", blocking),
                    ("class:selected" if chosen else "", clip(version.get("title", ""), max(4, room)))]
        return out

    def diff_text(self):
        screen = self.screen
        path = screen.path()
        if path is None:
            return [("class:muted", self.missing_diff())]
        rows = screen.rows(path)
        entries = [f for f in self.visible() if f["status"] != "withdrawn" and f["current"].get("path") == path]
        selected = screen.finding_fid
        width = self.number_width()
        out: list = []
        for number, row in enumerate(rows):
            if number:
                out.append(("", "\n"))
            if row.kind == "note":
                out.append(("class:muted", row.text))
                continue
            if row.kind == "hunk":
                out.append(("class:diff.hunk", row.text))
                continue
            if row.kind == "card":
                out += row.tokens or []
                continue
            mark, mark_style = " ", ""
            hits = [e for e in entries if covers(e["current"], path, row)]
            if hits:
                hit = next((e for e in hits if e["fid"] == selected), hits[0])
                if hit["fid"] == selected:
                    anchor = row.line(hit["current"].get("side") or "RIGHT") == hit["current"]["line"]
                    mark, mark_style = ("▶" if anchor else "┃"), "class:mark.selected"
                elif hit["source"] == "user":
                    mark, mark_style = "✎", "class:mark.user"
                elif hit["status"] == "approved":
                    mark, mark_style = "●", "class:mark.approved"
                elif hit["status"] == "discarded":
                    mark, mark_style = "●", "class:mark.dim"
                else:
                    mark, mark_style = "●", "class:mark.finding"
            line = row.new if row.kind != "-" else row.old
            cursor = number == screen.diff_cursor and screen.focus == DIFF
            chosen = screen.anchor is not None and min(screen.anchor, screen.diff_cursor) <= number <= max(
                screen.anchor, screen.diff_cursor)
            number_style = "class:diff.cursor" if cursor else "class:diff.selected" if chosen else "class:diff.number"
            line_class = LINE_CLASS[row.kind]
            sign_style = {"+": "class:diff.sign.added", "-": "class:diff.sign.removed", " ": ""}[row.kind]
            # Marca e número ficam na margem, sem fundo; o fundo começa no sinal, como no delta.
            out += [(mark_style, mark), ("", " "), (number_style, f"{line or '':>{width}}"), ("", " "),
                    (f"{line_class} {sign_style}", "+" if row.kind == "+" else "-" if row.kind == "-" else " "),
                    (line_class, " ")]
            code = row.tokens or [("", row.text)]
            # O fundo vem depois do token: as regras "noinherit" (que zeram o tema do Pygments) apagariam o fundo.
            out += [(f"{style} {line_class}", text) for style, text in code]
            if line_class:
                out.append((line_class, " " * self.fill(number, row)))  # o fundo vai até a borda
        return out

    def fill(self, number: int, row: Row) -> int:
        """Espaços que levam o fundo da linha até a borda direita, na última linha visual (com ou sem wrap)."""
        width = self.pane_width(DIFF)
        used = self.diff_margin() + get_cwidth(row.text.replace("\t", "    "))
        if used <= width:
            return width - used
        if not self.diff_wrap:
            return 0
        room = max(1, width - self.diff_margin() - self.row_indent(row))
        return (-(used - width)) % room

    def detail_lines(self) -> list[list]:
        screen = self.screen
        width = self.pane_width(DETAIL)
        entry = screen.finding() if screen.mode == "finding" and self.run else None
        preview = self.current_preview()
        key = (self.revision, width, screen.mode, entry and entry["fid"], self.show_nits, self.loaded,
               preview.get("fetched"), id(self.thread), self.waiting is None)
        if getattr(self, "_detail_cache", None) and self._detail_cache[0] == key:
            return self._detail_cache[1]
        if screen.mode == "chat" and self.thread is not None:
            blocks = self.thread.body(width)
        elif entry is not None:
            blocks = self.finding_card(entry) + self.finding_conversation(entry)
        elif self.run is not None and self.state()["briefing"]:
            item = self.prs.current()
            meta = self.pr_meta(item) if item else []
            blocks = meta + ([Text("")] if meta else []) + HomeScreen(self).body(width)
        else:
            blocks = self.pr_view()
        lines = render(Padding(Group(*markdownify(blocks)), (0, 1, 0, 0)), width)
        self._detail_cache = (key, lines)
        return lines

    def finding_card(self, entry: dict) -> list:
        """O achado na ordem de leitura: o comentário proposto (o texto que vai para o GitHub), o porquê
        (problema e impacto) e, depois, onde está e as evidências."""
        version = entry["current"]
        severity, color = SEVERITY.get(version.get("severity"), ("", ""))
        meta = [status_text(entry)]
        for value, style in ((severity, color), (version.get("category", ""), "")):
            if value:
                meta += [Text(" · "), Text(value, style)]
        if version.get("blocking"):
            meta += [Text(" · "), Text("bloqueante", "bold red")]
        if entry["source"] == "user":
            meta += [Text(" · "), Text("seu")]
        out: list = [Text.assemble(*meta), Text(version.get("title", ""), "bold")]
        if entry["withdrawn"]:
            out += [Text(f"Retirado pela IA: {entry['withdrawn']} (a recupera)", WARN)]
        out += [blank(), self.comment_block(entry, "Comentário proposto")]
        out += section("Problema", version.get("explanation"))
        out += section("Impacto", version.get("impact"))
        out += section("Cenário", version.get("scenario"))
        assumptions = version.get("assumptions") or []
        if assumptions:
            out += [blank(), heading("Depende de", WARN), bullets(assumptions, "~", f"bold {WARN}")]
        out += [blank(), heading("Local"), location_view(version)]
        evidence = version.get("evidence") or []
        if evidence:
            out += [blank(), heading("Evidências"),
                    bullets([Text.assemble((item.get("label", ""), ""),
                                           (f"\n{item['ref']}" if item.get("ref") else "", ACCENT))
                             for item in evidence], "•")]
        return out

    def finding_conversation(self, entry: dict) -> list:
        """As conversas sobre o achado (debate, explicação, perspectivas), em ordem, embaixo do card."""
        if self.run is None:
            return []
        context = {"kind": "finding", "fid": entry["fid"]}
        events = [e for e in store.read_jsonl(self.run / channel.TO_AGENT)
                  if e.get("type") in ("chat", "learn", "perspective") and e.get("context") == context]
        out: list = [blank(), heading("Conversa")]
        if not events:
            return out + [Text.assemble(("c", "bold cyan"), (" debate o achado · ", ""), ("l", "bold cyan"),
                                        (" pede uma explicação didática · ", ""), ("p", "bold cyan"),
                                        (" outras perspectivas", ""))]
        replies = {m.get("reply_to"): m for m in store.read_jsonl(self.run / channel.TO_UI) if m.get("type") == "reply"}
        for event in events:
            question = {"chat": event.get("text", ""), "perspective": f"perspectiva · {event.get('lens', '')}",
                        "learn": f"explicação · {event.get('topic') or 'o achado'}"}[event["type"]]
            out += [blank(), bar_block("você", question, ACCENT)]
            reply = replies.get(event["id"])
            if reply is None:
                out.append(Padding(Text("aguardando resposta", WARN), (0, 0, 0, 2)))
                continue
            out += [blank(), heading("IA", "default"), Padding(ReplyMarkdown(reply.get("text", "")), (0, 0, 0, 2))]
        return out

    def pr_view(self) -> list:
        """O painel 5 de um PR sem análise (ou ainda analisando): os dados e a descrição do PR."""
        item = self.prs.current()
        if not self.loaded or item is None:
            return [Text("Escolha um PR no painel 1.")]
        view = self.current_preview().get("view") or {}
        out: list = [Text(f"#{item.number} {view.get('title') or item.title}", "bold"),
                     Text(f"{item.owner}/{item.repo}", "dim"), *self.pr_meta(item)]
        if view:
            out.append(Text(f"{plural(view.get('changedFiles', 0), 'arquivo', 'arquivos')} · "
                            f"+{view.get('additions', 0)} −{view.get('deletions', 0)}"
                            + (" · rascunho" if view.get("isDraft") else "")))
            labels = [label.get("name", "") for label in view.get("labels") or []]
            if labels:
                out.append(Text("rótulos: " + ", ".join(labels)))
        out.append(Text(""))
        if self.run is None:
            out.append(Text.assemble(("Não analisado. ", "bold"), ("a", "bold cyan"),
                                     (" analisa com a IA; o diff já dá para ler nos painéis 2 e 4.", "")))
        else:
            out.append(Text(f"{item.status.label}: o briefing e os achados aparecem aqui quando a análise "
                            "terminar.", "cyan"))
        if view.get("body"):
            out += [Text(""), Text("Descrição", "bold cyan"), ReplyMarkdown(view["body"][:6000])]
        elif item.key in self.fetching:
            out += [Text(""), Text("carregando a descrição…")]
        return out

    def detail_text(self):
        lines = self.detail_lines()
        screen = self.screen
        height = self.pane_height(DETAIL)
        screen.detail_scroll = max(0, min(screen.detail_scroll, len(lines) - height))
        return self.join(lines[screen.detail_scroll:])

    def number_width(self) -> int:
        """Largura da coluna de números do arquivo aberto: 4, ou mais em arquivo com linha acima de 9999."""
        numbers = [row.new or row.old or 0 for row in self.screen.base_rows()] if self.stack else []
        return max(4, len(str(max(numbers, default=0))))

    def diff_margin(self) -> int:
        """Colunas antes do código: marca, espaço, número, espaço, sinal, espaço ("▶ 1234 + ")."""
        return self.number_width() + 5

    def row_indent(self, row: Row) -> int:
        """Recuo do código da linha (até metade do painel), para a continuação quebrada ficar embaixo dele."""
        if row.kind not in ("+", "-", " "):
            return 0
        code = row.text.replace("\t", "    ")
        return min(len(code) - len(code.lstrip(" ")), max(0, self.pane_width(DIFF) // 2 - self.diff_margin()))

    def diff_prefix(self, line: int, wrap_count: int) -> list:
        """Recuo da continuação de uma linha quebrada: a margem vazia e o recuo do próprio código (como o
        breakindent dos editores), com o fundo verde ou vermelho da linha."""
        if not wrap_count:
            return []
        rows = self.screen.rows() if self.stack else []
        row = rows[line] if 0 <= line < len(rows) else None
        indent = self.row_indent(row) if row else 0
        line_class = LINE_CLASS.get(row.kind, "") if row else ""
        sign = 2  # a coluna do sinal e o espaço depois dele: onde o fundo da linha começa
        return [("", " " * (self.diff_margin() - sign)), (line_class, " " * (sign + indent))]

    def detail_footer(self) -> list:
        """Na borda de baixo do painel 5: quanto texto falta abaixo (e se há texto acima)."""
        if not self.stack:
            return []
        lines = self.detail_lines()
        height = self.pane_height(DETAIL)
        below = len(lines) - self.screen.detail_scroll - height
        above = self.screen.detail_scroll > 0
        if below <= 0 and not above:
            return []
        parts = (["↑"] if above else []) + ([f"↓ mais {plural(below, 'linha', 'linhas')}"] if below > 0 else [])
        return [("class:muted", f" {' · '.join(parts)} ")]

    def diff_cursor(self) -> Point:
        return Point(0, self.screen.diff_cursor if self.stack else 0)

    # títulos ----------------------------------------------------------------------------------

    def title(self, pane: int) -> list:
        """Título na borda de cima, como no Lazygit: ─[1]─ e as abas (painéis 1 e 5) ou o nome do painel."""
        if not self.stack:
            return []
        screen = self.screen
        head = [("class:pane.title", f"[{pane + 1}]"), ("class:pane.border", "─")]
        room = max(4, self.pane_width(pane) - 6)
        if pane == PRS:
            return head + self.tabs_line(room)
        if pane == DETAIL:
            tabs = screen.detail_tabs()
            names = {"finding": f"Achado {screen.counter()} & Conversa", "chat": "Conversa",
                     "briefing": "Briefing" if self.run is not None and self.state()["briefing"] else "PR"}
            current = tabs.index(screen.mode) if screen.mode in tabs else tabs.index("briefing")
            if len(tabs) == 1:
                return head + [("class:pane.title", names[tabs[0]])]
            return head + self.tabs_line(room, [names[t] for t in tabs], current)
        if pane == DIFF and screen.path():
            path = screen.path()
            added, removed = counts(self.index[path])
            numbers = f" +{added} −{removed}"
            return head + [("class:pane.title", clip_left(path, max(8, room - len(numbers)))),
                           ("class:added", f" +{added}"), ("class:removed", f" −{removed}")]
        return head + [("class:pane.title", NAMES[pane])]

    def list_counter(self, pane: int) -> list:
        """Na borda de baixo das listas: a posição, como o "1 of 8" do Lazygit."""
        if not self.stack:
            return []
        screen = self.screen
        extra = ""
        if pane == PRS:
            prs = self.prs
            items = prs.visible()
            position, total = (prs.cursor + 1 if items else 0), len(items)
            cached = prs.cache.get(prs.section.query) if prs.section is not LOCAL else None
            if cached and cached["total"] > len(cached["items"]):
                extra += f" · {cached['total']} na busca"
            if prs.query:
                extra += f" · “{prs.query}”"
            if prs.section.query in prs.loading:
                extra += f" · {SPINNER[int(time.monotonic() * 10) % len(SPINNER)]}"
        elif pane == FILES:
            rows = screen.tree_rows()
            position, total = (screen.tree_pos() + 1 if rows else 0), len(rows)
            files = screen.paths()
            if files:
                extra += f" · {len(self.read_files & set(files))}/{len(files)} lidos"
        else:
            items = screen.findings()
            position, total = (screen.finding_pos() + 1 if items else 0), len(items)
        if not total:
            return [("class:pane.counter", f" 0 de 0{extra} ")] if extra else []
        return [("class:pane.counter", f" {position} de {total}{extra} ")]

    def header_text(self):
        if not self.base_visible():
            return super().header_text()
        width = self.columns() - 2
        busy = slots.busy(self.config.slots_dir, self.config.max_concurrent)
        queued = sum(1 for run in self.prs.latest.values() if runs.status(run).code == runs.QUEUED)
        right = Text(f"{busy}/{self.config.max_concurrent} análises" + (f" · {queued} na fila" if queued else ""),
                     "bold")
        item = self.prs.current()
        name = "review" + (f" / #{item.number}" if item and self.loaded else "")
        room = width - right.cell_len - 2 - len(name) - 3
        step, used = [], 0
        for style, text in self.next_step():  # o que falta fazer nesta rodada
            piece = clip(text, room - used) if get_cwidth(text) > room - used else text
            if not piece or room - used <= 0:
                break
            step.append((style, piece))
            used += get_cwidth(piece)
        gap = " " * max(2, width - len(name) - 3 - used - right.cell_len)
        return [("", " "), ("bold", name), ("class:muted", " · ")] + step + [("", gap), ("bold", right.plain)]

    # menu ------------------------------------------------------------------------------------------

    def menu_text(self):
        menu = self.menu
        if menu is None:
            return []
        out: list = []
        width = self.menu_width() - 2
        groups = [group for group in menu.groups() if group]
        if not groups:
            return [("class:popup.hint", f" nenhum comando com “{menu.query}”".ljust(width))]
        index = 0
        for number, group in enumerate(groups):
            if number:
                out += [("", "\n"), ("class:popup", " " * width)]  # a linha em branco entre o painel e as globais
            for entry in group:
                if out:
                    out.append(("", "\n"))
                style = (" class:popup.selected" if index == menu.selected else "") + \
                        ("" if entry.enabled else " class:popup.disabled")
                text = f" {entry.key:<6}"
                out += [("class:popup.key" + style, text),
                        ("class:popup.text" + style, clip(f" {entry.label}", width - len(text)).ljust(width - len(text)))]
                index += 1
        return out

    def menu_width(self) -> int:
        if self.menu is None:
            return 30
        longest = max(len(e.label) for e in self.menu.local + self.menu.common)
        return min(self.columns() - 4, max(40, longest + 12))

    def menu_height(self) -> int:
        """Altura pela lista inteira (sem filtro): a caixa não muda de tamanho enquanto se digita."""
        if self.menu is None:
            return 3
        return min(self.rows() - 2, len(self.menu.local) + len(self.menu.common) + 1 + 2)

    def menu_footer(self):
        menu = self.menu
        if menu is None:
            return []
        if not menu.query:
            return [("class:popup.hint", " (Type to filter) ")]
        return [("class:popup.key", f" Filtro: {menu.query}▏ ")]

    def menu_title(self):
        names = NAMES[self.screen.focus]
        return [("class:popup.title", f" Menu · {self.screen.focus + 1} {names} ")]

    # layout ------------------------------------------------------------------------------------------

    # Alturas da coluna da esquerda: proporção fixa da tela, sem mudar com a aba, o PR ou a quantidade de itens.
    # Cada painel rola por dentro (o cursor das listas vem do [SetCursorPosition]). Com weight, o prompt_toolkit
    # divide o espaço real da coluna, que muda quando o rodapé de atalhos ocupa 2 linhas.
    LEFT_WEIGHTS = (25, 45, 30)  # 1 PRs, 2 Arquivos (a árvore precisa de mais linhas), 3 Achados
    # Direita: o diff em altura total, ou a visão ampliada no lugar dele; a Atividade tem 3 linhas fixas.

    def box(self, body, title, height, *, focused=None, border="class:pane.border", footer=None, base=None):
        def style():
            if base:
                return base
            return "class:pane.focused" if focused is not None and focused() else "class:pane"

        def line(char):
            return Window(char=char, style=border, height=1)

        top = VSplit([Window(char="╭", width=1, height=1, style=border), Window(char="─", width=1, height=1,
                                                                                    style=border),
                      Window(FormattedTextControl(title), height=1, dont_extend_width=True), line("─"),
                      Window(char="╮", width=1, height=1, style=border)])
        middle = VSplit([Window(char="│", width=1, style=border), body, Window(char="│", width=1, style=border)])
        label = [Window(FormattedTextControl(footer), height=1, dont_extend_width=True),
                 Window(char="─", width=1, height=1, style=border)] if footer else []
        bottom = VSplit([Window(char="╰", width=1, height=1, style=border), line("─"), *label,
                         Window(char="╯", width=1, height=1, style=border)])
        return HSplit([top, middle, bottom], style=style, height=height)

    def detail_open(self) -> bool:
        return bool(self.stack) and self.screen.focus == DETAIL

    def build(self):
        app = super().build()
        self.pane_windows = [
            # O cursor de cada lista vem do marcador [SetCursorPosition] no texto: o prompt_toolkit guarda o
            # conteúdo enquanto o texto não muda, então uma posição calculada fora dele ficaria velha.
            Window(FormattedTextControl(self.prs_text), wrap_lines=False, scroll_offsets=ScrollOffsets(top=1,
                                                                                                        bottom=1)),
            Window(FormattedTextControl(self.files_text), wrap_lines=False,
                   scroll_offsets=ScrollOffsets(top=1, bottom=1)),
            Window(FormattedTextControl(self.findings_text), wrap_lines=False,
                   scroll_offsets=ScrollOffsets(top=1, bottom=1)),
            # Com wrap, a continuação começa depois da margem (marca, número e sinal), alinhada ao código.
            Window(FormattedTextControl(self.diff_text, get_cursor_position=self.diff_cursor),
                   wrap_lines=Condition(lambda: self.diff_wrap), get_line_prefix=self.diff_prefix,
                   scroll_offsets=ScrollOffsets(top=4, bottom=4)),
            Window(FormattedTextControl(self.detail_text), wrap_lines=False),
        ]
        heights = [Dimension(weight=weight) for weight in self.LEFT_WEIGHTS] + [Dimension(), Dimension()]
        # As abas do painel 1 ficam na borda de cima: a lista usa todas as linhas e rola sem levar as abas.
        bodies = self.pane_windows
        footers = {PRS: lambda: self.list_counter(PRS), FILES: lambda: self.list_counter(FILES),
                   FINDINGS: lambda: self.list_counter(FINDINGS), DETAIL: self.detail_footer}
        boxes = []
        for number, (body, height) in enumerate(zip(bodies, heights)):
            focused = Condition(lambda n=number: bool(self.stack) and self.screen.focus == n)
            boxes.append(self.box(body, lambda n=number: self.title(n), height, focused=focused,
                                  footer=footers.get(number)))
        wide = Condition(self.wide)
        in_panes = Condition(self.base_visible)
        modal = Condition(self.modal)
        activity = self.box(Window(FormattedTextControl(self.activity_text), wrap_lines=False),
                            lambda: [("class:pane.title", "Atividade")], Dimension.exact(3))
        two_columns = VSplit([
            HSplit([boxes[PRS], boxes[FILES], boxes[FINDINGS]], width=lambda: Dimension.exact(self.left_width())),
            HSplit([ConditionalContainer(boxes[DIFF], filter=Condition(lambda: not self.detail_open())),
                    ConditionalContainer(boxes[DETAIL], filter=Condition(self.detail_open)), activity]),
        ])
        single = HSplit([ConditionalContainer(boxes[n], filter=Condition(lambda n=n: bool(self.stack)
                                                                          and self.screen.focus == n))
                         for n in range(5)])
        old = app.layout.container  # HSplit: cabeçalho, corpo, campo de texto, estado, atalhos
        header, body, input_area, status, keys = old.children
        middle = HSplit([
            ConditionalContainer(two_columns, filter=in_panes & wide),
            ConditionalContainer(single, filter=in_panes & ~wide),
            ConditionalContainer(body, filter=~in_panes),
        ])
        # char=" " faz a janela pintar todas as células com o fundo do popup: o painel de trás não aparece.
        menu_box = self.box(Window(FormattedTextControl(self.menu_text), wrap_lines=False, char=" ",
                                   style="class:popup"), self.menu_title, Dimension(),
                            border="class:popup.border", base="class:popup", footer=self.menu_footer)
        # A caixa do comentário e do refino: o conteúdo da tela do núcleo e o campo de texto, com o mesmo
        # Buffer do campo do rodapé (veja input_window).
        typing = Condition(lambda: self.input is not None)
        self._modal_body = Window(FormattedTextControl(self.body_text, focusable=True), wrap_lines=False,
                                  always_hide_cursor=True, char=" ", style="class:popup")
        self._modal_input = Window(
            BufferControl(self.buffer), wrap_lines=True, height=Dimension(min=1, max=8), dont_extend_height=True,
            get_line_prefix=lambda line, wrap: [("class:arrow", " ❯ " if line == 0 and not wrap else "   ")],
            style="class:popup")
        modal_box = self.box(HSplit([
            self._modal_body,
            ConditionalContainer(HSplit([Window(FormattedTextControl(self.input_label), height=1,
                                                style="class:popup"), self._modal_input]), filter=typing),
        ]), self.modal_title, Dimension(), border="class:popup.border", base="class:popup")
        dialog = Float(ConditionalContainer(HSplit([modal_box], width=lambda: Dimension.exact(self.modal_width()),
                                                   height=lambda: Dimension.exact(self.modal_height())),
                                            filter=modal))
        menu = Float(ConditionalContainer(HSplit([menu_box], width=lambda: Dimension.exact(self.menu_width()),
                                                 height=lambda: Dimension.exact(self.menu_height())),
                                          filter=Condition(lambda: self.menu is not None)))
        root = FloatContainer(HSplit([header, middle, ConditionalContainer(input_area, filter=~modal), status, keys]),
                              floats=[dialog, menu])
        app.layout = Layout(root, focused_element=self.body_window)
        if TRUE_COLOR:
            app._color_depth = ColorDepth.DEPTH_24_BIT  # sem isso, o tmux-256color faz o prompt_toolkit usar 256
            app.style = PANES_STYLE
        else:
            app.style = merge_styles([PANES_STYLE, DIFF_256])
        return app

    # laço e teclado --------------------------------------------------------------------------------

    def boot(self) -> None:
        self.watch_runs()  # a primeira leitura só guarda o status; os acontecimentos começam daqui
        self.push(PanesScreen(self, self.start_focus))
        self.settle(force=True)
        if self.start_focus == FINDINGS and not self.screen.findings():
            self.screen.focus = FILES

    async def poll(self) -> None:
        import asyncio

        last_reload = time.monotonic()
        while True:
            if self.inbox is not None:
                messages = self.inbox.read()
                if messages:
                    self.changed()
                    quiet = any(m.get("type") == "briefing" for m in messages)
                    for message in messages:
                        self.dispatch(message, quiet)
            if time.monotonic() - last_reload > 1:
                last_reload = time.monotonic()
                self.prs.reload()       # estado das análises de cada PR
                self.watch_runs()       # caixa Atividade
                self.prs.ensure_fresh()  # a aba aberta venceu: busca de novo
            if self.stack:
                self.settle()
                self.screen.sync()
            self.app.invalidate()
            await asyncio.sleep(0.1)

    def keys_text(self):
        """Rodapé numa linha só, no formato do Lazygit: "Ação: tecla | Ação: tecla". O que não cabe fica no menu
        (?), que sempre aparece no fim."""
        screen = self.top()
        if self.input:
            pairs = list(self.input.keys)
        elif self.waiting and self.panes() is None:
            pairs = [("↑↓", "rolar"), ("ctrl+c", "sair sem esperar")]
        else:
            pairs = list(screen.keys()) if screen else []
        tail = [pair for pair in pairs if pair[0] == "?"]
        pairs = [pair for pair in pairs if pair[0] != "?"]
        width = self.columns() - 2

        def size(pair):
            return len(pair[1]) + 2 + len(pair[0])

        room = width - sum(size(pair) + 3 for pair in tail)
        fitted, used = [], 0
        for pair in pairs:
            if used + size(pair) + (3 if fitted else 0) > room:
                break
            used += size(pair) + (3 if fitted else 0)
            fitted.append(pair)
        parts: list = [("", " ")]
        for index, (key, label) in enumerate(fitted + tail):
            if index:
                parts.append(("class:sep", " | "))
            parts += [("", f"{label[:1].upper()}{label[1:]}: "), ("class:key", key)]
        return parts

    def body_height(self) -> int:
        screen = self.panes()
        if screen is not None:
            return self.pane_height(screen.focus)  # pgup/pgdn andam uma página do painel com foco
        return super().body_height()

    def scroll_by(self, lines: int) -> None:
        screen = self.panes()
        if screen is None:
            super().scroll_by(lines)
        else:
            screen.move(lines)

    def on_key(self, pressed) -> None:
        name = pressed.key.value if hasattr(pressed.key, "value") else pressed.key
        name = {"c-i": "tab", "c-m": "enter", "c-j": "enter"}.get(name, name)
        if self.menu is not None:
            self.menu_key(name)
            return
        screen = self.panes()
        if screen is not None and self.waiting and (name in NAVIGATION
                                                    or (screen.focus == PRS and name in PR_ACTIONS)):
            self.toast = None
            screen.handle(name)
            self.revision += 1
            return
        super().on_key(pressed)


def run(config: Config, flag: str = "", pinned: Item | None = None, focus: int = PRS) -> None:
    """Abre a tela única. Ao sair, avisa a rodada aberta que a tela fechou (o worker só registra)."""
    ui = Workspace(config, flag, pinned, focus)
    try:
        ui.main()
    except KeyboardInterrupt:
        pass
    finally:
        if ui.run is not None:
            channel.send(ui.run / channel.TO_AGENT, {"type": "closed"})
