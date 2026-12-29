"""Markdown nas telas: as respostas da IA, o briefing e os achados vêm em Markdown.

O núcleo (review_ui) desenha esses textos como `Text(...)`, literal, e o `**negrito**`
aparece cru. O núcleo não muda (é cópia da skill), então o programa troca, antes de
renderizar, cada texto simples que tem marcação de Markdown por um `Markdown` do Rich.
A renderização continua a do núcleo (`render`: Rich com force_terminal, na largura da
tela, convertido para o prompt_toolkit com ANSI), então a quebra é por palavra e a
rolagem anda pelas linhas já renderizadas.

Só vira Markdown o texto sem estilo próprio (um título colorido, um aviso, um trecho de
diff não mudam) e que tem marcação: assim um texto comum, com quebras de linha que
importam, continua como está.
"""

from __future__ import annotations

import re

from rich.markdown import Heading, Markdown
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

# Marcação de Markdown que a IA usa: **negrito**, *itálico*, `código`, títulos, listas, blocos de código e links.
MARKUP = re.compile(
    r"\*\*[^*\n]+\*\*"                     # **negrito**
    r"|__[^_\n]+__"                        # __negrito__
    r"|(?<![\w*])\*[^\s*][^*\n]*\*(?!\w)"  # *itálico*
    r"|`[^`\n]+`"                          # `código`
    r"|^\s{0,3}#{1,6}\s"                   # # título
    r"|^\s{0,3}[-*+]\s+\S"                 # - item
    r"|^\s{0,3}\d+[.)]\s+\S"               # 1. item
    r"|^\s{0,3}(```|~~~)"                  # bloco de código
    r"|^\s{0,3}>\s"                        # citação
    r"|\[[^\]\n]+\]\([^)\s]+\)",           # [link](url)
    re.MULTILINE)


class LeftHeading(Heading):
    """Título alinhado à esquerda: no painel estreito, o centralizado do Rich parece solto."""
    LEVEL_ALIGN: dict = {}


class ReplyMarkdown(Markdown):
    elements = {**Markdown.elements, "heading_open": LeftHeading}

    def __init__(self, markup: str):
        # ansi_dark: cores ANSI sem fundo fixo, legíveis no tema escuro do terminal. Links como "texto (url)":
        # o escape de hyperlink (OSC 8) não passa pela conversão para o prompt_toolkit.
        super().__init__(markup, code_theme="ansi_dark", hyperlinks=False)


def has_markup(text: str) -> bool:
    return bool(MARKUP.search(text))


def plain(text: Text) -> bool:
    """Texto sem estilo nem trechos coloridos: é prosa, não um rótulo ou aviso desenhado pela tela."""
    return not text.spans and not str(text.style or "").strip()


def markdownify(block):
    """Troca, dentro do bloco, cada texto simples com marcação por Markdown. Devolve o bloco (ou o novo)."""
    if isinstance(block, list):
        return [markdownify(item) for item in block]
    if isinstance(block, Text):
        return ReplyMarkdown(block.plain) if plain(block) and has_markup(block.plain) else block
    if isinstance(block, Padding):
        block.renderable = markdownify(block.renderable)
        return block
    if isinstance(block, Table):
        for column in block.columns:
            column._cells = [ReplyMarkdown(cell) if isinstance(cell, str) and has_markup(cell)
                             else markdownify(cell) for cell in column._cells]
        return block
    renderables = getattr(block, "_renderables", None)  # rich.console.Group
    if isinstance(renderables, list):
        block._renderables = [markdownify(item) for item in renderables]
        return block
    if type(block).__name__ == "Bar" and isinstance(getattr(block, "text", None), Text):
        block.text = markdownify(block.text)  # bloco com barra (a pergunta do usuário): a barra segue cada linha
        return block
    if type(block).__name__ == "Focus":
        block.renderable = markdownify(block.renderable)
    return block
