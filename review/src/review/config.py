"""Configuração do review: arquivo TOML opcional, com padrões que funcionam sem ele.

Arquivos: ~/.config/review/config.toml (o chezmoi instala, vai para o git) e, por
cima dele, ~/.config/review/config.local.toml (fora do git), para o que não deve
ir para os dotfiles, como as abas e o site do Jira da empresa. Uma chave do
arquivo local substitui a do principal; `sections` no local troca todas as abas.
Chaves:

    max_concurrent = 2        # análises rodando ao mesmo tempo; o resto espera na fila
    idle_minutes = 10         # sem atividade, o processo do PR encerra (a sessão é retomada pelo id)
    model = ""                # vazio: o modelo padrão da conta
    effort = ""               # low, medium, high, xhigh, max; vazio: o padrão
    skill_dir = "~/.agents/skills/assist-review"   # de onde vem a metodologia
    instructions = "~/.claude/CLAUDE.md"           # instruções pessoais de comunicação
    jira_site = ""            # site do Jira (empresa.atlassian.net); vazio, sem Jira
    section_cache_minutes = 5 # quanto tempo a lista de uma aba vale antes de buscar de novo

    [[sections]]              # abas da tela inicial, nesta ordem (sem nenhuma: as padrão abaixo)
    title = "Para mim (direto)"
    query = "is:pr is:open review:required user-review-requested:@me -reviewed-by:@me"
    short_title = "Direto"    # opcional: nome curto na barra de abas
    flag = "requested"        # opcional: --requested, --mine ou --history abrem esta aba
    limit = 50                # opcional: quantos PRs buscar (máximo 100)

Na busca do GitHub, `org:` e `repo:` na mesma query se somam (OU): para um
repositório só, use `repo:dono/nome` sem `org:`.

A pasta de estado é a mesma da skill (PR_REVIEW_STATE ou ~/.local/state/pr-review),
para as rodadas antigas continuarem visíveis.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

import review_store as store

CONFIG_FILE = Path(os.environ.get("REVIEW_CONFIG", Path.home() / ".config" / "review" / "config.toml"))


def local_file() -> Path:
    """O arquivo local fica ao lado do principal: config.toml → config.local.toml."""
    return CONFIG_FILE.with_name(CONFIG_FILE.stem + ".local" + CONFIG_FILE.suffix)


@dataclass(frozen=True)
class Section:
    title: str
    query: str
    flag: str = ""
    limit: int = 50
    short_title: str = ""  # nome na barra de abas; vazio usa o title

    @property
    def label(self) -> str:
        return self.short_title or self.title


DEFAULT_SECTIONS = (
    Section("Para mim (direto)", "is:pr is:open review:required user-review-requested:@me -reviewed-by:@me",
            short_title="Direto"),
    Section("Para mim ou time",
            "is:pr is:open review:required review-requested:@me -reviewed-by:@me -author:dependabot[bot]",
            flag="requested", short_title="Para mim"),
    Section("Meus PRs abertos", "is:pr is:open author:@me", flag="mine", short_title="Meus"),
    Section("Meus mergeados", "is:pr author:@me is:merged", flag="history", short_title="Merge"),
)


@dataclass(frozen=True)
class Config:
    max_concurrent: int = 2
    idle_minutes: float = 10
    model: str = ""
    effort: str = ""
    skill_dir: Path = Path.home() / ".agents" / "skills" / "assist-review"
    instructions: Path = Path.home() / ".claude" / "CLAUDE.md"
    sections: tuple[Section, ...] = DEFAULT_SECTIONS
    jira_site: str = ""  # ex.: empresa.atlassian.net; vazio, a análise segue sem o Jira
    section_cache_minutes: float = 5

    @property
    def state_root(self) -> Path:
        return store.STATE_ROOT

    @property
    def repos_dir(self) -> Path:
        """Clones dos repositórios, dentro da pasta de estado (dado corporativo não sai dela)."""
        return self.state_root / "repos"

    @property
    def worktrees_dir(self) -> Path:
        return self.state_root / "worktrees"

    @property
    def slots_dir(self) -> Path:
        return self.state_root / "slots"


def load() -> Config:
    """Lê o arquivo principal e o local, se existirem. Chave desconhecida é ignorada; valor fora do tipo cai no padrão."""
    data: dict = {}
    for path in (CONFIG_FILE, local_file()):
        if path.exists():
            with path.open("rb") as handle:
                data.update(tomllib.load(handle))
    defaults = Config()
    return Config(
        max_concurrent=max(1, int(data.get("max_concurrent", defaults.max_concurrent))),
        idle_minutes=float(data.get("idle_minutes", defaults.idle_minutes)),
        model=str(data.get("model", "")),
        effort=str(data.get("effort", "")),
        skill_dir=Path(os.path.expanduser(data.get("skill_dir", str(defaults.skill_dir)))),
        instructions=Path(os.path.expanduser(data.get("instructions", str(defaults.instructions)))),
        sections=tuple(Section(str(raw["title"]), str(raw["query"]), str(raw.get("flag", "")),
                               max(1, min(100, int(raw.get("limit", 50)))), str(raw.get("short_title", "")))
                       for raw in data.get("sections", []) if raw.get("title") and raw.get("query"))
        or defaults.sections,
        jira_site=str(data.get("jira_site", defaults.jira_site)),
        section_cache_minutes=float(data.get("section_cache_minutes", defaults.section_cache_minutes)),
    )
