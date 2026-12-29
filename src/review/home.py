"""Tela inicial: abas de PRs (seções configuráveis), o estado de cada revisão e as análises em segundo plano.

Cada aba é uma busca do GitHub definida em ~/.config/review/config.toml
(`[[sections]]`), no estilo do gh-dash, mais uma aba fixa no fim com as
revisões locais que não aparecem em nenhuma busca. Só a aba visível é
consultada: ao abrir ou trocar de aba, a lista em cache aparece na hora e,
se tiver mais de `section_cache_minutes`, é buscada de novo em segundo plano;
`r` força a busca da aba atual. Assim abrir o `review` não espera o GitHub e
o limite de buscas (30 por minuto) fica longe.

O estado local (Na fila, Analisando, Aguardando sua revisão, Em revisão,
Publicado, Falha) aparece em qualquer aba em que o PR estiver.

Mesmas cores e mesmo jeito de mostrar atalhos do painel da skill (review_ui).
"""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import review_github as github
import review_store as store
from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import BufferControl, ConditionalContainer, FormattedTextControl, HSplit, Layout, Window
from prompt_toolkit.styles import Style
from review_ui import SPINNER, task_key

from review import runs, slots, worker
from review.config import Config, Section

LOCAL = Section("Revisões locais", "", short_title="Locais")
STYLE = Style.from_dict({
    "key": "ansicyan bold", "sep": "ansibrightblack", "rule": "ansibrightblack", "title": "bold",
    "tab.name": "noinherit", "tab.current": "ansicyan bold reverse", "tab.full": "ansicyan", "tab.empty": "ansibrightblack",
    "cursor": "ansicyan bold", "title.item": "bold", "title.draft": "ansibrightblack nobold",
    "muted": "ansibrightblack", "tag": "ansibrightblack italic",
    "status.not_analyzed": "", "status.queued": "ansiyellow", "status.analyzing": "ansicyan",
    "status.waiting": "ansigreen bold", "status.reviewing": "ansigreen", "status.published": "ansigreen",
    "status.failed": "ansired", "toast": "ansiyellow", "spinner": "ansicyan", "arrow": "ansicyan bold",
})
SYMBOL = {runs.QUEUED: "●", runs.ANALYZING: "●", runs.WAITING: "●", runs.REVIEWING: "●",
          runs.PUBLISHED: "✓", runs.FAILED: "×"}  # sem revisão local (Não analisado) o PR não mostra estado
HEADER_ROWS = 3
FOOTER_ROWS = 2  # linha de estado (aviso, busca ou contagem) e atalhos: altura fixa para a lista não pular


def clip(text: str, width: int) -> str:
    """Corta no fim de uma palavra e põe reticências, para o texto caber em `width` colunas."""
    if len(text) <= width:
        return text
    cut = text[: max(1, width - 1)]
    if " " in cut[width // 2:]:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,;:-·([") + "…"


@dataclass
class Item:
    """Um PR numa aba: de uma busca do GitHub ou de uma rodada local."""
    owner: str
    repo: str
    number: int
    title: str
    url: str
    author: str = ""
    draft: bool = False
    run: Path | None = None
    status: runs.RunStatus = field(default_factory=lambda: runs.RunStatus(runs.NOT_ANALYZED))

    @property
    def key(self) -> str:
        return f"{self.owner}/{self.repo}#{self.number}"


def search(section: Section) -> dict:
    """Uma busca da API (search/issues, GET). Devolve os itens e o total, que pode passar do limite."""
    data = github.gh("api", "-X", "GET", "search/issues", "-f", f"q={section.query}",
                     "-f", f"per_page={section.limit}", "-f", "sort=updated", "-f", "order=desc")
    items = []
    for raw in data.get("items", []):
        owner, repo = raw["repository_url"].split("/")[-2:]
        items.append({"owner": owner, "repo": repo, "number": raw["number"], "title": raw["title"],
                      "url": raw["html_url"], "author": (raw.get("user") or {}).get("login", ""),
                      "draft": bool(raw.get("draft"))})
    return {"items": items, "total": data.get("total_count", len(items)), "fetched": time.time()}


class Home:
    """A aplicação da tela inicial. `run()` devolve a rodada que o usuário quer abrir, ou None para sair."""

    def __init__(self, config: Config, start_flag: str = ""):
        self.config = config
        self.sections = [*config.sections, LOCAL]
        self.tab = next((i for i, s in enumerate(self.sections) if start_flag and s.flag == start_flag), 0)
        self.cursor = 0
        self.selected_key: str | None = None  # o cursor segue o PR, não a posição, quando a lista muda
        self.query = ""
        self.toast = ""
        self.toast_at = 0.0
        self.loading: set[str] = set()  # queries sendo buscadas agora
        self.errors: dict[str, str] = {}
        self.cache: dict[str, dict] = store.read_json(self.cache_file(), {})
        self.items: list[Item] = []
        self.latest: dict[str, Path] = {}
        self.chosen: Path | None = None
        self.offset = 0  # primeiro item mostrado: a lista rola de item em item, nunca pela metade
        self.searching = False
        self.buffer = Buffer(multiline=False, on_text_changed=lambda _b: self.set_query(self.buffer.text))
        self.reload()
        self.ensure_fresh()
        self.app = self.build()

    # --- dados ---------------------------------------------------------------------

    @property
    def section(self) -> Section:
        return self.sections[self.tab]

    def cache_file(self) -> Path:
        return store.STATE_ROOT / "sections_cache.json"

    def ensure_fresh(self, force: bool = False) -> None:
        """Busca a aba atual se o cache não existe, venceu ou se `force`. Nunca bloqueia a tela."""
        section = self.section
        if section is LOCAL or section.query in self.loading:
            return
        if not force and section.query in self.errors:
            return  # a busca falhou: só tenta de novo com r, para não insistir a cada segundo
        cached = self.cache.get(section.query)
        age = time.time() - cached["fetched"] if cached else None
        if not force and age is not None and age < self.config.section_cache_minutes * 60:
            return
        self.loading.add(section.query)

        def work():
            try:
                self.cache[section.query] = search(section)
                self.errors.pop(section.query, None)
                store.private_dir(store.STATE_ROOT)
                store.write_json(self.cache_file(), self.cache)
            except Exception as error:  # sem rede ou query inválida: a lista em cache continua valendo
                self.errors[section.query] = str(error)[:160]
                self.notify(f"{section.title}: {str(error)[:100]}")
            finally:
                self.loading.discard(section.query)
                self.reload()
                self.invalidate()

        threading.Thread(target=work, daemon=True).start()

    def reload(self) -> None:
        """Monta os itens da aba atual com o estado local de cada PR."""
        self.latest = runs.latest_runs()
        section = self.section
        if section is LOCAL:
            items = self.local_items()
        else:
            items = [Item(**data) for data in (self.cache.get(section.query) or {}).get("items", [])]
        for item in items:
            item.run = self.latest.get(item.key)
            try:
                item.status = runs.status(item.run)
            except Exception:
                item.status = runs.RunStatus(runs.FAILED, "rodada ilegível")
        self.items = items
        if self.selected_key:
            keys = [i.key for i in self.visible()]
            if self.selected_key in keys:
                self.cursor = keys.index(self.selected_key)

    def local_items(self) -> list[Item]:
        """Rodadas locais de PRs que não aparecem em nenhuma busca."""
        shown = set()
        for other in self.config.sections:
            shown |= {f"{i['owner']}/{i['repo']}#{i['number']}"
                      for i in (self.cache.get(other.query) or {}).get("items", [])}
        items = []
        for key, run in sorted(self.latest.items(), key=lambda kv: kv[1].name, reverse=True):
            if key in shown:
                continue
            info = store.meta(run)
            items.append(Item(info.get("owner", "?"), info.get("repo", "?"), int(info.get("number") or 0),
                              info.get("title", ""), info.get("url", ""), info.get("author", "")))
        return items

    def visible(self) -> list[Item]:
        query = self.query.lower()
        return [i for i in self.items if not query or query in f"{i.number} {i.title} {i.repo} {i.author}".lower()]

    def current(self) -> Item | None:
        items = self.visible()
        if not items:
            return None
        self.cursor = max(0, min(self.cursor, len(items) - 1))
        self.selected_key = items[self.cursor].key
        return items[self.cursor]

    def set_query(self, text: str) -> None:
        self.query = text
        self.cursor = 0
        self.offset = 0

    def switch(self, tab: int) -> None:
        self.tab = tab % len(self.sections)
        self.cursor = 0
        self.offset = 0
        self.selected_key = None
        self.reload()
        self.ensure_fresh()

    def notify(self, text: str) -> None:
        self.toast, self.toast_at = text, time.monotonic()

    def invalidate(self) -> None:
        app = getattr(self, "app", None)
        if app:
            app.invalidate()

    # --- ações -----------------------------------------------------------------------

    def analyze(self, item: Item, mode: str = "padrão") -> None:
        if item.run and item.status.code in (runs.QUEUED, runs.ANALYZING):
            self.notify("já está em análise")
            return
        if item.run and item.status.code == runs.FAILED:
            worker.spawn(item.run)  # retoma a mesma rodada (e a mesma sessão do Claude)
            self.notify(f"retomando #{item.number}")
            return
        if item.run and item.status.code != runs.NOT_ANALYZED:
            self.notify("já analisado: enter abre; para analisar de novo, use review <url> --new")
            return
        self.notify(f"#{item.number} na fila")

        def work():
            try:
                run = runs.create(github.resolve_pr(item.url), mode)
                worker.spawn(run)
            except Exception as error:
                self.notify(f"não deu para analisar #{item.number}: {str(error)[:80]}")
            self.reload()

        threading.Thread(target=work, daemon=True).start()

    def cancel(self, item: Item) -> None:
        if item.run and worker.cancel(item.run):
            self.notify(f"cancelando #{item.number}")
        else:
            self.notify("nada em andamento neste PR")

    def open(self, item: Item) -> None:
        if not item.run:
            self.notify("ainda não analisado: aperte a para analisar")
            return
        self.chosen = item.run
        self.app.exit()

    # --- desenho ---------------------------------------------------------------------

    def columns(self) -> int:
        try:
            return self.app.output.get_size().columns
        except Exception:
            return 100

    def width(self) -> int:
        return max(40, min(self.columns() - 2, 120))

    def rows(self) -> int:
        try:
            return self.app.output.get_size().rows
        except Exception:
            return 30

    def has_items(self, section: Section) -> bool | None:
        """True com PRs, False vazia, None ainda não buscada."""
        if section is LOCAL:
            return bool(self.local_items())
        cached = self.cache.get(section.query)
        return None if cached is None else bool(cached["items"])

    def tabs(self) -> list:
        """Barra de abas: número, nome curto e ● com PRs (○ apagado se vazia). Sem caber, só o número."""
        def render(compact: bool) -> list:
            out = []
            for index, section in enumerate(self.sections):
                current = index == self.tab
                number = str(index + 1) if index < 9 else ""
                label = " ".join(p for p in (number, "" if compact and not current else section.label) if p)
                full = self.has_items(section)
                mark = [] if full is None else [("class:tab.full" if full else "class:tab.empty", "●" if full else "○")]
                if current:
                    out.append(("class:tab.current", f" {label} " + (("● " if full else "○ ") if mark else "")))
                else:
                    out += [("class:tab.name", f" {label} "), *mark, ("", " " if mark else "")]
                out.append(("class:sep", "│"))
            return out[:-1]

        full = render(False)
        if sum(len(text) for _, text in full) <= self.columns() - 2:
            return full
        return render(True)

    def header(self):
        width = self.width()
        busy = slots.busy(self.config.slots_dir, self.config.max_concurrent)
        queued = sum(1 for run in self.latest.values() if runs.status(run).code == runs.QUEUED)
        right = f"{busy}/{self.config.max_concurrent} análises" + (f" · {queued} na fila" if queued else "")
        left = "review"
        pad = max(2, width - len(left) - len(right))
        return [("", " "), ("class:title", left), ("", " " * pad), ("class:title", right), ("", "\n "),
                *self.tabs(), ("", "\n "), ("class:rule", "─" * width)]

    def capacity(self) -> int:
        """Quantos PRs inteiros (2 linhas cada) cabem na lista, descontada a linha em branco do topo."""
        height = self.rows() - HEADER_ROWS - FOOTER_ROWS - (1 if self.searching else 0)
        return max(1, (height - 1) // 2)

    def body(self):
        items = self.visible()
        current = self.current()
        section = self.section
        if section.query and section.query in self.errors and not items:
            return [("", "\n  "), ("class:status.failed", clip(f"A busca falhou: {self.errors[section.query]}",
                                                              self.columns() - 3)),
                    ("", "\n  "), ("class:muted", clip(f"query: {section.query}", self.columns() - 3)),
                    ("", "\n  r tenta de novo")]
        if not items:
            if section.query in self.loading:
                empty = "buscando no GitHub…"
            else:
                empty = "nenhum PR com essa busca." if self.query else "nenhum PR nesta aba."
            return [("", f"\n  {empty}")]
        capacity = self.capacity()
        self.offset = max(0, min(self.offset, len(items) - capacity))
        if self.cursor < self.offset:
            self.offset = self.cursor
        elif self.cursor >= self.offset + capacity:
            self.offset = self.cursor - capacity + 1
        width = self.columns() - 4  # "❯ " à esquerda e uma coluna livre à direita
        out: list = [("", "\n")]
        for item in items[self.offset: self.offset + capacity]:
            selected = item is current
            title_style = "class:title.draft" if item.draft else "class:title.item"
            out += [("class:cursor", " ❯ " if selected else "   "),
                    (title_style, clip(f"#{item.number} {item.title}", width)), ("", "\n")]
            jira = task_key({"title": item.title, "number": item.number})
            jira = "" if jira.startswith("#") else jira  # sem chave do Jira, task_key devolve o número do PR
            meta = " · ".join(p for p in (item.repo, jira, item.author) if p)
            line: list = [("class:muted", meta)]
            used = len(meta)
            if item.draft:
                line += [("", " "), ("class:tag", "[rascunho]")]
                used += 11
            status = item.status
            if status.code in SYMBOL:
                label = f"{SYMBOL[status.code]} {status.label}" + (f" · {status.detail}" if status.detail else "")
                line += [("class:muted", " · "), (f"class:status.{status.code}", clip(label, max(8, width - used - 3)))]
                used += 3 + len(label)
            if used > width:  # repositório ou autor longos: corta a parte cinza, o estado fica
                line[0] = ("class:muted", clip(meta, max(8, width - (used - len(meta)))))
            out += [("", "   "), *line, ("", "\n")]
        return out

    def status_line(self) -> list:
        section = self.section
        if self.toast and time.monotonic() - self.toast_at < 6:
            return [("class:toast", self.toast)]
        if section.query in self.loading:
            return [("class:spinner", SPINNER[int(time.monotonic() * 10) % len(SPINNER)]),
                    ("", f" atualizando {section.title}")]
        if section is LOCAL:
            count = len(self.items)
            return [("class:muted", f"{count} {'revisão local' if count == 1 else 'revisões locais'} "
                                    "fora das outras abas")]
        cached = self.cache.get(section.query)
        if not cached:
            return []
        shown, total = len(cached["items"]), cached["total"]
        count = f"{shown} de {total} PRs" if total > shown else f"{shown} PR" + ("" if shown == 1 else "s")
        if self.query:
            count = f"{len(self.visible())} com “{self.query}” · " + count
        minutes = int((time.time() - cached["fetched"]) // 60)
        when = f"atualizada há {minutes} min" if minutes else "atualizada agora"
        return [("class:muted", f"{section.title} · {count} · {when}")]

    def shortcuts(self) -> list[tuple[str, str]]:
        if self.searching:
            return [("enter", "filtrar"), ("esc", "limpar")]
        item = self.current()
        last = min(9, len(self.sections))
        pairs = [("↑↓", "mover"), (f"tab/1-{last}", "aba"), ("enter", "abrir"), ("a", "analisar")]
        if item and item.status.code in (runs.QUEUED, runs.ANALYZING):
            pairs.append(("x", "cancelar"))
        pairs += [("/", "filtrar"), ("r", "atualizar"), ("q", "sair")]
        optional = [("r", "atualizar"), ("/", "filtrar"), ("enter", "abrir")]  # somem nesta ordem se faltar espaço
        while sum(len(k) + len(v) + 4 for k, v in pairs) > self.columns() - 2 and optional:
            pair = optional.pop(0)
            if pair in pairs:
                pairs.remove(pair)
        return pairs

    def footer(self):
        out: list = [("", " "), *self.status_line(), ("", "\n ")]
        for index, (key, label) in enumerate(self.shortcuts()):
            if index:
                out.append(("class:sep", " · "))
            out += [("class:key", key), ("", f" {label}")]
        return out

    def build(self) -> Application:
        bindings = KeyBindings()
        typing = Condition(lambda: self.searching)

        def move(delta: int):
            self.cursor = max(0, min(len(self.visible()) - 1, self.cursor + delta))

        def on_item(action):
            def handler(event):
                item = self.current()
                if item:
                    action(item)
            return handler

        for key in ("up", "k"):
            bindings.add(key, filter=~typing)(lambda e: move(-1))
        for key in ("down", "j"):
            bindings.add(key, filter=~typing)(lambda e: move(1))
        for key in ("tab", "right", "l"):
            bindings.add(key, filter=~typing)(lambda e: self.switch(self.tab + 1))
        for key in ("s-tab", "left", "h"):
            bindings.add(key, filter=~typing)(lambda e: self.switch(self.tab - 1))
        for number in range(1, min(9, len(self.sections)) + 1):
            bindings.add(str(number), filter=~typing)(lambda e, n=number: self.switch(n - 1))
        bindings.add("enter", filter=~typing)(on_item(self.open))
        bindings.add("a", filter=~typing)(on_item(self.analyze))
        bindings.add("x", filter=~typing)(on_item(self.cancel))
        bindings.add("r", filter=~typing)(lambda e: self.ensure_fresh(force=True))

        @bindings.add("/", filter=~typing)
        def _search(event):
            self.searching = True
            event.app.layout.focus(self.search_window)

        @bindings.add("enter", filter=typing)
        def _search_done(event):
            self.searching = False
            event.app.layout.focus(self.body_window)

        @bindings.add("escape", filter=typing)
        def _search_cancel(event):
            self.buffer.text = ""
            self.searching = False
            event.app.layout.focus(self.body_window)

        @bindings.add("q", filter=~typing)
        @bindings.add("c-c")
        def _quit(event):
            event.app.exit()

        self.body_window = Window(FormattedTextControl(self.body, focusable=True), wrap_lines=False,
                                  always_hide_cursor=True)
        self.search_window = Window(BufferControl(self.buffer), height=1,
                                    get_line_prefix=lambda *_: [("class:arrow", " / ")])
        layout = Layout(HSplit([
            Window(FormattedTextControl(self.header), height=HEADER_ROWS),
            self.body_window,
            ConditionalContainer(self.search_window, filter=typing),
            Window(FormattedTextControl(self.footer), height=FOOTER_ROWS),
        ]), focused_element=self.body_window)
        app = Application(layout=layout, key_bindings=bindings, style=STYLE, full_screen=True,
                          refresh_interval=0.2, mouse_support=False)
        app.ttimeoutlen = 0.05
        return app

    def run(self) -> Path | None:
        async def tick():
            while True:
                await asyncio.sleep(1)
                self.reload()
                self.ensure_fresh()  # cache venceu com a aba aberta: busca de novo

        self.chosen = None
        self.app.run(pre_run=lambda: self.app.create_background_task(tick()))
        return self.chosen
