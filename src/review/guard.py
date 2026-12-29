"""O que o agente pode executar. Tudo aqui é regra pura, sem IA, e é testado.

O agente investiga e propõe; quem publica é o programa. Por isso ele não tem
Bash, Write, Edit, WebFetch nem conectores: só leitura de arquivos dentro de
pastas permitidas, `git` de leitura e `gh` de leitura, executados sem shell
(lista de argumentos, sem interpretação de `;`, `|`, `$()`).

Duas camadas usam estas regras:
- as ferramentas `git_read` e `gh_read` recusam o comando antes de executar;
- o hook PreToolUse do agente (`tool_decision`) nega qualquer ferramenta fora
  da lista, inclusive as chamadas de subagentes.
"""

from __future__ import annotations

import os
from pathlib import Path

GIT_SUBCOMMANDS = {"log", "show", "diff", "blame", "grep", "ls-files", "ls-tree", "rev-parse", "merge-base",
                   "cat-file", "shortlog", "describe", "name-rev", "rev-list", "status", "branch", "tag"}
# Opções que escrevem arquivo ou executam programa, em qualquer subcomando.
GIT_FORBIDDEN = ("--output", "-o", "--ext-diff", "--open-files-in-pager", "-O", "--exec", "-c", "--config-env",
                 "--git-dir", "--work-tree", "--no-index", "--delete", "-d", "-D", "-m", "-M", "--move",
                 "--set-upstream-to", "-u", "--edit-description", "-f", "--force", "--create-reflog")

GH_COMMANDS = {("pr", "view"), ("pr", "diff"), ("pr", "checks"), ("pr", "list"), ("issue", "view"),
               ("issue", "list"), ("search", "prs"), ("search", "issues"), ("search", "code"), ("repo", "view"),
               ("run", "view"), ("run", "list"), ("api",)}
# `gh api` vira POST com campo ou entrada, e o método pode ser trocado: só GET passa.
GH_API_FORBIDDEN = ("-f", "-F", "--field", "--raw-field", "--input", "-X", "--method")
GH_FORBIDDEN = ("--web", "-w", "--edit", "--comment", "--approve", "--request-changes", "--body", "--body-file")

BLOCKED_PATHS = (Path.home() / ".config", Path.home() / ".ssh", Path.home() / ".aws", Path.home() / ".gnupg",
                 Path.home() / ".claude", Path.home() / ".local" / "share" / "keyrings")


class Refused(ValueError):
    """Comando ou caminho fora do que o review permite. A mensagem diz o motivo ao agente."""


def _option_name(arg: str) -> str:
    return arg.split("=", 1)[0]


def check_git(args: list[str]) -> None:
    if not args:
        raise Refused("informe o subcomando do git")
    if args[0] not in GIT_SUBCOMMANDS:
        raise Refused(f"git {args[0]} não é permitido; use um destes: {', '.join(sorted(GIT_SUBCOMMANDS))}")
    for arg in args[1:]:
        if _option_name(arg) in GIT_FORBIDDEN:
            raise Refused(f"a opção {arg} não é permitida (escreve arquivo, executa programa ou altera o repositório)")
    if args[0] in ("branch", "tag") and any(not a.startswith("-") for a in args[1:]):
        raise Refused(f"git {args[0]} só para listar (sem nome de branch ou tag)")


def check_gh(args: list[str]) -> None:
    if not args:
        raise Refused("informe o comando do gh")
    command = (args[0],) if args[0] == "api" else tuple(args[:2])
    if command not in GH_COMMANDS:
        raise Refused(f"gh {' '.join(command)} não é permitido; só leitura: "
                      f"{', '.join(' '.join(c) for c in sorted(GH_COMMANDS))}")
    for arg in args:
        if _option_name(arg) in GH_FORBIDDEN:
            raise Refused(f"a opção {arg} não é permitida no review")
    if command == ("api",):
        endpoint = next((a for a in args[1:] if not a.startswith("-")), "")
        if endpoint.strip("/") == "graphql" or endpoint.startswith("graphql"):
            raise Refused("gh api graphql não é permitido (aceitaria mutation); use a API REST com GET")
        for arg in args[1:]:
            name = _option_name(arg)
            if name in GH_API_FORBIDDEN or (arg.startswith("-X") and len(arg) > 2):
                raise Refused(f"gh api só com GET: {arg} não é permitido")


def _under(path: Path, folder: Path) -> bool:
    folder = Path(os.path.realpath(folder))
    return path == folder or folder in path.parents


def inside(path: Path, roots: list[Path]) -> bool:
    """Dentro de uma raiz e fora das pastas de credenciais. Links simbólicos são seguidos antes de comparar."""
    resolved = Path(os.path.realpath(path))
    if any(_under(resolved, blocked) for blocked in BLOCKED_PATHS):
        return False
    return any(_under(resolved, root) for root in roots)


def check_path(tool_name: str, tool_input: dict, roots: list[Path], cwd: Path) -> None:
    """Read, Grep e Glob só dentro das raízes (worktree do PR, skills, pasta da rodada)."""
    candidates = []
    for key in ("file_path", "path", "notebook_path"):
        if tool_input.get(key):
            candidates.append(tool_input[key])
    pattern = tool_input.get("pattern")
    if tool_name == "Glob" and pattern and os.path.isabs(pattern):
        candidates.append(pattern.split("*", 1)[0] or "/")
    if not candidates:
        candidates.append(str(cwd))
    for candidate in candidates:
        path = Path(candidate if os.path.isabs(candidate) else cwd / candidate)
        if not inside(path, roots):
            raise Refused(f"{tool_name} fora das pastas do review: {candidate}")


READ_TOOLS = ("Read", "Grep", "Glob")


def tool_decision(tool_name: str, tool_input: dict, *, allowed: set[str], roots: list[Path], cwd: Path) -> str | None:
    """None se pode; senão, o motivo da recusa. Usado pelo hook PreToolUse."""
    if tool_name in READ_TOOLS:
        try:
            check_path(tool_name, tool_input, roots, cwd)
        except Refused as reason:
            return str(reason)
        return None
    if tool_name in allowed:
        return None
    return f"{tool_name} não é permitido no review: o agente só lê e propõe; quem publica é o programa"
