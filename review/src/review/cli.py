"""Linha de comando do review.

  review                 tela única: PRs (abas do config.toml), arquivos, achados, diff e detalhe
  review 12329           a mesma tela, com o PR escolhido (da pasta atual ou URL); analisa se preciso
  review --requested     abre na aba com flag = "requested" (padrão: Para mim ou time)
  review --mine          aba com flag = "mine" (padrão: Meus PRs abertos)
  review --history       aba com flag = "history" (padrão: Meus mergeados)
  review 12329 --deep    modo da análise: --quick, --deep ou --learn (padrão: equilibrado)
  review 12329 --new     começa outra rodada mesmo havendo uma salva
  review worker <pasta>  (interno) processo de um PR em segundo plano
  review cancel <n|url>  cancela a análise em andamento de um PR
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import review_github as github

from review import runs, worker
from review.config import load


def find_run(ref: str) -> tuple[dict, Path | None]:
    pr = github.resolve_pr(ref)
    return pr, runs.latest_runs().get(runs.pr_key(pr))


def open_pr(ref: str, mode: str, new: bool) -> Path:
    pr, run = find_run(ref)
    if run is None or new:
        run = runs.create(pr, mode)
        print(f"#{pr['number']} {pr['title']}\nna fila para análise ({mode})")
    if not store_has_briefing(run):
        worker.spawn(run)
    return run


def store_meta(run: Path) -> dict:
    import review_store as store
    return store.meta(run)


def store_has_briefing(run: Path) -> bool:
    import review_store as store
    return bool(store.state(run)["briefing"])


def main() -> None:
    parser = argparse.ArgumentParser(prog="review", description="Revisão de PRs com um agente do Claude.")
    parser.add_argument("pr", nargs="?", help="número ou URL do PR, worker <pasta> ou cancel <pr>")
    parser.add_argument("extra", nargs="?", help=argparse.SUPPRESS)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--requested", action="store_true")
    group.add_argument("--mine", action="store_true")
    group.add_argument("--history", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--quick", action="store_true")
    modes.add_argument("--deep", action="store_true")
    modes.add_argument("--learn", action="store_true")
    parser.add_argument("--new", action="store_true")
    args = parser.parse_args()

    if args.pr == "worker":
        sys.exit(worker.run_worker(Path(args.extra)))
    if args.pr == "cancel":
        _, run = find_run(args.extra)
        print("cancelando" if run and worker.cancel(run) else "nada em andamento")
        return

    from review import panes
    from review.home import Item

    config = load()
    mode = "quick" if args.quick else "deep" if args.deep else "learn" if args.learn else "padrão"
    flag = "requested" if args.requested else "mine" if args.mine else "history" if args.history else ""
    pinned, focus = None, panes.PRS
    if args.pr:
        try:
            run = open_pr(args.pr, mode, args.new)
        except github.GitHubError as error:
            sys.exit(f"review: GitHub: {error}")
        info = store_meta(run)
        pinned = Item(info["owner"], info["repo"], int(info["number"]), info.get("title", ""), info.get("url", ""),
                      info.get("author", ""), bool(info.get("draft")))
        focus = panes.FINDINGS  # sem achados, a tela troca para Arquivos
    panes.run(config, flag, pinned, focus)
