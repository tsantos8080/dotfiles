"""O painel da skill (review_ui.ReviewUi) rodando dentro do `review`, no próprio terminal.

Duas diferenças em relação à skill:
- quando o usuário faz algo que precisa do agente, o worker do PR é aberto se
  não estiver rodando (ele encerra depois de 10 minutos parado e retoma a
  sessão pelo id);
- o cabeçalho diz "review";
- o diff é relido quando chega depois de o painel abrir (rodada nova);
- o texto com Markdown (respostas da IA, briefing, achados) aparece formatado
  (review.markdown), menos no plano de envio e no comentário sendo escrito, que
  mostram o texto exato que vai para o GitHub.
"""

from __future__ import annotations

import review_store as store
from review_ui import RULE, CommentScreen, Focus, Group, Padding, PlanScreen, ReviewUi, Text, render, task_key

from review import worker
from review.markdown import markdownify

RAW_SCREENS = (PlanScreen, CommentScreen)  # mostram o texto exato que será publicado


class StandaloneUi(ReviewUi):
    def changed(self) -> None:
        super().changed()
        # Numa rodada nova o painel abre antes de o worker gravar o diff: relê até ele existir.
        if not self.index:
            self.index = store.diff_index(self.run)

    def tell(self, message: dict) -> dict:
        sent = super().tell(message)
        if message.get("type") in store.WAKES_AGENT - {"closed"}:
            worker.spawn(self.run)
        return sent

    def body_lines(self):
        """O body_lines do núcleo, com o Markdown formatado antes de renderizar (veja review.markdown)."""
        screen = self.top()
        width = self.width()
        key = (id(screen), self.revision, width, self.show_nits)
        if self._cache and self._cache[0] == key:
            return self._cache[1], self._cache[2]
        blocks = screen.body(width) if screen else []
        if not isinstance(screen, RAW_SCREENS):
            blocks = markdownify(blocks)
        lines: list[list] = []
        focus = None
        for block in blocks:
            target = block.renderable if isinstance(block, Focus) else block
            rendered = render(Padding(target, (0, 1)), width + 2)
            if isinstance(block, Focus):
                focus = (len(lines), len(lines) + len(rendered))
            lines += rendered
        self._cache = (key, lines, focus)
        return lines, focus

    def header_text(self):
        screen = self.top()
        width = self.width()
        left = Text.assemble(("review", "bold"), (f" / {task_key(self.info)}", ""),
                             (f" / {screen.suffix}" if screen and screen.suffix else "", ""))
        right = Text(screen.right() if screen else "", "bold")
        pad = width - left.cell_len - right.cell_len
        line = Text.assemble(left, " " * max(2, pad), right) if pad >= 2 else Group(left, right)
        return self.join(render(Padding(Group(line, Text("─" * width, RULE)), (0, 1)), width + 2))
