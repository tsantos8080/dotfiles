"""O painel da skill (review_ui.ReviewUi) rodando dentro do `review`, no próprio terminal.

Duas diferenças em relação à skill:
- quando o usuário faz algo que precisa do agente, o worker do PR é aberto se
  não estiver rodando (ele encerra depois de 10 minutos parado e retoma a
  sessão pelo id);
- o cabeçalho diz "review";
- o diff é relido quando chega depois de o painel abrir (rodada nova).
"""

from __future__ import annotations

from pathlib import Path

import review_channel as channel
import review_store as store
from review_ui import RULE, Group, Padding, ReviewUi, Text, render, task_key

from review import worker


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

    def header_text(self):
        screen = self.top()
        width = self.width()
        left = Text.assemble(("review", "bold"), (f" / {task_key(self.info)}", ""),
                             (f" / {screen.suffix}" if screen and screen.suffix else "", ""))
        right = Text(screen.right() if screen else "", "bold")
        pad = width - left.cell_len - right.cell_len
        line = Text.assemble(left, " " * max(2, pad), right) if pad >= 2 else Group(left, right)
        return self.join(render(Padding(Group(line, Text("─" * width, RULE)), (0, 1)), width + 2))


def open_run(run: Path) -> None:
    """Abre o painel da rodada e volta quando o usuário sair dele."""
    ui = StandaloneUi(run)
    try:
        ui.main()
    except KeyboardInterrupt:
        pass
    finally:
        channel.send(run / channel.TO_AGENT, {"type": "closed"})
