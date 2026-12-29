"""Lista de PRs do painel 1: abas (seções configuráveis), cache por aba e estado local de cada PR.

Cada aba é uma busca do GitHub definida em ~/.config/review/config.toml
(`[[sections]]`), no estilo do gh-dash, mais uma aba fixa no fim com as
revisões locais que não aparecem em nenhuma busca. Só a aba visível é
consultada: ao abrir ou trocar de aba, a lista em cache aparece na hora e,
se tiver mais de `section_cache_minutes`, é buscada de novo em segundo plano;
`r` força a busca da aba atual. Assim abrir o `review` não espera o GitHub e
o limite de buscas (30 por minuto) fica longe.

O estado local (Na fila, Analisando, Aguardando sua revisão, Em revisão,
Publicado, Falha) aparece em qualquer aba em que o PR estiver.

Só dados: quem desenha é o painel 1 (review.panes). `on_change` avisa a tela
quando uma busca termina; `notify` mostra um aviso.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Callable

import review_github as github
import review_store as store

from review import prmeta, runs, worker
from review.config import Config, Section

LOCAL = Section("Revisões locais", "", short_title="Locais")


def clip(text: str, width: int) -> str:
    """Corta no fim de uma palavra e põe reticências, para o texto caber em `width` colunas."""
    if len(text) <= width:
        return text
    cut = text[: max(1, width - 1)]
    if " " in cut[width // 2:]:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,;:-·([") + "…"


def item_from(data: dict) -> "Item":
    """Item do cache: campo que o cache não tem (versão antiga) fica no padrão; campo desconhecido é ignorado."""
    return Item(**{k: v for k, v in data.items() if k in ITEM_FIELDS and k not in ("run", "status")})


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
    approvals: int = 0  # aprovações e pedidos de mudança (última review de cada pessoa), da busca
    changes: int = 0
    run: Path | None = None
    status: runs.RunStatus = field(default_factory=lambda: runs.RunStatus(runs.NOT_ANALYZED))

    @property
    def key(self) -> str:
        return f"{self.owner}/{self.repo}#{self.number}"

    def pr(self) -> dict:
        """O mínimo que o review_github precisa para `gh pr diff` e `gh pr view`."""
        return {"owner": self.owner, "repo": self.repo, "number": self.number, "url": self.url,
                "title": self.title, "author": self.author, "draft": self.draft}


def search(section: Section) -> dict:
    """Uma busca do GitHub (GraphQL search, leitura) com o mesmo filtro da seção, já com as revisões de cada PR.
    Devolve os itens e o total, que pode passar do limite."""
    data = github.graphql(prmeta.SEARCH_QUERY, q=f"{section.query} sort:updated-desc", n=int(section.limit))
    found = data.get("search") or {}
    items = [item for item in map(prmeta.search_item, found.get("nodes") or []) if item]
    return {"items": items, "total": found.get("issueCount", len(items)), "fetched": time.time()}


class PrList:
    """PRs da aba ativa com o estado local. O cursor segue o PR (pela chave) quando a lista muda."""

    def __init__(self, config: Config, start_flag: str = "", *, notify: Callable[[str], None] = lambda _t: None,
                 on_change: Callable[[], None] = lambda: None):
        self.config = config
        self.sections = [*config.sections, LOCAL]
        self.tab = next((i for i, s in enumerate(self.sections) if start_flag and s.flag == start_flag), 0)
        self.cursor = 0
        self.selected_key: str | None = None
        self.query = ""
        self.loading: set[str] = set()  # queries sendo buscadas agora
        self.errors: dict[str, str] = {}
        self.cache: dict[str, dict] = store.read_json(self.cache_file(), {})
        self.items: list[Item] = []
        self.latest: dict[str, Path] = {}
        self.pinned: Item | None = None  # PR aberto por `review <n>`: fica na lista mesmo fora da aba
        self.notify = notify
        self.on_change = on_change
        self.reload()
        self.ensure_fresh()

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
                self.on_change()

        threading.Thread(target=work, daemon=True).start()

    def reload(self) -> None:
        """Monta os itens da aba atual com o estado local de cada PR."""
        self.latest = runs.latest_runs()
        section = self.section
        if section is LOCAL:
            items = self.local_items()
        else:
            items = [item_from(data) for data in (self.cache.get(section.query) or {}).get("items", [])]
        if self.pinned and self.pinned.key not in {i.key for i in items}:
            items.insert(0, Item(**{k: v for k, v in vars(self.pinned).items() if k not in ("run", "status")}))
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

    def has_items(self, section: Section) -> bool | None:
        """True com PRs, False vazia, None ainda não buscada."""
        if section is LOCAL:
            return bool(self.local_items())
        cached = self.cache.get(section.query)
        return None if cached is None else bool(cached["items"])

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

    def move(self, step: int) -> None:
        items = self.visible()
        if items:
            self.cursor = max(0, min(len(items) - 1, self.cursor + step))
            self.selected_key = items[self.cursor].key

    def select(self, key: str) -> None:
        self.selected_key = key
        self.reload()

    def set_query(self, text: str) -> None:
        self.query = text
        self.cursor = 0

    def switch(self, tab: int) -> None:
        self.tab = tab % len(self.sections)
        self.cursor = 0
        self.selected_key = None
        self.reload()
        self.ensure_fresh()

    # --- ações -----------------------------------------------------------------------

    def analyze(self, item: Item, mode: str = "padrão", done: Callable[[Path], None] = lambda _r: None) -> None:
        """Cria a rodada e abre o worker (em segundo plano: resolve_pr consulta o GitHub)."""
        if item.run and item.status.code in (runs.QUEUED, runs.ANALYZING):
            self.notify("já está em análise")
            return
        if item.run and item.status.code == runs.FAILED:
            worker.spawn(item.run)  # retoma a mesma rodada (e a mesma sessão do Claude)
            self.notify(f"retomando #{item.number}")
            return
        if item.run and item.status.code != runs.NOT_ANALYZED:
            self.notify("já analisado; para analisar de novo, use review <url> --new")
            return
        self.notify(f"#{item.number} na fila")

        def work():
            try:
                run = runs.create(github.resolve_pr(item.url), mode)
                worker.spawn(run)
                self.reload()
                done(run)
            except Exception as error:
                self.notify(f"não deu para analisar #{item.number}: {str(error)[:80]}")
            self.on_change()

        threading.Thread(target=work, daemon=True).start()

    def cancel(self, item: Item) -> None:
        if item.run and worker.cancel(item.run):
            self.notify(f"cancelando #{item.number}")
        else:
            self.notify("nada em andamento neste PR")


ITEM_FIELDS = {f.name for f in fields(Item)}
