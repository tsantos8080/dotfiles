"""Copiar para a área de transferência: o comentário proposto, o achado inteiro em Markdown ou o local no diff.

O texto é montado aqui (funções puras, testáveis) e entregue ao primeiro programa de clipboard que existir:
wl-copy (Wayland), xclip ou xsel (X11) e pbcopy (macOS).
"""

from __future__ import annotations

import os
import shutil
import subprocess

from review_ui import location


def comment_text(entry: dict) -> str:
    """O texto exato que iria para o GitHub."""
    return (entry["current"].get("comment") or "").strip()


def finding_markdown(entry: dict) -> str:
    """O achado completo: local, título, problema, impacto e o comentário proposto."""
    version = entry["current"]
    out = [f"**{version.get('title', '').strip()}**", f"`{location(version)}`"]
    for title, key in (("Problema", "explanation"), ("Impacto", "impact")):
        value = (version.get(key) or "").strip()
        if value:
            out += ["", f"**{title}:** {value}"]
    comment = comment_text(entry)
    if comment:
        out += ["", "**Comentário proposto:**", "", *[f"> {line}" if line else ">" for line in comment.splitlines()]]
    return "\n".join(out)


def location_text(path: str, first: int, last: int | None = None) -> str:
    """arquivo:linha, ou arquivo:início-fim."""
    return f"{path}:{first}" if last in (None, first) else f"{path}:{min(first, last)}-{max(first, last)}"


def tools() -> list[list[str]]:
    """Programas de clipboard disponíveis, na ordem em que vale tentar."""
    candidates = []
    if os.environ.get("WAYLAND_DISPLAY"):
        candidates.append(["wl-copy"])
    candidates += [["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"], ["pbcopy"]]
    if not os.environ.get("WAYLAND_DISPLAY"):
        candidates.append(["wl-copy"])
    return [command for command in candidates if shutil.which(command[0])]


def copy(text: str) -> str | None:
    """Copia o texto. Devolve o nome do programa usado, ou None se nenhum funcionou."""
    for command in tools():
        try:
            subprocess.run(command, input=text, text=True, check=True, timeout=3,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return command[0]
        except (OSError, subprocess.SubprocessError):
            continue
    return None
